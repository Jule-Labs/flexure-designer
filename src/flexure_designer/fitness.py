"""Fitness scoring: combine analysis output + spec config into a single scalar score.

Score components
----------------
* **parasitic_ratio_term**: log10(parasitic_ratio) — rewards high ratio on a log scale.
* **stroke_term**: Gaussian peak at stroke_ratio=1; rewards exactly hitting the target.
* **stress_margin_term**: linear fraction of yield margin; negative when overstressed.
* **amplification_term**: Gaussian peak at achieved/target amplification = 1 (v1.2).
* **rotational_term**: log10 of intended_compliance / parasitic_compliance_theta (v1.1).
* **over_travel_term**: one-sided quadratic penalty when realised_stroke (intended_compliance ×
  max_actuator_force_n) exceeds target_stroke. Proxy for the absent end-stop / nonlinear
  stiffness ramp under linear FEA — penalises designs that would over-travel under rated force.

Penalties (subtracted from total)
----------------------------------
* Degenerate candidate (inf compliance or zero DOFs): +100.
* Yield violation: +10 × overstress fraction.
* Low parasitic ratio: +5 × shortfall fraction.

A ``total > 0`` means a physically feasible, good candidate.  The GA maximises total.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from flexure_designer.analysis import AnalysisResult
from flexure_designer.spec import Spec


@dataclass
class ScoreBreakdown:
    parasitic_ratio_term: float
    stroke_term: float
    stress_margin_term: float
    amplification_term: float
    rotational_term: float
    off_axis_term: float
    over_travel_term: float
    penalty: float
    total: float
    # Feasibility flag — used by the GA for *lexicographic* ranking
    # (feasible, total). Computed by ``oracle.feasibility_from_analysis``: True
    # iff the candidate moves under rated force, doesn't yield, has acceptable
    # parasitic ratio, and otherwise passes physics-feasibility. The smooth
    # ``total`` score is still optimized inside each feasibility class so the
    # GA has a continuous gradient to climb, but no infeasible candidate ever
    # outranks a feasible one. See ``oracle.py``.
    feasible: bool = False


def score(
    ar: AnalysisResult,
    spec: Spec,
    over_travel_penalty_scale: float = 1.0,
) -> ScoreBreakdown:
    """Dispatch on ``spec.fitness.formulation``; default = legacy."""
    if spec.fitness.formulation == "v1_precision":
        return _score_v1_precision(ar, spec, over_travel_penalty_scale)
    if spec.fitness.formulation == "v1_min_force":
        return _score_v1_min_force(ar, spec, over_travel_penalty_scale)
    return _score_legacy(ar, spec, over_travel_penalty_scale)


def _score_legacy(
    ar: AnalysisResult,
    spec: Spec,
    over_travel_penalty_scale: float = 1.0,
) -> ScoreBreakdown:
    w = spec.fitness.weights

    # ------------------------------------------------------------------
    # Stroke achievement: how much stroke can the actuator drive?
    # achievable_stroke = max_force × intended_compliance
    # Bipolar peaked term centered at stroke_ratio = 1.0:
    #   +w at ratio = 1.0 (perfect match)
    #    0 at ratio ≈ 0.5 or 1.5 (one σ off)
    #   -w when ratio is far off (>2× target or <0.5× target)
    # The bipolar shift is critical: with a non-negative Gaussian, the GA had
    # no gradient pushing back from over-compliant designs (a stroke_ratio of
    # 2.6 gave the same near-zero stroke_term as a perfect-match candidate).
    # σ=0.25 (tighter than the original 0.3) so the peak is sharper.
    # ------------------------------------------------------------------
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        achievable_stroke = spec.motion.max_actuator_force_n * ar.intended_compliance
        stroke_ratio = achievable_stroke / spec.motion.target_stroke
        gauss = math.exp(-((stroke_ratio - 1.0) / 0.25) ** 2)
        stroke_term = w.stroke_achievement * (2.0 * gauss - 1.0)
    else:
        stroke_term = -1.0

    # ------------------------------------------------------------------
    # Parasitic ratio: log scale; higher is always better
    # ------------------------------------------------------------------
    if ar.parasitic_ratio > 0 and math.isfinite(ar.parasitic_ratio):
        ratio_term = w.parasitic_ratio_log * math.log10(max(ar.parasitic_ratio, 1.0))
    else:
        ratio_term = -1.0

    # ------------------------------------------------------------------
    # Stress margin: positive when peak stress < yield/SF
    # ------------------------------------------------------------------
    yield_allowable = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    if math.isfinite(ar.peak_stress_mpa):
        stress_margin = (yield_allowable - ar.peak_stress_mpa) / yield_allowable
        stress_term = w.stress_margin * stress_margin
    else:
        stress_term = -1.0

    # ------------------------------------------------------------------
    # Amplification (v1.2): peaked term (only meaningful if target != 1.0)
    # If amplification_ratio == 1.0, this term is 0 (no amplification target).
    # ------------------------------------------------------------------
    target_amp = spec.motion.amplification_ratio
    if target_amp != 1.0 and math.isfinite(ar.achieved_amplification) and ar.achieved_amplification > 0:
        amp_ratio_err = ar.achieved_amplification / target_amp
        amplification_term = w.amplification * math.exp(-((amp_ratio_err - 1.0) / 0.3) ** 2)
    else:
        amplification_term = 0.0  # no amplification target; term contributes nothing

    # ------------------------------------------------------------------
    # Rotational stiffness (v1.1): log term
    # Ratio: intended_compliance (mm/N) / parasitic_compliance_theta (rad/(N·mm))
    # gives a characteristic length (mm²/rad). Higher = rotationally stiffer = better.
    # ------------------------------------------------------------------
    if ar.parasitic_compliance_theta > 0 and math.isfinite(ar.parasitic_compliance_theta):
        rotational_ratio = ar.intended_compliance / max(ar.parasitic_compliance_theta, 1e-12)
        rotational_term = w.rotational_stiffness_log * math.log10(max(rotational_ratio, 1.0))
    else:
        rotational_term = 0.0

    # ------------------------------------------------------------------
    # Off-axis coupling (v1.7): log penalty for in-plane sag
    # ratio 0.001 → +1, ratio 0.01 → 0, ratio 0.1 → -1, ratio 1.0 → -2
    # ------------------------------------------------------------------
    if math.isfinite(ar.off_axis_coupling) and ar.off_axis_coupling >= 0:
        if ar.off_axis_coupling > 1e-6:
            off_axis_term = -w.off_axis_penalty * math.log10(ar.off_axis_coupling / 0.01)
        else:
            off_axis_term = w.off_axis_penalty * 2.0  # essentially zero coupling — reward!
    else:
        off_axis_term = 0.0

    # ------------------------------------------------------------------
    # Over-travel penalty (Task #52): proxy for absent end-stops.
    # Under linear FEA there is nothing physically constraining a design from
    # stretching past target_stroke under max_actuator_force_n until material
    # yields. Penalise designs whose realised stroke at rated force exceeds
    # target_stroke — quadratically, one-sided (zero below target).
    # ------------------------------------------------------------------
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        realised_stroke = ar.intended_compliance * spec.motion.max_actuator_force_n
        over_travel_ratio = realised_stroke / spec.motion.target_stroke
        over_travel_excess = max(0.0, over_travel_ratio - 1.0)
        over_travel_term = -w.over_travel_penalty * over_travel_penalty_scale * over_travel_excess ** 2
    else:
        over_travel_term = 0.0

    # ------------------------------------------------------------------
    # Penalties
    # ------------------------------------------------------------------
    penalty = 0.0

    # Degenerate candidate (inf compliance means disconnected/empty shape)
    # Note: n_dofs is a v1 stub (always 0); only use intended_compliance as the indicator.
    if not math.isfinite(ar.intended_compliance):
        penalty += 100.0

    # Yield violation
    if math.isfinite(ar.peak_stress_mpa) and ar.peak_stress_mpa > yield_allowable:
        penalty += 10.0 * (ar.peak_stress_mpa / yield_allowable - 1.0)

    # Low parasitic ratio
    if ar.parasitic_ratio < spec.fitness.parasitic_ratio_min:
        penalty += 5.0 * (1.0 - ar.parasitic_ratio / spec.fitness.parasitic_ratio_min)

    total = (
        ratio_term
        + stroke_term
        + stress_term
        + amplification_term
        + rotational_term
        + off_axis_term
        + over_travel_term
        - penalty
    )
    # Feasibility flag (oracle's physics gate) — local import to avoid a
    # circular import: oracle imports from analysis, analysis is imported here.
    from flexure_designer.oracle import feasibility_from_analysis

    feasible = feasibility_from_analysis(ar, spec)

    return ScoreBreakdown(
        parasitic_ratio_term=ratio_term,
        stroke_term=stroke_term,
        stress_margin_term=stress_term,
        amplification_term=amplification_term,
        rotational_term=rotational_term,
        off_axis_term=off_axis_term,
        over_travel_term=over_travel_term,
        penalty=penalty,
        total=total,
        feasible=feasible,
    )


def _score_v1_precision(
    ar: AnalysisResult,
    spec: Spec,
    over_travel_penalty_scale: float = 1.0,
) -> ScoreBreakdown:
    """V1 precision formulation: stroke-band tracking + parasitic-compliance soft term.

    Reuses legacy secondary terms (stress, amp, rotational, off-axis) but replaces
    the parasitic-ratio log term with a direct parasitic_compliance penalty and
    the bipolar Gaussian stroke term with a stroke-band tracking penalty.
    """
    legacy = _score_legacy(ar, spec, over_travel_penalty_scale)

    target = spec.motion.target_stroke
    F = spec.motion.max_actuator_force_n
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        actual_disp = ar.intended_compliance * F
    else:
        actual_disp = 0.0

    tol = spec.fitness.stroke_tolerance_pct / 100.0
    low = target * (1.0 - tol)
    high = target * (1.0 + tol)

    if spec.fitness.stroke_constraint_mode == "gate":
        stroke_penalty = 0.0
    else:
        under = max(0.0, low - actual_disp)
        over = max(0.0, actual_disp - high)
        stroke_penalty = (under ** 2 + over ** 2) / (target ** 2)

    stroke_term_v1 = -stroke_penalty

    pc = ar.parasitic_compliance if math.isfinite(ar.parasitic_compliance) else 0.0
    ratio_term_v1 = -spec.fitness.parasitic_compliance_weight * pc

    # Reconstruct penalty: keep degenerate + yield, drop parasitic_ratio_min
    yield_allowable = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    penalty = 0.0
    if not math.isfinite(ar.intended_compliance):
        penalty += 100.0
    if math.isfinite(ar.peak_stress_mpa) and ar.peak_stress_mpa > yield_allowable:
        penalty += 10.0 * (ar.peak_stress_mpa / yield_allowable - 1.0)

    total = (
        ratio_term_v1
        + stroke_term_v1
        + legacy.stress_margin_term
        + legacy.amplification_term
        + legacy.rotational_term
        + legacy.off_axis_term
        - penalty
    )

    from flexure_designer.oracle import feasibility_from_analysis
    feasible = feasibility_from_analysis(ar, spec)

    return ScoreBreakdown(
        parasitic_ratio_term=ratio_term_v1,
        stroke_term=stroke_term_v1,
        stress_margin_term=legacy.stress_margin_term,
        amplification_term=legacy.amplification_term,
        rotational_term=legacy.rotational_term,
        off_axis_term=legacy.off_axis_term,
        over_travel_term=0.0,
        penalty=penalty,
        total=total,
        feasible=feasible,
    )


def _score_v1_min_force(
    ar: AnalysisResult,
    spec: Spec,
    over_travel_penalty_scale: float = 1.0,
) -> ScoreBreakdown:
    """V1 min-force formulation: maximise compliance subject to stroke floor.

    "Given a target stroke, find the flexure that requires the lowest force to
    reach it." Mathematically: maximise intended_compliance (= minimise force
    required for ``target_stroke``) subject to the stroke-floor, cross-coupling,
    and stress-cap feasibility gates (handled in ``oracle.py``).

    Reuses legacy secondary terms (stress, amp, rotational, off-axis); the
    parasitic-ratio log term and the bipolar Gaussian stroke term are replaced
    with a single compliance-reward term ``+log10(intended_compliance)``. The
    GA maximises ``total`` so higher compliance → higher score → preferred.
    parasitic_ratio_min is demoted to warning (same as v1_precision).
    """
    legacy = _score_legacy(ar, spec, over_travel_penalty_scale)

    # Compliance-reward term: log10(C). Higher compliance = higher score.
    # The GA's ranking is feasibility-first (lex), so within the feasible set
    # we want a smooth gradient pulling toward higher compliance.
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        compliance_term = math.log10(ar.intended_compliance)
    else:
        compliance_term = -10.0  # large negative for degenerate

    # Reconstruct penalty: keep degenerate + yield, drop parasitic_ratio_min.
    yield_allowable = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    penalty = 0.0
    if not math.isfinite(ar.intended_compliance):
        penalty += 100.0
    if math.isfinite(ar.peak_stress_mpa) and ar.peak_stress_mpa > yield_allowable:
        penalty += 10.0 * (ar.peak_stress_mpa / yield_allowable - 1.0)

    total = (
        compliance_term
        + legacy.stress_margin_term
        + legacy.amplification_term
        + legacy.rotational_term
        + legacy.off_axis_term
        - penalty
    )

    from flexure_designer.oracle import feasibility_from_analysis
    feasible = feasibility_from_analysis(ar, spec)

    return ScoreBreakdown(
        parasitic_ratio_term=compliance_term,
        stroke_term=0.0,
        stress_margin_term=legacy.stress_margin_term,
        amplification_term=legacy.amplification_term,
        rotational_term=legacy.rotational_term,
        off_axis_term=legacy.off_axis_term,
        over_travel_term=0.0,
        penalty=penalty,
        total=total,
        feasible=feasible,
    )
