"""Tests for builder/tree_screen.py — P2 of the generative composition search.

P2 exit criterion: screen reproduces the known-good/known-bad split of
existing nest_search pair sweeps.

Coverage
--------
KNOWN-GOOD trees (must PASS the screen):
  1. Compound parallelogram (nest_series): guide nested in guide
     Measured values (from test_tree.py physics smoke + direct probe):
       ratio ≈ 1.0000, parasitic ≈ 2.75e-6, tilt ≈ 2.21e-7, lf ≈ 2886
     ScreenSpec: target_ratio=1.0, ratio_rel_tol=0.5, expected_sign="same",
       max_parasitic_frac=0.05, max_tilt_rad_per_mm=1e-3

  2. Chained lever→guide (nest_chained): 3.3× amplifier
     Measured values (from test_chained.py + direct probe):
       ratio ≈ 0.335, parasitic ≈ 1.52e-4, tilt ≈ 1.23e-4, lf ≈ 2578
     ScreenSpec: target_ratio=0.335, ratio_rel_tol=0.5, expected_sign="opposite",
       max_parasitic_frac=0.05, max_tilt_rad_per_mm=5e-3

KNOWN-BAD trees (kill paths):
  (a) ratio_kill — geometry cannot hit target_ratio (e.g. lever→guide asked for
      ratio=0.01 when physics gives ~0.33)
  (b) buckling_kill — monkeypatched compute_buckling_load_factor returns lf=2.0 (<4.0);
      real-physics tree-expressible geometries do not reach lf<4 at unit load
      (thin blade compounds give lf≈20–27 minimum), so this path is tested via
      monkeypatching (explicitly noted per spec).
  (c) expand_failed — unknown leaf kind; expand_tree raises, caught as kill

ADDITIONAL coverage:
  - All-gates-recorded: a tree failing two gates lists both kill_reasons
  - screen_trees batch + artifacts: writes records/NNN.json + summary.json
  - sign gate kill
  - parasitic gate kill
  - tilt gate kill
  - lower_failed / solve_failed paths via monkeypatching
"""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
from flexure_designer_gen3.builder.composition import EnvelopeRect
from flexure_designer_gen3.builder.tree import Leaf, Node
from flexure_designer_gen3.builder.tree_screen import (
    ScreenRecord,
    ScreenSpec,
    screen_tree,
    screen_trees,
)
from flexure_designer_gen3.buckling import BucklingResult

# ---------------------------------------------------------------------------
# Shared params — identical to test_tree.py / test_chained.py for traceability
# ---------------------------------------------------------------------------

# Compound parallelogram leaves (from builder/compound.py COMPOUND_PARALLELOGRAM_PARAMS)
_CP_OUTER = {
    "blade_len_mm": CP["outer_blade_len_mm"],
    "blade_t_mm": CP["outer_blade_t_mm"],
    "span_mm": CP["outer_span_mm"],
}
_CP_INNER = {
    "blade_len_mm": CP["inner_blade_len_mm"],
    "blade_t_mm": CP["inner_blade_t_mm"],
    "span_mm": CP["inner_span_mm"],
}

# Lever→guide (winning recipe from test_chained.py::test_chained_lever_guide_amplifies_cleanly)
_LEVER_P = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE_Y_P = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y"}


def _make_compound_tree() -> Node:
    """Compound parallelogram as a nest_series tree."""
    return Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        host_body_id="stage",
        label="compound_parallelogram",
    )


def _make_chained_tree() -> Node:
    """Chained lever→guide as a nest_chained tree (3.3× amplifier)."""
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="lever_guide_chained",
    )


# ---------------------------------------------------------------------------
# KNOWN-GOOD: compound parallelogram passes the screen
# ---------------------------------------------------------------------------
#
# Measured values (see module docstring + direct probe run 2026-06-09):
#   ratio ≈ 1.0000000671  (target 1.0, well within rel_tol=0.5)
#   parasitic_frac ≈ 2.75e-6  (<< max 0.05)
#   tilt_rad_per_mm ≈ 2.21e-7  (<< max 1e-3)
#   buckling_lf ≈ 2886.5  (>> min 4.0)
#   sign: same (output and input move in the same direction for a compound guide)

def test_known_good_compound_parallelogram_passes():
    """Compound parallelogram tree passes with spec matching its design intent."""
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
    )
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "pass", (
        f"Compound parallelogram should pass but was killed: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.kill_reasons == []
    # Measured values match expected physics
    assert rec.ratio is not None
    assert abs(rec.ratio - 1.0) < 0.05, f"ratio={rec.ratio} unexpectedly far from 1.0"
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py): nested
    # compound inner blades flex only over their FREE length, moving parasitic
    # (~2.8e-6 -> ~2.1e-4) and tilt (~2.2e-7 -> ~3.0e-5) TOWARD the realized FEA
    # (verify_realized parasitic ~2.1e-3). Thresholds updated to the corrected,
    # more-honest values; the screen still passes the mechanism as precise.
    assert rec.parasitic_frac is not None and rec.parasitic_frac < 1e-3
    assert rec.tilt_rad_per_mm is not None and rec.tilt_rad_per_mm < 1e-4
    assert rec.buckling_load_factor is not None and rec.buckling_load_factor > 100.0


# ---------------------------------------------------------------------------
# KNOWN-GOOD: chained lever→guide passes the screen
# ---------------------------------------------------------------------------
#
# Measured values (see module docstring + direct probe run 2026-06-09):
#   ratio ≈ 0.3354  (target 0.335, within rel_tol=0.5)
#   parasitic_frac ≈ 1.52e-4  (<< max 0.05)
#   tilt_rad_per_mm ≈ 1.23e-4  (< max 5e-3)
#   buckling_lf ≈ 2578  (>> min 4.0)
#   sign: opposite (lever inverts; the output moves opposite to the input)
#
# Note: the sign is "opposite" because the lever inverts the direction of motion.
# The lowering.py motion_transform for the lever declares sign="opposite", and
# the linear displacement field confirms: output is negative when input is positive.

def test_known_good_chained_lever_guide_passes():
    """Chained lever→guide 3.3× amplifier tree passes with spec matching its design intent."""
    spec = ScreenSpec(
        target_ratio=0.335,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=5e-3,
        min_buckling_load_factor=4.0,
    )
    rec = screen_tree(_make_chained_tree(), spec)
    assert rec.verdict == "pass", (
        f"Chained lever→guide should pass but was killed: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.kill_reasons == []
    # Measured values match expected physics (within test tolerance)
    assert rec.ratio is not None
    assert 0.25 < rec.ratio < 0.45, f"ratio={rec.ratio} outside expected amplifier band"
    assert rec.parasitic_frac is not None and rec.parasitic_frac < 0.01
    assert rec.tilt_rad_per_mm is not None and rec.tilt_rad_per_mm < 1e-3
    assert rec.buckling_load_factor is not None and rec.buckling_load_factor > 100.0


# ---------------------------------------------------------------------------
# KNOWN-BAD: kill path (a) — ratio_kill
# ---------------------------------------------------------------------------

def test_ratio_kill():
    """A tree failing the ratio gate is killed with a ratio_kill reason.

    The chained lever→guide naturally produces ratio ≈ 0.335 (3.3× amplifier).
    Setting target_ratio=0.01 (100× amplifier target) with a tight tolerance
    guarantees a ratio miss.
    """
    spec = ScreenSpec(
        target_ratio=0.01,
        ratio_rel_tol=0.1,  # tight: allows ratio in [0.009, 0.011]
    )
    rec = screen_tree(_make_chained_tree(), spec)
    assert rec.verdict == "kill"
    ratio_kills = [r for r in rec.kill_reasons if r.startswith("ratio_kill")]
    assert ratio_kills, f"Expected ratio_kill in {rec.kill_reasons}"
    assert rec.solve_ok  # physics succeeded; only the gate failed


# ---------------------------------------------------------------------------
# KNOWN-BAD: kill path (b) — buckling_kill (monkeypatched)
# ---------------------------------------------------------------------------
#
# MONKEYPATCHED: Real-physics tree-expressible geometries do not reach lf < 4
# at unit load (1 N).  The thinnest-blade compound parallelogram gives lf ≈ 20–27;
# the structure is under transverse flexure (bending-dominated), not axial
# compression.  To test the buckling gate code path, we monkeypatch
# compute_buckling_load_factor to return a BucklingResult with load_factor=2.0.

def test_buckling_kill_monkeypatched():
    """Buckling gate kills a tree when load_factor < min_buckling_load_factor.

    NOTE: This test uses monkeypatching because no tree-expressible geometry
    reaches lf < 4.0 at unit load (1 N) — the blades are in transverse bending,
    not axial compression.  The minimum observed real-physics lf is ~20 for the
    thinnest blade configurations.
    """
    spec = ScreenSpec(min_buckling_load_factor=4.0)
    low_lf_result = BucklingResult(
        load_factor=2.0,
        mode_shape=None,
        n_modes_checked=5,
        notes="monkeypatched low load factor for test",
    )
    with patch(
        "flexure_designer_gen3.builder.tree_screen.compute_buckling_load_factor",
        return_value=low_lf_result,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    buckling_kills = [r for r in rec.kill_reasons if r.startswith("buckling_kill")]
    assert buckling_kills, f"Expected buckling_kill in {rec.kill_reasons}"
    assert rec.buckling_load_factor == pytest.approx(2.0)
    # Recorded value must survive in the record
    assert "2.0" in buckling_kills[0] or "2" in buckling_kills[0]


def test_buckling_none_passes_gate():
    """load_factor=None (tension-dominated) passes the buckling gate per Q-GCS-2."""
    spec = ScreenSpec(min_buckling_load_factor=4.0)
    none_lf_result = BucklingResult(
        load_factor=None,
        mode_shape=None,
        n_modes_checked=3,
        status="tension_dominated",
        notes="tension-dominated, no positive root",
    )
    with patch(
        "flexure_designer_gen3.builder.tree_screen.compute_buckling_load_factor",
        return_value=none_lf_result,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    # buckling gate with None load_factor must not add a kill reason
    buckling_kills = [r for r in rec.kill_reasons if r.startswith("buckling_kill")]
    assert not buckling_kills, (
        f"load_factor=None should pass but got: {buckling_kills}"
    )
    assert rec.buckling_load_factor is None


# ---------------------------------------------------------------------------
# KNOWN-BAD: kill path (c) — expand_failed (unknown leaf kind)
# ---------------------------------------------------------------------------

def test_expand_failed_kill():
    """An unknown leaf kind is caught as expand_failed, not an unhandled exception.

    This exercises the expand-exception path in screen_tree.
    """
    bad_tree = Leaf(kind="nonexistent_primitive_xyz", params={})
    spec = ScreenSpec()
    rec = screen_tree(bad_tree, spec)
    assert rec.verdict == "kill"
    expand_kills = [r for r in rec.kill_reasons if r.startswith("expand_failed")]
    assert expand_kills, f"Expected expand_failed in {rec.kill_reasons}"
    assert not rec.solve_ok


# ---------------------------------------------------------------------------
# All-gates-recorded: two gates fail → both kill_reasons listed
# ---------------------------------------------------------------------------

def test_multiple_kill_reasons_all_recorded():
    """A tree failing two gates must list both kill_reasons (not just the first).

    Tree: chained lever→guide (ratio ≈ 0.335).
    Spec: target_ratio=0.01 (ratio miss) AND max_tilt=1e-9 (tilt miss).
    Both must appear in kill_reasons.
    """
    spec = ScreenSpec(
        target_ratio=0.01,
        ratio_rel_tol=0.1,
        max_tilt_rad_per_mm=1e-9,  # impossibly tight
    )
    rec = screen_tree(_make_chained_tree(), spec)
    assert rec.verdict == "kill"
    kinds = [r.split(":")[0] for r in rec.kill_reasons]
    assert "ratio_kill" in kinds, f"ratio_kill missing from {rec.kill_reasons}"
    assert "tilt_kill" in kinds, f"tilt_kill missing from {rec.kill_reasons}"


# ---------------------------------------------------------------------------
# Sign gate kill
# ---------------------------------------------------------------------------

def test_sign_kill():
    """Specifying the wrong expected_sign kills the tree."""
    # Compound guide moves in the "same" direction; asking for "opposite" kills it
    spec = ScreenSpec(expected_sign="opposite")
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill"
    sign_kills = [r for r in rec.kill_reasons if r.startswith("sign_kill")]
    assert sign_kills, f"Expected sign_kill in {rec.kill_reasons}"


# ---------------------------------------------------------------------------
# Parasitic gate kill
# ---------------------------------------------------------------------------

def test_parasitic_kill():
    """A very tight parasitic budget kills even the compound parallelogram."""
    # Compound parallelogram has parasitic ≈ 2.75e-6; set max to 1e-8 to force kill
    spec = ScreenSpec(max_parasitic_frac=1e-8)
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill"
    parasitic_kills = [r for r in rec.kill_reasons if r.startswith("parasitic_kill")]
    assert parasitic_kills, f"Expected parasitic_kill in {rec.kill_reasons}"


# ---------------------------------------------------------------------------
# Tilt gate kill
# ---------------------------------------------------------------------------

def test_tilt_kill():
    """A very tight tilt budget kills the chained lever→guide."""
    # Chained lever→guide has tilt ≈ 1.23e-4 rad/mm; set max to 1e-8 to force kill
    spec = ScreenSpec(max_tilt_rad_per_mm=1e-8)
    rec = screen_tree(_make_chained_tree(), spec)
    assert rec.verdict == "kill"
    tilt_kills = [r for r in rec.kill_reasons if r.startswith("tilt_kill")]
    assert tilt_kills, f"Expected tilt_kill in {rec.kill_reasons}"


# ---------------------------------------------------------------------------
# lower_failed path (monkeypatched)
# ---------------------------------------------------------------------------

def test_lower_failed_kill():
    """lower_composition_to_model raising is caught as lower_failed, not an exception."""
    spec = ScreenSpec()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.lower_composition_to_model",
        side_effect=ValueError("monkeypatched lower failure"),
    ):
        rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill"
    lower_kills = [r for r in rec.kill_reasons if r.startswith("lower_failed")]
    assert lower_kills, f"Expected lower_failed in {rec.kill_reasons}"
    assert not rec.solve_ok


# ---------------------------------------------------------------------------
# solve_failed path (monkeypatched)
# ---------------------------------------------------------------------------

def test_solve_failed_kill():
    """solve_linear_frame raising is caught as solve_failed, not an exception."""
    from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError

    spec = ScreenSpec()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.solve_linear_frame",
        side_effect=LinearSolveError("monkeypatched solve failure"),
    ):
        rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill"
    solve_kills = [r for r in rec.kill_reasons if r.startswith("solve_failed")]
    assert solve_kills, f"Expected solve_failed in {rec.kill_reasons}"
    assert not rec.solve_ok


# ---------------------------------------------------------------------------
# screen_trees batch + artifacts
# ---------------------------------------------------------------------------

def test_screen_trees_batch_returns_one_record_per_tree():
    """screen_trees returns exactly one ScreenRecord per input tree."""
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    trees = [_make_compound_tree(), _make_chained_tree(), Leaf(kind="bad_kind", params={})]
    records = screen_trees(trees, spec)
    assert len(records) == 3


def test_screen_trees_artifacts_written(tmp_path):
    """screen_trees with artifacts_dir writes records/NNN.json + summary.json.

    Failed trees are present in records with their kill_reasons (same
    'failed families are data' policy as the family workbench).
    """
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    trees = [
        _make_compound_tree(),                        # pass
        Leaf(kind="bad_kind", params={}),              # expand_failed kill
        _make_chained_tree(),                          # kill (ratio off by ~3×)
    ]
    records = screen_trees(trees, spec, artifacts_dir=tmp_path)

    # Check records directory
    rec_dir = tmp_path / "records"
    assert rec_dir.is_dir()
    record_files = sorted(rec_dir.glob("*.json"))
    assert len(record_files) == 3, f"Expected 3 record files, got {len(record_files)}"

    # Check summary
    summary_path = tmp_path / "summary.json"
    assert summary_path.exists()
    summary = json.loads(summary_path.read_text())
    assert summary["n_total"] == 3
    assert summary["n_passed"] + summary["n_killed"] == 3

    # Verify failed tree records contain kill_reasons
    for rec, record_file in zip(records, record_files):
        saved = json.loads(record_file.read_text())
        assert "kill_reasons" in saved
        assert saved["verdict"] == rec.verdict
        if rec.verdict == "kill":
            assert saved["kill_reasons"], (
                f"Killed record {record_file.name} has empty kill_reasons"
            )


def test_screen_trees_summary_kill_reason_counts(tmp_path):
    """summary.json kill_reason_counts bucket by reason prefix."""
    spec = ScreenSpec()
    trees = [
        Leaf(kind="bad_kind_1", params={}),  # expand_failed
        Leaf(kind="bad_kind_2", params={}),  # expand_failed
        _make_compound_tree(),               # pass
    ]
    screen_trees(trees, spec, artifacts_dir=tmp_path)
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["n_killed"] == 2
    assert summary["kill_reason_counts"].get("expand_failed", 0) == 2


def test_screen_record_to_dict_serializable():
    """ScreenRecord.to_dict() must produce a JSON-serializable dict."""
    spec = ScreenSpec()
    rec = screen_tree(_make_compound_tree(), spec)
    d = rec.to_dict()
    # Should not raise
    text = json.dumps(d)
    assert "verdict" in text


def test_screen_trees_no_artifacts_dir_does_not_crash():
    """screen_trees without artifacts_dir must not attempt any file I/O."""
    spec = ScreenSpec()
    trees = [_make_compound_tree()]
    # Must not raise even without artifacts_dir
    records = screen_trees(trees, spec, artifacts_dir=None)
    assert len(records) == 1


# ---------------------------------------------------------------------------
# ScreenSpec defaults
# ---------------------------------------------------------------------------

def test_screen_spec_defaults():
    """ScreenSpec defaults must match the spec §3 and Q-GCS-2."""
    s = ScreenSpec()
    assert s.target_ratio is None
    assert s.ratio_rel_tol == 0.5
    assert s.expected_sign is None
    assert s.max_parasitic_frac == pytest.approx(0.05)
    assert s.max_tilt_rad_per_mm == pytest.approx(1e-3)
    assert s.min_buckling_load_factor == pytest.approx(4.0)
    assert s.check_envelope is True


def test_default_spec_passes_both_known_good_trees():
    """Both known-good trees pass with the most permissive default ScreenSpec."""
    spec = ScreenSpec()
    for tree, name in [
        (_make_compound_tree(), "compound_parallelogram"),
        (_make_chained_tree(), "lever_guide_chained"),
    ]:
        rec = screen_tree(tree, spec)
        assert rec.verdict == "pass", (
            f"{name} failed with default spec: {rec.kill_reasons}"
        )


# ---------------------------------------------------------------------------
# Fail-closed gates: unavailable metrics must not become survivors
# ---------------------------------------------------------------------------
#
# These tests verify Finding 2 from the 2026-06-10 reviewer packet:
# if precision_report() cannot compute a metric (returns ok=False, all None),
# any spec that REQUIRES that metric must yield verdict=kill, not a soft-pass.
#
# Technique: monkeypatch precision_report (imported into tree_screen) to return
# a PrecisionReport with ok=False, all metrics None, while the linear solve path
# in screen_tree still succeeds normally.  This isolates the gate-unavailability
# path from solve failures.


def _make_unavailable_precision_report():
    """Return a PrecisionReport with ok=False and all metrics None."""
    from flexure_designer_gen3.builder.precision import PrecisionReport
    return PrecisionReport(
        ok=False,
        reduction_ratio=None,
        parasitic_frac=None,
        tilt_rad_per_mm=None,
        note="monkeypatched: metrics unavailable",
    )


def test_ratio_unavailable_kills_when_target_ratio_set():
    """ratio=None must kill when target_ratio is set (fail-closed gate A).

    Uses monkeypatched precision_report returning ok=False/None metrics while
    the linear solve path succeeds.  A spec with target_ratio set must yield
    verdict=kill with kill_reason "ratio_unavailable".
    """
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    unavailable_pr = _make_unavailable_precision_report()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.precision_report",
        return_value=unavailable_pr,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    assert "ratio_unavailable" in rec.kill_reasons, (
        f"Expected ratio_unavailable in kill_reasons but got: {rec.kill_reasons}"
    )
    assert rec.solve_ok  # linear solve itself succeeded; only precision is unavailable
    assert rec.ratio is None


def test_sign_unavailable_kills_when_expected_sign_set():
    """signed_output=None must kill when expected_sign is set (fail-closed gate B).

    Uses monkeypatched precision_report returning ok=False/None metrics while
    the linear solve path succeeds.  A spec with expected_sign set must yield
    verdict=kill with kill_reason "sign_unavailable".
    """
    spec = ScreenSpec(expected_sign="same")
    unavailable_pr = _make_unavailable_precision_report()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.precision_report",
        return_value=unavailable_pr,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    assert "sign_unavailable" in rec.kill_reasons, (
        f"Expected sign_unavailable in kill_reasons but got: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.signed_output is None


def test_parasitic_unavailable_kills():
    """parasitic_frac=None must kill (parasitic gate always active, fail-closed).

    The parasitic gate has a default budget (5%) — it is always active.
    An unavailable metric must kill, not pass.
    """
    spec = ScreenSpec()  # default max_parasitic_frac=0.05
    unavailable_pr = _make_unavailable_precision_report()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.precision_report",
        return_value=unavailable_pr,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    assert "parasitic_unavailable" in rec.kill_reasons, (
        f"Expected parasitic_unavailable in kill_reasons but got: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.parasitic_frac is None


def test_tilt_unavailable_kills():
    """tilt_rad_per_mm=None must kill (tilt gate always active, fail-closed).

    The tilt gate has a default budget (1e-3 rad/mm) — it is always active.
    An unavailable metric must kill, not pass.
    """
    spec = ScreenSpec()  # default max_tilt_rad_per_mm=1e-3
    unavailable_pr = _make_unavailable_precision_report()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.precision_report",
        return_value=unavailable_pr,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    assert "tilt_unavailable" in rec.kill_reasons, (
        f"Expected tilt_unavailable in kill_reasons but got: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.tilt_rad_per_mm is None


def test_unavailable_metrics_record_carries_available_metrics():
    """A record killed by unavailable precision still carries metrics that WERE computed.

    When precision_report is unavailable but the solve succeeds, the buckling
    load factor (a separate computation path) is still available and must be
    recorded.  This verifies "whatever metrics WERE computed" policy from the spec.
    """
    spec = ScreenSpec(target_ratio=1.0)
    unavailable_pr = _make_unavailable_precision_report()
    # Also supply a finite buckling result so we can confirm it was recorded
    finite_lf_result = BucklingResult(
        load_factor=500.0,
        mode_shape=None,
        n_modes_checked=5,
        notes="monkeypatched finite lf",
    )
    with (
        patch(
            "flexure_designer_gen3.builder.tree_screen.precision_report",
            return_value=unavailable_pr,
        ),
        patch(
            "flexure_designer_gen3.builder.tree_screen.compute_buckling_load_factor",
            return_value=finite_lf_result,
        ),
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    assert "ratio_unavailable" in rec.kill_reasons
    # Buckling metric was computed independently and must be present
    assert rec.buckling_load_factor == pytest.approx(500.0), (
        f"Buckling metric not carried in kill record: {rec.buckling_load_factor}"
    )
    assert rec.solve_ok


def test_unavailable_all_gates_recorded():
    """All four unavailable gates are recorded when precision_report fails.

    A spec requiring ratio + sign with defaults for parasitic/tilt should
    accumulate all four *_unavailable kill reasons.
    """
    spec = ScreenSpec(
        target_ratio=1.0,
        expected_sign="same",
    )
    unavailable_pr = _make_unavailable_precision_report()
    with patch(
        "flexure_designer_gen3.builder.tree_screen.precision_report",
        return_value=unavailable_pr,
    ):
        rec = screen_tree(_make_compound_tree(), spec)

    assert rec.verdict == "kill"
    kinds = set(rec.kill_reasons)
    assert "ratio_unavailable" in kinds
    assert "sign_unavailable" in kinds
    assert "parasitic_unavailable" in kinds
    assert "tilt_unavailable" in kinds


def test_known_good_trees_still_pass_when_metrics_available():
    """Known-good trees pass untouched — no behavior change when metrics are available.

    This is the regression guard: the fail-closed changes must not alter behavior
    for the normal (metrics available) case.
    """
    spec_compound = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
    )
    rec_compound = screen_tree(_make_compound_tree(), spec_compound)
    assert rec_compound.verdict == "pass", (
        f"Compound parallelogram should still pass: {rec_compound.kill_reasons}"
    )
    assert rec_compound.ratio is not None
    assert rec_compound.parasitic_frac is not None
    assert rec_compound.tilt_rad_per_mm is not None
    assert rec_compound.signed_output is not None

    spec_chained = ScreenSpec(
        target_ratio=0.335,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=5e-3,
    )
    rec_chained = screen_tree(_make_chained_tree(), spec_chained)
    assert rec_chained.verdict == "pass", (
        f"Chained lever→guide should still pass: {rec_chained.kill_reasons}"
    )
    assert rec_chained.ratio is not None
    assert rec_chained.parasitic_frac is not None
    assert rec_chained.tilt_rad_per_mm is not None
    assert rec_chained.signed_output is not None


# ---------------------------------------------------------------------------
# Envelope gate (Gate F)
# ---------------------------------------------------------------------------


def test_envelope_gate_passes_when_no_budget():
    """Known-good trees pass with check_envelope=True but no envelope_budget.

    When envelope_budget is None the gate is skipped — the expanded
    Composition's auto-sized envelope always contains its own coordinates
    (nest.py grows the envelope to include all module/anchor origins + margin),
    so the only useful kill gate is against an externally supplied budget.
    This test confirms the gate is a no-op (not a spurious kill) when no
    budget is supplied.
    """
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        check_envelope=True,
        envelope_budget=None,  # explicit: no budget → gate skipped
    )
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "pass", (
        f"Compound parallelogram should pass with no budget but got: {rec.kill_reasons}"
    )
    envelope_kills = [r for r in rec.kill_reasons if r.startswith("envelope_violation")]
    assert not envelope_kills, f"Unexpected envelope_violation: {envelope_kills}"


def test_envelope_gate_kills_when_mechanism_exceeds_budget():
    """An envelope_budget smaller than the mechanism footprint kills the tree.

    The compound parallelogram (outer guide: blade_len≈28 mm, span≈16 mm,
    cx=20 mm → stage at y≈33 mm; after nesting, envelope ≈ 56×120+ mm)
    is checked against a 1×1 mm budget.  Every module/anchor origin is
    outside this budget, so the gate fires.

    REAL construction — no monkeypatching: the tree expands normally;
    the kill comes from the actual module/anchor coordinates of the
    expanded Composition exceeding the tiny budget.  The budget (1×1 mm)
    is deliberately absurd so that any real flexure mechanism fails it,
    making the test stable against parameter changes.
    """
    spec = ScreenSpec(
        check_envelope=True,
        envelope_budget=EnvelopeRect(width_mm=1.0, height_mm=1.0),
    )
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill", (
        f"Expected kill from envelope gate but got verdict={rec.verdict!r}, "
        f"kill_reasons={rec.kill_reasons}"
    )
    envelope_kills = [r for r in rec.kill_reasons if r.startswith("envelope_violation")]
    assert envelope_kills, (
        f"Expected envelope_violation kill reason but got: {rec.kill_reasons}"
    )
    # Each violation message must identify the offending element
    for reason in envelope_kills:
        assert "outside budget" in reason, f"Kill reason missing detail: {reason!r}"
        assert "1" in reason, f"Budget dimensions not in kill reason: {reason!r}"


# ---------------------------------------------------------------------------
# compound_parallelogram leaf: depth-1 tree screen test
# ---------------------------------------------------------------------------

# Canonical compound params mapped through the unified 8-key schema.
_CP_LEAF_PARAMS = {
    "blade_len_mm":   CP["outer_blade_len_mm"],
    "blade_t_mm":     CP["outer_blade_t_mm"],
    "span_mm":        CP["outer_span_mm"],
    "input_arm_mm":   CP["inner_blade_len_mm"],
    "output_arm_mm":  CP["inner_blade_t_mm"],
    "hinge_len_mm":   CP["inner_span_mm"],
    "hinge_t_mm":     0.0,
    "motion_axis":    "x",
}


def _make_cp_leaf_tree() -> "Leaf":
    """Depth-1 tree: a single compound_parallelogram leaf."""
    from flexure_designer_gen3.builder.tree import Leaf
    return Leaf(kind="compound_parallelogram", params=_CP_LEAF_PARAMS, label="cp_leaf")


def _make_lever_series_cp_tree() -> Node:
    """Depth-2 nest_series(lever, compound_parallelogram) tree.

    The lever is the outer; compound_parallelogram is the inner that rides on the
    lever body.  This is the "clean amplifier output" pattern: the lever drives
    amplitude, the compound_parallelogram straightens the output.
    """
    return Node(
        op="nest_series",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="compound_parallelogram", params=_CP_LEAF_PARAMS, label="cp"),
        host_body_id="lever",
        label="lever_series_cp",
    )


def _make_lever_series_guide_tree() -> Node:
    """Depth-2 nest_series(lever, guide) — baseline for precision comparison."""
    return Node(
        op="nest_series",
        outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
        inner=Leaf(kind="guide", params={**_CP_OUTER, "motion_axis": "x"}, label="guide_x"),
        host_body_id="lever",
        label="lever_series_guide",
    )


def test_compound_parallelogram_leaf_passes_screen_1to1():
    """Depth-1 compound_parallelogram leaf passes a 1:1 precision screen."""
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
    )
    rec = screen_tree(_make_cp_leaf_tree(), spec)
    assert rec.verdict == "pass", (
        f"compound_parallelogram leaf should pass 1:1 spec but was killed: {rec.kill_reasons}"
    )
    assert rec.solve_ok
    assert rec.kill_reasons == []
    assert rec.ratio is not None
    assert abs(rec.ratio - 1.0) < 0.05, f"ratio={rec.ratio} unexpectedly far from 1.0"
    # The precision hallmark of compound_parallelogram: low tilt. Re-baselined for
    # the 2026-06-17 beam-model BURIAL FIX (lowering.py): corrected tilt ~3.0e-5
    # (was over-compliance-artifact ~2.2e-7), moving toward the realized FEA.
    assert rec.tilt_rad_per_mm is not None and rec.tilt_rad_per_mm < 1e-4, (
        f"tilt={rec.tilt_rad_per_mm} not below 1e-4 for compound_parallelogram (post burial-fix)"
    )
    assert rec.parasitic_frac is not None and rec.parasitic_frac < 1e-3, (
        f"parasitic={rec.parasitic_frac} not below 1e-3"
    )


def test_lever_series_compound_parallelogram_screen_metrics():
    """Depth-2 nest_series(lever, compound_parallelogram) is screened and reports metrics.

    Precision comparison vs nest_series(lever, guide):
      The lever is the outer (drives the amplitude); compound_parallelogram rides on
      the lever body as the inner precision output stage.  Both produce ~1:1 ratio
      (the inner just rides passively with sign=same), but the compound_parallelogram
      inner should achieve better (lower) tilt and parasitic.

    This test pins validity (both solve, both produce finite metrics) and reports
    numbers without forcing a strict inequality — at screen fidelity (linear FE)
    the numerical gap may vary.
    """
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
    )

    # Screen lever→guide (baseline)
    rec_guide = screen_tree(_make_lever_series_guide_tree(), spec)
    # Screen lever→compound_parallelogram
    rec_cp = screen_tree(_make_lever_series_cp_tree(), spec)

    # Both should solve
    assert rec_guide.solve_ok, f"lever series guide solve failed: {rec_guide.kill_reasons}"
    assert rec_cp.solve_ok, f"lever series cp solve failed: {rec_cp.kill_reasons}"

    # Report metrics for the archive (numbers, not forced assertions)
    guide_ratio = rec_guide.ratio
    cp_ratio = rec_cp.ratio
    guide_parasitic = rec_guide.parasitic_frac
    cp_parasitic = rec_cp.parasitic_frac
    guide_tilt = rec_guide.tilt_rad_per_mm
    cp_tilt = rec_cp.tilt_rad_per_mm

    # Validity: both ratios must be finite
    assert guide_ratio is not None, "lever+guide ratio is None"
    assert cp_ratio is not None, "lever+cp ratio is None"

    # Parasitic and tilt must be finite for both
    assert guide_parasitic is not None and cp_parasitic is not None
    assert guide_tilt is not None and cp_tilt is not None

    # Log the comparison (visible in pytest -s output)
    print(
        f"\nScreen metric comparison (lever series guide vs lever series compound_parallelogram):\n"
        f"  ratio:     {guide_ratio:.4f} vs {cp_ratio:.4f}\n"
        f"  parasitic: {guide_parasitic:.3e} vs {cp_parasitic:.3e}\n"
        f"  tilt:      {guide_tilt:.3e} vs {cp_tilt:.3e}\n"
        f"  guide verdict: {rec_guide.verdict}, cp verdict: {rec_cp.verdict}"
    )


# ---------------------------------------------------------------------------
# Footprint / material fields on ScreenRecord
# ---------------------------------------------------------------------------


def test_screen_record_footprint_and_material_fields():
    """screen_tree populates footprint_mm2 > 0 and material_mm2 > 0 on a known-good
    tree, with footprint_mm2 >= material_mm2 (bounding-box >= cross-section area).
    """
    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
    )
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "pass", f"Unexpected kill: {rec.kill_reasons}"

    assert rec.footprint_mm2 is not None, "footprint_mm2 must be computed for a known-good tree"
    assert rec.material_mm2 is not None, "material_mm2 must be computed for a known-good tree"
    assert rec.footprint_mm2 > 0.0, f"footprint_mm2={rec.footprint_mm2} should be > 0"
    assert rec.material_mm2 > 0.0, f"material_mm2={rec.material_mm2} should be > 0"
    assert rec.footprint_mm2 >= rec.material_mm2 - 1e-9, (
        f"footprint_mm2={rec.footprint_mm2:.2f} must be >= material_mm2={rec.material_mm2:.2f} "
        f"(bounding box cannot be smaller than union area)"
    )


def test_footprint_kill_when_max_footprint_mm2_exceeded():
    """ScreenSpec(max_footprint_mm2=1.0) kills the compound parallelogram tree.

    The compound parallelogram occupies hundreds of mm²; a 1 mm² budget is absurd
    and forces a footprint_kill regardless of parameter changes.
    """
    spec = ScreenSpec(max_footprint_mm2=1.0)
    rec = screen_tree(_make_compound_tree(), spec)
    assert rec.verdict == "kill", (
        f"Expected kill from footprint gate but got verdict={rec.verdict!r}, "
        f"kill_reasons={rec.kill_reasons}"
    )
    footprint_kills = [r for r in rec.kill_reasons if r.startswith("footprint_kill")]
    assert footprint_kills, (
        f"Expected footprint_kill reason but got: {rec.kill_reasons}"
    )
    # The kill message must include both measured and max values
    assert "footprint=" in footprint_kills[0], f"footprint value missing: {footprint_kills[0]!r}"
    assert "max=" in footprint_kills[0], f"max value missing: {footprint_kills[0]!r}"


def test_footprint_fields_in_to_dict():
    """ScreenRecord.to_dict() includes footprint_mm2 and material_mm2 fields."""
    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    rec = screen_tree(_make_compound_tree(), spec)
    d = rec.to_dict()
    assert "footprint_mm2" in d, f"footprint_mm2 missing from to_dict(); keys: {list(d.keys())}"
    assert "material_mm2" in d, f"material_mm2 missing from to_dict(); keys: {list(d.keys())}"
    # Values must be JSON-serializable (no NaN / non-finite)
    import json
    json.dumps(d)  # must not raise


# ---------------------------------------------------------------------------
# Gate I: member interference (2026-06-12, user-reported crossing primitives)
# ---------------------------------------------------------------------------


def test_interference_gate_passes_known_good_chain():
    """Attached-pair construction overlaps (blade roots in stages, couplers on
    arms) must NOT trigger the interference gate."""
    from flexure_designer_gen3.builder.tree import Leaf, Node
    tree = Node(op="nest_chained",
                outer=Leaf(kind="lever", params={"input_arm_mm": 24.0, "output_arm_mm": 6.0,
                                                 "hinge_len_mm": 5.0, "hinge_t_mm": 0.5,
                                                 "blade_len_mm": 0.0, "blade_t_mm": 0.0,
                                                 "span_mm": 0.0, "motion_axis": "x"}),
                inner=Leaf(kind="guide", params={"blade_len_mm": 18.0, "blade_t_mm": 0.4,
                                                 "span_mm": 12.0, "motion_axis": "y",
                                                 "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                                                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0}))
    rec = screen_tree(tree, ScreenSpec())
    assert not any("interference" in k for k in rec.kill_reasons), rec.kill_reasons


def test_interference_gate_kills_member_through_member():
    """A non-attached pair overlapping materially must be killed.

    Regression for the live finding: a verified 100:1's lever arm passed
    straight through its compound stage (16 mm² overlap) — FE beam centerlines
    have no contact, so only this gate catches it.
    """
    from flexure_designer_gen3.builder.tree_screen import _interference_issues
    from flexure_designer_gen3.builder.recipes import build_lever
    from dataclasses import replace
    comp = build_lever({"input_arm_mm": 30.0, "output_arm_mm": 6.0,
                        "hinge_len_mm": 5.0, "hinge_t_mm": 0.5})
    # Plant a second, unconnected lever right on top of the first one's arm.
    clone = replace(comp.modules[0], instance_id="intruder", label="intruder",
                    x_mm=comp.modules[0].x_mm - 10.0)
    comp2 = replace(comp, modules=comp.modules + (clone,))
    issues = _interference_issues(comp2)
    assert any("interference_kill" in s for s in issues), issues


def test_envelope_check_catches_geometry_extent_not_just_origin():
    """A member whose ORIGIN is inside the budget but whose GEOMETRY pokes out
    must be caught by the screen envelope gate (proposer-gym Q-GYM-1 point 1)."""
    from flexure_designer_gen3.builder.composition import (
        Composition, EnvelopeRect, ModuleInstance,
    )
    from flexure_designer_gen3.builder.tree_screen import _check_envelope

    # A 200 mm blade whose origin (5,5) sits well inside a 100x100 budget but
    # whose body extends to x≈205 — the origin/anchor check alone would miss it.
    comp = Composition(
        envelope=EnvelopeRect(300.0, 300.0),
        anchors=(),
        modules=(
            ModuleInstance("b", "fixed_guided_blade", 5.0, 5.0, 0.0,
                           {"length_mm": 200.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8}, label="b"),
        ),
        label="extent",
    )
    reasons = _check_envelope(comp, EnvelopeRect(100.0, 100.0))
    assert any("geometry extent" in r for r in reasons), reasons
    # and the origin itself is NOT what triggered it (origin is inside)
    assert not any("origin" in r for r in reasons), reasons


def test_envelope_check_passes_when_geometry_fits():
    """A member fully inside the budget produces no envelope violation."""
    from flexure_designer_gen3.builder.composition import (
        Composition, EnvelopeRect, ModuleInstance,
    )
    from flexure_designer_gen3.builder.tree_screen import _check_envelope

    comp = Composition(
        envelope=EnvelopeRect(300.0, 300.0),
        anchors=(),
        modules=(
            ModuleInstance("b", "fixed_guided_blade", 5.0, 5.0, 0.0,
                           {"length_mm": 30.0, "thickness_mm": 0.5,
                            "out_of_plane_thickness_mm": 3.0, "n_seg": 8}, label="b"),
        ),
        label="fits",
    )
    assert _check_envelope(comp, EnvelopeRect(100.0, 100.0)) == []


def test_interference_catches_thin_member_crossing_below_area_threshold():
    """Two non-attached thin blades that CROSS (X) must be flagged even though
    their overlap area is tiny — the p11-winner defect class (2026-06-14)."""
    from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect, ModuleInstance
    from flexure_designer_gen3.builder.tree_screen import _interference_issues

    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(),
        modules=(
            ModuleInstance("h", "fixed_guided_blade", 5.0, 20.0, 0.0,   {**bp, "length_mm": 40.0}, label="h"),
            ModuleInstance("v", "fixed_guided_blade", 20.0, 5.0, 90.0,  {**bp, "length_mm": 30.0}, label="v"),
        ),
        label="cross",
    )
    issues = _interference_issues(comp)
    assert any("crossing" in r for r in issues), issues


def test_interference_passes_two_parallel_noncrossing_blades():
    """Parallel, non-crossing thin blades produce no interference issue."""
    from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect, ModuleInstance
    from flexure_designer_gen3.builder.tree_screen import _interference_issues

    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 5.0, 10.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 5.0, 30.0, 0.0, {**bp, "length_mm": 40.0}, label="b"),
        ),
        label="parallel",
    )
    assert _interference_issues(comp) == []


def test_unavailable_buckling_fails_gate():
    with patch("flexure_designer_gen3.builder.tree_screen.compute_buckling_load_factor",
               return_value=BucklingResult(None, None, 0, "Failed", "solver_failed")):
        rec = screen_tree(_make_compound_tree(), ScreenSpec())
    assert "buckling_unavailable: solver_failed" in rec.kill_reasons
