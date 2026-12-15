"""CLI tests for scripts/sweep_pool_tier.py.

Pin the multi-base wrapper's CLI semantics + aggregation behavior
without actually running the inner sweep (which invokes the full
physics pipeline). Tests monkeypatch `_run_one_base` and then verify
that:

  - The right tier is selected.
  - Each base gets its own out_dir under out_dir/<candidate_id>/.
  - The aggregated multi_base_summary.json shape is correct.
  - Nonzero returncode on any base → wrapper exits 1.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


@pytest.fixture
def sweep_module(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    if "sweep_pool_tier" in sys.modules:
        del sys.modules["sweep_pool_tier"]
    import sweep_pool_tier  # noqa: F401
    return sweep_pool_tier


def _make_fake_run_one_base(returncode: int = 0, *, use_legacy_fields: bool = False):
    """Return a fake _run_one_base that creates a minimal leaderboard.json.

    By default emits the Day 63 refined_* field names (the current
    contract). With ``use_legacy_fields=True``, emits the legacy
    ``nseg16_*`` names so backward-compat fallback is exercised
    explicitly.
    """
    def _fake(ref, args):
        out = args.out_dir / ref.candidate_id
        out.mkdir(parents=True, exist_ok=True)
        if use_legacy_fields:
            # Day 62/early-Day-63 leaderboards used these names.
            lb = [{
                "variant": f"{ref.candidate_id}__synthetic_variant",
                "overrides": {"x": 1.0},
                "refined_signed_ratio": 75.0,
                "refined_n_seg_used": 16,
                "nseg16_max_mpa": 1000.0,  # legacy
                "tier1_max_mpa_nseg8": 990.0,
                "nseg16_convergence_verdict": "converged_at_16",  # legacy
                "refined_all_3_gates_clear": True,
            }]
        else:
            lb = [{
                "variant": f"{ref.candidate_id}__synthetic_variant",
                "overrides": {"x": 1.0},
                "refined_signed_ratio": 75.0,
                "refined_n_seg_used": 8,  # diagnostic stopped at n_seg=8
                "refined_max_mpa": 700.0,  # Day 63 contract
                "refined_convergence_verdict": "converged_at_8",
                "refined_stress_n_seg_used": 8,
                "tier1_max_mpa_nseg8": 690.0,
                "refined_all_3_gates_clear": True,
            }]
        (out / "leaderboard.json").write_text(json.dumps(lb))
        return returncode, out
    return _fake


def test_tier_production_iterates_production_seeds(sweep_module, monkeypatch, tmp_path):
    """--tier production must iterate over every production-tier seed."""
    seen = []

    def fake_run(ref, args):
        seen.append(ref)
        return _make_fake_run_one_base(returncode=0)(ref, args)

    monkeypatch.setattr(sweep_module, "_run_one_base", fake_run)
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "production",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0,1.5",
        "--out-dir", str(tmp_path),
    ])

    rc = sweep_module.main()
    assert rc == 0
    assert len(seen) >= 1, "must dispatch at least one base"
    for ref in seen:
        assert ref.tier == "production", (
            f"--tier production must yield production seeds only; got {ref.tier!r}"
        )


def test_tier_reference_iterates_reference_seeds_only(sweep_module, monkeypatch, tmp_path):
    """--tier reference yields reference-tier members."""
    seen = []

    def fake_run(ref, args):
        seen.append(ref)
        return _make_fake_run_one_base(returncode=0)(ref, args)

    monkeypatch.setattr(sweep_module, "_run_one_base", fake_run)
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "reference",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0",
        "--out-dir", str(tmp_path),
    ])

    rc = sweep_module.main()
    assert rc == 0
    for ref in seen:
        assert ref.tier == "reference"


def test_aggregate_summary_shape(sweep_module, monkeypatch, tmp_path):
    """multi_base_summary.json must have the documented top-level shape."""
    monkeypatch.setattr(sweep_module, "_run_one_base", _make_fake_run_one_base())
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "production",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0",
        "--out-dir", str(tmp_path),
    ])

    rc = sweep_module.main()
    assert rc == 0
    summary_path = tmp_path / "multi_base_summary.json"
    assert summary_path.exists()
    summary = json.loads(summary_path.read_text())
    for key in ("generated_at_utc", "tier", "family", "edge", "params",
                "ratio_band", "target_yield_mpa", "n_steps", "bases",
                "gate_clearing_variants_flat", "n_total_gate_clearing_variants",
                "overall_wall_time_s"):
        assert key in summary, f"missing top-level key {key!r}"
    # Each base entry has a base_id + tier + n_gate_clearing
    for base in summary["bases"]:
        assert "base_id" in base
        assert "tier" in base
        assert "n_gate_clearing" in base


def test_failed_base_propagates_nonzero_exit(sweep_module, monkeypatch, tmp_path):
    """If any base run returns nonzero, wrapper exits 1."""
    monkeypatch.setattr(sweep_module, "_run_one_base",
                        _make_fake_run_one_base(returncode=2))
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "production",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0",
        "--out-dir", str(tmp_path),
    ])

    rc = sweep_module.main()
    assert rc == 1, f"nonzero base returncode must yield exit 1; got {rc}"


def test_unknown_tier_rejected_by_argparse(sweep_module, monkeypatch, tmp_path):
    """--tier must be production / reserve / reference / all."""
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "bogus",
        "--edge", "mount_anchor",
        "--param", "x:mult:1.0",
        "--out-dir", str(tmp_path),
    ])
    with pytest.raises(SystemExit):
        sweep_module.main()


# ---------------------------------------------------------------------------
# Day 64 reviewer F3 — refined_* fields must survive aggregation
# ---------------------------------------------------------------------------


def test_refined_fields_propagate_into_multi_base_summary(sweep_module, monkeypatch, tmp_path):
    """When per-base leaderboards use the Day 63 refined_* contract
    (with refined_max_mpa / refined_convergence_verdict /
    refined_stress_n_seg_used = 8 for converged-at-N rows), the
    aggregated multi_base_summary.json must preserve those values.
    Catches regressions where the aggregator silently falls back to
    legacy nseg16_* lookups."""
    monkeypatch.setattr(
        sweep_module, "_run_one_base",
        _make_fake_run_one_base(returncode=0, use_legacy_fields=False),
    )
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "production",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0",
        "--out-dir", str(tmp_path),
    ])
    rc = sweep_module.main()
    assert rc == 0
    summary = json.loads((tmp_path / "multi_base_summary.json").read_text())
    flat = summary["gate_clearing_variants_flat"]
    assert flat, "expected at least one gate-clearing variant"
    for r in flat:
        # refined_max_mpa from leaderboard (700.0), NOT legacy nseg16_max_mpa
        assert r["refined_max_mpa"] == 700.0, (
            f"refined_max_mpa not preserved; got {r.get('refined_max_mpa')!r}"
        )
        # refined_stress_n_seg_used = 8 (diagnostic stopped at n_seg=8)
        assert r["refined_stress_n_seg_used"] == 8, (
            f"refined_stress_n_seg_used not preserved; "
            f"got {r.get('refined_stress_n_seg_used')!r}"
        )
        # verdict comes from refined_convergence_verdict, not legacy
        assert r["verdict"] == "converged_at_8"


def test_legacy_nseg16_fields_still_aggregate(sweep_module, monkeypatch, tmp_path):
    """Backward-compat: leaderboards from sweep runs predating Day 63
    use the nseg16_* names. The aggregator must still pick those up
    via fallback so old artifacts do not break new wrapper runs."""
    monkeypatch.setattr(
        sweep_module, "_run_one_base",
        _make_fake_run_one_base(returncode=0, use_legacy_fields=True),
    )
    monkeypatch.setattr("sys.argv", [
        "sweep_pool_tier.py",
        "--tier", "production",
        "--edge", "mount_anchor",
        "--param", "blade_thickness_mm:mult:1.0",
        "--out-dir", str(tmp_path),
    ])
    rc = sweep_module.main()
    assert rc == 0
    summary = json.loads((tmp_path / "multi_base_summary.json").read_text())
    flat = summary["gate_clearing_variants_flat"]
    assert flat, "expected at least one gate-clearing variant"
    for r in flat:
        # Legacy nseg16_max_mpa = 1000.0 falls through to refined_max_mpa
        # in the aggregated row.
        assert r["refined_max_mpa"] == 1000.0
        assert r["verdict"] == "converged_at_16"
