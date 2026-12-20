"""Bistable over-center toggle (von Mises truss) — a builder family.

``build_bistable_toggle(...)`` constructs an OVER-CENTER toggle as a builder
:class:`~flexure_designer_gen3.builder.composition.Composition`: two STRAIGHT
``fixed_guided_blade`` instances rise from bottom-corner mounts to a shared
apex (their guided ends fuse via exact coincidence in lowering), with the
input/output anchors sitting on that apex.  Arc-length continuation follows an
over-center equilibrium branch. The default point apex retains a free rotation,
and its second unloaded equilibrium is unstable in the beam model.

``verify_bistable(comp, ...)`` lowers the composition to its coupled
``NonlinearModel`` and runs Crisfield arc-length continuation
(:func:`~flexure_designer_gen3.nonlinear_bistable_stroke.verify_bistable_response`)
to trace the force-displacement curve through the snap-through limit point,
returning a frozen :class:`BistableToggleVerdict` (snap force, second
equilibrium, energy barrier, negative-stiffness region).  This is the bistable
analog of ``verify_buckling`` in ``buckling_check.py``.

Honest tier / NON-CLAIMS (read before interpreting results)
-----------------------------------------------------------
- **research / credible-template tier.**  The over-center toggle is buildable
  from straight blades and its REST-STATE geometry gate-passes for wire-EDM,
  but it is NOT a production-credible canonical-seed family — its defining
  motion (the over-center snap) cannot be certified by the linear
  motion-clearance gate, and it has no realized-continuum snap-through
  validation.
- **BEAM / co-rotational arc-length fidelity ONLY.**  Every force / energy /
  displacement number from ``verify_bistable`` comes from the co-rotational
  BEAM model via arc-length continuation.  The realized-FEA oracle
  (``verify_realized``) is LINEAR and CANNOT see snap-through, so it cannot
  validate this mechanism.  Snap-force estimates may differ from a true
  continuum FEA by 10–50%.
- **novel-to-TOOL, NOT novel-to-field.**  Over-center bistables (the von Mises
  truss) are textbook.  This adds a kinematic CLASS the workbench catalog
  lacked; it does not invent a topology.
- **DO NOT register into ``list_examples()``.**  A bistable toggle is an
  in-line over-center mechanism: ``verify_realized`` (linear) would mis-audit
  it (not_articulating / cannot see snap-through), and the full over-center
  stroke trips the linear ``motion_clearance`` gate.  This family is exposed
  as a standalone builder function + its OWN arc-length ``verify_bistable``,
  NOT as a ``list_examples`` entry that would be swept by the realized-FEA
  all-examples audits it is not meant for.
- **Full over-center stroke is NOT gate-certified (UNRESOLVED, not disproven).**
  ``gate_manufacturability`` PASSES (0 failures) for the rest state and declared
  strokes up to roughly half the over-center travel; it FAILS on
  ``motion_clearance`` at the full snap stroke (real blade-blade + blade/frame
  collisions in the swept geometry).  That check sweeps members LINEARLY and
  cannot represent the nonlinear over-center snap arc, so whether those
  collisions are PHYSICAL (a real interference through the snap) or LINEARISATION
  ARTIFACTS is UNRESOLVED until an arc-length-aware / nonlinear rendered-motion
  clearance gate exists.  Do NOT read the full-snap pass as buildable: the
  authoritative gate currently certifies only the rest state + the pre-snap
  declared strokes.  (Codex P1 2026-06-18.)

Evidence: ``docs/experiments/2026-06-18-bistable-synthesis.md`` (research
prototype) and ``docs/experiments/2026-06-18-bistable-toggle-family.md``
(this production family).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.lowering import LoweredModel, lower_composition_to_model
from flexure_designer_gen3.nonlinear import SOLVER_CONSTANTS
from flexure_designer_gen3.nonlinear_bistable_stroke import (
    BistableVerdict,
    verify_bistable_response,
)
from flexure_designer_gen3.nonlinear_corotational import corotational_internal_force_and_tangent
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses


__all__ = [
    "BistableToggleVerdict",
    "build_bistable_toggle",
    "verify_bistable",
]


# Out-of-plane plate thickness (mm) — spring-steel plate, codebase convention.
_H_MM = 3.0


def build_bistable_toggle(
    params: dict | None = None,
    *,
    rise_mm: float = 4.0,
    blade_t_mm: float = 0.5,
    span_mm: float = 60.0,
    n_seg: int = 16,
    declared_stroke_mm: float = 2.0,
    margin_mm: float = 18.0,
) -> Composition:
    """Build a bistable over-center toggle (von Mises truss) Composition.

    POINT-APEX form (the builder-faithful route with EXACT lowering parity to a
    direct V-truss NonlinearModel — NOT the ``rigid_island``-shuttle variant,
    which triggers lowering's burial fix and stiffens the apex).  Two
    ``fixed_guided_blade`` instances rise from bottom-corner mounts at
    ``(margin, margin)`` and ``(margin + span, margin)`` to a shared apex at
    ``(margin + span/2, margin + rise)``.  Both blades' guided ends fuse to one
    FE node at lowering (exact coincidence), and all elements stay
    ``family="blade"`` — so lowering rigidifies nothing and the lowered beam
    model is identical to the direct V-truss (exact snap-force / barrier /
    second-equilibrium parity).

    Parameters
    ----------
    params
        Optional dict of overrides for any of the keyword parameters below
        (``rise_mm``, ``blade_t_mm``, ``span_mm``, ``n_seg``,
        ``declared_stroke_mm``, ``margin_mm``).  Lets the family be driven from
        a serialized parameter map.  Explicit keyword arguments take precedence
        only when ``params`` does not supply that key.
    rise_mm
        Apex rise above the mount line (mm).  Larger rise → larger snap force
        and a larger over-center travel (~2·rise).
    blade_t_mm
        In-plane blade thickness (mm).
    span_mm
        Mount-to-mount span (mm).
    n_seg
        FE segments per blade (lowering fidelity).
    declared_stroke_mm
        Rated input stroke the gate's LINEAR motion-clearance check sweeps.
        Small strokes (≲ rise) clear; the full over-center snap (~2·rise) does
        NOT certified through the full snap (see the module docstring — unresolved pending an arc-length-aware motion-clearance gate).
    margin_mm
        Frame margin around the mechanism (mm).

    Returns
    -------
    Composition
        A two-blade over-center toggle.  Deterministic for fixed parameters.
    """
    if params:
        rise_mm = params.get("rise_mm", rise_mm)
        blade_t_mm = params.get("blade_t_mm", blade_t_mm)
        span_mm = params.get("span_mm", span_mm)
        n_seg = params.get("n_seg", n_seg)
        declared_stroke_mm = params.get("declared_stroke_mm", declared_stroke_mm)
        margin_mm = params.get("margin_mm", margin_mm)

    xL, yL = margin_mm, margin_mm
    xR, yR = margin_mm + span_mm, margin_mm
    xA, yA = margin_mm + span_mm / 2.0, margin_mm + rise_mm

    def _blade(iid: str, ax: float, ay: float, tx: float, ty: float) -> ModuleInstance:
        length = math.hypot(tx - ax, ty - ay)
        rot = math.degrees(math.atan2(ty - ay, tx - ax))
        return ModuleInstance(
            iid,
            "fixed_guided_blade",
            ax,
            ay,
            rot,
            {
                "length_mm": length,
                "thickness_mm": blade_t_mm,
                "out_of_plane_thickness_mm": _H_MM,
                "n_seg": n_seg,
            },
            iid,
        )

    blade_l = _blade("bladeL", xL, yL, xA, yA)
    blade_r = _blade("bladeR", xR, yR, xA, yA)

    # Envelope: leave 2·rise of headroom BELOW the apex for the full snap travel.
    env = EnvelopeRect(
        span_mm + 2 * margin_mm,
        rise_mm + 2 * margin_mm + 2 * rise_mm,
    )
    return Composition(
        envelope=env,
        anchors=(
            Anchor("mountL", "mount", xL, yL),
            Anchor("mountR", "mount", xR, yR),
            Anchor(
                "drive",
                "input",
                xA,
                yA,
                force_n=1.0,
                max_stroke_mm=declared_stroke_mm,
                force_axis="y",
            ),
            Anchor("tip", "output", xA, yA, motion_axis="y"),
        ),
        modules=(blade_l, blade_r),
        label=f"bistable_toggle_r{rise_mm:g}_t{blade_t_mm:g}",
    )


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------

_FIDELITY_NOTE = (
    "NON-CLAIMS: (a) all numbers are BEAM / co-rotational arc-length fidelity — "
    "verify_realized is LINEAR and CANNOT see snap-through, so this mechanism "
    "has no realized-continuum validation (snap force may differ from continuum "
    "FEA by 10-50%). (b) Over-center bistables (von Mises truss) are textbook: "
    "novel-to-TOOL, NOT novel-to-field. (c) gate_manufacturability certifies ONLY "
    "the rest state + pre-snap declared strokes (~half the over-center travel); "
    "the FULL over-center stroke FAILS motion_clearance (real swept collisions) "
    "and is NOT gate-certified — whether those are physical interferences or "
    "linearisation artifacts is UNRESOLVED pending an arc-length-aware motion "
    "clearance gate (not disproven, not certified). (d) No material yielding / "
    "large-strain / contact modelled."
)


@dataclass(frozen=True)
class BistableToggleVerdict:
    """Result of a builder-level bistable over-center toggle check.

    Derived from arc-length continuation at BEAM / co-rotational fidelity.

    Attributes
    ----------
    has_snap_through
        True iff the arc-length trace identified a limit point (a load peak
        followed by a negative-stiffness region).
    snap_through_force_n
        Peak force (N) before the over-center limit point, or None.
    second_stable_u_mm
        Legacy name for the interpolated second unloaded displacement (mm).
        Stability is evaluated separately. When the trace returns to zero load
        more than once, this is the first stable state, or the first return if
        none is stable.
    bistable_result
        ``"bistable"`` when a stable second unloaded state was found,
        ``"not_found_within_limits"`` when the trace found none (it can have
        found an unstable one, see ``second_state_stability``), or
        ``"unresolved"`` when the trace failed or a state could not be
        classified. The trace follows one path to a finite length, so no value
        says that a design is not bistable.
    second_state_stability
        Local stability of the second unloaded equilibrium in the in-plane
        beam model, with the original supports and all other DOFs free.
    second_state_min_eigenvalue
        Smallest free tangent eigenvalue in the solver's mm/radian coordinates,
        or None if the unloaded equilibrium could not be refined. Use its sign
        only: its size depends on the mesh.
    max_path_stress_mpa
        Largest extreme-fibre beam stress (bending + |axial|) over the flexure
        elements at any traced state, from rest up to the second unloaded state,
        or to the end of the trace when that state was not reached. No stress
        concentration at the blade roots.
    max_path_stress_u_mm
        Input displacement (mm) at that peak. It is usually between the two
        unloaded states.
    path_stress_limit_mpa
        Lowest yield among the flexure materials, for comparison.
    trace_end
        ``"second_unloaded_state"`` when the trace reached it, ``"step_budget"``
        when the trace used all ``max_arc_steps`` first, ``"solver"`` when the
        continuation stopped early, or ``""`` when no trace ran.
    traced_u_mm
        Input displacement (mm) where the reported trace ends, the endpoint that
        ``trace_end`` names: the interpolated second unloaded state when it was
        reached, otherwise the last solver sample. The stress range ends there too.
    solver_end_u_mm
        Input displacement (mm) at the last state the solver computed. After a
        second unloaded state the solver runs on until ``max_arc_steps``, so this
        can lie well past ``traced_u_mm``; it is not used for any other field.
    solver_steps
        Number of arc steps the solver took.
    energy_barrier_n_mm
        Signed work (N·mm) along the traced branch from rest to its first
        post-peak force-zero crossing, or None.
    n_negative_stiffness_steps
        Number of arc-steps where the load factor decreases.
    converged
        True iff the arc-length solve converged throughout the trace.
    n_nodes
        Number of FE nodes in the lowered model (0 if lowering failed).
    failure_reason
        Empty string on success; diagnostic on the first failure.
    notes
        Tuple of diagnostic / fidelity NON-CLAIM strings.
    """

    has_snap_through: bool
    snap_through_force_n: float | None
    second_stable_u_mm: float | None
    energy_barrier_n_mm: float | None
    n_negative_stiffness_steps: int
    converged: bool
    n_nodes: int
    failure_reason: str
    notes: tuple[str, ...]
    second_state_stability: str = "unresolved"
    second_state_min_eigenvalue: float | None = None
    max_path_stress_mpa: float | None = None
    max_path_stress_u_mm: float | None = None
    path_stress_limit_mpa: float | None = None
    trace_end: str = ""
    traced_u_mm: float | None = None
    solver_end_u_mm: float | None = None
    solver_steps: int | None = None
    bistable_result: str = "unresolved"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dict.  No Inf/NaN values; None → ``null``."""

        def _safe(v: float | None) -> float | None:
            if v is None:
                return None
            v = float(v)
            return v if math.isfinite(v) else None

        return {
            "has_snap_through": self.has_snap_through,
            "snap_through_force_n": _safe(self.snap_through_force_n),
            "second_stable_u_mm": _safe(self.second_stable_u_mm),
            "bistable_result": self.bistable_result,
            "second_state_stability": self.second_state_stability,
            "second_state_min_eigenvalue": _safe(self.second_state_min_eigenvalue),
            "max_path_stress_mpa": _safe(self.max_path_stress_mpa),
            "max_path_stress_u_mm": _safe(self.max_path_stress_u_mm),
            "path_stress_limit_mpa": _safe(self.path_stress_limit_mpa),
            "trace_end": self.trace_end,
            "traced_u_mm": _safe(self.traced_u_mm),
            "solver_end_u_mm": _safe(self.solver_end_u_mm),
            "solver_steps": self.solver_steps,
            "energy_barrier_n_mm": _safe(self.energy_barrier_n_mm),
            "n_negative_stiffness_steps": self.n_negative_stiffness_steps,
            "converged": self.converged,
            "n_nodes": self.n_nodes,
            "failure_reason": self.failure_reason,
            "notes": list(self.notes),
            "tier": "research / credible-template — BEAM/arc-length fidelity ONLY",
        }


def _second_unloaded_crossing(
    verdict: BistableVerdict, output_index: int,
) -> tuple[int, float, float] | None:
    """Find the full-field interpolation bracket matching the branch metric."""
    target = verdict.second_stable_u_mm
    if target is None:
        return None

    ar = verdict.arc_length_result
    best = None
    closest_error = math.inf
    for i, (l0, l1) in enumerate(zip(ar.lambda_trajectory, ar.lambda_trajectory[1:])):
        if (l0 < 0.0 <= l1) or (l0 <= 0.0 < l1):
            weight = -l0 / (l1 - l0)
            u0 = float(ar.trajectory[i][output_index])
            u1 = float(ar.trajectory[i + 1][output_index])
            output_u = u0 + weight * (u1 - u0)
            error = abs(output_u - target)
            if error < closest_error:
                best = (i, weight, output_u)
                closest_error = error
    return best


def _second_state_stability(
    lowered: LoweredModel,
    verdict: BistableVerdict,
    crossing: tuple[int, float, float] | None,
) -> tuple[str, float | None]:
    """Refine the crossing at zero load and classify its free tangent."""
    if not verdict.converged or crossing is None:
        return "unresolved", None

    ar = verdict.arc_length_result
    i, weight, _ = crossing
    step = ar.trajectory[i + 1] - ar.trajectory[i]
    interpolated = ar.trajectory[i] + weight * step
    displacement = interpolated.copy()
    fixed = {ar.dof_map[node][axis] for node, axis in lowered.fixed_dofs}
    free = [axis for axis in range(len(displacement)) if axis not in fixed]
    if not free:
        return "unresolved", None
    block = np.ix_(free, free)
    step_size = float(np.linalg.norm(step))
    resolution = float(SOLVER_CONSTANTS["noise_floor_du_mm"])

    try:
        for _ in range(8):
            force, tangent = corotational_internal_force_and_tangent(lowered.model, displacement)
            free_tangent = tangent[block]
            correction = np.linalg.solve(free_tangent, force[free])
            # Test the correction, not the force. With rigid parts the force left by
            # rounding alone can stay above any fixed limit (see SOLVER_CONSTANTS).
            if np.max(np.abs(correction)) <= resolution:
                eigenvalues = np.linalg.eigvalsh(free_tangent)
                if not np.all(np.isfinite(eigenvalues)):
                    break
                lowest = float(eigenvalues[0])
                tolerance = len(free) * np.finfo(float).eps * max(1.0, float(np.max(np.abs(eigenvalues))))
                if abs(lowest) <= tolerance:
                    return "unresolved", lowest
                return ("stable" if lowest > 0 else "unstable"), lowest
            displacement[free] -= correction
            # Keep Newton on the interpolated branch, away from other unloaded equilibria.
            if not np.all(np.isfinite(displacement)) or np.linalg.norm(displacement - interpolated) > step_size:
                break
    except (LinearSolveError, np.linalg.LinAlgError):
        pass
    return "unresolved", None


def _second_state(
    lowered: LoweredModel, verdict: BistableVerdict, output_index: int,
) -> tuple[tuple[int, float, float] | None, str, float | None]:
    """Choose the second unloaded state: ``(crossing, stability, eigenvalue)``.

    The path can return to zero load at an unstable state and pass a stable one
    later. Take the first stable return, then the first unresolved one, then the
    first unstable one.
    """
    first = _second_unloaded_crossing(verdict, output_index)
    if not verdict.converged or first is None:
        return first, "unresolved", None
    ar = verdict.arc_length_result
    crossings = [first]
    for i in range(first[0] + 1, len(ar.trajectory) - 1):
        l0, l1 = ar.lambda_trajectory[i], ar.lambda_trajectory[i + 1]
        if l0 < 0.0 <= l1:
            weight = -l0 / (l1 - l0)
            state = ar.trajectory[i] + weight * (ar.trajectory[i + 1] - ar.trajectory[i])
            # A path that closes on itself comes back to rest, which is not a second state.
            if np.linalg.norm(state) > np.linalg.norm(ar.trajectory[i + 1] - ar.trajectory[i]):
                crossings.append((i, weight, float(state[output_index])))
    states = [(c, *_second_state_stability(lowered, verdict, c)) for c in crossings]
    return min(states, key=lambda s: ("stable", "unresolved", "unstable").index(s[1]))


def _bistable_result(verdict: BistableVerdict, stability: str) -> str:
    """The ``bistable_result`` value, see :class:`BistableToggleVerdict`."""
    if not verdict.converged:
        return "unresolved"
    if verdict.second_stable_u_mm is None or stability == "unstable":
        return "not_found_within_limits"
    return "bistable" if stability == "stable" else "unresolved"


_UNSTABLE_NOTE = (
    "This does not show that the design is not bistable: the trace follows one path to a "
    "finite length. Raise max_arc_steps, or in Python lower arc_length_ds, to look further."
)


def _path_stresses(model, arc_length_result, last: int) -> list[float]:
    """Largest bending + |axial| stress (MPa) at each traced state 0..last.

    The sampler leaves out rigid stubs, so this covers the flexure elements.
    """
    return [
        max(
            (s.max_bending_stress_proxy_mpa + abs(s.axial_stress_proxy_mpa)
             for s in sample_element_stresses(model, arc_length_result, i)),
            default=0.0,
        )
        for i in range(last + 1)
    ]


def _path_report(
    comp: Composition,
    lowered: LoweredModel,
    verdict: BistableVerdict,
    crossing: tuple[int, float, float] | None,
    max_arc_steps: int,
) -> dict[str, Any]:
    """Peak stress along the trace, and where and why the trace ended."""
    from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa  # noqa: PLC0415

    ar = verdict.arc_length_result
    if not ar.trajectory:
        return {}
    axis = ar.dof_map[lowered.input_dof[0]][1]
    final = len(ar.trajectory) - 1
    solver_end_u = float(ar.trajectory[final][axis])
    # The reported trace ends where trace_end says: at the second unloaded state
    # when it was reached, even if the solver ran on past it, otherwise at the
    # last solver sample. The stress range and traced_u_mm both use that end.
    if verdict.converged and verdict.second_stable_u_mm is not None:
        end = "second_unloaded_state"
        if crossing is not None:
            # Include the state just past the crossing, so the bracket is covered.
            last, end_u = crossing[0] + 1, float(crossing[2])
        else:
            target = verdict.second_stable_u_mm
            last = min(range(final + 1), key=lambda i: abs(float(ar.trajectory[i][axis]) - target))
            end_u = float(target)
    else:
        end = "step_budget" if verdict.converged and final >= max_arc_steps else "solver"
        last, end_u = final, solver_end_u
    stresses = _path_stresses(lowered.model, ar, last)
    peak = int(np.argmax(stresses))
    return {
        "max_path_stress_mpa": stresses[peak],
        "max_path_stress_u_mm": float(ar.trajectory[peak][axis]),
        "path_stress_limit_mpa": _stress_ceiling_mpa(comp),
        "trace_end": end,
        "traced_u_mm": end_u,
        "solver_end_u_mm": solver_end_u,
        "solver_steps": final,
    }


def verify_bistable(
    comp: Composition,
    *,
    arc_length_ds: float = 0.12,
    max_arc_steps: int = 240,
    max_iter: int = 45,
) -> BistableToggleVerdict:
    """Verify the bistable over-center response of a builder composition.

    Procedure
    ---------
    1. Lower ``comp`` to its coupled ``NonlinearModel`` via
       :func:`~flexure_designer_gen3.builder.lowering.lower_composition_to_model`.
    2. Drive the apex/input node DOWNWARD (−y) over center and run
       :func:`~flexure_designer_gen3.nonlinear_bistable_stroke.verify_bistable_response`
       (Crisfield arc-length continuation) on the lowered model.
    3. Wrap the figures of merit in a frozen :class:`BistableToggleVerdict`.

    Parameters
    ----------
    comp
        A builder :class:`~flexure_designer_gen3.builder.composition.Composition`
        (typically from :func:`build_bistable_toggle`).
    arc_length_ds
        Crisfield arc-length step (mm).  Default 0.12 mm — fine enough to
        resolve the over-center limit point of the default V-truss.
    max_arc_steps, max_iter
        Continuation step / corrector iteration budgets.  Default
        ``max_arc_steps=240`` traces the default ``n_seg=16`` toggle through
        the limit point and on to a second unloaded equilibrium (the finer the
        mesh, the shorter each arc step, so more steps are needed to reach the
        crossing; a coarser ``n_seg=8`` toggle reaches it in ~95 steps).
        The trace length depends on this budget only, not on the input anchor's
        declared stroke. ``trace_end`` is ``"step_budget"`` when it is too small.

    Returns
    -------
    BistableToggleVerdict

    Notes
    -----
    Fail-closed: if lowering fails (e.g. disconnected composition,
    unregistered module), returns a verdict with ``has_snap_through=False`` and
    a descriptive note — it does NOT propagate the exception to the caller.
    This mirrors the fail-safe contract of ``verify_buckling``.

    NON-CLAIMS: BEAM / arc-length fidelity ONLY (no realized-continuum
    snap-through validation); over-center bistables are textbook
    (novel-to-tool, not novel-to-field).  See the module docstring.
    """
    # ---- Step 1: lower the composition ------------------------------------
    try:
        lowered = lower_composition_to_model(comp)
    except Exception as exc:  # noqa: BLE001 — fail-closed, mirror verify_buckling
        return BistableToggleVerdict(
            has_snap_through=False,
            snap_through_force_n=None,
            second_stable_u_mm=None,
            energy_barrier_n_mm=None,
            n_negative_stiffness_steps=0,
            converged=False,
            n_nodes=0,
            failure_reason=f"Lowering failed: {exc}",
            notes=(
                f"Lowering failed: {exc}. verify_bistable cannot proceed without "
                "a valid FE model.",
                _FIDELITY_NOTE,
            ),
        )

    model = lowered.model
    n_nodes = len(model.nodes)
    in_node = lowered.input_dof[0]

    if not in_node:
        return BistableToggleVerdict(
            has_snap_through=False,
            snap_through_force_n=None,
            second_stable_u_mm=None,
            energy_barrier_n_mm=None,
            n_negative_stiffness_steps=0,
            converged=False,
            n_nodes=n_nodes,
            failure_reason="No input anchor resolved on the lowered model.",
            notes=(
                "No input anchor resolved — declare an 'input' anchor at the apex.",
                _FIDELITY_NOTE,
            ),
        )

    # ---- Step 2: arc-length the over-center snap (drive apex DOWN, −y) -----
    try:
        v = verify_bistable_response(
            model,
            loads_ref={in_node: (0.0, -1.0, 0.0)},
            fixed_dofs=lowered.fixed_dofs,
            output_dof=None,
            arc_length_ds=arc_length_ds,
            max_arc_steps=max_arc_steps,
            max_iter=max_iter,
        )
    except Exception as exc:  # noqa: BLE001 — fail-closed
        return BistableToggleVerdict(
            has_snap_through=False,
            snap_through_force_n=None,
            second_stable_u_mm=None,
            energy_barrier_n_mm=None,
            n_negative_stiffness_steps=0,
            converged=False,
            n_nodes=n_nodes,
            failure_reason=f"verify_bistable_response failed: {exc}",
            notes=(f"verify_bistable_response raised: {exc}.", _FIDELITY_NOTE),
        )

    # ---- Step 3: wrap the verdict -----------------------------------------
    stability, eigenvalue = "unresolved", None
    crossing = None
    if v.converged and v.second_stable_u_mm is not None:
        crossing, stability, eigenvalue = _second_state(
            lowered, v, v.arc_length_result.dof_map[in_node][1])
    path = _path_report(comp, lowered, v, crossing, max_arc_steps)
    notes = [v.failure_reason or "ok"]
    if path.get("trace_end") == "step_budget":
        notes.append(
            f"The trace used its {max_arc_steps} arc steps at {path['traced_u_mm']:.2f} mm "
            "without reaching a second unloaded state. Raise max_arc_steps to trace further."
        )
    if stability == "unstable":
        notes.append(f"The second unloaded state found is unstable. {_UNSTABLE_NOTE}")
    return BistableToggleVerdict(
        has_snap_through=v.has_snap_through,
        snap_through_force_n=v.snap_through_force_n,
        second_stable_u_mm=v.second_stable_u_mm if crossing is None else crossing[2],
        energy_barrier_n_mm=v.energy_barrier_n_mm,
        n_negative_stiffness_steps=len(v.negative_stiffness_steps),
        converged=v.converged,
        n_nodes=n_nodes,
        failure_reason=v.failure_reason,
        notes=(*notes, _FIDELITY_NOTE),
        second_state_stability=stability,
        second_state_min_eigenvalue=eigenvalue,
        bistable_result=_bistable_result(v, stability),
        **path,
    )


def compute_bistable_states(
    comp: Composition,
    *,
    arc_length_ds: float = 0.12,
    max_arc_steps: int = 240,
    max_iter: int = 45,
) -> dict:
    """Beam geometry of rest and a second unloaded equilibrium, for visualization.

    Runs the same arc-length continuation as :func:`verify_bistable`, then recovers the
    full deformed node field at the second unloaded equilibrium from the trajectory (which
    the scalar verdict discards) and returns rest + snapped beam polylines, the
    force-displacement curve, and the local stability check.

    Returns a JSON-safe dict::

        {"has_snap": bool,
         "rest":    [[[x,y],[x,y]], ...],   # one segment per beam element (undeformed)
         "snapped": [[[x,y],[x,y]], ...] | None,   # at the second equilibrium (TRUE scale)
         "fd_curve": [[output_disp_mm, force_n], ...],
         "metrics": {snap_through_force_n, second_stable_u_mm, energy_barrier_n_mm,
                     has_snap_through, bistable_result, second_state_stability,
                     second_state_min_eigenvalue,
                     max_path_stress_mpa, max_path_stress_u_mm, path_stress_limit_mpa,
                     trace_end, traced_u_mm, solver_end_u_mm, solver_steps},
         "note": str}

    A lowering/continuation failure or a trace without a second unloaded state returns
    ``has_snap=False`` with ``snapped=None`` (rest geometry still provided when available)
    and a descriptive note — never raises. BEAM/arc-length fidelity only (see module
    docstring); the snapped shape is the real over-center solution, NOT exaggerated.
    """
    out: dict = {"has_snap": False, "rest": [], "snapped": None,
                 "fd_curve": [], "metrics": {
                     "bistable_result": "unresolved",
                     "second_state_stability": "unresolved",
                     "second_state_min_eigenvalue": None,
                 }, "note": ""}
    try:
        lowered = lower_composition_to_model(comp)
    except Exception as exc:  # noqa: BLE001 — fail-closed
        out["note"] = f"Lowering failed: {exc}"
        return out
    model = lowered.model
    nodes = {n.name: n for n in model.nodes}
    out["rest"] = [[[nodes[e.node_a].x_mm, nodes[e.node_a].y_mm],
                    [nodes[e.node_b].x_mm, nodes[e.node_b].y_mm]] for e in model.elements]

    in_node = lowered.input_dof[0]
    if not in_node:
        out["note"] = "No input anchor resolved — declare an 'input' anchor at the apex."
        return out
    try:
        v = verify_bistable_response(
            model,
            loads_ref={in_node: (0.0, -1.0, 0.0)},
            fixed_dofs=lowered.fixed_dofs,
            output_dof=None,
            arc_length_ds=arc_length_ds,
            max_arc_steps=max_arc_steps,
            max_iter=max_iter,
        )
    except Exception as exc:  # noqa: BLE001 — fail-closed
        out["note"] = f"continuation failed: {exc}"
        return out

    ar = v.arc_length_result
    out["metrics"].update({
        "snap_through_force_n": v.snap_through_force_n,
        "second_stable_u_mm": v.second_stable_u_mm,
        "energy_barrier_n_mm": v.energy_barrier_n_mm,
        "has_snap_through": v.has_snap_through,
        "bistable_result": _bistable_result(v, "unresolved"),
    })
    # Force-displacement curve: output-DOF displacement vs force (ref load = 1 N → λ is N).
    if in_node in ar.dof_map and ar.trajectory:
        oy = ar.dof_map[in_node][1]
        out["fd_curve"] = [[float(u[oy]), float(lam)]
                           for u, lam in zip(ar.trajectory, ar.lambda_trajectory)]

    if not v.converged:
        out["metrics"].update(_path_report(comp, lowered, v, None, max_arc_steps))
        out["note"] = "The equilibrium trace did not converge. Bistability is unresolved."
        return out
    if not v.has_snap_through or v.second_stable_u_mm is None or not ar.trajectory:
        path = _path_report(comp, lowered, v, None, max_arc_steps)
        out["metrics"].update(path)
        out["note"] = "No second unloaded equilibrium found within the traced range."
        if path.get("trace_end") == "step_budget":
            out["note"] += (f" The trace used its {max_arc_steps} arc steps at "
                            f"{path['traced_u_mm']:.2f} mm. Raise max_arc_steps to trace further.")
        return out

    # Keep the plotted shape on the same interpolated crossing as the legacy metric.
    oy = ar.dof_map[in_node][1]
    target = v.second_stable_u_mm
    lam = ar.lambda_trajectory
    traj = ar.trajectory
    crossing, stability, eigenvalue = _second_state(lowered, v, oy)
    if crossing is not None:
        target = crossing[2]
    out["metrics"].update(
        second_stable_u_mm=target,
        bistable_result=_bistable_result(v, stability),
        second_state_stability=stability,
        second_state_min_eigenvalue=eigenvalue,
        **_path_report(comp, lowered, v, crossing, max_arc_steps),
    )

    if crossing is None:
        # No clean λ=0 crossing found — fall back to the nearest traced sample and SAY SO.
        idx = min(range(len(traj)), key=lambda i: abs(float(traj[i][oy]) - target))
        u = traj[idx]
        out["second_state_provenance"] = {
            "mode": "nearest_traced_sample", "idx": idx,
            "lambda_n": float(lam[idx]), "output_u_mm": float(traj[idx][oy]),
        }
    else:
        i, w, u_out = crossing
        u = traj[i] + w * (traj[i + 1] - traj[i])  # full interpolated nodal field at λ=0
        out["second_state_provenance"] = {
            "mode": "interpolated_zero_load_crossing", "bracket": [i, i + 1],
            "weight": float(w), "lambda_n": 0.0, "output_u_mm": float(u_out),
        }

    def _deformed(nm: str) -> list[float]:
        ix, iy, _ = ar.dof_map[nm]
        return [nodes[nm].x_mm + float(u[ix]), nodes[nm].y_mm + float(u[iy])]

    out["snapped"] = [[_deformed(e.node_a), _deformed(e.node_b)] for e in model.elements]
    out["has_snap"] = True
    if stability == "unstable":
        out["note"] = ("The second unloaded equilibrium is unstable in the in-plane beam model. "
                       + _UNSTABLE_NOTE)
    elif stability == "unresolved":
        out["note"] = "Stability of the second unloaded equilibrium is unresolved."
    else:
        out["note"] = "ok"
    return out
