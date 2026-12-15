# src/flexure_designer_gen3/finite_stroke_surrogate.py
"""Track A — finite-stroke surrogate scorer for the NSGA-II inner loop.

Provides a per-candidate finite-stroke evaluation that overrides the linear-FEA
top-level transform_violation in score_composite_objectives, behind an opt-in
flag in scripts/run_gen3_wli_v0.py. See:

  docs/superpowers/specs/2026-05-09-gen3-track-a-finite-stroke-scorer-design.md

for the contract. The surrogate is deliberately scoped: only the TOP-LEVEL
transform (motion_transforms[0]) is overridden. Witnesses stay linear-FEA;
stroke / cc / tilt / structural_risk / cost_compactness all stay linear.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

import numpy as np  # noqa: F401 — kept for any numpy paths in the call chain

from flexure_designer_gen3.nonlinear_compiler import CompileMode, compile_nonlinear_model
from flexure_designer_gen3.nonlinear_finite_stroke import FiniteStrokeResult, verify_finite_stroke

if TYPE_CHECKING:
    from flexure_designer_gen3.compiler import CompiledCandidate
    from flexure_designer_gen3.spec import FlexureProblemSpec


_Q35_UNWRAPPED_WARN_THRESHOLD_RAD = 1.0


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


def _q35_unwrapped_warn(fs: FiniteStrokeResult) -> bool:
    chord = getattr(fs, "max_abs_unwrapped_chord_rotation_rad", None)
    theta = getattr(fs, "max_abs_unwrapped_theta_bar_rad", None)
    if chord is not None and chord > _Q35_UNWRAPPED_WARN_THRESHOLD_RAD:
        return True
    if theta is not None and theta > _Q35_UNWRAPPED_WARN_THRESHOLD_RAD:
        return True
    return False


def _ratio_or_none(value):
    """Convert NaN/Inf to None; preserve real floats."""
    if value is None:
        return None
    if not isinstance(value, (int, float)):
        return None
    f = float(value)
    if math.isnan(f) or math.isinf(f):
        return None
    return f


@dataclass(frozen=True)
class SurrogateResult:
    """Outcome of a single Track A finite-stroke surrogate evaluation.

    Field semantics match the spec's failure-mode contract: any of compile
    exception / non-convergence / NaN ratio leaves ratio + sign_ok = None and
    populates failure_reason. Successful runs populate all numeric fields.

    Q35 element_id and step companions match the wrapped/unwrapped magnitude
    fields exposed by the H4 solver after #232.
    """

    reached: bool                                                   # compile started successfully
    converged: bool                                                 # H4 solver converged
    finite_transform_ratio: Optional[float]                         # magnitude (positive) — scoring source
    finite_transform_signed_ratio: Optional[float]                  # diagnostic only
    finite_transform_sign_ok: Optional[bool]                        # scoring source for sign_violation
    n_steps_used: int

    max_abs_element_rotation_rad: Optional[float]
    max_abs_element_rotation_element_id: Optional[str]
    max_abs_element_rotation_step: Optional[int]

    max_abs_unwrapped_chord_rotation_rad: Optional[float]
    max_abs_unwrapped_chord_rotation_element_id: Optional[str]
    max_abs_unwrapped_chord_rotation_step: Optional[int]

    max_abs_unwrapped_theta_bar_rad: Optional[float]
    max_abs_unwrapped_theta_bar_element_id: Optional[str]
    max_abs_unwrapped_theta_bar_step: Optional[int]

    q35_unwrapped_warn: bool                                        # > 1.0 rad on either unwrapped magnitude

    arc_error_to_stroke_ratio: Optional[float]
    stress_proxy_mpa: Optional[float]
    failure_reason: Optional[str]
    wall_time_s: float
    # Q42 (2026-05-09): in-plane bending stress proxy; mirrors FiniteStrokeResult.
    # None when the surrogate did not converge or the field could not be computed.
    # Default None so existing instantiation patterns (e.g. tests, archived code)
    # that don't pass this field stay backward-compatible.
    bending_stress_proxy_in_plane_mpa: Optional[float] = None

    def to_score_dict(self, motion_transforms) -> dict:
        """Adapter: produce the dict shape `score_composite_objectives` expects.

        Keys are per-(input_port, output_port) for motion_transforms[0] only — Track A
        v0 overrides the top-level transform only. Witnesses are NOT included in the
        override; they continue to read from linear-FEA metrics.

        Always emits arc_error_mm = 0.0 to prevent the existing
        ``nonlinear.get("arc_error_mm", 0.0)`` path in score_composite_objectives
        from accidentally consuming a finite-stroke arc error in kinematic_quality.
        Track A v0 isolates the change to top-level transform_violation only.
        """
        out: dict = {"arc_error_mm": 0.0}
        if not motion_transforms:
            return out
        mt = motion_transforms[0]
        prefix = f"finite_transform_{mt.input_port}_to_{mt.output_port}"
        out[f"{prefix}_ratio"] = self.finite_transform_ratio
        out[f"{prefix}_sign_ok"] = self.finite_transform_sign_ok
        out[f"{prefix}_signed_ratio"] = self.finite_transform_signed_ratio
        return out


def run_finite_stroke_surrogate(
    spec: "FlexureProblemSpec",
    compiled: "CompiledCandidate",
    *,
    n_steps: int = 20,
) -> SurrogateResult:
    """Run a single finite-stroke forward pass for use as an NSGA-II scoring signal.

    All exceptions are caught at the top level. On any failure the returned
    SurrogateResult has reached=False, converged=False, all numeric fields None,
    failure_reason populated. On full success all fields are populated.

    Q35 isolation: q35_unwrapped_warn is set per spec section 4 but does NOT
    affect any other field — Q35 policy decisions are NOT made here.
    """
    t0 = time.monotonic()
    try:
        try:
            model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
        except Exception as exc:  # noqa: BLE001 — top-level guard per spec section 3
            return SurrogateResult(
                reached=False,
                converged=False,
                finite_transform_ratio=None,
                finite_transform_signed_ratio=None,
                finite_transform_sign_ok=None,
                n_steps_used=0,
                max_abs_element_rotation_rad=None,
                max_abs_element_rotation_element_id=None,
                max_abs_element_rotation_step=None,
                max_abs_unwrapped_chord_rotation_rad=None,
                max_abs_unwrapped_chord_rotation_element_id=None,
                max_abs_unwrapped_chord_rotation_step=None,
                max_abs_unwrapped_theta_bar_rad=None,
                max_abs_unwrapped_theta_bar_element_id=None,
                max_abs_unwrapped_theta_bar_step=None,
                q35_unwrapped_warn=False,
                arc_error_to_stroke_ratio=None,
                stress_proxy_mpa=None,
                failure_reason=f"nonlinear compile failed: {exc}",
                wall_time_s=time.monotonic() - t0,
                bending_stress_proxy_in_plane_mpa=None,
            )

        in_dof, out_dof = _resolve_input_output_dofs(model, spec)
        base_loads, fixed_dofs = _resolve_loads_and_fixed(model, in_dof)
        target_output_stroke_mm = (
            float(spec.motion_targets[0].target_mm)
            if spec.motion_targets
            else 0.01
        )

        try:
            fs = verify_finite_stroke(
                model,
                input_dof=in_dof,
                output_dof=out_dof,
                target_output_stroke_mm=target_output_stroke_mm,
                base_loads=base_loads,
                fixed_dofs=fixed_dofs,
                n_steps=n_steps,
            )
        except Exception as exc:  # noqa: BLE001
            return SurrogateResult(
                reached=True,
                converged=False,
                finite_transform_ratio=None,
                finite_transform_signed_ratio=None,
                finite_transform_sign_ok=None,
                n_steps_used=n_steps,
                max_abs_element_rotation_rad=None,
                max_abs_element_rotation_element_id=None,
                max_abs_element_rotation_step=None,
                max_abs_unwrapped_chord_rotation_rad=None,
                max_abs_unwrapped_chord_rotation_element_id=None,
                max_abs_unwrapped_chord_rotation_step=None,
                max_abs_unwrapped_theta_bar_rad=None,
                max_abs_unwrapped_theta_bar_element_id=None,
                max_abs_unwrapped_theta_bar_step=None,
                q35_unwrapped_warn=False,
                arc_error_to_stroke_ratio=None,
                stress_proxy_mpa=None,
                failure_reason=f"verify_finite_stroke raised: {exc}",
                wall_time_s=time.monotonic() - t0,
                bending_stress_proxy_in_plane_mpa=None,
            )

        if not fs.converged:
            return SurrogateResult(
                reached=True,
                converged=False,
                finite_transform_ratio=None,
                finite_transform_signed_ratio=None,
                finite_transform_sign_ok=None,
                n_steps_used=fs.n_steps,
                max_abs_element_rotation_rad=getattr(fs, "max_abs_element_rotation_rad", None),
                max_abs_element_rotation_element_id=getattr(fs, "max_abs_element_rotation_element_id", None),
                max_abs_element_rotation_step=getattr(fs, "max_abs_element_rotation_step", None),
                max_abs_unwrapped_chord_rotation_rad=getattr(fs, "max_abs_unwrapped_chord_rotation_rad", None),
                max_abs_unwrapped_chord_rotation_element_id=getattr(fs, "max_abs_unwrapped_chord_rotation_element_id", None),
                max_abs_unwrapped_chord_rotation_step=getattr(fs, "max_abs_unwrapped_chord_rotation_step", None),
                max_abs_unwrapped_theta_bar_rad=getattr(fs, "max_abs_unwrapped_theta_bar_rad", None),
                max_abs_unwrapped_theta_bar_element_id=getattr(fs, "max_abs_unwrapped_theta_bar_element_id", None),
                max_abs_unwrapped_theta_bar_step=getattr(fs, "max_abs_unwrapped_theta_bar_step", None),
                q35_unwrapped_warn=_q35_unwrapped_warn(fs),
                arc_error_to_stroke_ratio=_ratio_or_none(fs.arc_error_to_stroke_ratio),
                stress_proxy_mpa=_ratio_or_none(fs.stress_proxy_mpa),
                failure_reason=fs.failure_reason or "FiniteStrokeResult.converged=False",
                wall_time_s=time.monotonic() - t0,
                bending_stress_proxy_in_plane_mpa=_ratio_or_none(
                    getattr(fs, "bending_stress_proxy_in_plane_mpa", None)
                ),
            )

        ratio = _ratio_or_none(fs.finite_transform_ratio)
        signed = _ratio_or_none(fs.finite_transform_signed_ratio)
        sign_ok: Optional[bool] = fs.finite_transform_sign_ok
        if ratio is None or signed is None:
            return SurrogateResult(
                reached=True,
                converged=True,
                finite_transform_ratio=None,
                finite_transform_signed_ratio=None,
                finite_transform_sign_ok=None,
                n_steps_used=fs.n_steps,
                max_abs_element_rotation_rad=getattr(fs, "max_abs_element_rotation_rad", None),
                max_abs_element_rotation_element_id=getattr(fs, "max_abs_element_rotation_element_id", None),
                max_abs_element_rotation_step=getattr(fs, "max_abs_element_rotation_step", None),
                max_abs_unwrapped_chord_rotation_rad=getattr(fs, "max_abs_unwrapped_chord_rotation_rad", None),
                max_abs_unwrapped_chord_rotation_element_id=getattr(fs, "max_abs_unwrapped_chord_rotation_element_id", None),
                max_abs_unwrapped_chord_rotation_step=getattr(fs, "max_abs_unwrapped_chord_rotation_step", None),
                max_abs_unwrapped_theta_bar_rad=getattr(fs, "max_abs_unwrapped_theta_bar_rad", None),
                max_abs_unwrapped_theta_bar_element_id=getattr(fs, "max_abs_unwrapped_theta_bar_element_id", None),
                max_abs_unwrapped_theta_bar_step=getattr(fs, "max_abs_unwrapped_theta_bar_step", None),
                q35_unwrapped_warn=_q35_unwrapped_warn(fs),
                arc_error_to_stroke_ratio=_ratio_or_none(fs.arc_error_to_stroke_ratio),
                stress_proxy_mpa=_ratio_or_none(fs.stress_proxy_mpa),
                failure_reason="finite_transform_ratio is NaN (denominator near noise floor)",
                wall_time_s=time.monotonic() - t0,
                bending_stress_proxy_in_plane_mpa=_ratio_or_none(
                    getattr(fs, "bending_stress_proxy_in_plane_mpa", None)
                ),
            )

        return SurrogateResult(
            reached=True,
            converged=True,
            finite_transform_ratio=ratio,
            finite_transform_signed_ratio=signed,
            finite_transform_sign_ok=sign_ok,
            n_steps_used=fs.n_steps,
            max_abs_element_rotation_rad=getattr(fs, "max_abs_element_rotation_rad", None),
            max_abs_element_rotation_element_id=getattr(fs, "max_abs_element_rotation_element_id", None),
            max_abs_element_rotation_step=getattr(fs, "max_abs_element_rotation_step", None),
            max_abs_unwrapped_chord_rotation_rad=getattr(fs, "max_abs_unwrapped_chord_rotation_rad", None),
            max_abs_unwrapped_chord_rotation_element_id=getattr(fs, "max_abs_unwrapped_chord_rotation_element_id", None),
            max_abs_unwrapped_chord_rotation_step=getattr(fs, "max_abs_unwrapped_chord_rotation_step", None),
            max_abs_unwrapped_theta_bar_rad=getattr(fs, "max_abs_unwrapped_theta_bar_rad", None),
            max_abs_unwrapped_theta_bar_element_id=getattr(fs, "max_abs_unwrapped_theta_bar_element_id", None),
            max_abs_unwrapped_theta_bar_step=getattr(fs, "max_abs_unwrapped_theta_bar_step", None),
            q35_unwrapped_warn=_q35_unwrapped_warn(fs),
            arc_error_to_stroke_ratio=_ratio_or_none(fs.arc_error_to_stroke_ratio),
            stress_proxy_mpa=_ratio_or_none(fs.stress_proxy_mpa),
            failure_reason=None,
            wall_time_s=time.monotonic() - t0,
            bending_stress_proxy_in_plane_mpa=_ratio_or_none(
                getattr(fs, "bending_stress_proxy_in_plane_mpa", None)
            ),
        )
    except Exception as exc:  # noqa: BLE001 — outermost guard per spec section 3
        return SurrogateResult(
            reached=False,
            converged=False,
            finite_transform_ratio=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            n_steps_used=0,
            max_abs_element_rotation_rad=None,
            max_abs_element_rotation_element_id=None,
            max_abs_element_rotation_step=None,
            max_abs_unwrapped_chord_rotation_rad=None,
            max_abs_unwrapped_chord_rotation_element_id=None,
            max_abs_unwrapped_chord_rotation_step=None,
            max_abs_unwrapped_theta_bar_rad=None,
            max_abs_unwrapped_theta_bar_element_id=None,
            max_abs_unwrapped_theta_bar_step=None,
            q35_unwrapped_warn=False,
            arc_error_to_stroke_ratio=None,
            stress_proxy_mpa=None,
            failure_reason=f"unexpected: {exc}",
            wall_time_s=time.monotonic() - t0,
            bending_stress_proxy_in_plane_mpa=None,
        )
