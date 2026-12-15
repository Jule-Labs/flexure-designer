# src/flexure_designer_gen3/finite_stroke_stress_scorer.py
"""Track B v0 — finite-stroke stress scorer for the NSGA-II inner loop.

Provides a per-candidate finite-stroke stress evaluation that overrides the
linear-FEA ``structural_risk`` in ``score_composite_objectives``, behind an
opt-in flag (``--finite-stroke-stress-in-loop``) in
``scripts/run_gen3_wli_v0.py``. See:

  docs/superpowers/specs/2026-05-09-gen3-track-b-v0-design.md  §6.1–6.6

for the contract.

Design
------
This scorer is deliberately parallel to ``finite_stroke_surrogate.py`` (Track A)
and shares no state with it. When BOTH ``use_finite_stroke_in_loop`` (Track A)
AND ``use_finite_stroke_stress_in_loop`` (Track B) are enabled, the H3/H4 solve
runs TWICE — once per scorer. This is a known wall-time inefficiency deferred to
a future shared-payload optimisation (spec §6.4 reviewer F4). Do NOT implement
the shared-payload optimisation here; gate it on a separate task.

Stress convention
-----------------
All stress values use the in-plane bending stress proxy (per Q42 2026-05-09):
  c = sqrt(3 * I_z / A) = t/2  (in-plane blade half-thickness)

The ``sample_element_stresses`` primitive in ``nonlinear_stress_sampling`` already
uses this convention, so we compose the primitives rather than recompute.

Implementation strategy
-----------------------
``verify_finite_stroke`` returns a ``FiniteStrokeResult`` but does NOT expose the
underlying ``CorotationalResult``. ``sample_element_stresses`` requires the
``CorotationalResult``. Therefore this scorer replicates the key inner loop of
``verify_finite_stroke`` (linear estimate → scaled CR continuation) to obtain the
``CorotationalResult``, then passes it to ``sample_element_stresses`` at the final
step and pipes the output through ``aggregate_stress_distribution``.

Failure modes
-------------
Any exception at compile / H4 divergence / sampler raises is caught at the top
level. Failure returns ``reached=False, p99=None, ..., failure_reason=<reason>,
wall_time_s=<elapsed>``. Mirrors Track A's surrogate failure-mode pattern.

Q42 (2026-05-09) — MUST use ``bending_stress_proxy_in_plane_mpa``, NOT the
legacy ``stress_proxy_mpa``. This module has no reference to the legacy field.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import solve_corotational
from flexure_designer_gen3.nonlinear_finite_stroke import expected_sign_for
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.nonlinear_stress_distribution import aggregate_stress_distribution
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

if TYPE_CHECKING:
    from flexure_designer_gen3.compiler import CompiledCandidate
    from flexure_designer_gen3.spec import FlexureProblemSpec


__all__ = [
    "StressScorerResult",
    "run_finite_stroke_stress_scorer",
]

# Noise floor must match nonlinear_finite_stroke._INPUT_STROKE_NOISE_FLOOR_MM.
# Used here for the linear-scale fallback (Pass 1) and the output-displacement
# guard in Stage 3b.  Both sites must preserve the same value — 1e-12 — so
# that the scorer's signed-ratio computation is consistent with the verifier.
_INPUT_STROKE_NOISE_FLOOR_MM = 1e-12

# Default thresholds for vol_frac_above (same as Phase 0.3 default)
_DEFAULT_VOL_FRAC_THRESHOLDS_MPa: tuple[float, ...] = (
    100, 200, 270, 500, 1000, 2000, 5000, 10000, 20000,
)


def _build_thresholds(target_yield_mpa: float) -> tuple[float, ...]:
    """Return the vol_frac_thresholds_mpa tuple, ensuring target_yield_mpa is included.

    The aggregator keys vol_frac_above by str(int(threshold)) for integer-valued
    thresholds, so the lookup in to_score_dict must use the same string key.
    If target_yield_mpa is not in the default tuple, append it so the aggregator
    will include it and the lookup works.
    """
    base = set(_DEFAULT_VOL_FRAC_THRESHOLDS_MPa)
    base.add(float(target_yield_mpa))
    return tuple(sorted(base))


def _vol_frac_key(threshold_mpa: float) -> str:
    """Return the dict key for a given threshold as emitted by aggregate_stress_distribution."""
    if threshold_mpa == int(threshold_mpa):
        return str(int(threshold_mpa))
    return str(threshold_mpa)


def _resolve_input_output_dofs(model, spec):
    dof_map = {"x": 0, "y": 1, "theta": 2}
    mt = spec.motion_transforms[0]
    return (
        (model.input_port, dof_map.get(mt.input_dof, 1)),
        (model.output_port, dof_map.get(mt.output_dof, 1)),
    )


def _resolve_loads_and_fixed(model, input_dof):
    in_node, in_idx = input_dof
    load_vec = [0.0, 0.0, 0.0]
    load_vec[in_idx] = 1.0
    base_loads = {in_node: tuple(load_vec)}
    fixed: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    return base_loads, fixed


@dataclass(frozen=True)
class StressScorerResult:
    """Outcome of a single Track B v0 finite-stroke stress scorer evaluation.

    Field semantics mirror ``SurrogateResult`` from Track A:

    - ``reached`` — compile succeeded; model was built.
    - ``converged`` — H4 solver converged to the target stroke.
    - ``p99_bending_stress_proxy_mpa`` — volume-weighted 99th-percentile
      bending stress (in-plane, per Phase 0.2) at the FINAL trajectory step.
      None on any failure path.
    - ``p95_bending_stress_proxy_mpa`` — volume-weighted 95th-percentile. None
      on failure.
    - ``max_bending_stress_proxy_mpa`` — maximum over all elements at final
      step. None on failure.
    - ``vol_frac_above_target`` — volume fraction with bending stress >
      target_yield_mpa (strict ">"). None on failure.
    - ``finite_transform_signed_ratio`` — signed input/output displacement
      ratio at final CR step (input_disp / output_disp). None on any failure
      path or when output displacement is below the noise floor. Used by
      Q46 α v0.1 to gate whether the stress objective is active.
    - ``finite_transform_sign_ok`` — True iff the sign of
      ``finite_transform_signed_ratio`` matches the spec's expected sign
      convention for the top-level motion transform. None when no expected
      sign is known (no matching motion transform record on the nonlinear
      model) or on any failure path.
    - ``failure_reason`` — short diagnostic string. None on full success.
    - ``wall_time_s`` — elapsed wall time, always set.
    """

    reached: bool
    converged: bool
    p99_bending_stress_proxy_mpa: Optional[float]
    p95_bending_stress_proxy_mpa: Optional[float]
    max_bending_stress_proxy_mpa: Optional[float]
    vol_frac_above_target: Optional[float]
    finite_transform_signed_ratio: Optional[float] = None
    finite_transform_sign_ok: Optional[bool] = None
    failure_reason: Optional[str] = None
    wall_time_s: float = 0.0

    def to_score_dict(self, target_yield_mpa: float) -> dict:
        """Adapter into score_composite_objectives's nonlinear arg shape.

        Emits ``finite_stroke_stress_risk`` consumed by the structural_risk
        override path, plus gating fields consumed by Q46 α v0.1:

        - ``finite_stroke_stress_risk`` — p99 / target_yield_mpa; None on
          failure.
        - ``finite_stroke_signed_ratio_for_stress_gate`` — signed ratio passed
          to the gate in ``score_composite_objectives``; None on failure.
        - ``finite_stroke_sign_ok_for_stress_gate`` — sign_ok flag passed to
          the gate; None on failure.

        On any failure path all three values are None — the
        caller in ``score_composite_objectives`` will fail-close to 50.0 per
        spec §6.2 reviewer F5 (or 100.0 per Q46 α v0.1 if gate logic fires).
        """
        if self.p99_bending_stress_proxy_mpa is None:
            return {
                "finite_stroke_stress_risk": None,
                "finite_stroke_signed_ratio_for_stress_gate": None,
                "finite_stroke_sign_ok_for_stress_gate": None,
            }
        if math.isnan(self.p99_bending_stress_proxy_mpa) or math.isinf(self.p99_bending_stress_proxy_mpa):
            return {
                "finite_stroke_stress_risk": None,
                "finite_stroke_signed_ratio_for_stress_gate": None,
                "finite_stroke_sign_ok_for_stress_gate": None,
            }
        risk = self.p99_bending_stress_proxy_mpa / target_yield_mpa
        return {
            "finite_stroke_stress_risk": risk,
            "finite_stroke_signed_ratio_for_stress_gate": self.finite_transform_signed_ratio,
            "finite_stroke_sign_ok_for_stress_gate": self.finite_transform_sign_ok,
        }


def run_finite_stroke_stress_scorer(
    spec: "FlexureProblemSpec",
    compiled: "CompiledCandidate",
    *,
    n_steps: int = 20,
    target_yield_mpa: float = 1200.0,
) -> StressScorerResult:
    """Run the Track B v0 finite-stroke stress scorer for one candidate.

    Solves H3/H4 (linear-estimate → CR continuation), then at the FINAL step
    calls ``sample_element_stresses`` (Phase 0.2) →
    ``aggregate_stress_distribution`` (Phase 0.3) to compute p99/p95/max and
    ``vol_frac_above[target_yield_mpa]``.

    All exceptions are caught at the top level. On any failure the returned
    ``StressScorerResult`` has ``reached=False`` (or ``converged=False``),
    all numeric fields None, ``failure_reason`` populated, and ``wall_time_s``
    always set.

    Parameters
    ----------
    spec
        Problem specification (used to resolve input/output DOFs and stroke
        target).
    compiled
        Already-compiled architecture candidate.
    n_steps
        Number of CR continuation steps. Must be >= 5 (nonlinear_finite_stroke
        contract). Default 20 to match Track A's surrogate default.
    target_yield_mpa
        Yield threshold (MPa) for the vol_frac_above lookup and the
        ``to_score_dict`` ratio denominator. Default 1200.0 (spring steel /
        17-7 PH per Track B v0 spec §2).

    Returns
    -------
    StressScorerResult
    """
    t0 = time.monotonic()

    # ---- Stage 1: compile -------------------------------------------------
    try:
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    except Exception as exc:  # noqa: BLE001 — top-level guard per spec §6.1
        return StressScorerResult(
            reached=False,
            converged=False,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            failure_reason=f"nonlinear compile failed: {exc}",
            wall_time_s=time.monotonic() - t0,
        )

    # ---- Stage 2: resolve DOFs, loads, fixtures ---------------------------
    try:
        in_dof, out_dof = _resolve_input_output_dofs(model, spec)
        base_loads, fixed_list = _resolve_loads_and_fixed(model, in_dof)
        target_output_stroke_mm = (
            float(spec.motion_targets[0].target_mm)
            if spec.motion_targets
            else 0.01
        )

        # Append pivot grounding (mirrors verify_finite_stroke)
        combined = fixed_list + list(get_pivot_grounded_dofs(model))
        full_fixed: list[tuple[str, int]] = list(dict.fromkeys(combined))
        moment_springs = get_pivot_moment_springs(model)
        out_node, out_idx = out_dof

    except Exception as exc:  # noqa: BLE001
        return StressScorerResult(
            reached=True,
            converged=False,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            failure_reason=f"DOF/load resolution failed: {exc}",
            wall_time_s=time.monotonic() - t0,
        )

    # ---- Stage 3: H3/H4 — linear estimate + CR continuation ---------------
    try:
        # Pass 1: linear estimate of scale_target (mirrors verify_finite_stroke)
        h2 = solve_linear_frame(
            model,
            loads=dict(base_loads),
            fixed_dofs=full_fixed,
            moment_springs=moment_springs,
        )
        out_dof_idx_global = h2.dof_map[out_node][out_idx]
        u_lin_out = float(h2.displacements_mm[out_dof_idx_global])
        if abs(u_lin_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
            scale_target = 1.0
        else:
            scale_target = float(target_output_stroke_mm) / abs(u_lin_out)

        # Pass 2: CR continuation
        scaled_loads = {
            node: tuple(scale_target * c for c in components)
            for node, components in base_loads.items()
        }
        cr = solve_corotational(
            model,
            loads=scaled_loads,
            fixed_dofs=full_fixed,
            moment_springs=moment_springs,
            n_steps=n_steps,
        )

    except Exception as exc:  # noqa: BLE001
        return StressScorerResult(
            reached=True,
            converged=False,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            failure_reason=f"verify_finite_stroke raised: {exc}",
            wall_time_s=time.monotonic() - t0,
        )

    if not cr.converged:
        return StressScorerResult(
            reached=True,
            converged=False,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            failure_reason=cr.failure_reason or "CorotationalResult.converged=False",
            wall_time_s=time.monotonic() - t0,
        )

    # ---- Stage 3b: compute signed_ratio + sign_ok from final CR state -----
    # These are the gating signals for Q46 α v0.1.
    #
    # Convention: signed_ratio = final_input_disp / final_output_disp
    # (i.e. input/output, same as Track A's finite_transform_signed_ratio).
    # sign_ok is True iff signed_ratio has the expected sign per the spec's
    # motion_transform sign field ("same" → +1, "opposite" → -1).
    # Both are None if output displacement is below the noise floor or if
    # the model's motion_transform record cannot be found.
    #
    # expected_sign_for is the single source of truth for the sign/ratio
    # convention; imported from nonlinear_finite_stroke to prevent drift.
    try:
        in_node, in_idx = in_dof
        out_node, out_idx = out_dof
        final_in_disp = float(cr.displacements_mm[cr.dof_map[in_node][in_idx]])
        final_out_disp = float(cr.displacements_mm[cr.dof_map[out_node][out_idx]])
        if abs(final_out_disp) < _INPUT_STROKE_NOISE_FLOOR_MM:
            _signed_ratio: Optional[float] = None
            _sign_ok: Optional[bool] = None
        else:
            _signed_ratio = final_in_disp / final_out_disp
            _exp_sign = expected_sign_for(model, in_dof, out_dof)
            if _exp_sign is None:
                _sign_ok = None
            else:
                _sign_ok = bool(_signed_ratio * _exp_sign > 0.0)
    except Exception:  # noqa: BLE001 — gating fields are diagnostic; never crash the scorer
        _signed_ratio = None
        _sign_ok = None

    # ---- Stage 4: per-element stress sampling at the FINAL step -----------
    try:
        final_step_index = len(cr.trajectory) - 1
        thresholds = _build_thresholds(target_yield_mpa)
        samples = sample_element_stresses(model, cr, step_index=final_step_index)
        dist = aggregate_stress_distribution(
            samples,
            percentiles=(50.0, 90.0, 95.0, 99.0),
            vol_frac_thresholds_mpa=thresholds,
        )
    except Exception as exc:  # noqa: BLE001
        return StressScorerResult(
            reached=True,
            converged=True,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=_signed_ratio,
            finite_transform_sign_ok=_sign_ok,
            failure_reason=f"stress sampler raised: {exc}",
            wall_time_s=time.monotonic() - t0,
        )

    # ---- Stage 5: extract scalar metrics ----------------------------------
    pct = dist.get("bending_stress_proxy_percentiles", {})
    p99 = pct.get("p99")
    p95 = pct.get("p95")
    max_stress = dist.get("max_bending_stress_proxy_mpa")
    vfa_key = _vol_frac_key(target_yield_mpa)
    vol_frac_above = dist.get("vol_frac_above", {}).get(vfa_key)

    # Guard NaN/Inf from percentile computation (empty-sample corner case)
    def _clean(v):
        if v is None:
            return None
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return f

    return StressScorerResult(
        reached=True,
        converged=True,
        p99_bending_stress_proxy_mpa=_clean(p99),
        p95_bending_stress_proxy_mpa=_clean(p95),
        max_bending_stress_proxy_mpa=_clean(max_stress),
        vol_frac_above_target=_clean(vol_frac_above),
        finite_transform_signed_ratio=_signed_ratio,
        finite_transform_sign_ok=_sign_ok,
        failure_reason=None,
        wall_time_s=time.monotonic() - t0,
    )
