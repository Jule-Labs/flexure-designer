import math

from flexure_designer.analysis import AnalysisResult
from flexure_designer.fitness import ScoreBreakdown, score


def _spec(target_stroke=1.0, parasitic_min=200.0, yield_sf=2.0, yield_mpa=50.0, amplification_ratio=1.0):
    from flexure_designer.spec import (
        ActuatorPad,
        Fab,
        FitnessConfig,
        FitnessWeights,
        FixedMount,
        Material,
        Motion,
        MovingPlatform,
        OptimizerConfig,
        Plate,
        Project,
        Regions,
        Spec,
    )

    return Spec(
        project=Project(name="t"),
        units="mm",
        plate=Plate(
            outline=[(0, 0), (10, 0), (10, 10), (0, 10)],
            thickness=1.0,
            material=Material(young_modulus_gpa=2.0, poisson_ratio=0.3, yield_mpa=yield_mpa),
        ),
        regions=Regions(
            fixed_mount=FixedMount(shape="rectangle", xy=(0, 0), size=(10, 1)),
            moving_platform=MovingPlatform(shape="rectangle", xy=(0, 9), size=(10, 1)),
            actuator_pad=ActuatorPad(shape="circle", center=(5, 8), radius=0.5),
        ),
        fab=Fab(min_web_thickness=1.0, min_cut_radius=0.4),
        motion=Motion(
            intended_dof="x",
            target_stroke=target_stroke,
            max_actuator_force_n=10,
            amplification_ratio=amplification_ratio,
        ),
        fitness=FitnessConfig(
            parasitic_ratio_min=parasitic_min,
            yield_safety_factor=yield_sf,
            weights=FitnessWeights(),
        ),
        optimizer=OptimizerConfig(),
    )


def _good_ar(**kwargs):
    defaults = dict(
        intended_compliance=0.1,
        parasitic_compliance=0.0001,
        parasitic_compliance_theta=0.001,
        peak_stress_mpa=20.0,
        parasitic_ratio=1000.0,
        n_dofs=1000,
        achieved_amplification=1.0,
        actuator_compliance=0.1,
    )
    defaults.update(kwargs)
    return AnalysisResult(**defaults)


def test_score_good_candidate_positive():
    spec = _spec()
    ar = _good_ar(
        intended_compliance=0.1,       # 0.1 mm/N → 10 N gives 1 mm stroke ✓
        parasitic_compliance=0.0001,   # very stiff in parasitic direction
        peak_stress_mpa=20.0,          # well below yield/SF = 25 MPa
        parasitic_ratio=1000.0,
    )
    s = score(ar, spec)
    assert isinstance(s, ScoreBreakdown)
    assert s.total > 0
    assert s.penalty == 0
    # amplification_ratio=1.0 → amplification_term should be 0
    assert s.amplification_term == 0.0
    # rotational_term should be positive (parasitic_compliance_theta > 0)
    assert s.rotational_term >= 0.0


def test_score_yield_violation_penalized():
    spec = _spec()
    ar = _good_ar(
        intended_compliance=0.1,
        parasitic_compliance=0.0001,
        peak_stress_mpa=100.0,          # > 50/2 = 25 → yield violation
        parasitic_ratio=1000.0,
    )
    s = score(ar, spec)
    assert s.penalty > 0
    assert s.total < 0


def test_score_low_parasitic_ratio_penalized():
    spec = _spec(parasitic_min=2000.0)
    ar = _good_ar(
        intended_compliance=0.1,
        parasitic_compliance=0.001,
        peak_stress_mpa=20.0,
        parasitic_ratio=100.0,   # well below min 2000
    )
    s = score(ar, spec)
    assert s.penalty > 0


def test_score_amplification_term_zero_when_ratio_is_one():
    """amplification_term should be 0 when amplification_ratio=1.0 (default)."""
    spec = _spec(amplification_ratio=1.0)
    ar = _good_ar()
    s = score(ar, spec)
    assert s.amplification_term == 0.0


def test_score_amplification_term_nonzero_when_target_set():
    """amplification_term should be positive when achieved matches target."""
    spec = _spec(amplification_ratio=3.0)
    ar = _good_ar(achieved_amplification=3.0)  # perfect match
    s = score(ar, spec)
    # Perfect match → exp(0) = 1.0 * weight (1.0)
    assert math.isclose(s.amplification_term, 1.0, abs_tol=1e-9)


def test_score_amplification_term_peaks_at_target():
    """amplification_term is higher when achieved == target than when far off."""
    spec = _spec(amplification_ratio=3.0)
    ar_perfect = _good_ar(achieved_amplification=3.0)
    ar_poor = _good_ar(achieved_amplification=1.0)
    s_perfect = score(ar_perfect, spec)
    s_poor = score(ar_poor, spec)
    assert s_perfect.amplification_term > s_poor.amplification_term


def test_score_rotational_term_positive_when_theta_finite():
    """rotational_term should be positive when theta compliance is finite and > 0."""
    spec = _spec()
    ar = _good_ar(intended_compliance=0.1, parasitic_compliance_theta=0.001)
    s = score(ar, spec)
    assert s.rotational_term > 0.0


def test_score_rotational_term_zero_when_theta_zero():
    """rotational_term should be 0 when theta compliance is 0."""
    spec = _spec()
    ar = _good_ar(parasitic_compliance_theta=0.0)
    s = score(ar, spec)
    assert s.rotational_term == 0.0


def test_score_breakdown_fields_present():
    """ScoreBreakdown should have all expected fields."""
    spec = _spec()
    ar = _good_ar()
    s = score(ar, spec)
    assert hasattr(s, "parasitic_ratio_term")
    assert hasattr(s, "stroke_term")
    assert hasattr(s, "stress_margin_term")
    assert hasattr(s, "amplification_term")
    assert hasattr(s, "rotational_term")
    assert hasattr(s, "penalty")
    assert hasattr(s, "total")
    assert math.isfinite(s.total)


def test_score_stroke_gaussian_peaks_at_ratio_one():
    """Stroke term should be highest when achievable stroke == target stroke."""
    spec = _spec(target_stroke=1.0)
    # Perfect: 10N * 0.1mm/N = 1.0mm stroke_ratio=1.0
    ar_perfect = _good_ar(intended_compliance=0.1)
    # Over-achieves: stroke_ratio = 2.0
    ar_over = _good_ar(intended_compliance=0.2)
    # Under-achieves: stroke_ratio = 0.5
    ar_under = _good_ar(intended_compliance=0.05)
    s_perfect = score(ar_perfect, spec)
    s_over = score(ar_over, spec)
    s_under = score(ar_under, spec)
    # Perfect should be highest (peak of Gaussian)
    assert s_perfect.stroke_term > s_over.stroke_term
    assert s_perfect.stroke_term > s_under.stroke_term


def test_off_axis_term_zero_at_one_percent_coupling():
    """off_axis_coupling=0.01 (1% coupling) is the reference point → off_axis_term ≈ 0."""
    spec = _spec()
    ar = _good_ar(off_axis_coupling=0.01)
    s = score(ar, spec)
    assert hasattr(s, "off_axis_term"), "ScoreBreakdown must have off_axis_term field"
    assert math.isclose(s.off_axis_term, 0.0, abs_tol=1e-9), (
        f"off_axis_term={s.off_axis_term} should be ~0 when coupling=0.01"
    )


def test_off_axis_term_penalizes_high_coupling():
    """off_axis_coupling=0.1 (10% coupling) should produce a negative off_axis_term."""
    spec = _spec()
    ar = _good_ar(off_axis_coupling=0.1)
    s = score(ar, spec)
    assert s.off_axis_term < 0, (
        f"off_axis_term={s.off_axis_term} should be negative when coupling=0.1"
    )


def test_off_axis_term_rewards_very_low_coupling():
    """off_axis_coupling close to zero should produce a positive off_axis_term."""
    spec = _spec()
    ar = _good_ar(off_axis_coupling=0.0)
    s = score(ar, spec)
    assert s.off_axis_term > 0, (
        f"off_axis_term={s.off_axis_term} should be positive when coupling ≈ 0"
    )


def test_score_breakdown_has_off_axis_term():
    """ScoreBreakdown must include the off_axis_term field."""
    spec = _spec()
    ar = _good_ar()
    s = score(ar, spec)
    assert hasattr(s, "off_axis_term")
    assert math.isfinite(s.off_axis_term)


# ---------------------------------------------------------------------------
# Over-travel penalty (Task #52): proxy for absent end-stops.
# realised_stroke = intended_compliance × max_actuator_force_n
# over_travel_ratio = realised_stroke / target_stroke
# over_travel_term = -w * max(0, over_travel_ratio - 1) ** 2
# Tests use target_stroke=1.0, max_actuator_force_n=10 (from _spec defaults).
# ---------------------------------------------------------------------------


def test_over_travel_penalty_zero_when_under_target():
    """realised_stroke = 0.5 × target → over_travel_term must be 0 (one-sided)."""
    spec = _spec(target_stroke=1.0)
    # 0.05 mm/N × 10 N = 0.5 mm = 0.5 × target_stroke
    ar = _good_ar(intended_compliance=0.05)
    s = score(ar, spec)
    assert hasattr(s, "over_travel_term"), "ScoreBreakdown must have over_travel_term field"
    assert s.over_travel_term == 0.0, (
        f"over_travel_term={s.over_travel_term} should be exactly 0 when realised < target"
    )


def test_over_travel_penalty_quadratic_above_target():
    """realised_stroke = 2 × target → over_travel_term = -w × (2-1)² = -w."""
    spec = _spec(target_stroke=1.0)
    # 0.2 mm/N × 10 N = 2.0 mm = 2 × target_stroke
    ar = _good_ar(intended_compliance=0.2)
    s = score(ar, spec)
    expected = -spec.fitness.weights.over_travel_penalty * 1.0
    assert math.isclose(s.over_travel_term, expected, abs_tol=1e-9), (
        f"over_travel_term={s.over_travel_term} should equal {expected} at 2× target"
    )


def test_over_travel_penalty_disabled_when_weight_zero():
    """over_travel_penalty=0 → over_travel_term is 0 regardless of stroke."""
    spec = _spec(target_stroke=1.0)
    spec.fitness.weights.over_travel_penalty = 0.0
    # Wildly over-travelling design (10× target) — still no penalty.
    ar = _good_ar(intended_compliance=1.0)
    s = score(ar, spec)
    assert s.over_travel_term == 0.0, (
        f"over_travel_term={s.over_travel_term} should be 0 when weight=0"
    )


# ---------------------------------------------------------------------------
# V1 precision formulation
# ---------------------------------------------------------------------------


def test_compute_fitness_legacy_unchanged():
    """Regression guard: legacy formulation score is bit-identical to pre-V1."""
    spec = _spec()
    ar = _good_ar()
    s = score(ar, spec)
    assert math.isclose(s.total, 6.699999999999999, abs_tol=1e-9), (
        f"legacy total={s.total} drifted from pinned 6.7"
    )


def test_compute_fitness_v1_penalty_at_target_is_high():
    """V1 penalty mode: actual_disp = target → stroke penalty ≈ 0, score is high."""
    spec = _spec(target_stroke=1.0)
    spec.fitness.formulation = "v1_precision"
    # 0.1 mm/N × 10 N = 1.0 mm = target
    ar = _good_ar(intended_compliance=0.1)
    s = score(ar, spec)
    assert math.isclose(s.stroke_term, 0.0, abs_tol=1e-9), (
        f"stroke_term={s.stroke_term} should be ~0 at target"
    )
    assert s.total > 0


def test_compute_fitness_v1_penalty_under_target_drops_score():
    spec = _spec(target_stroke=1.0)
    spec.fitness.formulation = "v1_precision"
    s_target = score(_good_ar(intended_compliance=0.1), spec)
    s_under = score(_good_ar(intended_compliance=0.05), spec)  # 0.5 × target
    assert s_under.total < s_target.total
    assert s_under.stroke_term < 0


def test_compute_fitness_v1_penalty_over_target_drops_score():
    spec = _spec(target_stroke=1.0)
    spec.fitness.formulation = "v1_precision"
    s_target = score(_good_ar(intended_compliance=0.1), spec)
    s_over = score(_good_ar(intended_compliance=0.15), spec)  # 1.5 × target
    assert s_over.total < s_target.total
    assert s_over.stroke_term < 0


# ---------------------------------------------------------------------------
# V1 min-force formulation
# ---------------------------------------------------------------------------


def test_compute_fitness_v1_min_force_higher_compliance_scores_better():
    """Higher intended_compliance must produce a higher v1_min_force total."""
    spec = _spec(target_stroke=1.0)
    spec.fitness.formulation = "v1_min_force"
    # Both candidates are above the stroke floor (10 N × C >= 1 mm, i.e. C >= 0.1).
    ar_low = _good_ar(intended_compliance=0.1)   # at the floor
    ar_high = _good_ar(intended_compliance=0.5)  # 5× more compliant
    s_low = score(ar_low, spec)
    s_high = score(ar_high, spec)
    assert s_high.total > s_low.total, (
        f"higher-compliance candidate (total={s_high.total}) should outscore "
        f"stiffer one (total={s_low.total}) under v1_min_force"
    )
