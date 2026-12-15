"""T2 tests: dual_precision_report + verify_dual_drive in dual_drive.py.

Tests
-----
1. Mirrored y-guide: dual_precision_report — tilt_under_common ≈ 0 (< 1e-8),
   z_under_diff_frac ≈ 0, z_gain_common ≈ 1.0 (guide is 1:1), verdict pass.
2. THE HEADLINE — mirrored single-stage 100:1 reducer:
   Build via tree Node(op="mirror", outer=Node(op="nest_chained",
   outer=lever ia=100/oa=1/hinge 5x0.5, inner=guide blade 30/0.4/span 16 y)).
   Report all 4 metrics + compare to design sketch §5 predictions.
   Assert ≥10x tilt cancellation vs single-drive (kill signal gate).
3. verify_dual_drive on the mirrored 100:1: common-mode coupled converged True
   (or honest verify_error reported), audit_tier exact, to_dict round-trips.
4. Non-mirrored comp → fail-closed verdict with clear reason (twin unavailable).

Design sketch: docs/superpowers/specs/2026-06-11-dual-actuator-drive-mode-design.md §2 §4 §5 §6-T2
"""
from __future__ import annotations

import math

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.dual_drive import (
    DualDriveSpec,
    DualPrecisionReport,
    DualVerifyResult,
    dual_precision_report,
    verify_dual_drive,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model, dual_drive_loads
from flexure_designer_gen3.builder.mirror import mirror
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.recipes import build_guide, build_lever
from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# ---------------------------------------------------------------------------
# Shared geometry helpers
# ---------------------------------------------------------------------------

_GUIDE_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
}


def _make_mirrored_guide():
    """Symmetric mirrored y-guide (ground truth for mode-decomposition tests).

    Uses an outward-pointing guide layout where primary blades extend from
    x=0 (fixed) to x=22 (guided), and the twin blades (after mirroring about
    x=24) extend from x=48 (fixed) to x=26 (guided).  The two blade sets do
    NOT physically overlap (4 mm gap between x=22 and x=26), so Track B
    body-polygon dedupe does NOT fire and all 4 blades survive.

    Geometry:
      - bA / bB: rot=0, fixed at x=0, guided at x=22 (blade_L=22 mm)
      - stage: rigid_island at (22, 5), width=4, height=16
        port_n=(22,13), port_s=(22,-3), port_e=(24,5), port_w=(20,5)
      - input anchor: stage port_w = (20, 5)
      - output anchor: stage port_e = (24, 5) → mirror axis x=24

    After mirror:
      - mir_bA / mir_bB: rot=180, fixed at x=48, guided at x=26
      - mir_stage: stage at (26, 5) with port_e=(24, 5) shared with primary

    Result: tilt_under_common ≈ 3.4e-14 rad/mm (essentially zero by symmetry);
    z_gain_common ≈ 1.0; verdict=pass.  Confirmed via probe 2026-06-13.
    """
    _blade_L = 22.0
    _axis = 24.0
    bA = ModuleInstance(
        "bA", "fixed_guided_blade", 0.0, 13.0, 0.0,
        {"length_mm": _blade_L, "thickness_mm": 0.5,
         "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    bB = ModuleInstance(
        "bB", "fixed_guided_blade", 0.0, -3.0, 0.0,
        {"length_mm": _blade_L, "thickness_mm": 0.5,
         "out_of_plane_thickness_mm": 3.0, "n_seg": 8},
    )
    stage = ModuleInstance(
        "stage", "rigid_island", 22.0, 5.0, 0.0,
        {"width_mm": 4.0, "height_mm": 16.0},
    )
    primary = Composition(
        envelope=EnvelopeRect(100.0, 100.0),
        anchors=(
            Anchor("mA", "mount", 0.0, 13.0),
            Anchor("mB", "mount", 0.0, -3.0),
            Anchor("gin", "input", 20.0, 5.0, force_n=1.0,
                   max_stroke_mm=0.05, force_axis="y"),
            Anchor("gout", "output", _axis, 5.0, motion_axis="y"),
        ),
        modules=(bA, bB, stage),
    )
    return mirror(primary)


def _make_mirrored_100x_reducer():
    """Mirrored single-stage 100:1 reducer via expand_tree.

    Tree: mirror(nest_chained(lever ia=100/oa=1/hinge 5x0.5, guide blade 30/0.4/span 16 y))
    This is the capstone probe geometry (capstone md §'Honest Physics', line 125).
    Depth: mirror wraps depth-2 nest_chained → depth-3 (within _DEPTH_CAP=3).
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
    tree = Node(
        op="mirror",
        outer=Node(
            op="nest_chained",
            outer=Leaf(kind="lever", params=lever_params),
            inner=Leaf(kind="guide", params=guide_params),
            coupler_len_mm=6.0,
            coupler_t_mm=0.2,
        ),
    )
    return expand_tree(tree)


# ---------------------------------------------------------------------------
# Test 1 — Mirrored y-guide: symmetric mode-decomposition
# ---------------------------------------------------------------------------

class TestMirroredGuideSymmetry:
    """Mirrored y-guide: linear 2-DOF report for a perfectly symmetric composition.

    Predictions (design sketch §5):
      - common-mode tilt → 0 by symmetry (tilt_under_common ≈ 0)
      - z_gain_common ≈ 1.0 (parallel guide is 1:1 translation)
      - z_under_diff_frac → 0 by symmetry
      - verdict: pass (default spec with generous crosstalk budget)
    """

    def setup_method(self):
        self.comp = _make_mirrored_guide()
        self.spec = DualDriveSpec()  # default thresholds

    def test_report_is_dual_precision_report(self):
        """dual_precision_report returns a DualPrecisionReport."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert isinstance(rpt, DualPrecisionReport)

    def test_tier_is_linear_2dof(self):
        """tier field is 'linear-2dof'."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.tier == "linear-2dof", f"Expected 'linear-2dof', got {rpt.tier!r}"

    def test_tilt_under_common_near_zero(self):
        """Symmetric guide: tilt_under_common ≈ 0 (< 1e-8 rad/mm by symmetry)."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.tilt_under_common_rad_per_mm is not None, (
            "tilt_under_common is None — stage z may be zero under common mode"
        )
        print(
            f"\n[guide symmetry] tilt_under_common = {rpt.tilt_under_common_rad_per_mm:.3e} rad/mm  "
            f"(target ≈ 0, limit 1e-8)"
        )
        assert rpt.tilt_under_common_rad_per_mm < 1e-8, (
            f"Symmetric guide should have tilt_under_common ≈ 0, got "
            f"{rpt.tilt_under_common_rad_per_mm:.3e} rad/mm (symmetry broken?)"
        )

    def test_z_gain_common_near_unity(self):
        """Guide 1:1 translation: z_gain_common should be near 1.0."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.z_gain_common is not None, "z_gain_common is None"
        print(f"\n[guide symmetry] z_gain_common = {rpt.z_gain_common:.4f}  (target ≈ 1.0)")
        assert 0.5 < rpt.z_gain_common < 2.0, (
            f"Parallel guide z_gain_common should be near 1.0, got {rpt.z_gain_common:.4f}"
        )

    def test_z_under_diff_frac_near_zero(self):
        """Symmetric guide: z_under_diff_frac ≈ 0 (opposite loads cancel translation)."""
        rpt = dual_precision_report(self.comp, self.spec)
        # May be None if tilt is exactly 0 (degenerate); accept None as passing.
        if rpt.z_under_diff_frac is not None:
            print(
                f"\n[guide symmetry] z_under_diff_frac = {rpt.z_under_diff_frac:.3e}  "
                f"(target ≈ 0, limit 0.02)"
            )
            assert rpt.z_under_diff_frac < 0.02, (
                f"Symmetric guide z_under_diff_frac should be near 0, got "
                f"{rpt.z_under_diff_frac:.3e}"
            )
        else:
            # Differential tilt is essentially 0 → crosstalk computation degenerate.
            # This is acceptable for a perfect guide (tilt IS 0 under differential).
            print("\n[guide symmetry] z_under_diff_frac is None (differential tilt ≈ 0 — expected)")

    def test_verdict_pass(self):
        """Default spec should give verdict='pass' for the mirrored guide."""
        rpt = dual_precision_report(self.comp, self.spec)
        print(f"\n[guide symmetry] verdict={rpt.verdict}, reasons={rpt.reasons}")
        assert rpt.verdict == "pass", (
            f"Expected verdict='pass', got {rpt.verdict!r}. Reasons: {rpt.reasons}"
        )
        assert rpt.ok is True

    def test_stage_half_width_auto_derived(self):
        """stage_half_width_mm is auto-derived (spec.stage_half_width_mm=None)."""
        rpt = dual_precision_report(self.comp, self.spec)
        print(f"\n[guide symmetry] auto stage_half_width = {rpt.stage_half_width_mm:.3f} mm")
        assert rpt.stage_half_width_mm > 0.0, (
            f"Auto-derived stage_half_width_mm must be positive, got {rpt.stage_half_width_mm}"
        )

    def test_to_dict_round_trips(self):
        """to_dict() returns a plain dict with all expected keys."""
        rpt = dual_precision_report(self.comp, self.spec)
        d = rpt.to_dict()
        assert isinstance(d, dict)
        for key in ("ok", "z_gain_common", "tilt_under_common_rad_per_mm",
                    "tilt_gain_diff", "z_under_diff_frac", "stage_half_width_mm",
                    "tier", "verdict", "reasons"):
            assert key in d, f"Missing key {key!r} in to_dict() output"
        # reasons is serialised as a list
        assert isinstance(d["reasons"], list)


# ---------------------------------------------------------------------------
# Test 2 — THE HEADLINE: mirrored single-stage 100:1 reducer
# ---------------------------------------------------------------------------

class TestMirrored100xReducer:
    """THE HEADLINE: mirrored 100:1 chained lever→guide.

    Design sketch §5 falsifiable predictions:
      common-mode Z gain   ≈ 1/100 = 0.01  (±50% tolerance)
      common-mode tilt     → 0 by symmetry — ≥10× lower than single-drive tilt
                             (kill signal if not; check mirror reflection or port fusion)
      differential tilt    finite and nonzero
      differential Z       → 0 by symmetry
    """

    def setup_method(self):
        self.comp = _make_mirrored_100x_reducer()
        self.spec = DualDriveSpec()

    def test_report_is_ok_type(self):
        """dual_precision_report returns a DualPrecisionReport."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert isinstance(rpt, DualPrecisionReport)
        assert rpt.tier == "linear-2dof"

    def test_z_gain_common_near_0_01(self):
        """Common-mode Z gain ≈ 0.01 (=1/100) ± 50% (design sketch §5)."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.z_gain_common is not None, "z_gain_common is None"
        print(f"\n[100x headline] z_gain_common = {rpt.z_gain_common:.5f}  (prediction: ~0.01)")
        # ±50% of 0.01: acceptable range [0.005, 0.015]
        assert 0.005 <= rpt.z_gain_common <= 0.015, (
            f"z_gain_common {rpt.z_gain_common:.5f} outside [0.005, 0.015]. "
            "Prediction: 1/100 = 0.01."
        )

    def test_tilt_cancellation_at_least_10x(self):
        """Headline symmetry test: common-mode tilt ≥10× lower than single-drive tilt.

        Single-drive tilt is obtained by solving with only the primary input loaded
        (the standard single-DOF solve from precision_report or a direct solve with
        base_loads = {primary: +F}).

        The design sketch §5 'kill signal': if the common-mode tilt does NOT drop
        ≥10× vs single-drive tilt, the symmetry is broken — most likely a reflection
        sign error or non-coincident twin output stage.
        """
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.tilt_under_common_rad_per_mm is not None, (
            "tilt_under_common_rad_per_mm is None — cannot compute cancellation ratio"
        )

        # Single-drive tilt: solve with primary input only (base_loads).
        lo = lower_composition_to_model(self.comp)
        ms = getattr(lo.model, "pivot_moment_springs", ()) or ()
        res_single = solve_linear_frame(
            lo.model,
            loads=lo.base_loads,
            fixed_dofs=lo.fixed_dofs,
            moment_springs=ms,
        )
        out_node, out_dof = lo.output_dof
        dm = res_single.dof_map
        u = res_single.displacements_mm
        out_on_single = float(u[dm[out_node][out_dof]])
        out_theta_single = float(u[dm[out_node][2]])
        if abs(out_on_single) < 1e-18:
            pytest.fail("Single-drive on-axis output ≈ 0; cannot compute single-drive tilt")
        tilt_single = abs(out_theta_single / out_on_single)

        tilt_common = rpt.tilt_under_common_rad_per_mm
        cancellation_ratio = tilt_single / max(tilt_common, 1e-30)

        print(
            f"\n[100x headline — TILT CANCELLATION EVIDENCE]\n"
            f"  single-drive tilt       = {tilt_single:.4e} rad/mm\n"
            f"  common-mode tilt        = {tilt_common:.4e} rad/mm\n"
            f"  cancellation ratio      = {cancellation_ratio:.1f}×  (target ≥ 10×)\n"
            f"  §5 prediction: mirrored common-mode should cancel single-drive tilt ≥10×\n"
            f"  capstone line 133: single-drive tilt = 6.7e-3 rad/mm; target ≤1e-4 => ≥67×"
        )

        assert cancellation_ratio >= 10.0, (
            f"SYMMETRY BROKEN or MIRROR REFLECTION ERROR:\n"
            f"  single-drive tilt = {tilt_single:.4e} rad/mm\n"
            f"  common-mode tilt  = {tilt_common:.4e} rad/mm\n"
            f"  cancellation ratio = {cancellation_ratio:.2f}×  (need ≥ 10×)\n"
            "Design sketch §5 kill signal triggered. Check mirror_x reflection or "
            "port-terminal fusion at the shared output stage."
        )

    def test_differential_tilt_gain_finite_nonzero(self):
        """Differential tilt gain is finite and nonzero (the tilt DOF exists)."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.tilt_gain_diff is not None, "tilt_gain_diff is None"
        print(f"\n[100x headline] tilt_gain_diff = {rpt.tilt_gain_diff:.4e} rad/mm")
        assert math.isfinite(rpt.tilt_gain_diff), (
            f"tilt_gain_diff is not finite: {rpt.tilt_gain_diff}"
        )
        assert rpt.tilt_gain_diff > 1e-9, (
            f"tilt_gain_diff is essentially zero: {rpt.tilt_gain_diff:.4e}. "
            "Differential tilt DOF should be nonzero for a mirrored reducer."
        )

    def test_all_four_metrics_report(self):
        """Evidence report: all 4 metrics + §5 prediction comparison (always passes)."""
        rpt = dual_precision_report(self.comp, self.spec)

        # Single-drive tilt for comparison.
        lo = lower_composition_to_model(self.comp)
        ms = getattr(lo.model, "pivot_moment_springs", ()) or ()
        res_single = solve_linear_frame(
            lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs, moment_springs=ms,
        )
        out_node, out_dof = lo.output_dof
        dm = res_single.dof_map
        u = res_single.displacements_mm
        out_on = float(u[dm[out_node][out_dof]])
        out_theta = float(u[dm[out_node][2]])
        tilt_single = abs(out_theta / out_on) if abs(out_on) > 1e-18 else float("nan")

        cancellation = (
            tilt_single / max(rpt.tilt_under_common_rad_per_mm or 1e-30, 1e-30)
            if (rpt.tilt_under_common_rad_per_mm is not None and not math.isnan(tilt_single))
            else float("nan")
        )

        print(
            f"\n[100x headline — FULL METRIC REPORT vs DESIGN SKETCH §5 PREDICTIONS]\n"
            f"\n  === Z / piston DOF (common-mode) ===\n"
            f"  z_gain_common             = {rpt.z_gain_common:.5f}\n"
            f"  §5 prediction:              ~0.01 (=1/100)  ±50%\n"
            f"  tilt_under_common         = {rpt.tilt_under_common_rad_per_mm:.4e} rad/mm\n"
            f"  §5 prediction:              → 0 by symmetry (≤ ~1e-4 rad/mm)\n"
            f"\n  === tilt DOF (differential) ===\n"
            f"  tilt_gain_diff            = {rpt.tilt_gain_diff:.4e} rad/mm_diff_input\n"
            f"  §5 prediction:              finite and nonzero\n"
            f"  z_under_diff_frac         = {rpt.z_under_diff_frac}\n"
            f"  §5 prediction:              → 0 by symmetry\n"
            f"\n  === geometry ===\n"
            f"  stage_half_width_mm       = {rpt.stage_half_width_mm:.3f} mm\n"
            f"\n  === tilt cancellation ===\n"
            f"  single-drive tilt         = {tilt_single:.4e} rad/mm  "
            f"(capstone: 6.7e-3)\n"
            f"  common-mode tilt          = {rpt.tilt_under_common_rad_per_mm:.4e} rad/mm\n"
            f"  cancellation ratio        = {cancellation:.1f}×  (§5 kill signal if < 10×)\n"
            f"\n  === verdict ===\n"
            f"  verdict = {rpt.verdict}, reasons = {list(rpt.reasons)}\n"
        )
        assert True  # Evidence-only; hard assertions in other tests.


# ---------------------------------------------------------------------------
# Test 3 — verify_dual_drive on the mirrored 100:1
# ---------------------------------------------------------------------------

class TestVerifyDualDrive100x:
    """verify_dual_drive: common-mode coupled + differential linear-screen."""

    def setup_method(self):
        self.comp = _make_mirrored_100x_reducer()
        self.spec = DualDriveSpec()

    def test_returns_dual_verify_result(self):
        """verify_dual_drive returns a DualVerifyResult."""
        res = verify_dual_drive(self.comp, self.spec)
        assert isinstance(res, DualVerifyResult)

    def test_audit_tier_exact(self):
        """audit_tier is the exact required string."""
        res = verify_dual_drive(self.comp, self.spec)
        expected = "V1-dual: common-mode coupled + differential linear-screen"
        assert res.audit_tier == expected, (
            f"audit_tier mismatch.\n  Got:      {res.audit_tier!r}\n  Expected: {expected!r}"
        )

    def test_common_mode_coupled(self):
        """Common-mode coupled: converged, or CR diverged cleanly, or exception reported.

        Three honest outcomes:
          1. converged=True, ratio available — ideal.
          2. converged=False, verify_error=None — CR solver ran but did not converge
             (diverged cleanly); still "failed is data" per design sketch §4b.
          3. converged=False, verify_error=<str> — exception during coupled solve;
             recorded honestly, linear sections remain valid.

        What is NOT acceptable: coupled solve is silently skipped entirely
        (common_mode_converged=False, verify_error=None, AND linear_report also None).
        """
        res = verify_dual_drive(self.comp, self.spec)
        print(
            f"\n[verify_dual_drive] converged={res.common_mode_converged}  "
            f"ratio={res.common_mode_ratio}  "
            f"verify_error={res.verify_error!r}"
        )
        # linear_report must always be populated (the linear screen always runs).
        assert res.linear_report is not None, "linear_report must always be populated"

        if res.verify_error is not None:
            # Exception path — honest failure.
            print(f"  [exception recorded] verify_error = {res.verify_error}")
        elif res.common_mode_converged:
            assert res.common_mode_ratio is not None, (
                "Converged=True but common_mode_ratio is None"
            )
            print(f"  [coupled converged] ratio = {res.common_mode_ratio:.4f}")
        else:
            # CR ran but diverged (no exception). Still valid — failed is data.
            print(
                "  [CR diverged cleanly] common_mode_converged=False, no exception — "
                "design sketch §4b 'failed is data'; linear screen still valid."
            )

    def test_linear_report_always_populated(self):
        """linear_report is always populated, even if coupled solve fails."""
        res = verify_dual_drive(self.comp, self.spec)
        assert res.linear_report is not None, "linear_report must always be populated"
        assert isinstance(res.linear_report, DualPrecisionReport)
        assert res.linear_report.tier == "linear-2dof"

    def test_to_dict_round_trips(self):
        """to_dict() round-trips and contains all required top-level keys."""
        res = verify_dual_drive(self.comp, self.spec)
        d = res.to_dict()
        assert isinstance(d, dict)
        for key in ("ok", "linear_report", "common_mode_converged",
                    "common_mode_ratio", "common_mode_residual_tilt",
                    "verify_error", "audit_tier"):
            assert key in d, f"Missing key {key!r} in to_dict() output"
        # linear_report is nested dict
        assert isinstance(d["linear_report"], dict)
        # audit_tier is the exact string
        expected = "V1-dual: common-mode coupled + differential linear-screen"
        assert d["audit_tier"] == expected

    def test_to_dict_is_json_serialisable(self):
        """to_dict() output can be serialised to JSON (no numpy arrays)."""
        import json
        res = verify_dual_drive(self.comp, self.spec)
        d = res.to_dict()
        try:
            json.dumps(d)
        except TypeError as e:
            pytest.fail(f"to_dict() output is not JSON-serialisable: {e}")


# ---------------------------------------------------------------------------
# Test 3b — verify_dual_drive on the mirrored guide (coupled converges)
# ---------------------------------------------------------------------------

class TestVerifyDualDriveMirroredGuide:
    """verify_dual_drive on the simple mirrored guide: coupled solve converges."""

    def setup_method(self):
        self.comp = _make_mirrored_guide()
        self.spec = DualDriveSpec()

    def test_coupled_converges(self):
        """Mirrored y-guide coupled solve should converge (simpler geometry)."""
        res = verify_dual_drive(self.comp, self.spec)
        print(
            f"\n[guide verify_dual_drive] converged={res.common_mode_converged}  "
            f"ratio={res.common_mode_ratio}  error={res.verify_error!r}"
        )
        assert res.common_mode_converged is True, (
            f"Expected coupled solve to converge for mirrored guide. "
            f"verify_error={res.verify_error!r}"
        )
        assert res.common_mode_ratio is not None
        # Guide is 1:1 — ratio ≈ 1.0
        assert 0.5 < res.common_mode_ratio < 2.0, (
            f"Guide common-mode ratio should be near 1.0, got {res.common_mode_ratio:.4f}"
        )

    def test_audit_tier_exact(self):
        """audit_tier is exactly the required string."""
        res = verify_dual_drive(self.comp, self.spec)
        expected = "V1-dual: common-mode coupled + differential linear-screen"
        assert res.audit_tier == expected


# ---------------------------------------------------------------------------
# Test 4 — Non-mirrored comp → fail-closed
# ---------------------------------------------------------------------------

class TestNonMirroredFailClosed:
    """Non-mirrored composition: dual_precision_report and verify_dual_drive fail closed."""

    def setup_method(self):
        # Plain single-sided guide (not mirrored).
        self.comp = build_guide(_GUIDE_PARAMS, motion_axis="y")
        self.spec = DualDriveSpec()

    def test_report_verdict_kill(self):
        """Non-mirrored comp: verdict is 'kill'."""
        rpt = dual_precision_report(self.comp, self.spec)
        print(f"\n[fail-closed] verdict={rpt.verdict}, reasons={rpt.reasons}")
        assert rpt.verdict == "kill", (
            f"Expected verdict='kill' for non-mirrored comp, got {rpt.verdict!r}"
        )
        assert rpt.ok is False

    def test_report_reason_mentions_twin(self):
        """Kill reason mentions 'twin_input_dof'."""
        rpt = dual_precision_report(self.comp, self.spec)
        reasons_text = " ".join(str(r) for r in rpt.reasons)
        assert "twin_input_dof" in reasons_text.lower() or "twin" in reasons_text.lower(), (
            f"Kill reason should mention twin_input_dof. Got: {rpt.reasons}"
        )

    def test_report_metrics_are_none(self):
        """Non-mirrored comp: all 4 metrics are None (fail-closed)."""
        rpt = dual_precision_report(self.comp, self.spec)
        assert rpt.z_gain_common is None, f"Expected None, got {rpt.z_gain_common}"
        assert rpt.tilt_under_common_rad_per_mm is None
        assert rpt.tilt_gain_diff is None
        assert rpt.z_under_diff_frac is None

    def test_verify_dual_drive_fail_closed(self):
        """verify_dual_drive on non-mirrored: ok=False, honest error, linear_report populated."""
        res = verify_dual_drive(self.comp, self.spec)
        assert res.ok is False, f"Expected ok=False for non-mirrored comp"
        assert isinstance(res.linear_report, DualPrecisionReport)
        assert res.linear_report.verdict == "kill"
        print(
            f"\n[fail-closed verify] ok={res.ok}  "
            f"converged={res.common_mode_converged}  "
            f"error={res.verify_error!r}"
        )

    def test_non_mirrored_lever_also_fails_closed(self):
        """Single-sided lever (no mirror): also fails closed."""
        lever = build_lever(
            {"input_arm_mm": 100.0, "output_arm_mm": 1.0,
             "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}
        )
        rpt = dual_precision_report(lever, self.spec)
        assert rpt.verdict == "kill", (
            f"Expected kill for single-sided lever, got {rpt.verdict!r}"
        )


# ---------------------------------------------------------------------------
# Test 5 — Nonlinear common-mode gain gate (reviewer F1, 2026-06-13)
# ---------------------------------------------------------------------------

class TestCommonModeGainGate:
    """verify_dual_drive.ok must actually gate the NONLINEAR common-mode CR gain
    when a piston-gain target is declared — not just convergence + the linear
    differential gate. Closes reviewer F1 (the boolean tree_verify treats as the
    authoritative gain check never gated the coupled ratio)."""

    def setup_method(self):
        self.comp = _make_mirrored_100x_reducer()
        # 100:1 reducer → target piston gain 0.01 (stage z per input mm).
        self.spec = DualDriveSpec(target_z_per_input_mm=0.01)

    def test_on_target_passes(self):
        """The real 100:1 reducer's coupled CR gain is on band → gain_ok and ok True."""
        res = verify_dual_drive(self.comp, self.spec)
        assert res.common_mode_converged is True, res.verify_error
        assert res.common_mode_gain_ok is True, res.common_mode_gain_reason
        assert res.ok is True
        # Sanity: implied z-gain within the ±50% band of 0.01.
        assert res.common_mode_ratio is not None
        z_gain_cr = 1.0 / res.common_mode_ratio
        assert abs(z_gain_cr - 0.01) / 0.01 <= 0.5

    def test_off_band_cr_ratio_fails_closed(self, monkeypatch):
        """Linear ok + converged but the coupled CR ratio off-band → dual_ok False.

        Monkeypatch ONLY the coupled finite-stroke solve (verify_finite_stroke) to
        report convergence at a wildly off-target ratio. The linear_report still
        runs on the real linear solves (it uses solve_linear_frame, not
        verify_finite_stroke), so linear_report.ok stays True — isolating the
        nonlinear gain gate."""
        import types
        import flexure_designer_gen3.nonlinear_finite_stroke as nfs

        def _fake_verify_finite_stroke(*args, **kwargs):
            # ratio 5.0 → implied z-gain 0.2, 20× the 0.01 target → far off band.
            return types.SimpleNamespace(
                converged=True,
                finite_transform_ratio=5.0,
                finite_transform_signed_ratio=5.0,
            )

        monkeypatch.setattr(nfs, "verify_finite_stroke", _fake_verify_finite_stroke)
        res = verify_dual_drive(self.comp, self.spec)

        assert res.common_mode_converged is True
        assert res.linear_report.ok is True, (
            "linear report should still pass on the real linear solve; "
            f"reasons={res.linear_report.reasons}"
        )
        assert res.common_mode_gain_ok is False
        assert res.common_mode_gain_reason is not None
        assert res.ok is False, (
            "dual_ok must fail closed when the coupled common-mode gain is off-band "
            "even though convergence + the linear gate pass"
        )

    def test_missing_ratio_fails_closed(self, monkeypatch):
        """A converged solve whose ratio is NaN/unavailable also fails the gain gate."""
        import types
        import math as _math
        import flexure_designer_gen3.nonlinear_finite_stroke as nfs

        def _fake_verify_finite_stroke(*args, **kwargs):
            return types.SimpleNamespace(
                converged=True,
                finite_transform_ratio=_math.nan,
                finite_transform_signed_ratio=_math.nan,
            )

        monkeypatch.setattr(nfs, "verify_finite_stroke", _fake_verify_finite_stroke)
        res = verify_dual_drive(self.comp, self.spec)
        assert res.common_mode_ratio is None
        assert res.common_mode_gain_ok is False
        assert res.ok is False

    def test_no_target_leaves_gate_open(self):
        """With no piston-gain target declared, the gain gate is a no-op (stays True)."""
        res = verify_dual_drive(self.comp, DualDriveSpec())  # target_z_per_input_mm=None
        assert res.common_mode_gain_ok is True
        assert res.common_mode_gain_reason is None
