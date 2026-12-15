"""Unit tests for scripts/single_edge_perturb_sweep.py helpers.

Day 61 (reviewer Day 58-59 packet's productization step): pin the
param-grid parser, grid enumerator, and variant-label generator. The
end-to-end pipeline (surrogate → diagnostic → refined-audit) is tested
implicitly by the smoke-test invocation in the experiment log; these
unit tests cover only the deterministic CLI/data-shaping helpers.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


@pytest.fixture
def sweep_module(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    if "single_edge_perturb_sweep" in sys.modules:
        del sys.modules["single_edge_perturb_sweep"]
    import single_edge_perturb_sweep  # noqa: F401
    return single_edge_perturb_sweep


def test_parse_param_arg_mult(sweep_module):
    spec = sweep_module._parse_param_arg("blade_thickness_mm:mult:1.0,1.25,1.5")
    assert spec.name == "blade_thickness_mm"
    assert spec.op == "mult"
    assert spec.values == (1.0, 1.25, 1.5)


def test_parse_param_arg_set(sweep_module):
    spec = sweep_module._parse_param_arg("n_blade_pairs:set:2,3,4")
    assert spec.name == "n_blade_pairs"
    assert spec.op == "set"
    assert spec.values == (2.0, 3.0, 4.0)


def test_parse_param_arg_strips_whitespace(sweep_module):
    spec = sweep_module._parse_param_arg(" t : mult : 1.0 , 2.0 ")
    assert spec.name == "t"
    assert spec.op == "mult"
    assert spec.values == (1.0, 2.0)


def test_parse_param_arg_bad_op_raises(sweep_module):
    with pytest.raises(argparse.ArgumentTypeError):
        sweep_module._parse_param_arg("foo:scale:1.0,2.0")


def test_parse_param_arg_no_values_raises(sweep_module):
    with pytest.raises(argparse.ArgumentTypeError):
        sweep_module._parse_param_arg("foo:mult:")


def test_parse_param_arg_non_numeric_raises(sweep_module):
    with pytest.raises(argparse.ArgumentTypeError):
        sweep_module._parse_param_arg("foo:mult:abc")


def test_parse_param_arg_missing_field_raises(sweep_module):
    with pytest.raises(argparse.ArgumentTypeError):
        sweep_module._parse_param_arg("not-enough-colons")


def test_enumerate_grid_mult(sweep_module):
    specs = [sweep_module.ParamSpec("t", "mult", (1.0, 2.0))]
    baseline = {"t": 0.5}
    grid = sweep_module._enumerate_grid(specs, baseline)
    assert grid == [{"t": 0.5}, {"t": 1.0}]


def test_enumerate_grid_set(sweep_module):
    specs = [sweep_module.ParamSpec("n", "set", (2.0, 3.0))]
    grid = sweep_module._enumerate_grid(specs, {"n": 999.0})  # baseline ignored
    assert grid == [{"n": 2.0}, {"n": 3.0}]


def test_enumerate_grid_cartesian_product(sweep_module):
    specs = [
        sweep_module.ParamSpec("t", "mult", (1.0, 2.0)),
        sweep_module.ParamSpec("n", "set", (2.0, 3.0)),
    ]
    baseline = {"t": 0.5, "n": 99.0}
    grid = sweep_module._enumerate_grid(specs, baseline)
    assert len(grid) == 4  # 2 × 2
    assert {"t": 0.5, "n": 2.0} in grid
    assert {"t": 0.5, "n": 3.0} in grid
    assert {"t": 1.0, "n": 2.0} in grid
    assert {"t": 1.0, "n": 3.0} in grid


def test_enumerate_grid_mult_missing_baseline_raises(sweep_module):
    """Day 63 reviewer F1: both mult and set require the baseline param
    to exist; mult additionally requires it for the multiplication."""
    specs = [sweep_module.ParamSpec("missing_param", "mult", (1.0, 2.0))]
    with pytest.raises(SystemExit, match="not present on the selected edge"):
        sweep_module._enumerate_grid(specs, {})


def test_enumerate_grid_set_unknown_param_raises_by_default(sweep_module):
    """Day 63 reviewer F1 (P1): a `set` op against a non-existent param
    must raise. Previously this silently injected an unknown key; a
    typo (blade_thicknes_mm) would produce no-op variants labelled as
    if they differed."""
    specs = [sweep_module.ParamSpec("blade_thicknes_mm", "set", (1.0, 2.0))]
    baseline = {"blade_thickness_mm": 0.5}  # note correct name in baseline
    with pytest.raises(SystemExit, match="not present on the selected edge"):
        sweep_module._enumerate_grid(specs, baseline)


def test_enumerate_grid_allow_new_param_set_succeeds(sweep_module):
    """Escape hatch: --allow-new-param permits set on a missing baseline."""
    specs = [sweep_module.ParamSpec("brand_new_param", "set", (1.0, 2.0))]
    grid = sweep_module._enumerate_grid(specs, {}, allow_new_param=True)
    assert grid == [{"brand_new_param": 1.0}, {"brand_new_param": 2.0}]


def test_enumerate_grid_allow_new_param_mult_still_raises(sweep_module):
    """Even with --allow-new-param, mult requires a baseline (cannot
    multiply by a missing value). Fail loudly rather than treat baseline
    as 1.0 implicitly."""
    specs = [sweep_module.ParamSpec("brand_new_param", "mult", (1.0, 2.0))]
    with pytest.raises(SystemExit, match="mult.*baseline"):
        sweep_module._enumerate_grid(specs, {}, allow_new_param=True)


def test_variant_label_int_like(sweep_module):
    label = sweep_module._variant_label({"n_blade_pairs": 3.0})
    assert label == "n_blade_pairs=3"


def test_variant_label_float_strips_dot(sweep_module):
    label = sweep_module._variant_label({"blade_thickness_mm": 1.25})
    assert "." not in label
    assert "blade_thickness_mm=1p25" == label


def test_variant_label_sorted_keys(sweep_module):
    label = sweep_module._variant_label({"z_param": 1.0, "a_param": 2.0})
    # alphabetical
    assert label.startswith("a_param=") and "z_param=" in label


# ---------------------------------------------------------------------------
# Day 65 reviewer F1 — Tier 2 failure must propagate as exit 1
# ---------------------------------------------------------------------------


def test_main_propagates_tier2_failure_as_nonzero_exit(sweep_module, tmp_path, monkeypatch):
    """Day 64 reviewer F1 (regression): if Tier 0 and Tier 1 succeed but
    the Tier 2 (n_seg=16) diagnostic returns nonzero, single_edge_perturb_sweep
    must exit 1. Previously the script printed the stderr tail and continued,
    producing a leaderboard.json that LOOKED successful with partial refined
    fields — the pool-wrapper would then aggregate those into a misleading
    multi_base_summary.

    This test pins the exact failure path by monkeypatching `_run_diagnostic`
    so Tier 1 succeeds and Tier 2 fails, while leaving the surrogate +
    track_b summary writers intact. We rely on the production canonical
    pool's cand_0024 baseline (real artifact on disk) to produce a real
    Tier 0 + Tier 1 result.
    """
    import json

    diag_calls = []

    def fake_run_diagnostic(out_dir, candidate_dirs, **kwargs):
        n_seg_levels = kwargs.get("n_seg_levels", "")
        n_seg_conditional = kwargs.get("n_seg_conditional", 0)
        archive_root_for_spec = kwargs.get("archive_root_for_spec")
        diag_calls.append(("call", n_seg_levels, n_seg_conditional))
        # Always copy spec across so subsequent code can read it
        spec_dst = out_dir / "problem_spec.json"
        if not spec_dst.exists() and archive_root_for_spec is not None:
            spec_dst.write_text(
                (archive_root_for_spec / "problem_spec.json").read_text()
            )
        # First call (Tier 1): write a minimal summary.json with a
        # sub-yield row so Tier 2 promotion fires.
        if n_seg_conditional == 0:
            (out_dir / "summary.json").write_text(json.dumps({
                "candidates": [{
                    "candidate_id": candidate_dirs[0].name,
                    "max_bending_stress_proxy_mpa": 1000.0,
                    "p99_bending_stress_proxy_mpa": 400.0,
                    "vol_frac_above_1200": 0.0,
                    "convergence_verdict": "non_converged",
                }]
            }))
            return {"returncode": 0, "stdout_tail": "", "stderr_tail": "",
                    "wall_time_s": 0.01}
        # Second call (Tier 2): simulate failure.
        return {"returncode": 1, "stdout_tail": "",
                "stderr_tail": "synthetic Tier 2 failure",
                "wall_time_s": 0.01}

    monkeypatch.setattr(sweep_module, "_run_diagnostic", fake_run_diagnostic)
    out_dir = tmp_path / "edge_sweep_smoke"
    monkeypatch.setattr("sys.argv", [
        "single_edge_perturb_sweep.py",
        "--base-canonical", "lever_then_lever_cand_0024",
        "--edge", "mount_anchor",
        "--param", "n_blade_pairs:set:2",
        "--out-dir", str(out_dir),
    ])

    rc = sweep_module.main()
    assert rc == 1, (
        f"Tier 2 diagnostic failure must propagate as exit 1; got {rc}"
    )
    # Tier 1 + Tier 2 should both have been attempted
    assert len(diag_calls) == 2, f"expected 2 diagnostic calls, got {len(diag_calls)}"
