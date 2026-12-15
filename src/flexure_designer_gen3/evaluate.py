"""Linear FEA evaluation orchestration — Stage 2 of the ladder.

Calls Gen 2 compute_loss on the compiled MultiPortProblem with a uniform
density seed (or a polished density if Stage 3 already ran).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping, Optional

import numpy as np

from flexure_designer_gen3.compiler import CompiledCandidate


# Q46 α v0.1 (2026-05-09): gate threshold for the stress objective.
# Only candidates with |finite_transform_signed_ratio| >= this value AND
# sign_ok=True are in the design regime where the stress objective is
# informative.  Below-floor candidates receive structural_risk_surrogate=100.0
# (hard penalty) so they cannot win the structural axis.
#
# Rationale for 100.0 penalty value: the worst plausible above-floor stress
# reading for a real high-stress candidate at ~60 GPa peak is 60000/1200 ≈ 50.
# A candidate must score *worse* than that to be penalized harder than any
# real failure; 100.0 achieves this and matches the spec's required value.
# The +50 floor matches the spec's `kinematic_stress_hit` gate (ratio ∈
# [+50, +200]); below this floor the candidate is not attempting the WLI
# reduction task and stress is not a meaningful discriminator.
RATIO_FLOOR_DEFAULT: float = 50.0

# Q46 α v0.2 (2026-05-09 Day 46): target-shaped bonus constants.
# TARGET_RATIO_DEFAULT: the "ideal" signed_ratio; within the gate, smaller
#   deviation from this target increases structural_risk_surrogate slightly
#   so that +100 beats +85 beats +58 when stresses are otherwise equal.
# TARGET_SHAPE_WEIGHT_DEFAULT: 0.0 → v0.1 behaviour preserved byte-for-byte
#   when neither flag is passed.  Set to a positive value (e.g. 0.10) to
#   activate target-shape scoring.
TARGET_RATIO_DEFAULT: float = 100.0
TARGET_SHAPE_WEIGHT_DEFAULT: float = 0.0


def _normalize_sign_ok(value) -> Optional[bool]:
    """Normalize a sign_ok value to Optional[bool].

    Archives and surrogates may emit sign_ok as:
      - None             → None   (unknown / not populated)
      - bool True/False  → itself (modern archives)
      - float 1.0 / 0.0 → True / False via >= 0.5 threshold (legacy archives)
      - float 0.49       → False  (below threshold; see divergence note below)

    The threshold is 0.5 (same as the `>= 0.5` test used at lines 268 and 380
    for linear/witness sign_ok).  The surrogate site (line 305) previously used
    `bool(sur_sign_ok)` which would treat 0.49 as True — a divergence from the
    linear/witness sites.  This helper unifies all sites: the decision for any
    given value is now identical across linear, surrogate, and witness paths.

    BEHAVIORAL NOTE (divergence audit):
      - Linear site (was `sign_ok_linear >= 0.5`): identical after refactor.
      - Witness site (was `sign_ok >= 0.5`): identical after refactor.
      - Surrogate site (was `bool(sur_sign_ok)`): diverges for numeric inputs
        strictly between 0.0 and 0.5 exclusive (e.g. 0.49 → was True, now
        False).  Real archives emit only 0.0, 1.0, or bool; this case does not
        arise in practice but is documented here for completeness.  The behavior
        for None is the same (None is guarded before this call at that site).
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    # Numeric: 1.0 → True, 0.0 → False; threshold 0.5 matches existing sites.
    return bool(value >= 0.5)


@dataclass(frozen=True)
class EvaluationResult:
    metrics: Mapping[str, float]
    loss: float
    components: Mapping[str, float] = field(default_factory=dict)


def _add_transform_ratios(
    metrics: dict,
    spec,
    compiled: CompiledCandidate,
) -> dict:
    """Derive input/output ratio metrics from raw displacement measurements.

    For each MotionTransform in spec.motion_transforms and
    compiled.witness_motion_transforms, compute abs(in_disp / out_disp)
    and store under a DOF-qualified key:

        transform_{input_port}_{input_dof}_to_{output_port}_{output_dof}_ratio
        transform_{input_port}_{input_dof}_to_{output_port}_{output_dof}_signed_ratio
        transform_{input_port}_{input_dof}_to_{output_port}_{output_dof}_sign_ok

    For backward compatibility with existing archive JSON files that used the
    OLD short key (without DOF), the old short keys are also written when the
    new long prefix differs from the short prefix.  Specifically, for specs
    with a single transform where input_dof == output_dof (the common WLI /
    parallel_guide case), the old short key is written as an alias so that
    archive readers and scripts that read ``transform_input_to_output_*`` still
    work without modification.  The old alias is written ONLY when there is
    exactly ONE transform with that (input_port, output_port) pair so that the
    alias is unambiguous; if two transforms share a port pair (the multi-DOF
    collision case), only the new long keys are written to avoid misleading
    downstream consumers.
    """
    out = dict(metrics)
    all_transforms = list(spec.motion_transforms) + list(compiled.witness_motion_transforms)

    # Count transforms per (input_port, output_port) pair to detect collisions.
    from collections import Counter as _Counter
    pair_counts: _Counter = _Counter(
        (mt.input_port, mt.output_port) for mt in all_transforms
    )

    for mt in all_transforms:
        in_key = (
            f"{mt.input_port}_y_mean"
            if mt.input_dof == "y"
            else f"{mt.input_port}_x_mean"
        )
        out_key = (
            f"{mt.output_port}_y_mean"
            if mt.output_dof == "y"
            else f"{mt.output_port}_x_mean"
        )
        if in_key not in out or out_key not in out:
            continue
        in_val = out[in_key]
        out_val = out[out_key]
        # New DOF-qualified long prefix (Day 91 namespace-collision fix).
        long_prefix = (
            f"transform_{mt.input_port}_{mt.input_dof}"
            f"_to_{mt.output_port}_{mt.output_dof}"
        )
        if abs(out_val) < 1e-12:
            # out_val effectively zero: magnitude ratio is inf; sign is undefined — treat as fail
            ratio = float("inf")
            signed_ratio = float("inf") if in_val >= 0 else float("-inf")
            sign_ok = 0.0
        else:
            ratio = abs(in_val / out_val)
            signed_ratio = in_val / out_val
            # expected_sign: +1 for "same", -1 for "opposite"
            expected_sign = 1.0 if mt.sign == "same" else -1.0
            sign_ok = 1.0 if signed_ratio * expected_sign > 0.0 else 0.0
        out[f"{long_prefix}_ratio"] = ratio
        out[f"{long_prefix}_signed_ratio"] = signed_ratio
        out[f"{long_prefix}_sign_ok"] = sign_ok

        # Backward-compat alias: emit old short key only when there is exactly
        # one transform for this (input_port, output_port) pair so the alias
        # is unambiguous.  Multi-DOF specs with colliding pairs get long keys
        # only — the alias would silently overwrite and is intentionally skipped.
        short_prefix = f"transform_{mt.input_port}_to_{mt.output_port}"
        if pair_counts[(mt.input_port, mt.output_port)] == 1:
            out[f"{short_prefix}_ratio"] = ratio
            out[f"{short_prefix}_signed_ratio"] = signed_ratio
            out[f"{short_prefix}_sign_ok"] = sign_ok

    return out


def evaluate_linear_fea(
    compiled: CompiledCandidate,
    density_fill: float = 0.4,
) -> EvaluationResult:
    from flexure_designer_next.density import build_active_mask
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    spec = compiled.spec
    grid = Grid2D(
        domain_width_mm=spec.domain_width_mm,
        domain_height_mm=spec.domain_height_mm,
        cell_size_mm=1.0,
    )
    mask = build_active_mask(compiled.multi_port_problem, grid)
    rho = np.where(mask, density_fill, 0.0)
    result = compute_loss(
        rho,
        compiled.multi_port_problem,
        grid,
        compute_sensitivity=False,
    )
    enriched_metrics = _add_transform_ratios(dict(result.metrics), spec, compiled)
    return EvaluationResult(
        metrics=enriched_metrics,
        loss=float(result.loss),
        components=dict(result.components or {}),
    )


def score_composite_objectives(
    spec,
    compiled: CompiledCandidate,
    linear_eval: EvaluationResult,
    nonlinear=None,
) -> dict[str, float]:
    """Collapse raw metrics into 3 NSGA-II-tractable composite objectives.

    All composites are 'minimize'. Higher score = worse design.
    """
    m = linear_eval.metrics

    # Kinematic quality (lower better)
    # Q-MD-1 (A): sum stroke violations across all motion_targets.
    # For length-1 tuples (every existing spec) the result is byte-identical
    # to the old `motion_targets[0]` read.  For empty tuples the sum is 0.0.
    stroke_violation = 0.0
    for target in spec.motion_targets:
        # Each MotionTarget can be x- or y-directed.  The measurement key is
        # `output_{dof}_mean`; fall back to 0.0 if absent (e.g. the dof wasn't
        # compiled for this candidate).
        dof_meas_key = f"output_{target.dof}_mean"
        achieved = abs(m.get(dof_meas_key, 0.0))
        band = target.target_mm * target.band_pct / 100.0
        stroke_violation += max(0.0, abs(achieved - target.target_mm) - band) / target.target_mm

    cc = abs(m.get("output_x_mean", 0.0)) / max(abs(m.get("output_y_mean", 1e-9)), 1e-9)
    # Q-MD-2 (A): sum cross-coupling violations across all parasitic_limits.
    # For empty tuples the sum is 0.0 (same as the old `if spec.parasitic_limits:` guard).
    cc_violation = 0.0
    for parasitic in spec.parasitic_limits:
        cc_violation += max(0.0, cc - parasitic.max_ratio)
    if not spec.parasitic_limits:
        # Legacy behaviour: when no parasitic limits are declared, apply a
        # default 1% cap so the old single-spec behaviour is preserved for
        # specs that relied on the implicit default.
        cc_violation = max(0.0, cc - 0.01)

    # Q-MD-2 (A): sum tilt violations across all rigid_body_limits.
    tilt = abs(m.get("output_tilt_to_stroke_ratio_rms", 0.0))
    tilt_violation = 0.0
    for rigid in spec.rigid_body_limits:
        tilt_violation += max(0.0, tilt - rigid.max_tilt_to_stroke_rms)
    if not spec.rigid_body_limits:
        # Legacy behaviour: when no rigid-body limits are declared, apply a
        # default 0.5 cap so the old single-spec behaviour is preserved.
        tilt_violation = max(0.0, tilt - 0.5)

    arc_error = 0.0 if nonlinear is None else float(nonlinear.get("arc_error_mm", 0.0))

    # Transform violation: penalise top-level motion transforms whose
    # achieved ratio deviates from the spec target beyond tolerance_pct.
    # Also penalise sign violations (binary, full weight).
    #
    # When a nonlinear override dict contains per-port surrogate keys
    # (finite_transform_{in}_to_{out}_ratio / _sign_ok), those values replace
    # the linear-FEA values for the ACTIVE violation used in transform_violation.
    # Linear-FEA values are always computed and stored for delta-visibility.
    # WITNESS transforms always use linear-FEA (out of scope for v0 surrogate).
    transform_violation = 0.0
    raw_transform_violations: dict[str, float] = {}
    raw_transform_violations_surrogate: dict[str, float | None] = {}
    raw_transform_violations_linear: dict[str, float] = {}
    raw_magnitude_violations_linear: dict[str, float] = {}
    raw_sign_violations_linear: dict[str, float] = {}
    raw_total_violations_linear: dict[str, float] = {}
    raw_magnitude_violations_surrogate: dict[str, float | None] = {}
    raw_sign_violations_surrogate: dict[str, float | None] = {}
    raw_total_violations_surrogate: dict[str, float | None] = {}

    for mt in spec.motion_transforms:
        target_ratio = mt.ratio_input_to_output
        # Day 91: use DOF-qualified long prefix for the active scoring path.
        # The short prefix (without DOF) is used only for the backward-compat
        # fallback when reading metrics from historical archives.
        long_prefix = (
            f"transform_{mt.input_port}_{mt.input_dof}"
            f"_to_{mt.output_port}_{mt.output_dof}"
        )
        short_prefix = f"transform_{mt.input_port}_to_{mt.output_port}"
        # Prefer long key; fall back to short key so existing archives still score.
        achieved_key = (
            f"{long_prefix}_ratio"
            if f"{long_prefix}_ratio" in m
            else f"{short_prefix}_ratio"
        )
        sign_ok_linear_key = (
            f"{long_prefix}_sign_ok"
            if f"{long_prefix}_sign_ok" in m
            else f"{short_prefix}_sign_ok"
        )
        # Use the long prefix for output diagnostic keys so new archives have
        # unambiguous per-DOF violation fields.  Short-prefix output keys are NOT
        # emitted — they would collide for multi-DOF specs.
        out_prefix = long_prefix
        tol = mt.tolerance_pct / 100.0

        # ----- Linear-FEA-derived (always computed for diagnostics) -----
        achieved_linear = m.get(achieved_key, math.inf)
        if math.isinf(achieved_linear):
            violation_linear = 1.0  # finite non-zero penalty when ratio is undefined
        else:
            violation_linear = max(0.0, abs(achieved_linear - target_ratio) / target_ratio - tol)
        sign_ok_linear = _normalize_sign_ok(m.get(sign_ok_linear_key, 0.0))
        sign_violation_linear = 0.0 if sign_ok_linear else 1.0
        raw_transform_violations_linear[f"{out_prefix}_violation_linear"] = (
            violation_linear + sign_violation_linear
        )
        # Split linear diagnostic fields
        raw_magnitude_violations_linear[f"{out_prefix}_magnitude_violation_linear"] = violation_linear
        raw_sign_violations_linear[f"{out_prefix}_sign_violation_linear"] = sign_violation_linear
        raw_total_violations_linear[f"{out_prefix}_total_violation_linear"] = (
            violation_linear + sign_violation_linear
        )

        # ----- Surrogate-derived (when nonlinear override keys are present) -----
        # Per spec section 2: override is per-(input_port, output_port). Track A v0
        # only overrides TOP-LEVEL motion_transforms; witnesses stay linear.
        # If both override keys are absent → linear fallback (byte-identical to old path).
        # If override keys are present but either is None → fail-closed (2.0 total).
        surrogate_ratio_key = f"finite_transform_{mt.input_port}_to_{mt.output_port}_ratio"
        surrogate_sign_ok_key = f"finite_transform_{mt.input_port}_to_{mt.output_port}_sign_ok"
        override_present = (
            nonlinear is not None
            and (surrogate_ratio_key in nonlinear or surrogate_sign_ok_key in nonlinear)
        )

        if override_present:
            sur_ratio = nonlinear.get(surrogate_ratio_key)
            sur_sign_ok = nonlinear.get(surrogate_sign_ok_key)
            if sur_ratio is None or sur_sign_ok is None:
                # Fail-closed per spec section 3
                violation_active = 1.0
                sign_violation_active = 1.0
                raw_transform_violations_surrogate[f"{out_prefix}_violation_surrogate"] = 2.0
                # Split surrogate diagnostic fields (fail-closed)
                raw_magnitude_violations_surrogate[f"{out_prefix}_magnitude_violation_surrogate"] = 1.0
                raw_sign_violations_surrogate[f"{out_prefix}_sign_violation_surrogate"] = 1.0
                raw_total_violations_surrogate[f"{out_prefix}_total_violation_surrogate"] = 2.0
            else:
                violation_active = max(0.0, abs(float(sur_ratio) - target_ratio) / target_ratio - tol)
                sign_violation_active = 0.0 if _normalize_sign_ok(sur_sign_ok) else 1.0
                raw_transform_violations_surrogate[f"{out_prefix}_violation_surrogate"] = (
                    violation_active + sign_violation_active
                )
                # Split surrogate diagnostic fields
                raw_magnitude_violations_surrogate[f"{out_prefix}_magnitude_violation_surrogate"] = violation_active
                raw_sign_violations_surrogate[f"{out_prefix}_sign_violation_surrogate"] = sign_violation_active
                raw_total_violations_surrogate[f"{out_prefix}_total_violation_surrogate"] = (
                    violation_active + sign_violation_active
                )
        else:
            # Linear fallback: behaviour byte-identical to today
            violation_active = violation_linear
            sign_violation_active = sign_violation_linear
            raw_transform_violations_surrogate[f"{out_prefix}_violation_surrogate"] = None
            # Split surrogate diagnostic fields (all None when no override)
            raw_magnitude_violations_surrogate[f"{out_prefix}_magnitude_violation_surrogate"] = None
            raw_sign_violations_surrogate[f"{out_prefix}_sign_violation_surrogate"] = None
            raw_total_violations_surrogate[f"{out_prefix}_total_violation_surrogate"] = None

        raw_transform_violations[f"{out_prefix}_violation"] = violation_active
        raw_transform_violations[f"{out_prefix}_sign_violation"] = sign_violation_active
        transform_violation += violation_active + sign_violation_active

    # Witness transform violations: penalise per-stage transforms with lower weight.
    # Normalized by witness count so multi-stage families don't accumulate more
    # penalty than single-stage ones purely from having more witness terms.
    #
    # Per Q37b operational decision (Day 35 reviewer Finding 1, user-authorized
    # 2026-05-08): linear-FEA WITNESS sign violations are DEMOTED to a diagnostic
    # metric and NO LONGER contribute to kinematic_quality. Empirical evidence
    # (docs/experiments/2026-05-08-gen3-v1-day35-precheck-confirmation-and-canonical-h6.md):
    #   * 407/407 (100%) sign mismatch on every "opposite"-declared witness for
    #     lever-bearing families under linear FEA.
    #   * sign_ok=True on 100% of those same witnesses under finite-stroke verify
    #     for the 4 Day-35 verified picks.
    # Physical explanation: at small (linear) load, a lever element with no
    # perpendicular initial offset behaves like an axial bar — motion follows
    # force direction. Lever kinematics emerge only at finite stroke with
    # co-rotational geometric stiffness. Linear FEA solves a different physics
    # regime than the family contract's finite-stroke kinematics, so its witness
    # sign signal cannot ride into NSGA-II's kinematic_quality ranking.
    # Finite-stroke sign checks (nonlinear_finite_stroke / nonlinear_verify) remain
    # authoritative; magnitude (ratio) witness violations remain penalising;
    # TOP-LEVEL transform sign violations (above) remain penalising — WLI top-level
    # sign is a real spec requirement, not a proxy.
    witness_violations: list[float] = []
    witness_sign_violations: list[float] = []  # diagnostic-only, see comment above
    for mt in compiled.witness_motion_transforms:
        target_ratio = mt.ratio_input_to_output
        # Day 91: prefer DOF-qualified long key; fall back to short key for
        # backward compat with archives written before Day 91.
        long_prefix_w = (
            f"transform_{mt.input_port}_{mt.input_dof}"
            f"_to_{mt.output_port}_{mt.output_dof}"
        )
        short_prefix_w = f"transform_{mt.input_port}_to_{mt.output_port}"
        achieved_key_w = (
            f"{long_prefix_w}_ratio"
            if f"{long_prefix_w}_ratio" in m
            else f"{short_prefix_w}_ratio"
        )
        sign_ok_key_w = (
            f"{long_prefix_w}_sign_ok"
            if f"{long_prefix_w}_sign_ok" in m
            else f"{short_prefix_w}_sign_ok"
        )
        achieved = m.get(achieved_key_w, math.inf)
        tol = mt.tolerance_pct / 100.0
        if math.isinf(achieved):
            violation = 1.0
        else:
            violation = max(0.0, abs(achieved - target_ratio) / target_ratio - tol)
        witness_violations.append(violation)
        sign_ok = _normalize_sign_ok(m.get(sign_ok_key_w, 0.0))
        witness_sign_violations.append(0.0 if sign_ok else 1.0)
    n_witnesses = max(1, len(witness_violations))
    # Magnitude-only contribution to kq (sign violations excluded per Q37b).
    witness_transform_violation = (
        sum(witness_violations) / n_witnesses * 0.5
    )
    # Diagnostic: total count of witness sign violations observed under linear FEA.
    # Recorded for archive auditability so the demotion is observable; NOT included
    # in the kinematic_quality scalar that NSGA-II minimizes.
    witness_sign_violation_diagnostic = float(sum(witness_sign_violations))

    kinematic_quality = (
        stroke_violation
        + cc_violation
        + tilt_violation
        + transform_violation
        + witness_transform_violation
        + arc_error / max(abs(m.get("output_y_mean", 1e-9)), 1e-9)
    )

    # Structural / fabrication risk (lower better)
    #
    # Track B v0 override path: if ``nonlinear`` contains
    # ``finite_stroke_stress_risk`` (a float | None emitted by
    # ``StressScorerResult.to_score_dict``), use it for ``structural_risk``
    # instead of the linear-FEA fallback.
    #
    # - float value: structural_risk = finite_stroke_stress_risk
    #   (= p99_bending_stress_proxy_mpa / target_yield_mpa, already divided by
    #   the caller's chosen yield threshold).
    # - None value: fail-closed to 50.0 (per spec §6.2 reviewer F5: a stress
    #   risk of p99/1200 MPa is unbounded; Track A candidates report ratios
    #   near 8–14, so a fail-closed of 2.0 would let non-converged candidates
    #   outrank genuine high-stress ones; 50.0 → ~60 GPa peak, well above any
    #   plausible H3/H4 successful evaluation).
    # - Key absent (nonlinear is None, or key not present): linear-FEA
    #   fallback — behaviour byte-identical to pre-Track-B-v0.
    #
    # Both linear and surrogate values are always persisted in the returned
    # dict (structural_risk_linear, structural_risk_surrogate) for delta
    # visibility; structural_risk is the "active" value NSGA-II uses.
    stress = m.get("v1_shim_max_stress_mpa", 0.0)
    structural_risk_linear_base = stress / 138.0  # 138 MPa allowable
    stress_risk_override_key = "finite_stroke_stress_risk"
    stress_risk_override_present = (
        nonlinear is not None and stress_risk_override_key in nonlinear
    )
    # Q46 α v0.1 / v0.2: gate the stress objective on kinematic regime.
    # structural_risk_surrogate_gate_passed records the gate decision:
    #   None  → override path not active (default-OFF; gate does not apply)
    #   True  → override active AND gate passed (sign_ok=True, |ratio| >= floor)
    #   False → override active BUT gate failed (low-motion / wrong-sign candidate)
    structural_risk_surrogate_gate_passed: Optional[bool] = None
    structural_risk_gate_active: bool = False  # True iff override path evaluated the gate
    stress_gate_ratio_floor_used: Optional[float] = None
    stress_gate_penalty_used: Optional[float] = None
    # Q46 α v0.2 target-shape provenance (None when override path not active)
    structural_risk_surrogate_pre_target_shape: Optional[float] = None
    structural_risk_surrogate_target_ratio_used: Optional[float] = None
    structural_risk_surrogate_target_shape_weight_used: Optional[float] = None
    if stress_risk_override_present:
        structural_risk_gate_active = True
        risk = nonlinear.get(stress_risk_override_key)  # type: ignore[union-attr]
        signed_ratio = nonlinear.get("finite_stroke_signed_ratio_for_stress_gate")
        sign_ok = nonlinear.get("finite_stroke_sign_ok_for_stress_gate")
        # Q46 α v0.1: consume optional gate parameters from nonlinear dict;
        # fallback to module-level defaults when absent (back-compat).
        ratio_floor = nonlinear.get("stress_gate_ratio_floor", RATIO_FLOOR_DEFAULT)  # type: ignore[union-attr]
        gate_penalty = nonlinear.get("stress_gate_penalty", 100.0)  # type: ignore[union-attr]
        # Q46 α v0.2: target-shape bonus parameters.  Default 0.0 weight →
        # byte-identical to v0.1 when neither flag is passed.
        target_ratio = nonlinear.get("stress_gate_target_ratio", TARGET_RATIO_DEFAULT)  # type: ignore[union-attr]
        if target_ratio <= 0:
            raise ValueError(f"stress_gate_target_ratio must be > 0, got {target_ratio}")
        target_shape_weight = nonlinear.get("stress_gate_target_shape_weight", TARGET_SHAPE_WEIGHT_DEFAULT)  # type: ignore[union-attr]
        stress_gate_ratio_floor_used = float(ratio_floor)
        stress_gate_penalty_used = float(gate_penalty)
        structural_risk_surrogate_target_ratio_used = float(target_ratio)
        structural_risk_surrogate_target_shape_weight_used = float(target_shape_weight)
        # Gate: candidate must be sign-correct AND have |ratio| >= ratio_floor.
        gate_passed = (
            sign_ok is True
            and signed_ratio is not None
            and abs(signed_ratio) >= ratio_floor
        )
        structural_risk_surrogate_gate_passed = gate_passed
        if gate_passed:
            # Above-floor candidate: use real stress reading (or fail-closed 50.0 on None).
            # Q46 α v0.2: when target_shape_weight > 0 and risk is not None, add a
            # target-shape penalty so closeness to target_ratio is preferred (lower is
            # better for structural_risk_surrogate).  The v0.1 base value is always
            # persisted as structural_risk_surrogate_pre_target_shape for auditability.
            base_stress_ratio: Optional[float] = (
                float(risk) if risk is not None else None
            )
            structural_risk_surrogate_pre_target_shape = base_stress_ratio
            if base_stress_ratio is not None and target_shape_weight != 0.0 and signed_ratio is not None:
                shape_penalty = float(target_shape_weight) * abs(float(signed_ratio) - float(target_ratio)) / float(target_ratio)
                structural_risk_surrogate_val: Optional[float] = base_stress_ratio + shape_penalty
            else:
                structural_risk_surrogate_val = base_stress_ratio
            structural_risk_active = (
                float(structural_risk_surrogate_val) if structural_risk_surrogate_val is not None else 50.0
            )
        else:
            # Below-floor / wrong-sign candidate: hard penalty.
            # gate_penalty >> 50.0 (worst plausible above-floor fail-closed), ensuring
            # no below-gate candidate can outrank any above-gate failure.
            # Gate fired even if risk is a valid float: stress is not informative
            # below the ratio floor, so we do NOT reward low-stress low-motion
            # candidates.
            structural_risk_surrogate_val = gate_penalty
            structural_risk_active = gate_penalty
    else:
        structural_risk_active = structural_risk_linear_base
        structural_risk_surrogate_val = None
    floor = spec.fabrication.min_feature_mm
    feature_margin_violation = 0.0
    for edge in compiled.candidate.flexures:
        for k, v in edge.params.items():
            if "thickness" in k and v < 1.5 * floor:
                feature_margin_violation += (1.5 * floor - v) / floor
    structural_risk = structural_risk_active + feature_margin_violation

    # Persist linear and surrogate diagnostic values for delta visibility.
    # structural_risk_linear: always the linear-FEA path + feature_margin_violation.
    # structural_risk_surrogate: surrogate-override + feature_margin_violation (or None
    # when the override path was not used).
    structural_risk_linear_full = structural_risk_linear_base + feature_margin_violation
    if stress_risk_override_present:
        if structural_risk_surrogate_val is None:
            # Fail-closed (gate passed, but p99 was None from scorer): 50.0 + fmv
            structural_risk_surrogate_full: Optional[float] = 50.0 + feature_margin_violation
        else:
            structural_risk_surrogate_full = structural_risk_surrogate_val + feature_margin_violation
    else:
        structural_risk_surrogate_full = None

    # Cost / compactness (lower better)
    vol = m.get("active_physical_volume_fraction", m.get("volume_fraction", 0.0))
    cost = vol  # smaller volume preferred for compactness
    if spec.load_cases and spec.load_cases[0].forces:
        cost += sum(abs(f[2]) for f in spec.load_cases[0].forces) / 100.0

    result = {
        "kinematic_quality": float(kinematic_quality),
        "structural_risk": float(structural_risk),
        "cost_compactness": float(cost),
        # Diagnostic-only — see comment block above the witness loop. Not consumed
        # by NSGA-II ranking; surfaced for archive auditability of the Q37b demotion.
        "kinematic_quality_witness_sign_diagnostic": float(
            witness_sign_violation_diagnostic
        ),
        # Track B v0 delta-visibility: always-populated linear fallback and
        # always-nullable surrogate override. When Track B v0 is not in use
        # (default-off), structural_risk_surrogate is None and
        # structural_risk_linear == structural_risk exactly.
        "structural_risk_linear": float(structural_risk_linear_full),
        "structural_risk_surrogate": (
            float(structural_risk_surrogate_full)
            if structural_risk_surrogate_full is not None
            else None
        ),
        # Q46 α v0.1 gate diagnostic: None when override not active (default-OFF),
        # True when override active and gate passed, False when gate failed.
        "structural_risk_surrogate_gate_passed": structural_risk_surrogate_gate_passed,
        # Gate-activity flag: True when the Track B override path was active and
        # gate logic was evaluated; False when the key was absent (default-OFF,
        # linear-FEA fallback). Additive field — downstream consumers can
        # distinguish "gate passed" from "gate never ran" without knowing
        # whether the nonlinear override dict was provided.
        "structural_risk_gate_active": structural_risk_gate_active,
        # Q46 α v0.1 gate parameters (recorded ONLY when override active):
        "structural_risk_surrogate_gate_floor_used": stress_gate_ratio_floor_used,
        "structural_risk_surrogate_gate_penalty_used": stress_gate_penalty_used,
        # Q46 α v0.2 target-shape provenance (None when override path not active).
        # pre_target_shape: the base p99/target value before shape bonus; equals
        #   structural_risk_surrogate (minus fmv) when target_shape_weight=0.0.
        # target_ratio_used / target_shape_weight_used: echo of the inputs so a
        #   downstream reader can recover the v0.1 reading from a v0.2 archive.
        "structural_risk_surrogate_pre_target_shape": (
            float(structural_risk_surrogate_pre_target_shape)
            if structural_risk_surrogate_pre_target_shape is not None
            else None
        ),
        "structural_risk_surrogate_target_ratio_used": structural_risk_surrogate_target_ratio_used,
        "structural_risk_surrogate_target_shape_weight_used": structural_risk_surrogate_target_shape_weight_used,
    }
    result.update({k: float(v) for k, v in raw_transform_violations.items()})
    result.update({k: float(v) for k, v in raw_transform_violations_linear.items()})
    result.update(
        {k: (float(v) if v is not None else None)
         for k, v in raw_transform_violations_surrogate.items()}
    )
    # Split diagnostic fields for linear (always populated)
    result.update({k: float(v) for k, v in raw_magnitude_violations_linear.items()})
    result.update({k: float(v) for k, v in raw_sign_violations_linear.items()})
    result.update({k: float(v) for k, v in raw_total_violations_linear.items()})
    # Split diagnostic fields for surrogate (may be None)
    result.update(
        {k: (float(v) if v is not None else None)
         for k, v in raw_magnitude_violations_surrogate.items()}
    )
    result.update(
        {k: (float(v) if v is not None else None)
         for k, v in raw_sign_violations_surrogate.items()}
    )
    result.update(
        {k: (float(v) if v is not None else None)
         for k, v in raw_total_violations_surrogate.items()}
    )
    return result
