"""Bistable / negative-stiffness verifier built on arc-length continuation.

Thin wrapper around :func:`solve_arc_length` that:

1. Runs the cylindrical arc-length solver to trace the full F-D curve
   through a snap-through limit point.
2. Derives bistable figures of merit:
   - snap_through_force_n: peak force before the load drops at the limit
     point (N, beam-model fidelity only).
   - second_stable_u_mm: displacement at the second equilibrium (mm).
   - energy_barrier_n_mm: ∫ F du between the two equilibria via the
     trapezoid rule (N·mm).
   - negative_stiffness_range: arc-step indices where dF/du < 0.

NON-CLAIMS (beam / co-rotational fidelity)
------------------------------------------
- All numbers are co-rotational beam-model fidelity.  Realized-continuum
  (``verify_realized``) cannot be called on these results because the beam
  skeleton is not a manufacturable geometry.
- No account for material yielding, contact, or large-strain effects.
- The energy barrier is a beam-level approximation only.  Geometric and
  constitutive nonlinearities at the stress-concentration sites near
  clamped ends are NOT captured.
- Snap-through force estimates at beam fidelity may differ from realized
  FEA by 10–50% depending on arch geometry and thickness.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_arc_length import ArcLengthResult, solve_arc_length
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError


__all__ = [
    "BistableVerdict",
    "verify_bistable_response",
]


@dataclass
class BistableVerdict:
    """Figures of merit for a bistable / snap-through flexure.

    Derived from arc-length continuation at BEAM / co-rotational fidelity.
    All stress and geometry claims should be independently validated with
    a realized-FEA oracle before engineering use.

    Attributes
    ----------
    arc_length_result
        The raw :class:`ArcLengthResult` (trajectory + λ path).
    has_snap_through
        True if the arc-length trace identified a limit point (load peak
        followed by a negative-stiffness region).
    snap_through_force_n
        Peak force (N) before the limit point.  None if no limit point
        detected.
    second_stable_u_mm
        Output-DOF displacement at the end of the trace (second
        equilibrium if a snap occurred).  None if no limit point.
    energy_barrier_n_mm
        Approximate ∫ F du (N·mm) between the two equilibria (trapezoid).
        None if insufficient trace data.
    negative_stiffness_steps
        Arc-step indices where the tangential stiffness is negative.
    converged
        True iff the arc-length solve converged throughout the trace.
    failure_reason
        Empty string on success; diagnostic on first failure.
    """

    arc_length_result: ArcLengthResult
    has_snap_through: bool
    snap_through_force_n: float | None
    second_stable_u_mm: float | None
    energy_barrier_n_mm: float | None
    negative_stiffness_steps: list[int]
    converged: bool
    failure_reason: str

    def to_dict(self) -> dict:
        """JSON-serialisable dict (omits the raw ArcLengthResult trajectory)."""
        return {
            "has_snap_through": self.has_snap_through,
            "snap_through_force_n": (
                float(self.snap_through_force_n)
                if self.snap_through_force_n is not None
                else None
            ),
            "second_stable_u_mm": (
                float(self.second_stable_u_mm)
                if self.second_stable_u_mm is not None
                else None
            ),
            "energy_barrier_n_mm": (
                float(self.energy_barrier_n_mm)
                if self.energy_barrier_n_mm is not None
                else None
            ),
            "negative_stiffness_steps": list(self.negative_stiffness_steps),
            "converged": self.converged,
            "failure_reason": self.failure_reason,
            "n_arc_steps_traced": len(self.arc_length_result.trajectory) - 1,
            "lambda_range": (
                [
                    float(min(self.arc_length_result.lambda_trajectory)),
                    float(max(self.arc_length_result.lambda_trajectory)),
                ]
                if self.arc_length_result.lambda_trajectory
                else [0.0, 0.0]
            ),
            "tier": "beam/co-rotational fidelity only — NOT realized-continuum",
        }


def verify_bistable_response(
    model: NonlinearModel,
    *,
    loads_ref: Mapping[str, tuple[float, float, float]],
    fixed_dofs: Iterable[tuple[str, int]] = (),
    moment_springs: Sequence[Mapping] | None = None,
    output_dof: int | None = None,
    arc_length_ds: float = 0.5,
    max_arc_steps: int = 80,
    tol_rel: float = 1e-4,
    tol_abs: float = 1e-9,
    max_iter: int = 25,
) -> BistableVerdict:
    """Verify bistable / snap-through response via arc-length continuation.

    Traces the force-displacement path through limit points where the
    load-controlled NR solver diverges.  Returns a :class:`BistableVerdict`
    with the snap-through force, second equilibrium, energy barrier, and
    negative-stiffness region.

    Parameters
    ----------
    model
        The compiled :class:`NonlinearModel` (direct or compiler-built).
    loads_ref
        Reference load direction {node_name: (Fx, Fy, M)}.  The arc-
        length solver scales this by λ; λ=1 corresponds to the full
        supplied loads_ref magnitude.
    fixed_dofs
        Zero-displacement Dirichlet constraints.
    moment_springs
        Optional rotational pivot springs (same as solve_corotational).
    output_dof
        Global DOF index for the output displacement used in F-D figures
        of merit.  If None, uses the DOF with the largest loads_ref
        component.
    arc_length_ds
        Arc-length step size (mm).  Default 0.5 mm; reduce for finer
        resolution near the limit point.
    max_arc_steps
        Maximum arc steps to trace.
    tol_rel, tol_abs
        Corrector convergence tolerances.
    max_iter
        Max corrector Newton iterations per step.

    Returns
    -------
    BistableVerdict
        All beam-fidelity figures of merit + the raw ArcLengthResult.
    """
    try:
        result = solve_arc_length(
            model,
            loads_ref=loads_ref,
            fixed_dofs=fixed_dofs,
            moment_springs=moment_springs,
            arc_length_ds=arc_length_ds,
            max_arc_steps=max_arc_steps,
            tol_rel=tol_rel,
            tol_abs=tol_abs,
            max_iter=max_iter,
            output_dof_for_fom=output_dof,
        )
    except LinearSolveError as exc:
        # Return a failed verdict so callers don't need to catch exceptions.
        from flexure_designer_gen3.nonlinear_arc_length import ArcLengthResult
        empty = ArcLengthResult(
            trajectory=[],
            lambda_trajectory=[],
            converged=False,
            failure_reason=str(exc),
            dof_map={},
        )
        return BistableVerdict(
            arc_length_result=empty,
            has_snap_through=False,
            snap_through_force_n=None,
            second_stable_u_mm=None,
            energy_barrier_n_mm=None,
            negative_stiffness_steps=[],
            converged=False,
            failure_reason=str(exc),
        )

    has_snap = bool(result.negative_stiffness_range)

    return BistableVerdict(
        arc_length_result=result,
        has_snap_through=has_snap,
        snap_through_force_n=result.snap_through_force_n,
        second_stable_u_mm=result.second_stable_u_mm,
        energy_barrier_n_mm=result.energy_barrier_n_mm,
        negative_stiffness_steps=result.negative_stiffness_range,
        converged=result.converged,
        failure_reason=result.failure_reason,
    )
