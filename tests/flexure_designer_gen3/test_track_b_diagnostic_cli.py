"""Regression tests for the CLI summary helpers in
``scripts/track_b_stress_diagnostic.py`` (per Day 41 follow-up reviewer F3).

These helpers were added under reviewer Findings F2/F3/F4/F5 and the follow-up
F1/F2 in `docs/reviewer/2026-05-09-gen3-day41-*-reviewer-packet.md`. They are
not in a normal importable module path because they live in `scripts/`; we
import the script via ``importlib.util.spec_from_file_location`` so the
helpers can be exercised directly.

The CLI is the public Track B diagnostic interface. Schema fields landed in
``summary.json`` (``summary_basis``, ``terminal_level_n_seg``,
``converged_level_n_seg``, ``vol_frac_above_270``, the ``a_archive_ts`` /
``b_archive_ts`` keys on pairwise verdicts, and the root
``summary_level_policy`` string) are part of the contract downstream tooling
reads. Tests here pin the contract.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Module loader — lift helpers out of the script for direct testing.
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "track_b_stress_diagnostic.py"


def _load_cli_module():
    spec = importlib.util.spec_from_file_location(
        "track_b_stress_diagnostic_cli", _SCRIPT_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cli():
    return _load_cli_module()


# ---------------------------------------------------------------------------
# Synthetic per-candidate JSON builder.
# ---------------------------------------------------------------------------


def _build_synthetic_candidate_json(
    *,
    candidate_id: str,
    archive_ts: str,
    convergence_verdict: str,
    n_seg_levels: tuple[int, ...] = (1, 2),
    peak_body: str = "stage_a_lever",
    peak_element: str = "stage_a_lever__input_arm__seg_2_of_2",
    peak_fiber: str = "top",
    max_stress: float = 1234.5,
    p99_stress: float = 1230.0,
    strain_energy: float = 100.0,
    vol_frac_270: float = 0.42,
) -> dict:
    """Produce the minimum subset of fields ``build_candidate_summary_entry``
    reads. Mirrors the orchestration's ``to_self_contained_dict`` shape but
    without the full per-element distribution arrays.

    ``converged_relative_to_previous`` is derived from ``convergence_verdict``:
    if the verdict is ``converged_at_N``, the level with n_seg==N gets True;
    all others (except the first, which always gets None) get False.  This
    ensures that ``_recompute_verdict_from_per_level`` (Day 51 F1) agrees with
    the stated ``convergence_verdict`` in the produced JSON.
    """
    # Parse which n_seg should be marked as converged (if any)
    converged_at_nseg: int | None = None
    if convergence_verdict.startswith("converged_at_"):
        try:
            converged_at_nseg = int(convergence_verdict.split("_")[-1])
        except (ValueError, IndexError):
            converged_at_nseg = None

    per_level = []
    for n_seg in n_seg_levels:
        if n_seg == n_seg_levels[0]:
            cvp = None
        elif converged_at_nseg is not None and n_seg == converged_at_nseg:
            cvp = True
        else:
            cvp = False
        per_level.append({
            "n_seg": n_seg,
            "final_step": {
                "max_bending_stress_proxy_mpa": max_stress,
                "bending_stress_proxy_percentiles": {
                    "p50": p99_stress * 0.5,
                    "p90": p99_stress * 0.9,
                    "p95": p99_stress * 0.95,
                    "p99": p99_stress,
                },
                "strain_energy_nmm_total": strain_energy,
                "vol_frac_above": {
                    "100": 1.0,
                    "270": vol_frac_270,
                    "1200": vol_frac_270 * 0.4,
                    "5000": 0.0,
                },
            },
            "global_peak_step": {},
            "localization": {
                "peak_body": peak_body,
                "peak_element_id": peak_element,
                "peak_segment_id": peak_element,
                "peak_fiber": peak_fiber,
                "peak_step": 20,
                "peak_centroid_xy_deformed_mm": [10.0, 5.0],
            },
            "converged_relative_to_previous": cvp,
            "wall_time_s": 0.05,
        })
    return {
        "candidate_metadata": {
            "candidate_id": candidate_id,
            "source_archive_path": f"/abs/runs_gen3/wli_v0/{archive_ts}",
            "family": "lever_then_lever",
            "seed": 42,
        },
        "compiled_geometry_summary": {"bodies": [], "flexures": []},
        "spec_summary": {},
        "solver_constants": {},
        "per_level_results": per_level,
        "convergence_verdict": convergence_verdict,
        "overall_wall_time_s": 0.1,
    }


# ---------------------------------------------------------------------------
# Tests — pure helpers.
# ---------------------------------------------------------------------------


def test_parse_converged_n_seg(cli):
    assert cli.parse_converged_n_seg("converged_at_2") == 2
    assert cli.parse_converged_n_seg("converged_at_4") == 4
    assert cli.parse_converged_n_seg("converged_at_8") == 8
    assert cli.parse_converged_n_seg("non_converged") is None
    assert cli.parse_converged_n_seg("") is None
    assert cli.parse_converged_n_seg("converged_at_garbage") is None


def test_candidate_key_archive_aware(cli):
    a = {"archive_ts": "20260508T215318Z", "candidate_id": "cand_X"}
    b = {"archive_ts": "20260508T180509Z", "candidate_id": "cand_X"}
    # F2 — same candidate_id, different archive_ts → DIFFERENT keys
    assert cli.candidate_key(a) != cli.candidate_key(b)


def test_pairwise_verdict_body_and_element_only(cli):
    """F4 — verdict uses body+element only; fiber preserved as diagnostic flag."""
    loc_same = {"peak_body": "B", "peak_element_id": "E", "peak_fiber": "top"}
    loc_diff_fiber = {"peak_body": "B", "peak_element_id": "E", "peak_fiber": "bottom"}
    loc_diff_elem = {"peak_body": "B", "peak_element_id": "E2", "peak_fiber": "top"}
    loc_diff_body = {"peak_body": "B2", "peak_element_id": "E", "peak_fiber": "top"}

    # Same body, same element, different fiber → still "same_body_same_element"
    v = cli.compute_pairwise_verdict(loc_same, loc_diff_fiber)
    assert v["verdict"] == "same_body_same_element"
    assert v["shared_fiber_diagnostic_only"] is False
    assert v["shared_body"] is True
    assert v["shared_element_id"] is True

    # Same body, different element → "same_body_different_element"
    assert cli.compute_pairwise_verdict(loc_same, loc_diff_elem)["verdict"] == "same_body_different_element"

    # Different body → "different_body"
    assert cli.compute_pairwise_verdict(loc_same, loc_diff_body)["verdict"] == "different_body"


def test_summary_basis_uses_converged_level(cli):
    """F3 — summary_basis = "converged_level" when verdict is converged_at_N."""
    d = _build_synthetic_candidate_json(
        candidate_id="cand_A",
        archive_ts="20260508T215318Z",
        convergence_verdict="converged_at_2",
    )
    entry = cli.build_candidate_summary_entry(d, archive_ts="20260508T215318Z")
    assert entry["summary_basis"] == "converged_level"
    assert entry["converged_level_n_seg"] == 2
    assert entry["terminal_level_n_seg"] == 2  # n_seg_levels=(1,2), terminal=2
    assert entry["vol_frac_above_270"] == 0.42  # F5 — populated, not None
    assert entry["max_bending_stress_proxy_mpa"] == 1234.5
    assert entry["p99_bending_stress_proxy_mpa"] == 1230.0


def test_summary_basis_falls_back_for_non_converged(cli):
    """F3 — summary_basis falls back to terminal level when non_converged."""
    d = _build_synthetic_candidate_json(
        candidate_id="cand_B",
        archive_ts="20260508T215318Z",
        convergence_verdict="non_converged",
        n_seg_levels=(1, 2, 4, 8),
    )
    entry = cli.build_candidate_summary_entry(d, archive_ts="20260508T215318Z")
    assert entry["summary_basis"] == "terminal_level_fallback_for_non_converged"
    assert entry["converged_level_n_seg"] is None
    assert entry["terminal_level_n_seg"] == 8


def test_compute_summary_includes_policy_string(cli):
    """F3 — summary_level_policy must be present so downstream tooling
    can interpret which level the entries reference."""
    entries = [
        cli.build_candidate_summary_entry(
            _build_synthetic_candidate_json(
                candidate_id="A",
                archive_ts="20260508T214432Z",
                convergence_verdict="converged_at_2",
            ),
            archive_ts="20260508T214432Z",
        ),
        cli.build_candidate_summary_entry(
            _build_synthetic_candidate_json(
                candidate_id="B",
                archive_ts="20260508T215318Z",
                convergence_verdict="converged_at_2",
                peak_body="other_body",
            ),
            archive_ts="20260508T215318Z",
        ),
    ]
    summary = cli.compute_summary(entries)
    assert "summary_level_policy" in summary
    assert "converged" in summary["summary_level_policy"].lower()
    assert summary["rollup_verdict"] == "all_different"
    assert summary["conditional_secondary_reference_should_run"] is False


def test_pairwise_keys_carry_archive_ts(cli):
    """F2 — pairwise verdict objects identify candidates by both
    candidate_id and archive_ts so downstream consumers can disambiguate
    duplicate-ID candidates from different archives."""
    e1 = cli.build_candidate_summary_entry(
        _build_synthetic_candidate_json(
            candidate_id="cand_X",
            archive_ts="20260508T214432Z",
            convergence_verdict="converged_at_2",
        ),
        archive_ts="20260508T214432Z",
    )
    e2 = cli.build_candidate_summary_entry(
        _build_synthetic_candidate_json(
            candidate_id="cand_X",  # same id
            archive_ts="20260508T215318Z",  # different archive
            convergence_verdict="converged_at_2",
        ),
        archive_ts="20260508T215318Z",
    )
    summary = cli.compute_summary([e1, e2])
    assert len(summary["pairwise_hotspot_verdicts"]) == 1
    p = summary["pairwise_hotspot_verdicts"][0]
    assert p["a_archive_ts"] == "20260508T214432Z"
    assert p["b_archive_ts"] == "20260508T215318Z"
    assert p["a_candidate_id"] == "cand_X"
    assert p["b_candidate_id"] == "cand_X"


def test_rebuild_from_files_keeps_duplicate_ids(cli, tmp_path):
    """F2 — duplicate candidate_id from different archives must be retained
    in the rebuilt summary; the CLI dedup is keyed by (archive_ts, candidate_id)."""
    # Two synthetic per-candidate JSONs with the SAME candidate_id but DIFFERENT
    # source_archive_path. Pre-fix CLI dropped one; post-fix CLI keeps both.
    d1 = _build_synthetic_candidate_json(
        candidate_id="cand_dup",
        archive_ts="20260508T214432Z",
        convergence_verdict="converged_at_2",
    )
    d2 = _build_synthetic_candidate_json(
        candidate_id="cand_dup",  # same!
        archive_ts="20260508T215318Z",
        convergence_verdict="converged_at_2",
        peak_body="other_body",  # different localization
    )
    (tmp_path / "cand_dup_seed42__20260508T214432Z.json").write_text(json.dumps(d1))
    (tmp_path / "cand_dup_seed42__20260508T215318Z.json").write_text(json.dumps(d2))

    summary = cli.rebuild_summary_from_files(tmp_path)
    assert len(summary["candidates"]) == 2  # both retained
    archive_tses = {c["archive_ts"] for c in summary["candidates"]}
    assert archive_tses == {"20260508T214432Z", "20260508T215318Z"}
    # Both have F3 schema fields
    for c in summary["candidates"]:
        assert "summary_basis" in c
        assert "converged_level_n_seg" in c
        assert "terminal_level_n_seg" in c
        assert "vol_frac_above_270" in c
    # Pairwise verdict reflects the different localizations
    assert len(summary["pairwise_hotspot_verdicts"]) == 1
    assert summary["pairwise_hotspot_verdicts"][0]["verdict"] == "different_body"
    # Policy string present
    assert "summary_level_policy" in summary


def test_rebuild_skips_summary_json(cli, tmp_path):
    """rebuild_summary_from_files must NOT consume an existing summary.json
    as if it were a per-candidate JSON. (Belt-and-suspenders against a
    self-consuming append loop.)"""
    d1 = _build_synthetic_candidate_json(
        candidate_id="cand_S",
        archive_ts="20260508T214432Z",
        convergence_verdict="converged_at_2",
    )
    (tmp_path / "cand_S_seed42__20260508T214432Z.json").write_text(json.dumps(d1))
    # Pre-existing summary.json — must be ignored during rebuild
    (tmp_path / "summary.json").write_text(json.dumps({"stale": "garbage"}))

    summary = cli.rebuild_summary_from_files(tmp_path)
    assert len(summary["candidates"]) == 1
    assert summary["candidates"][0]["candidate_id"] == "cand_S"


# ---------------------------------------------------------------------------
# Integration test — exercise the CLI's --rebuild-summary-only path end-to-end
# via subprocess (per Day 41 follow-up F2). Locks down the user-facing
# behavior, not just the helpers.
# ---------------------------------------------------------------------------


def test_cli_rebuild_summary_only_subprocess(tmp_path):
    """End-to-end CLI test: write 2 per-candidate JSONs sharing candidate_id
    but differing on archive_ts + an old-format summary.json, invoke the CLI
    with --rebuild-summary-only, and assert the rebuilt summary.json has the
    F2/F3/F5 schema fields and keeps both candidates."""
    import subprocess
    import sys

    d1 = _build_synthetic_candidate_json(
        candidate_id="cand_dup",
        archive_ts="20260508T214432Z",
        convergence_verdict="converged_at_2",
    )
    d2 = _build_synthetic_candidate_json(
        candidate_id="cand_dup",
        archive_ts="20260508T215318Z",
        convergence_verdict="non_converged",
        n_seg_levels=(1, 2, 4, 8),
        peak_body="other_body",
    )
    (tmp_path / "cand_dup_seed42__20260508T214432Z.json").write_text(json.dumps(d1))
    (tmp_path / "cand_dup_seed42__20260508T215318Z.json").write_text(json.dumps(d2))
    # Old-format summary.json that pre-dates F2/F3/F5 — should be overwritten
    (tmp_path / "summary.json").write_text(json.dumps({
        "candidates": [{"candidate_id": "old_format_only", "archive_ts": "stale"}],
        "rollup_verdict": "stale_value",
    }))

    env = {"PYTHONPATH": str(_REPO_ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    # Inherit PATH so .venv python resolves
    import os as _os
    env = {**_os.environ, **env}

    result = subprocess.run(
        [sys.executable, str(_SCRIPT_PATH),
         "--output-dir", str(tmp_path),
         "--rebuild-summary-only"],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert result.returncode == 0, (
        f"CLI exited {result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}"
    )
    assert "Rebuilt summary.json" in result.stdout

    summary = json.loads((tmp_path / "summary.json").read_text())
    # F2 — both candidates retained despite shared candidate_id
    assert len(summary["candidates"]) == 2
    archive_tses = sorted(c["archive_ts"] for c in summary["candidates"])
    assert archive_tses == ["20260508T214432Z", "20260508T215318Z"]
    # F3 — schema fields present on every entry
    for c in summary["candidates"]:
        assert "summary_basis" in c
        assert "converged_level_n_seg" in c
        assert "terminal_level_n_seg" in c
        # F5 — vol_frac_above_270 populated (not the missing-key None footgun)
        assert c["vol_frac_above_270"] == 0.42
    # Pairwise verdicts use archive-aware identity (F2)
    pv = summary["pairwise_hotspot_verdicts"]
    assert len(pv) == 1
    assert pv[0]["a_archive_ts"] != pv[0]["b_archive_ts"]
    # Different bodies → different_body verdict
    assert pv[0]["verdict"] == "different_body"
    # Root carries the policy string (F3)
    assert "summary_level_policy" in summary
    # Stale "old_format_only" entry is gone
    candidate_ids = [c["candidate_id"] for c in summary["candidates"]]
    assert "old_format_only" not in candidate_ids
