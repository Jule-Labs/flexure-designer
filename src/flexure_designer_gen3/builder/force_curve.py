"""Force-displacement curve of a Freeform composition (issue #26).

The coupled audit reports one end-point force. Constant-force mechanisms,
negative-stiffness elements and preloaded springs are judged by the whole
curve, so this module traces it.

Model: the same lowered beam model, input load direction, mounts, pivot
constraints and pivot moment springs as the coupled audit
(``builder.audit`` via ``track_b_stress_diagnostic._solve_with_cr``). Only the
continuation differs. The audit steps the load, which cannot pass a force
maximum. This trace uses the Crisfield arc-length solver
(``nonlinear_arc_length.solve_arc_length``), the same continuation that
``verify_bistable`` uses, so it can follow the path past a force maximum
(snap-through).

What a point means: the input force (N) that holds the input node at that
displacement, with the rest of the mechanism free and no load at the output.
Input displacement and force are both measured along the drive direction, so a
negative force means the input must be held back. Output displacement is along
the output anchor's axis in model coordinates.

Limits:
- Beam model only, in-plane, small strain, the registry material's E. Plate
  effects, contact, friction and hysteresis are not modelled.
- A point where the force returns to zero is a zero-load crossing, not a
  confirmed stable state.
- The trace stops at the declared input stroke, at the step budget, or where
  the solver fails; ``ended`` says which.
- Near a force maximum the equilibrium path can branch. On the plywood bistable
  example, arc steps of 0.25 mm or more follow a branch whose peak is 37.02 N;
  steps of 0.2 mm or less follow the branch ``verify_bistable`` reports
  (35.79 N). The half-step check compares the peak at ``ds`` and ``ds / 2``. It
  misses a switch when both steps are coarse, so retrace with more points.

Public API:
    force_displacement_curve(comp, *, stroke_mm=None, direction=1, n_points=40,
                             max_arc_steps=None, max_iter=45) -> dict
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from flexure_designer_gen3.builder.plywood import material_reports, warning_text

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

_AXIS = ("x", "y", "rz")
# Largest relative change in peak force allowed when the arc step is halved.
_STEP_TOL = 0.01


def _fail(reason: str, **extra) -> dict:
    out = {"ok": False, "reason": reason, "points": []}
    out.update(extra)
    return out


def force_displacement_curve(
    comp: Composition,
    *,
    stroke_mm: float | None = None,
    direction: int = 1,
    n_points: int = 40,
    max_arc_steps: int | None = None,
    max_iter: int = 45,
) -> dict:
    """Trace input force against input displacement up to the declared stroke.

    Parameters
    ----------
    comp
        A builder composition with an input anchor.
    stroke_mm
        Input stroke to trace to (mm, > 0). Default: the ``max_stroke_mm`` of the
        input anchor the lowered model drives (``input_anchor_id``), or 1 mm when
        none is declared, as in the coupled audit. An explicit value is kept.
    direction
        +1 drives the input along +axis, as the audit does; -1 drives it the
        other way (for example towards a snap).
    n_points
        The arc-length step is ``stroke_mm / n_points``, so each step moves the
        input by at most that much (more steps where other nodes move further).
    max_arc_steps
        Step budget. Default ``20 * n_points``. The trace is repeated at half the
        step (twice the budget) and ``step_check`` reports whether the peak force
        changes by more than 1 %. ``step_check.status`` is "ok", "changed" or
        "inconclusive"; inconclusive (``ok`` is None) when the half-step trace
        stops on a solver failure or does not get past the peak of the normal
        trace, so the peak is not verified.

    Returns a JSON-safe dict with ``ok``, ``points`` (list of
    ``{"input_mm", "force_n", "output_mm"}``, input and output measured along
    their anchor axes, starting at the rest state), ``input_anchor_id``,
    ``ended`` ("stroke" | "step_budget" | "solver"), ``reached_stroke``,
    ``peak_force_n``, ``min_force_n``, ``negative_stiffness``, ``step_check``
    and ``notes``.
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_arc_length import solve_arc_length
    from flexure_designer_gen3.nonlinear_compiler import (
        get_pivot_grounded_dofs,
        get_pivot_moment_springs,
    )
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    if direction not in (1, -1):
        return _fail(f"direction must be +1 or -1; got {direction!r}")
    if n_points < 2:
        return _fail(f"n_points must be at least 2; got {n_points}")

    inputs = [a for a in comp.anchors if a.role == "input"]
    if not inputs:
        return _fail("the composition has no input anchor")
    if stroke_mm is not None:
        stroke_mm = float(stroke_mm)
        if not (stroke_mm > 0 and math.isfinite(stroke_mm)):
            return _fail(f"stroke must be a positive number of mm; got {stroke_mm}")

    try:
        lo = lower_composition_to_model(comp)
    except Exception as exc:  # noqa: BLE001 - report, do not raise
        return _fail(f"lowering failed: {exc}")
    in_node, in_idx = lo.input_dof
    out_node, out_idx = lo.output_dof
    # The lowered model drives one input anchor; the default stroke is that
    # anchor's, as in the coupled audit (#50), not the first declared input's.
    driven = next((a for a in inputs if a.id == lo.input_anchor_id), None)
    if not in_node or in_node not in lo.base_loads or driven is None:
        return _fail("no input anchor resolved onto a module port")
    if stroke_mm is None:
        stroke_mm = float(driven.max_stroke_mm) if driven.max_stroke_mm > 0 else 1.0

    # Same constraints and springs as the audit's coupled solve.
    fixed = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(lo.model))))
    springs = get_pivot_moment_springs(lo.model)
    loads_ref = {n: tuple(direction * c for c in v) for n, v in lo.base_loads.items()}

    # Arc-length step from the linear solution: the cylindrical constraint
    # measures the whole displacement vector, so scale by |u| / |u_in|.
    try:
        lin = solve_linear_frame(lo.model, loads=dict(loads_ref), fixed_dofs=fixed,
                                 moment_springs=springs)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"linear solve failed: {exc}")
    u_lin = np.asarray(lin.displacements_mm, dtype=float)
    u_lin_in = float(u_lin[lin.dof_map[in_node][in_idx]])
    if not (abs(u_lin_in) > 1e-15 and math.isfinite(u_lin_in)):
        return _fail("the input does not move under an input load (locked mechanism)")
    # The arc-length constraint measures the whole displacement vector, which is
    # never shorter than the input displacement, so a step of stroke/n_points moves
    # the input by at most that much. Larger steps can jump to another equilibrium
    # branch near a force maximum (seen on the plywood bistable example: steps of
    # 0.5 mm or more give a 3.5 % higher snap force than steps of 0.2 mm or less).
    ds = stroke_mm / n_points
    budget = int(max_arc_steps) if max_arc_steps else 20 * n_points

    def _trace(step: float, steps: int) -> tuple[list[dict], str, str]:
        ar = solve_arc_length(
            lo.model, loads_ref=loads_ref, fixed_dofs=fixed, moment_springs=springs,
            arc_length_ds=step, max_arc_steps=steps, max_iter=max_iter,
            tol_abs=1e-4,  # the audit's absolute floor (builder.audit _AUDIT_TOL_ABS)
        )
        gi = ar.dof_map[in_node][in_idx]
        go = ar.dof_map[out_node][out_idx] if out_node in ar.dof_map else None

        def _point(u: np.ndarray, lam: float) -> dict:
            # Input displacement is measured along the drive (direction * axis). lam
            # scales the unit reference load, which points along the drive, so it is
            # the drive force; negative means the input must be held back.
            return {
                "input_mm": float(direction * u[gi]),
                "force_n": float(lam),
                "output_mm": None if go is None else float(u[go]),
            }

        pts: list[dict] = []
        how = "solver" if not ar.converged else "step_budget"
        prev = None
        for u, lam in zip(ar.trajectory, ar.lambda_trajectory, strict=True):
            s = direction * float(u[gi])  # input displacement along the drive
            if s >= stroke_mm and prev is not None:
                pu, plam, ps = prev  # interpolate the last point onto the stroke
                w = (stroke_mm - ps) / (s - ps) if s != ps else 1.0
                pts.append(_point(pu + w * (u - pu), plam + w * (lam - plam)))
                how = "stroke"
                break
            pts.append(_point(u, lam))
            prev = (u, lam, s)
        return pts, how, ar.failure_reason

    try:
        points, ended, failure = _trace(ds, budget)
        fine, fine_ended, fine_failure = _trace(ds / 2, 2 * budget)
    except Exception as exc:  # noqa: BLE001
        return _fail(f"arc-length solve failed: {exc}")

    # Step check: the largest force magnitude over the input range both traces
    # cover must not change when the step is halved. The half-step trace can only
    # verify the peak if it ran without a solver failure and got past the input
    # at which the normal trace peaks (or to its end, if the peak is the end);
    # otherwise the comparison is inconclusive, not passed.
    main_reach = max(p["input_mm"] for p in points)
    fine_reach = max((p["input_mm"] for p in fine), default=0.0)
    peak_at = max(points, key=lambda p: abs(p["force_n"]))["input_mm"]
    need = min(main_reach, peak_at + ds)
    reach = min(main_reach, fine_reach)

    def _peak(pts: list[dict]) -> float:
        return max((abs(p["force_n"]) for p in pts if p["input_mm"] <= reach + 1e-12), default=0.0)

    pa, pb = _peak(points), _peak(fine)
    step_diff: float | None = abs(pa - pb) / max(pa, pb, 1e-12)
    inconclusive = None
    if fine_ended == "solver":
        inconclusive = (f"the half-step trace stopped at {fine_reach:.4g} mm: "
                        f"{fine_failure or 'no reason given'}")
    elif fine_reach < need - 1e-9 * stroke_mm:
        inconclusive = (f"the half-step trace reached {fine_reach:.4g} mm, short of the "
                        f"{need:.4g} mm needed to cover the peak at {peak_at:.4g} mm "
                        f"({fine_ended})")
    if inconclusive:
        step_diff = None
        step_status = "inconclusive"
    else:
        step_status = "ok" if step_diff <= _STEP_TOL else "changed"

    forces = [p["force_n"] for p in points]
    neg = any(
        (b["force_n"] - a["force_n"]) * (b["input_mm"] - a["input_mm"]) < 0
        for a, b in zip(points, points[1:], strict=False)
        if abs(b["input_mm"] - a["input_mm"]) > 1e-12
    )
    notes = [
        "Beam model with the audit's mounts, pivots and material; in-plane, no contact.",
        f"Drive along {'+' if direction > 0 else '-'}{_AXIS[in_idx]}. Input displacement and "
        "force are both measured along the drive; a negative force means the input must be "
        f"held back. Output is along {_AXIS[out_idx]} in model axes. No load at the output.",
    ]
    notes.extend(warning_text(m) for m in material_reports(comp) if m.get("experimental"))
    if ended == "step_budget":
        notes.append(f"The trace used its {budget}-step budget before reaching the stroke.")
    elif ended == "solver":
        notes.append(f"The solver stopped before the stroke: {failure or 'no reason given'}.")
    if len(inputs) > 1:
        others = ", ".join(repr(a.id) for a in inputs if a is not driven)
        notes.append(f"Drives one input only: {driven.id!r}. Not driven and left free: {others}.")
    if step_status == "changed":
        notes.append(f"Step check failed: halving the step changes the peak force by "
                     f"{100 * step_diff:.1f} %. The trace may follow a different branch; "
                     "rerun with more points before relying on it.")
    elif step_status == "inconclusive":
        notes.append(f"Step check inconclusive: {inconclusive}. The peak force is not "
                     "verified; rerun with more points before relying on it.")
    if neg:
        notes.append("The force falls while the input advances (negative stiffness). "
                     "A zero-force point is a crossing, not a confirmed stable state. "
                     "Near a force maximum the path can branch: a coarse step can follow "
                     "another branch, and the half-step check does not always catch it. "
                     "Retrace with more points and compare.")
    return {
        "ok": len(points) > 1,
        "reason": None if len(points) > 1 else "no converged step",
        "points": points,
        "input_anchor_id": driven.id,
        "input_axis": _AXIS[in_idx],
        "output_anchor_id": lo.output_anchor_id,
        "output_axis": _AXIS[out_idx],
        "direction": direction,
        "stroke_mm": stroke_mm,
        "ended": ended,
        "reached_stroke": ended == "stroke",
        "peak_force_n": max(forces) if forces else None,
        "min_force_n": min(forces) if forces else None,
        "negative_stiffness": neg,
        "arc_step_mm": ds,
        "step_check": {
            "status": step_status,
            "ok": None if inconclusive else step_status == "ok",
            "reason": inconclusive,
            "peak_force_n": pa,
            "peak_force_n_half_step": pb,
            "relative_difference": step_diff,
            "half_step_ended": fine_ended,
            "half_step_reach_mm": fine_reach,
            "required_reach_mm": need,
        },
        "notes": notes,
    }
