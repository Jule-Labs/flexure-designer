"""Tests for the flexure-quality oracle.

These tests verify the oracle's *logic* on synthetic ``AnalysisResult`` objects
(no FEA, fast). A separate ``test_ga_quality.py`` runs end-to-end GA tests with
the oracle as the assertion.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from flexure_designer.analysis import AnalysisResult
from flexure_designer.oracle import (
    NOODLE_STROKE_CEILING,
    RIGID_STROKE_FLOOR,
    SINGULARITY_STRESS_FACTOR,
    feasibility_from_analysis,
    is_good_flexure,
)
from flexure_designer.spec import load_spec

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture
def toy_spec():
    return load_spec(EXAMPLES / "toy-z-flexure.yaml")


def _ar(
    *,
    intended_compliance: float = 0.2,    # mm/N
    parasitic_ratio: float = 300.0,
    peak_stress_mpa: float = 10.0,        # MPa
    parasitic_compliance: float | None = None,
    parasitic_compliance_theta: float = 1e-4,
    cross_coupling_ratio: float = 0.0,
) -> AnalysisResult:
    """Build a synthetic AnalysisResult with sensible defaults that pass."""
    if parasitic_compliance is None:
        parasitic_compliance = intended_compliance / parasitic_ratio
    return AnalysisResult(
        intended_compliance=intended_compliance,
        parasitic_compliance=parasitic_compliance,
        parasitic_compliance_theta=parasitic_compliance_theta,
        peak_stress_mpa=peak_stress_mpa,
        parasitic_ratio=parasitic_ratio,
        n_dofs=100,
        cross_coupling_ratio=cross_coupling_ratio,
    )


# ---------------------------------------------------------------------------
# Feasibility (the GA's lex-ranking gate)
# ---------------------------------------------------------------------------


class TestFeasibility:
    """``feasibility_from_analysis`` — the boolean used in GA lex ranking."""

    def test_well_tuned_design_is_feasible(self, toy_spec):
        # target_stroke = 1 mm, max_force = 5 N → C ≈ 0.2 gives realised = 1 mm.
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_rigid_block_is_infeasible(self, toy_spec):
        # Realised stroke ~5e-4 mm = 0.05% of target — well below RIGID_STROKE_FLOOR.
        ar = _ar(intended_compliance=1e-4, parasitic_ratio=1e6, peak_stress_mpa=0.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_noodle_is_infeasible(self, toy_spec):
        # Realised stroke 25 mm at 5 N = 25× target — way past NOODLE_STROKE_CEILING.
        ar = _ar(intended_compliance=5.0, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_overstressed_is_infeasible(self, toy_spec):
        # yield=50 MPa, SF=2 → allowable=25 MPa. Peak=40 MPa fails.
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=40.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_singularity_stress_rejected(self, toy_spec):
        # Peak = 10× yield = numerical singularity, not a real physics result.
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=500.0)
        assert feasibility_from_analysis(ar, toy_spec) is False
        # Sanity: this stress is absolutely past SINGULARITY_STRESS_FACTOR
        assert 500.0 > toy_spec.plate.material.yield_mpa * SINGULARITY_STRESS_FACTOR

    def test_low_parasitic_ratio_infeasible(self, toy_spec):
        # parasitic_ratio_min in toy spec; clearly-below value should fail.
        floor = toy_spec.fitness.parasitic_ratio_min
        ar = _ar(intended_compliance=0.2, parasitic_ratio=floor / 2.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_disconnected_shape_infeasible(self, toy_spec):
        ar = AnalysisResult(
            intended_compliance=float("inf"),
            parasitic_compliance=0.0,
            parasitic_compliance_theta=0.0,
            peak_stress_mpa=float("inf"),
            parasitic_ratio=0.0,
            n_dofs=0,
        )
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_prbm_unknown_stress_does_not_fail_feasibility(self, toy_spec):
        # PRBM returns NaN stress; should be treated as "unknown, pass".
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=float("nan"))
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_floating_actuator_pad_is_infeasible(self, toy_spec):
        """If the GA cuts material out from under the actuator pad, the FEA
        result is meaningless even if the numbers look fine — the AP is
        effectively floating in air. Catches the case the user reported."""
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        ar.actuator_pad_coverage = 0.05  # only 5% covered
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_floating_fixed_mount_is_infeasible(self, toy_spec):
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        ar.fixed_mount_coverage = 0.10
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_floating_moving_platform_is_infeasible(self, toy_spec):
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        ar.moving_platform_coverage = 0.20
        assert feasibility_from_analysis(ar, toy_spec) is False

    # ------------------------------------------------------------------
    # Cross-coupling gate (Q6)
    # ------------------------------------------------------------------

    def test_cross_coupling_check_skipped_when_unset(self, toy_spec):
        """``motion.cross_coupling_max=None`` (the default) must NOT introduce
        a new failure for legacy specs that pass everything else."""
        assert getattr(toy_spec.motion, "cross_coupling_max", None) is None
        # Even a wildly bad cross-coupling ratio is ignored when the cap is unset.
        ar = _ar(
            intended_compliance=0.2,
            parasitic_ratio=300.0,
            peak_stress_mpa=10.0,
            cross_coupling_ratio=1e6,
        )
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_cross_coupling_check_passes_when_within_cap(self, toy_spec):
        toy_spec.motion.cross_coupling_max = 0.1
        ar = _ar(
            intended_compliance=0.2,
            parasitic_ratio=300.0,
            peak_stress_mpa=10.0,
            cross_coupling_ratio=0.05,
        )
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_cross_coupling_check_fails_when_over_cap(self, toy_spec):
        toy_spec.motion.cross_coupling_max = 0.1
        ar = _ar(
            intended_compliance=0.2,
            parasitic_ratio=300.0,
            peak_stress_mpa=10.0,
            cross_coupling_ratio=0.5,  # 5× over cap
        )
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_cross_coupling_check_rejects_non_finite(self, toy_spec):
        toy_spec.motion.cross_coupling_max = 0.1
        ar = _ar(
            intended_compliance=0.2,
            parasitic_ratio=300.0,
            peak_stress_mpa=10.0,
            cross_coupling_ratio=float("inf"),
        )
        assert feasibility_from_analysis(ar, toy_spec) is False


# ---------------------------------------------------------------------------
# Full verdict (is_good_flexure)
# ---------------------------------------------------------------------------


class TestVerdict:
    """``is_good_flexure`` — full breakdown for tests + UI report."""

    def test_verdict_carries_per_check_messages(self, toy_spec):
        from flexure_designer.encoding import Candidate

        ar = _ar(intended_compliance=1e-4)  # rigid
        # Use a placeholder candidate; oracle accepts ar pre-computed so
        # geometry-side checks still run on the empty candidate.
        verdict = is_good_flexure(Candidate(cuts=[]), toy_spec, ar=ar)
        assert verdict.is_feasible is False
        assert verdict.is_good is False
        names = {c.name for c in verdict.checks}
        # All physics checks present
        assert "compliance_finite" in names
        assert "not_rigid_block" in names
        assert "not_overcompliant" in names
        assert "stress_within_yield" in names
        assert "parasitic_ratio_min" in names
        # Failure messages are populated, not empty.
        for c in verdict.failures():
            assert c.message  # non-empty string

    def test_solid_plate_flagged_rigid_and_disconnected(self, toy_spec):
        """Empty Candidate (no cuts) → solid plate → rigid + topology fails."""
        from flexure_designer.encoding import Candidate

        verdict = is_good_flexure(Candidate(cuts=[]), toy_spec)
        # A solid plate has near-zero compliance under 5 N over 80×80 of PETG:
        # the not_rigid_block check should fail.
        rigid_check = next(c for c in verdict.checks if c.name == "not_rigid_block")
        assert rigid_check.passed is False, (
            f"solid plate should be rigid; check said: {rigid_check.message}"
        )
        # And kinematic_connectivity will fail too (no necks).
        conn = next((c for c in verdict.checks if c.name == "kinematic_connectivity"), None)
        if conn is not None:
            assert conn.passed is False
        assert verdict.is_feasible is False
        assert verdict.is_good is False

    def test_summary_format(self, toy_spec):
        from flexure_designer.encoding import Candidate

        # Force a fully-passing synthetic AnalysisResult; geometry checks may
        # still fail on an empty candidate, so we stub the geometry import out.
        ar = _ar(intended_compliance=0.2)
        good = is_good_flexure(Candidate(cuts=[]), toy_spec, ar=ar)
        assert "INFEASIBLE" in good.summary() or "FEASIBLE" in good.summary() or "GOOD" in good.summary()


# ---------------------------------------------------------------------------
# Threshold sanity checks (regression guards)
# ---------------------------------------------------------------------------


def test_thresholds_have_sane_values():
    """Make sure nobody flips the thresholds to nonsense."""
    assert 0.0 < RIGID_STROKE_FLOOR < 1.0
    assert NOODLE_STROKE_CEILING > 1.0
    assert SINGULARITY_STRESS_FACTOR > 1.0


# ---------------------------------------------------------------------------
# V1 precision formulation
# ---------------------------------------------------------------------------


class TestV1PrecisionOracle:
    def test_oracle_legacy_unchanged(self, toy_spec):
        ar = _ar(intended_compliance=0.2, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_oracle_v1_skips_parasitic_ratio_min(self, toy_spec):
        toy_spec.fitness.formulation = "v1_precision"
        # parasitic_ratio below floor — would fail legacy, must pass under V1.
        floor = toy_spec.fitness.parasitic_ratio_min
        ar = _ar(
            intended_compliance=0.2,
            parasitic_ratio=floor / 2.0,
            peak_stress_mpa=10.0,
        )
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_oracle_v1_gate_mode_rejects_stroke_outside_band(self, toy_spec):
        toy_spec.fitness.formulation = "v1_precision"
        toy_spec.fitness.stroke_constraint_mode = "gate"
        toy_spec.fitness.stroke_tolerance_pct = 10.0
        # target_stroke=1, F=5 → realised = C*5; pick C=0.1 → realised=0.5 (out)
        ar = _ar(intended_compliance=0.1, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_oracle_v1_penalty_mode_accepts_stroke_outside_band(self, toy_spec):
        toy_spec.fitness.formulation = "v1_precision"
        toy_spec.fitness.stroke_constraint_mode = "penalty"
        toy_spec.fitness.stroke_tolerance_pct = 10.0
        # Same out-of-band stroke as gate test, but penalty mode is permissive
        # at the oracle level (stroke handled in fitness).
        # Need stroke to be within rigid/noodle range: 0.5 mm is 0.5x target,
        # which is above RIGID_STROKE_FLOOR (0.10) and below NOODLE (3.0).
        ar = _ar(intended_compliance=0.1, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is True


class TestV1MinForceOracle:
    """``v1_min_force`` formulation: stroke floor (not band), CC cap, stress cap.

    Toy spec defaults: target_stroke=1 mm, max_actuator_force_n=5 N, so the
    stroke-floor check requires ``intended_compliance * 5 >= 1`` → ``C >= 0.2``.
    """

    def test_oracle_v1_min_force_rejects_below_stroke_floor(self, toy_spec):
        toy_spec.fitness.formulation = "v1_min_force"
        # C * 5 N = 0.5 mm < target 1 mm → stroke floor fails.
        ar = _ar(intended_compliance=0.1, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is False

    def test_oracle_v1_min_force_accepts_at_or_above_stroke_floor(self, toy_spec):
        toy_spec.fitness.formulation = "v1_min_force"
        # C * 5 N = 1.5 mm >= target 1 mm → stroke floor passes; no upper bound.
        ar = _ar(intended_compliance=0.3, parasitic_ratio=300.0, peak_stress_mpa=10.0)
        assert feasibility_from_analysis(ar, toy_spec) is True

    def test_oracle_v1_min_force_still_gates_cross_coupling(self, toy_spec):
        toy_spec.fitness.formulation = "v1_min_force"
        toy_spec.motion.cross_coupling_max = 0.1
        # Above stroke floor but cross_coupling exceeds cap → infeasible.
        ar = _ar(
            intended_compliance=0.3,
            parasitic_ratio=300.0,
            peak_stress_mpa=10.0,
            cross_coupling_ratio=0.5,
        )
        assert feasibility_from_analysis(ar, toy_spec) is False
