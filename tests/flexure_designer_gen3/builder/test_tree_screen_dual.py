"""T3 tests: screen_dual_drive + DualScreenRecord in tree_screen.py.

Tests
-----
1. screen_dual_drive on the mirrored single-stage 100:1 tree (from test_dual_drive
   fixture) → pass, all 4 metrics finite, tier label "linear-2dof" present.
2. Non-mirrored tree → kill with "dual_mode_unavailable" reason.
3. Tight DualDriveSpec (max_tilt_under_common tighter than measured) → kill with
   a "tilt_under_common_kill" or "tilt_under_common_unavailable" reason.
4. CONTEXT_PACK_V1 contains the new dual-drive guidance string (pin one stable phrase).

Design sketch: docs/superpowers/specs/2026-06-11-dual-actuator-drive-mode-design.md §6-T3
"""
from __future__ import annotations

import json
import math

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.dual_drive import DualDriveSpec
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.builder.tree import Leaf, Node
from flexure_designer_gen3.builder.tree_screen import DualScreenRecord, screen_dual_drive


# ---------------------------------------------------------------------------
# Shared fixture helpers — reuse the exact geometry from test_dual_drive.py
# ---------------------------------------------------------------------------

_GUIDE_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
}


def _make_mirrored_100x_reducer_tree() -> Node:
    """Return the tree (not yet expanded) for the mirrored single-stage 100:1 reducer.

    Tree: mirror(nest_chained(lever ia=100/oa=1/hinge 5x0.5,
                               guide blade 30/0.4/span 16 y))
    This is the capstone probe geometry (capstone md §'Honest Physics', line 125).
    """
    lever_params = {
        "input_arm_mm": 100.0,
        "output_arm_mm": 1.0,
        "hinge_len_mm": 5.0,
        "hinge_t_mm": 0.5,
    }
    guide_params = {
        "blade_len_mm": 30.0,
        "blade_t_mm": 0.4,
        "span_mm": 16.0,
        "motion_axis": "y",
    }
    return Node(
        op="mirror",
        outer=Node(
            op="nest_chained",
            outer=Leaf(kind="lever", params=lever_params),
            inner=Leaf(kind="guide", params=guide_params),
            coupler_len_mm=6.0,
            coupler_t_mm=0.2,
        ),
    )


def _make_non_mirrored_tree() -> Leaf:
    """A plain (non-mirrored) guide leaf — no twin DOF."""
    return Leaf(
        kind="guide",
        params={**_GUIDE_PARAMS, "motion_axis": "y"},
    )


# ---------------------------------------------------------------------------
# Test 1 — mirrored 100:1 reducer: screen passes, metrics finite, tier correct
# ---------------------------------------------------------------------------


class TestScreenDualDriveMirrored100x:
    """screen_dual_drive on the mirrored single-stage 100:1 reducer tree.

    Expectations (from design sketch §5 + T2 physics):
      - verdict: "pass" under default DualDriveSpec (generous crosstalk budgets)
      - z_gain_common ≈ 0.01 (finite)
      - tilt_under_common_rad_per_mm finite (near 0 by symmetry cancellation)
      - tilt_gain_diff finite and nonzero
      - z_under_diff_frac finite (near 0 by symmetry)
      - tier == "linear-2dof"
      - solve_ok == True
    """

    def setup_method(self):
        self.tree = _make_mirrored_100x_reducer_tree()
        self.spec = DualDriveSpec()  # default generous thresholds

    def test_returns_dual_screen_record(self):
        """screen_dual_drive returns a DualScreenRecord."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert isinstance(rec, DualScreenRecord)

    def test_verdict_pass(self):
        """Default spec passes the mirrored 100:1 tree."""
        rec = screen_dual_drive(self.tree, self.spec)
        print(f"\n[T3 100x pass] verdict={rec.verdict}, reasons={rec.kill_reasons}")
        assert rec.verdict == "pass", (
            f"Expected verdict='pass', got {rec.verdict!r}. "
            f"Kill reasons: {rec.kill_reasons}"
        )
        assert rec.kill_reasons == []

    def test_tier_is_linear_2dof(self):
        """tier field is 'linear-2dof'."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert rec.tier == "linear-2dof", f"Expected 'linear-2dof', got {rec.tier!r}"

    def test_z_gain_common_finite(self):
        """z_gain_common is finite and in the expected 100:1 band."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert rec.z_gain_common is not None, "z_gain_common must not be None"
        assert math.isfinite(rec.z_gain_common), f"z_gain_common is not finite: {rec.z_gain_common}"
        print(f"\n[T3 100x] z_gain_common = {rec.z_gain_common:.5f}  (expect ≈ 0.01)")
        assert 0.005 <= rec.z_gain_common <= 0.015, (
            f"z_gain_common {rec.z_gain_common:.5f} outside [0.005, 0.015]; "
            "design sketch §5 predicts 1/100 = 0.01"
        )

    def test_tilt_under_common_finite(self):
        """tilt_under_common_rad_per_mm is finite (near-zero by symmetry cancellation)."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert rec.tilt_under_common_rad_per_mm is not None, (
            "tilt_under_common_rad_per_mm must not be None for a mirrored composition"
        )
        assert math.isfinite(rec.tilt_under_common_rad_per_mm), (
            f"tilt_under_common_rad_per_mm is not finite: {rec.tilt_under_common_rad_per_mm}"
        )
        print(
            f"\n[T3 100x] tilt_under_common = "
            f"{rec.tilt_under_common_rad_per_mm:.3e} rad/mm  (expect near 0 by symmetry)"
        )

    def test_tilt_gain_diff_finite_nonzero(self):
        """tilt_gain_diff is finite and nonzero (differential tilt DOF exists)."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert rec.tilt_gain_diff is not None, "tilt_gain_diff must not be None"
        assert math.isfinite(rec.tilt_gain_diff), (
            f"tilt_gain_diff is not finite: {rec.tilt_gain_diff}"
        )
        print(f"\n[T3 100x] tilt_gain_diff = {rec.tilt_gain_diff:.4e} rad/mm_diff_input")
        assert rec.tilt_gain_diff > 1e-9, (
            f"tilt_gain_diff should be nonzero for a mirrored reducer, "
            f"got {rec.tilt_gain_diff:.4e}"
        )

    def test_z_under_diff_finite(self):
        """z_under_diff_frac is finite (near-zero by symmetry)."""
        rec = screen_dual_drive(self.tree, self.spec)
        if rec.z_under_diff_frac is not None:
            assert math.isfinite(rec.z_under_diff_frac), (
                f"z_under_diff_frac is not finite: {rec.z_under_diff_frac}"
            )
            print(f"\n[T3 100x] z_under_diff_frac = {rec.z_under_diff_frac:.3e}")
        else:
            # None is acceptable when differential tilt is essentially zero
            print("\n[T3 100x] z_under_diff_frac is None (differential tilt ≈ 0 — ok)")

    def test_solve_ok_true(self):
        """solve_ok is True for a valid mirrored tree."""
        rec = screen_dual_drive(self.tree, self.spec)
        assert rec.solve_ok is True, (
            f"Expected solve_ok=True for mirrored 100x tree, got {rec.solve_ok}"
        )

    def test_to_dict_is_json_serializable(self):
        """to_dict() output is JSON-serializable (no NaN passthrough)."""
        rec = screen_dual_drive(self.tree, self.spec)
        d = rec.to_dict()
        assert isinstance(d, dict)
        try:
            text = json.dumps(d)
        except (TypeError, ValueError) as exc:
            pytest.fail(f"to_dict() output is not JSON-serializable: {exc}")
        assert "verdict" in text

    def test_to_dict_has_all_required_keys(self):
        """to_dict() contains tree, verdict, kill_reasons, tier, and all 4 metrics."""
        rec = screen_dual_drive(self.tree, self.spec)
        d = rec.to_dict()
        for key in (
            "tree", "verdict", "kill_reasons", "tier", "solve_ok",
            "z_gain_common", "tilt_under_common_rad_per_mm",
            "tilt_gain_diff", "z_under_diff_frac", "stage_half_width_mm",
        ):
            assert key in d, f"Missing key {key!r} in to_dict() output"

    def test_to_dict_no_nan_passthrough(self):
        """to_dict() must not contain NaN (sanitize must have been applied)."""
        import json as _json
        rec = screen_dual_drive(self.tree, self.spec)
        text = _json.dumps(rec.to_dict(), allow_nan=True)
        assert "NaN" not in text, f"NaN found in to_dict() output: {text[:500]}"
        assert "Infinity" not in text


# ---------------------------------------------------------------------------
# Test 2 — non-mirrored tree → kill with dual_mode_unavailable
# ---------------------------------------------------------------------------


class TestScreenDualDriveNonMirrored:
    """Non-mirrored tree: screen_dual_drive kills with 'dual_mode_unavailable'."""

    def setup_method(self):
        self.tree = _make_non_mirrored_tree()
        self.spec = DualDriveSpec()

    def test_verdict_kill(self):
        """Non-mirrored tree: verdict is 'kill'."""
        rec = screen_dual_drive(self.tree, self.spec)
        print(f"\n[T3 non-mirrored] verdict={rec.verdict}, reasons={rec.kill_reasons}")
        assert rec.verdict == "kill", (
            f"Expected verdict='kill' for non-mirrored tree, got {rec.verdict!r}"
        )

    def test_kill_reason_dual_mode_unavailable(self):
        """Kill reason must contain 'dual_mode_unavailable'."""
        rec = screen_dual_drive(self.tree, self.spec)
        kill_text = " ".join(rec.kill_reasons)
        assert "dual_mode_unavailable" in kill_text, (
            f"Expected 'dual_mode_unavailable' in kill_reasons but got: {rec.kill_reasons}"
        )

    def test_kill_reason_mentions_mirrored_composition(self):
        """dual_mode_unavailable reason mentions 'mirrored composition'."""
        rec = screen_dual_drive(self.tree, self.spec)
        kill_text = " ".join(rec.kill_reasons)
        assert "mirrored" in kill_text.lower(), (
            f"Kill reason should mention 'mirrored composition'. Got: {rec.kill_reasons}"
        )

    def test_non_mirrored_lever_also_dual_mode_unavailable(self):
        """A plain lever leaf (no mirror) also gets dual_mode_unavailable."""
        lever_tree = Leaf(
            kind="lever",
            params={
                "input_arm_mm": 100.0,
                "output_arm_mm": 1.0,
                "hinge_len_mm": 5.0,
                "hinge_t_mm": 0.5,
            },
        )
        rec = screen_dual_drive(lever_tree, self.spec)
        assert rec.verdict == "kill"
        kill_text = " ".join(rec.kill_reasons)
        assert "dual_mode_unavailable" in kill_text, (
            f"Expected 'dual_mode_unavailable' for plain lever, got: {rec.kill_reasons}"
        )

    def test_to_dict_serializable_on_kill(self):
        """to_dict() is JSON-serializable even for a killed record."""
        rec = screen_dual_drive(self.tree, self.spec)
        d = rec.to_dict()
        try:
            json.dumps(d)
        except (TypeError, ValueError) as exc:
            pytest.fail(f"to_dict() not JSON-serializable on kill: {exc}")


# ---------------------------------------------------------------------------
# Test 3 — tight crosstalk spec → kill with tilt_under_common_kill
# ---------------------------------------------------------------------------


class TestScreenDualDriveTightSpec:
    """A tight DualDriveSpec with max_tilt_under_common tighter than measured kills the tree.

    The mirrored 100:1 reducer has measured tilt_under_common ≈ 2.8e-12 rad/mm
    (design sketch §5), which passes the generous default 1e-4 limit.
    Setting the limit to 1e-30 (impossibly tight) must produce a kill.
    """

    def setup_method(self):
        self.tree = _make_mirrored_100x_reducer_tree()
        # Impossibly tight tilt budget — no real composition can pass this
        self.tight_spec = DualDriveSpec(
            max_tilt_under_common_rad_per_mm=1e-30,  # tighter than any real measurement
            max_z_under_diff_frac=0.02,
        )

    def test_tight_tilt_kills(self):
        """Tight max_tilt_under_common kills the mirrored 100:1 reducer."""
        rec = screen_dual_drive(self.tree, self.tight_spec)
        print(
            f"\n[T3 tight spec] verdict={rec.verdict}, reasons={rec.kill_reasons}\n"
            f"  tilt_under_common = {rec.tilt_under_common_rad_per_mm}"
        )
        assert rec.verdict == "kill", (
            f"Expected verdict='kill' with impossibly tight tilt spec, "
            f"got {rec.verdict!r}. Reasons: {rec.kill_reasons}"
        )

    def test_kill_reason_is_tilt_related(self):
        """Kill reason must mention tilt_under_common (kill or unavailable)."""
        rec = screen_dual_drive(self.tree, self.tight_spec)
        kill_text = " ".join(rec.kill_reasons)
        assert "tilt_under_common" in kill_text, (
            f"Expected 'tilt_under_common' in kill reasons, got: {rec.kill_reasons}"
        )

    def test_all_metrics_still_recorded(self):
        """Even a killed record carries the metric values that were computable."""
        rec = screen_dual_drive(self.tree, self.tight_spec)
        # solve_ok: the solve ran — we should still have the other metrics
        assert rec.solve_ok is True, f"Expected solve_ok=True even on gate-kill"
        # The metrics are available (the computation succeeded; only the gate failed)
        assert rec.z_gain_common is not None, "z_gain_common should be populated even on kill"
        assert rec.tilt_gain_diff is not None, "tilt_gain_diff should be populated even on kill"

    def test_tight_z_under_diff_also_kills(self):
        """A tight z_under_diff_frac budget also produces a kill."""
        tight_z_spec = DualDriveSpec(
            max_tilt_under_common_rad_per_mm=1e-4,  # generous
            max_z_under_diff_frac=1e-30,             # impossibly tight
        )
        rec = screen_dual_drive(self.tree, tight_z_spec)
        print(
            f"\n[T3 tight z_diff] verdict={rec.verdict}, reasons={rec.kill_reasons}\n"
            f"  z_under_diff_frac = {rec.z_under_diff_frac}"
        )
        # z_under_diff_frac may be None for a perfectly symmetric composition
        # (differential tilt ≈ 0 → commanded arc ≈ 0 → metric undefined).
        # In either case, the record must be killed (None → z_under_diff_unavailable,
        # finite → z_under_diff_kill).
        assert rec.verdict == "kill", (
            f"Expected kill with tight z_under_diff spec, got {rec.verdict!r}. "
            f"Reasons: {rec.kill_reasons}"
        )
        kill_text = " ".join(rec.kill_reasons)
        assert "z_under_diff" in kill_text, (
            f"Expected 'z_under_diff' in kill reasons, got: {rec.kill_reasons}"
        )


# ---------------------------------------------------------------------------
# Test 4 — CONTEXT_PACK_V1 contains dual-drive guidance (stable phrase pin)
# ---------------------------------------------------------------------------


def test_context_pack_contains_dual_drive_guidance():
    """CONTEXT_PACK_V1 must contain the new dual-drive guidance for 2-DOF specs.

    Pins one stable phrase from the added guidance block.
    This is a regression guard: if the text is accidentally removed, this test
    catches it immediately.
    """
    from flexure_designer_gen3.builder.proposer import CONTEXT_PACK_V1
    # Stable phrase from the T3-added guidance block
    assert "DUAL-ACTUATOR 2-DOF GUIDANCE" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must contain 'DUAL-ACTUATOR 2-DOF GUIDANCE' "
        "(T3 addition for 2-DOF tip/tilt-piston specs)"
    )


def test_context_pack_dual_drive_mentions_common_mode_and_differential():
    """CONTEXT_PACK_V1 dual-drive guidance must mention both drive modes."""
    from flexure_designer_gen3.builder.proposer import CONTEXT_PACK_V1
    assert "common-mode" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 dual-drive guidance must mention 'common-mode'"
    )
    assert "differential" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 dual-drive guidance must mention 'differential'"
    )


def test_context_pack_dual_drive_mentions_preferred_architecture():
    """CONTEXT_PACK_V1 dual-drive guidance names mirrored lever chain as PREFERRED."""
    from flexure_designer_gen3.builder.proposer import CONTEXT_PACK_V1
    assert "PREFERRED" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must say 'PREFERRED' for mirrored lever chains in 2-DOF context"
    )


def test_context_pack_dual_drive_mentions_screen_dual_drive():
    """CONTEXT_PACK_V1 dual-drive guidance mentions screen_dual_drive (not the single-input screen)."""
    from flexure_designer_gen3.builder.proposer import CONTEXT_PACK_V1
    assert "screen_dual_drive" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must mention 'screen_dual_drive' — the dual-drive spec uses "
        "a separate screen, not the standard single-input screen"
    )


def test_context_pack_single_drive_warning_still_present():
    """CONTEXT_PACK_V1 must still contain the single-drive lever mirror warning.

    The dual-drive guidance is ADDITIVE — the single-drive warning must not be removed.
    The warning phrase: 'Tilt improvement for lever chains requires COMMON-MODE loading'
    or equivalent must remain, because the single-drive case still degrades with mirror.
    """
    from flexure_designer_gen3.builder.proposer import CONTEXT_PACK_V1
    assert "single-sided FE loading" in CONTEXT_PACK_V1 or "single-drive" in CONTEXT_PACK_V1, (
        "CONTEXT_PACK_V1 must still warn about single-drive tilt degradation for lever chains"
    )


# ===========================================================================
# Phase 2 integration tests — ScreenSpec.dual_spec + ScreenSpec.min_first_mode_clamped_hz
# (Tasks A, B, C from 2026-06-12-wli-2dof-mirrored-stage-arc.md Phase 2)
# ===========================================================================


# ---------------------------------------------------------------------------
# Shared tree builders
# ---------------------------------------------------------------------------

def _make_single_stage_lever_cp() -> Node:
    """Single-stage lever(100:1)→compound_parallelogram — topology of p7/verify/000.json.

    Not mirrored. Passes single-drive gates (ratio≈100, parasitic small, no interference).
    Expected clamped F1 ~89 Hz per the capstone (above 80 Hz floor).
    """
    return Node(
        op="nest_chained",
        outer=Leaf(
            kind="lever",
            params={
                "blade_len_mm": 0.0,
                "blade_t_mm": 0.0,
                "span_mm": 0.0,
                "motion_axis": "x",
                "input_arm_mm": 99.9,
                "output_arm_mm": 1.0,
                "hinge_len_mm": 4.88,
                "hinge_t_mm": 0.5,
            },
        ),
        inner=Leaf(
            kind="compound_parallelogram",
            params={
                "blade_len_mm": 17.0,
                "blade_t_mm": 0.44,
                "span_mm": 18.6,
                "motion_axis": "y",
                "input_arm_mm": 13.0,
                "output_arm_mm": 0.43,
                "hinge_len_mm": 12.4,
                "hinge_t_mm": 0.0,
            },
        ),
        coupler_len_mm=10.5,
        coupler_t_mm=0.2,
    )


def _make_depth3_cascade() -> Node:
    """Depth-3 cascade: lever(100:2)→lever(20:10)→compound_parallelogram.

    Topology matching p7/verify/001.json.
    Expected clamped F1 ~18-25 Hz per capstone (below 80 Hz floor).
    """
    return Node(
        op="nest_chained",
        outer=Leaf(
            kind="lever",
            params={
                "blade_len_mm": 0.0,
                "blade_t_mm": 0.0,
                "span_mm": 0.0,
                "motion_axis": "x",
                "input_arm_mm": 100.0,
                "output_arm_mm": 2.0,
                "hinge_len_mm": 6.0,
                "hinge_t_mm": 0.7,
            },
        ),
        inner=Node(
            op="nest_chained",
            outer=Leaf(
                kind="lever",
                params={
                    "blade_len_mm": 0.0,
                    "blade_t_mm": 0.0,
                    "span_mm": 0.0,
                    "motion_axis": "x",
                    "input_arm_mm": 20.0,
                    "output_arm_mm": 10.0,
                    "hinge_len_mm": 6.0,
                    "hinge_t_mm": 0.7,
                },
            ),
            inner=Leaf(
                kind="compound_parallelogram",
                params={
                    "blade_len_mm": 26.0,
                    "blade_t_mm": 0.6,
                    "span_mm": 24.0,
                    "motion_axis": "y",
                    "input_arm_mm": 22.0,
                    "output_arm_mm": 0.6,
                    "hinge_len_mm": 18.0,
                    "hinge_t_mm": 0.0,
                },
            ),
            coupler_len_mm=8.0,
            coupler_t_mm=0.6,
        ),
        coupler_len_mm=8.0,
        coupler_t_mm=0.56,
    )


# ---------------------------------------------------------------------------
# Test S1 — ScreenSpec(dual_spec=None) regression guard
# ---------------------------------------------------------------------------


class TestScreenSpecDualNoneRegression:
    """ScreenSpec(dual_spec=None, min_first_mode_clamped_hz=None) → identical behavior.

    Three fixture trees (compound_parallelogram, lever→guide, non-mirrored guide)
    screened with the new ScreenSpec fields set to None must produce the same
    verdict and kill_reasons as the old ScreenSpec (without those fields).
    """

    @pytest.fixture(autouse=True)
    def _build_trees(self):
        from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as _CP
        _CP_OUTER = {
            "blade_len_mm": _CP["outer_blade_len_mm"],
            "blade_t_mm": _CP["outer_blade_t_mm"],
            "span_mm": _CP["outer_span_mm"],
        }
        _CP_INNER = {
            "blade_len_mm": _CP["inner_blade_len_mm"],
            "blade_t_mm": _CP["inner_blade_t_mm"],
            "span_mm": _CP["inner_span_mm"],
        }
        self.compound_tree = Node(
            op="nest_series",
            outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
            inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        )
        self.lever_guide_tree = Node(
            op="nest_chained",
            outer=Leaf(
                kind="lever",
                params={"input_arm_mm": 8.0, "output_arm_mm": 24.0,
                        "hinge_len_mm": 4.0, "hinge_t_mm": 0.5},
            ),
            inner=Leaf(
                kind="guide",
                params={"blade_len_mm": 20.0, "blade_t_mm": 0.5,
                        "span_mm": 16.0, "motion_axis": "y"},
            ),
            coupler_len_mm=6.0,
            coupler_t_mm=0.3,
        )
        self.guide_leaf = Leaf(
            kind="guide",
            params={"blade_len_mm": 20.0, "blade_t_mm": 0.5,
                    "span_mm": 16.0, "motion_axis": "y"},
        )

    def _screen_both(self, tree, old_spec_kwargs, new_spec_kwargs):
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        old_spec = ScreenSpec(**old_spec_kwargs)
        new_spec = ScreenSpec(**new_spec_kwargs, dual_spec=None, min_first_mode_clamped_hz=None)
        old_rec = screen_tree(tree, old_spec)
        new_rec = screen_tree(tree, new_spec)
        return old_rec, new_rec

    def test_compound_tree_same_verdict(self):
        """Compound parallelogram: verdict unchanged when dual_spec=None."""
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        spec_kw = {"target_ratio": 1.0, "ratio_rel_tol": 0.5, "expected_sign": "same"}
        old_rec, new_rec = self._screen_both(self.compound_tree, spec_kw, spec_kw)
        assert old_rec.verdict == new_rec.verdict, (
            f"Compound tree verdict changed: {old_rec.verdict} vs {new_rec.verdict}"
        )
        assert old_rec.kill_reasons == new_rec.kill_reasons, (
            f"Kill reasons changed: {old_rec.kill_reasons} vs {new_rec.kill_reasons}"
        )

    def test_lever_guide_tree_same_verdict(self):
        """Lever→guide amplifier: verdict unchanged when dual_spec=None."""
        spec_kw = {"target_ratio": 0.335, "ratio_rel_tol": 0.5, "expected_sign": "opposite",
                   "max_tilt_rad_per_mm": 5e-3}
        old_rec, new_rec = self._screen_both(self.lever_guide_tree, spec_kw, spec_kw)
        assert old_rec.verdict == new_rec.verdict, (
            f"Lever-guide tree verdict changed: {old_rec.verdict} vs {new_rec.verdict}"
        )
        assert old_rec.kill_reasons == new_rec.kill_reasons, (
            f"Kill reasons changed: {old_rec.kill_reasons} vs {new_rec.kill_reasons}"
        )

    def test_guide_leaf_same_verdict(self):
        """Plain guide leaf: verdict unchanged when dual_spec=None."""
        spec_kw = {}
        old_rec, new_rec = self._screen_both(self.guide_leaf, spec_kw, spec_kw)
        assert old_rec.verdict == new_rec.verdict, (
            f"Guide leaf verdict changed: {old_rec.verdict} vs {new_rec.verdict}"
        )


# ---------------------------------------------------------------------------
# Test S2 — Mirrored tree passes the dual screen via ScreenSpec.dual_spec
# ---------------------------------------------------------------------------


class TestScreenSpecWithDualSpecMirrored:
    """ScreenSpec.dual_spec set → mirrored tree passes the integrated dual gate."""

    def test_mirrored_tree_passes_dual_gate(self):
        """Mirrored 100:1 tree passes ScreenSpec with generous DualDriveSpec."""
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_mirrored_100x_reducer_tree()
        # Permissive spec: target ratio 100 (screen convention = 100:1 reduction), sign opposite.
        # The dual gate uses a permissive DualDriveSpec(target_z_per_input_mm=0.01).
        spec = ScreenSpec(
            target_ratio=100.0,
            ratio_rel_tol=0.5,
            expected_sign="opposite",
            max_tilt_rad_per_mm=0.1,       # generous — mirror tilt is high single-drive
            max_parasitic_frac=0.1,         # generous
            dual_spec=DualDriveSpec(target_z_per_input_mm=0.01),
        )
        rec = screen_tree(tree, spec)
        print(f"\n[S2 mirrored] verdict={rec.verdict}, reasons={rec.kill_reasons}")
        # The dual gate must not produce dual_mode_unavailable for a mirrored tree.
        dual_kills = [r for r in rec.kill_reasons if "dual_mode_unavailable" in r]
        assert not dual_kills, (
            f"Mirrored tree should NOT get dual_mode_unavailable kill, "
            f"got: {rec.kill_reasons}"
        )

    def test_mirrored_tree_no_dual_mode_unavailable(self):
        """ScreenSpec.dual_spec set: mirrored tree does not hit dual_mode_unavailable."""
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_mirrored_100x_reducer_tree()
        spec = ScreenSpec(
            max_tilt_rad_per_mm=1.0,        # no single-drive tilt kill
            max_parasitic_frac=0.5,
            dual_spec=DualDriveSpec(),
        )
        rec = screen_tree(tree, spec)
        kill_text = " ".join(rec.kill_reasons)
        assert "dual_mode_unavailable" not in kill_text, (
            f"Mirrored tree should not get dual_mode_unavailable, got: {rec.kill_reasons}"
        )


# ---------------------------------------------------------------------------
# Test S3 — Non-mirrored tree killed by dual gate in ScreenSpec
# ---------------------------------------------------------------------------


class TestScreenSpecWithDualSpecNonMirrored:
    """ScreenSpec.dual_spec set → non-mirrored tree is killed with dual_mode_unavailable."""

    def test_non_mirrored_tree_killed_dual_mode_unavailable(self):
        """Plain guide leaf with dual_spec → kill with dual_mode_unavailable reason."""
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_non_mirrored_tree()
        # Very generous single-drive gates so the dual gate is the only active gate.
        spec = ScreenSpec(
            max_tilt_rad_per_mm=1.0,
            max_parasitic_frac=0.5,
            dual_spec=DualDriveSpec(),
        )
        rec = screen_tree(tree, spec)
        print(f"\n[S3 non-mirrored] verdict={rec.verdict}, reasons={rec.kill_reasons}")
        assert rec.verdict == "kill", (
            f"Non-mirrored tree with dual_spec must be killed, got {rec.verdict!r}. "
            f"Kill reasons: {rec.kill_reasons}"
        )
        kill_text = " ".join(rec.kill_reasons)
        assert "dual_mode_unavailable" in kill_text, (
            f"Expected 'dual_mode_unavailable' in kill_reasons, got: {rec.kill_reasons}"
        )

    def test_single_drive_kills_take_priority(self):
        """Gate ordering with dual_spec set (repinned 2026-06-13).

        The single-drive RATIO gate now defers to the dual z-gain gate when
        dual_spec is set (the single-drive ratio of a mirrored pair is an
        off-design measurement), so a non-mirrored tree under a dual spec is
        killed by the DUAL gate with the actionable 'dual_mode_unavailable'
        reason — more useful to the proposer than a misleading off-design
        ratio number. Non-deferring single-drive gates (buckling /
        interference / envelope) killing first still suppress the dual gate
        (fail-closed order unchanged); ratio is simply no longer one of them.
        """
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_non_mirrored_tree()
        spec = ScreenSpec(
            target_ratio=999.0,
            ratio_rel_tol=0.01,
            dual_spec=DualDriveSpec(),
        )
        rec = screen_tree(tree, spec)
        assert rec.verdict == "kill"
        kill_text = " ".join(rec.kill_reasons)
        # Ratio deferred -> no ratio_kill; dual gate runs and reports honestly.
        assert "ratio_kill" not in kill_text
        assert "dual_mode_unavailable" in kill_text
        assert any("ratio gate deferred" in n for n in rec.notes)


# ---------------------------------------------------------------------------
# Test S4 — Clamped F1 floor kills depth-3 cascade
# ---------------------------------------------------------------------------


class TestFirstModeClamped:
    """min_first_mode_clamped_hz gate kills depth-3 cascade, passes single-stage."""

    def test_depth3_cascade_killed_by_f1_gate(self):
        """Depth-3 cascade (p7/001 topology) with F1 floor 80 Hz → killed.

        The depth-3 two-lever cascade reaches 18-25 Hz clamped (per capstone);
        the 80 Hz floor must kill it.
        """
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_depth3_cascade()
        # Generous single-drive gates so only F1 gate decides
        spec = ScreenSpec(
            target_ratio=100.0,
            ratio_rel_tol=0.9,           # very generous — cascade may hit 50:1*2:1 = 100
            max_parasitic_frac=0.5,
            max_tilt_rad_per_mm=1.0,
            min_first_mode_clamped_hz=80.0,
            payload_kg=0.5,
        )
        rec = screen_tree(tree, spec)
        print(
            f"\n[S4 cascade] verdict={rec.verdict}, reasons={rec.kill_reasons}\n"
            f"  ratio={rec.ratio}"
        )
        kill_text = " ".join(rec.kill_reasons)
        # The cascade must be killed — either by the F1 gate or by a single-drive gate.
        # We assert the F1 gate fires if the cascade passes single-drive gates.
        # If a prior gate already kills, that is also acceptable (spec: F1 only runs
        # when no prior kills). We just check that either way it ends up killed.
        assert rec.verdict == "kill", (
            f"Expected kill for depth-3 cascade with F1 floor=80 Hz, "
            f"got {rec.verdict!r}. Reasons: {rec.kill_reasons}"
        )

    def test_depth3_cascade_f1_kill_reason_when_no_prior_kills(self):
        """Depth-3 cascade killed by F1 gate: reason contains 'first_mode_clamped_below_floor'
        when all single-drive gates are generous enough to pass.

        Uses the exact topology from p7/001.json which has ratio~100 and passes
        the generous single-drive gates.
        """
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_depth3_cascade()
        spec = ScreenSpec(
            target_ratio=100.0,
            ratio_rel_tol=0.9,
            max_parasitic_frac=0.5,
            max_tilt_rad_per_mm=1.0,
            min_first_mode_clamped_hz=80.0,
            payload_kg=0.5,
        )
        rec = screen_tree(tree, spec)
        print(f"\n[S4 cascade F1 reason] kill_reasons={rec.kill_reasons}")
        # If no prior kills, the F1 gate must have fired with the floor reason.
        # If a prior gate fired (ratio/parasitic/tilt killed the cascade), that is
        # acceptable — we just verify the tree is killed.
        assert rec.verdict == "kill"
        # Additionally: if solve succeeded AND no prior kills fired, F1 reason must appear.
        if rec.solve_ok and not any(r for r in rec.kill_reasons
                                    if not r.startswith("first_mode")):
            assert any("first_mode_clamped_below_floor" in r for r in rec.kill_reasons), (
                f"Expected first_mode_clamped_below_floor reason, got: {rec.kill_reasons}"
            )

    def test_single_stage_not_killed_by_f1_gate(self):
        """Single-stage lever→compound_parallelogram (p7/000 topology) at F1 floor 80 Hz.

        Expected clamped F1 ~89 Hz per capstone → NOT killed by the F1 gate.
        Single-drive gates: ratio≈100, sign=opposite, parasitic small.
        """
        from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree
        tree = _make_single_stage_lever_cp()
        spec = ScreenSpec(
            target_ratio=100.0,
            ratio_rel_tol=0.5,
            expected_sign="opposite",
            max_parasitic_frac=0.1,
            max_tilt_rad_per_mm=0.05,
            min_first_mode_clamped_hz=80.0,
            payload_kg=0.5,
        )
        rec = screen_tree(tree, spec)
        print(
            f"\n[S4 single-stage] verdict={rec.verdict}, reasons={rec.kill_reasons}\n"
            f"  ratio={rec.ratio}"
        )
        # The F1 gate must NOT kill the single-stage topology.
        f1_kills = [r for r in rec.kill_reasons if "first_mode" in r]
        assert not f1_kills, (
            f"Single-stage lever→CP should NOT be killed by F1 gate at 80 Hz, "
            f"got F1 kill reasons: {f1_kills}. All reasons: {rec.kill_reasons}"
        )


# ---------------------------------------------------------------------------
# Test S5 — F1 gate off (None) → no modal call (cheap path unchanged)
# ---------------------------------------------------------------------------


def test_f1_gate_off_no_modal_call(monkeypatch):
    """When min_first_mode_clamped_hz=None, first_mode_hz is NEVER called.

    Verified by monkeypatching modal.first_mode_hz to raise if called.
    A ScreenSpec with None gate must complete without triggering it.
    """
    import flexure_designer_gen3.modal as _modal_mod
    from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree

    def _raise_if_called(*args, **kwargs):
        raise AssertionError(
            "first_mode_hz was called even though min_first_mode_clamped_hz=None"
        )

    monkeypatch.setattr(_modal_mod, "first_mode_hz", _raise_if_called)

    tree = _make_non_mirrored_tree()
    spec = ScreenSpec(
        max_tilt_rad_per_mm=1.0,
        max_parasitic_frac=0.5,
        min_first_mode_clamped_hz=None,   # gate off
    )
    # This must not raise — first_mode_hz must not be called.
    rec = screen_tree(tree, spec)
    # Also assert no F1 kill reason was added.
    assert not any("first_mode" in r for r in rec.kill_reasons), (
        f"No first_mode reason expected when gate is None. Got: {rec.kill_reasons}"
    )


# ---------------------------------------------------------------------------
# Test S6 — build_multi_dof_guidance content tests
# ---------------------------------------------------------------------------


class TestBuildMultiDofGuidance:
    """build_multi_dof_guidance() produces correct content."""

    def test_without_f1_floor_contains_mirror_required(self):
        """Without F1 floor, guidance contains MIRRORED TOPOLOGY REQUIRED."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance()
        assert "MIRRORED TOPOLOGY REQUIRED" in guidance, (
            "build_multi_dof_guidance must mention MIRRORED TOPOLOGY REQUIRED"
        )

    def test_without_f1_floor_contains_dual_mode_unavailable(self):
        """Guidance mentions the kill reason non-mirrored trees receive."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance()
        assert "dual_mode_unavailable" in guidance, (
            "build_multi_dof_guidance must mention the kill reason 'dual_mode_unavailable'"
        )

    def test_with_f1_floor_mentions_value(self):
        """With F1 floor set, guidance mentions the numeric value."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance(min_first_mode_clamped_hz=80.0)
        assert "80" in guidance, (
            "build_multi_dof_guidance with min_first_mode_clamped_hz=80.0 must mention '80'"
        )

    def test_with_f1_floor_mentions_floor_gate(self):
        """With F1 floor set, guidance mentions the first-mode floor gate."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance(min_first_mode_clamped_hz=80.0)
        assert "first" in guidance.lower() or "Hz" in guidance, (
            "build_multi_dof_guidance with F1 floor must mention frequency gate"
        )

    def test_no_floor_no_f1_content(self):
        """Without F1 floor, guidance does not contain F1 Hz floor text."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance()
        # Should not mention '80' or '89' Hz without a floor being set
        assert "80.0 Hz" not in guidance and "89 Hz" not in guidance, (
            "Without F1 floor, guidance should not mention specific Hz values"
        )

    def test_empty_call_returns_string(self):
        """build_multi_dof_guidance() with all defaults returns a non-empty string."""
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance
        guidance = build_multi_dof_guidance()
        assert isinstance(guidance, str)
        assert len(guidance) > 0


def test_single_drive_ratio_gate_deferred_when_dual_spec_set():
    """The single-drive ratio of a mirrored pair measures an off-design
    condition (twin train loads the shared stage; mirrored p9 reads ~178
    single-drive while its dual z-gain is the targeted 0.01). With dual_spec
    set the ratio gate defers to the dual z-gain gate with a recorded note."""
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec
    from flexure_designer_gen3.builder.tree import Leaf, Node
    from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree

    lever = {"input_arm_mm": 100.0, "output_arm_mm": 1.0,
             "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}
    guide = {"blade_len_mm": 30.0, "blade_t_mm": 0.4, "span_mm": 16.0,
             "motion_axis": "y"}
    tree = Node(op="mirror", outer=Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=lever),
        inner=Leaf(kind="guide", params=guide),
        coupler_len_mm=6.0, coupler_t_mm=0.2))

    # Absurdly tight ratio tol: would kill ANY candidate if the gate ran.
    spec = ScreenSpec(target_ratio=100.0, ratio_rel_tol=1e-9,
                      check_envelope=False,
                      dual_spec=DualDriveSpec(target_z_per_input_mm=0.01))
    rec = screen_tree(tree, spec)
    assert not any(k.startswith("ratio_kill") for k in rec.kill_reasons)
    assert any("ratio gate deferred" in n for n in rec.notes)

    # Control: without dual_spec the tight gate kills.
    spec2 = ScreenSpec(target_ratio=100.0, ratio_rel_tol=1e-9, check_envelope=False)
    rec2 = screen_tree(tree, spec2)
    assert any(k.startswith("ratio_kill") for k in rec2.kill_reasons)


def test_mirror_does_not_count_toward_depth_cap():
    """mirror is a symmetry op, not a chain stage: a depth-3 chain wrapped in
    mirror must still expand (the p10 winner is exactly this shape)."""
    from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree

    guide = {"blade_len_mm": 30.0, "blade_t_mm": 0.4, "span_mm": 16.0,
             "motion_axis": "y"}
    lever = {"input_arm_mm": 100.0, "output_arm_mm": 1.0,
             "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}
    depth3 = Node(op="nest_chained",
                  outer=Leaf(kind="lever", params=lever),
                  inner=Node(op="nest_chained",
                             outer=Leaf(kind="lever", params=dict(lever, input_arm_mm=20.0)),
                             inner=Leaf(kind="guide", params=guide),
                             coupler_len_mm=6.0, coupler_t_mm=0.2),
                  coupler_len_mm=6.0, coupler_t_mm=0.2)
    comp = expand_tree(Node(op="mirror", outer=depth3))  # must not raise
    assert any(m.instance_id.startswith("mir_") for m in comp.modules)
