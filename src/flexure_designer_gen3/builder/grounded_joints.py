"""Small-displacement Freeform frame with ideal grounded joints (#29)."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from decimal import Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from math import hypot, isclose, isfinite, sqrt
from numbers import Real
from typing import Any, Literal

import numpy as np
from scipy.linalg import qr, solve_triangular

from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearModel, NonlinearNode
from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_linear_solve import (
    LinearSolveError,
    _build_dof_map,
)

from .composition import Composition
from .freeform_seed import validated_frame
from .lowering import _SNAP_TOL_MM

_AXES: dict[str, tuple[Literal["x", "y", "rz"], ...]] = {
    "clamp": ("x", "y", "rz"),
    "pin": ("x", "y"),
    "slider_x": ("y", "rz"),
    "slider_y": ("x", "rz"),
    "pin_slot_x": ("y",),
    "pin_slot_y": ("x",),
}


def _merge_uniform_spans(model: NonlinearModel, keep: set[str]) -> NonlinearModel:
    """Eliminate unloaded subdivisions before assembling the linear system.

    A straight uniform Euler-Bernoulli span under end loads has cubic transverse
    displacement. One element reproduces its exact end stiffness. Retaining
    finely spaced interior nodes instead can amplify roundoff in rail travel.
    """
    degree = Counter(n for e in model.elements for n in (e.node_a, e.node_b))
    nodes: dict[str, NonlinearNode] = {n.name: n for n in model.nodes}
    elements: list[CorotationalBeamElement] = []
    removed: set[str] = set()
    for e in model.elements:
        joint = e.node_a
        if elements and joint not in keep and degree[joint] == 2:
            prev = elements[-1]
            if (
                prev.node_b == joint
                and prev.family == e.family == "blade"
                and prev.E_mpa == e.E_mpa
                and prev.area_mm2 == e.area_mm2
                and prev.inertia_mm4 == e.inertia_mm4
            ):
                a, b, c = nodes[prev.node_a], nodes[joint], nodes[e.node_b]
                dx, dy = b.x_mm - a.x_mm, b.y_mm - a.y_mm
                ex, ey = c.x_mm - b.x_mm, c.y_mm - b.y_mm
                dot = dx * ex + dy * ey
                if dot > 0 and abs(dx * ey - dy * ex) <= 1e-12 * dot:
                    removed.add(joint)
                    elements[-1] = replace(prev, node_b=e.node_b, length_mm=hypot(dx + ex, dy + ey))
                    continue
        elements.append(e)
    return replace(
        model,
        elements=tuple(elements),
        nodes=tuple(n for n in model.nodes if n.name not in removed),
    )


def _precise_residual(target: np.ndarray, matrix: np.ndarray, vector: np.ndarray) -> np.ndarray:
    """Compute target - matrix @ vector with extra precision for cancellation."""
    with localcontext(Context(prec=50, traps=[InvalidOperation, DivisionByZero, Overflow])):
        residual = []
        for expected, row in zip(target, matrix, strict=True):
            value = Decimal.from_float(float(expected))
            # Only a handful of terms contribute to each beam strain.
            for index in np.flatnonzero(row):
                value -= Decimal.from_float(float(row[index])) * Decimal.from_float(
                    float(vector[index])
                )
            residual.append(float(value))
    return np.asarray(residual)


def _strain_matrix(model: NonlinearModel, dofs: dict[str, tuple[int, int, int]]) -> np.ndarray:
    """Factor beam stiffness as B.T @ B without forming the normal equations."""
    nodes = {n.name: n for n in model.nodes}
    matrix = np.zeros((3 * len(model.elements), 3 * len(nodes)))
    for i, e in enumerate(model.elements):
        a, b = nodes[e.node_a], nodes[e.node_b]
        dx, dy = b.x_mm - a.x_mm, b.y_mm - a.y_mm
        length = hypot(dx, dy)
        if length <= 0:
            raise LinearSolveError("Zero-length beam")
        cosine, sine = dx / length, dy / length
        axial = sqrt(e.E_mpa * e.area_mm2 / length)
        bend = sqrt(e.E_mpa * e.inertia_mm4 / length)
        shear = sqrt(12) * bend / length
        rotation = sqrt(3) * bend
        # Axial extension, relative end rotation, and chord rotation
        # relative to mean end rotation (Euler-Bernoulli bending energy).
        local = np.array(
            [
                [-axial, 0, 0, axial, 0, 0],
                [0, 0, -bend, 0, 0, bend],
                [0, shear, rotation, 0, -shear, rotation],
            ]
        )
        cols = dofs[e.node_a] + dofs[e.node_b]
        transform = np.array(
            [
                [cosine, sine, 0, 0, 0, 0],
                [-sine, cosine, 0, 0, 0, 0],
                [0, 0, 1, 0, 0, 0],
                [0, 0, 0, cosine, sine, 0],
                [0, 0, 0, -sine, cosine, 0],
                [0, 0, 0, 0, 0, 1],
            ]
        )
        matrix[3 * i : 3 * i + 3, cols] = local @ transform
    return matrix


def joint_response(
    comp: Composition, *, supports: Mapping[str, str], force_n: float
) -> dict[str, Any]:
    """Apply one signed input load. Specify every mount by ID, leaving the design intact.

    A pin releases rotation. A slider releases only translation along its named
    world axis. A pin in a slot releases both rotation and travel along that axis.
    Reactions act on the frame, with positive moments counterclockwise.
    """
    if isinstance(force_n, bool) or not isfinite(force_n):
        raise ValueError("Provide a finite force in N.")
    if len({a.id for a in comp.anchors}) != len(comp.anchors):
        raise ValueError("Anchor IDs must be unique.")
    mounts = {a.id: a for a in comp.anchors if a.role == "mount"}
    if set(supports) != set(mounts):
        raise ValueError("Specify exactly one support for each mount ID.")
    if any(kind not in _AXES for kind in supports.values()):
        raise ValueError(f"Choose a support from {', '.join(_AXES)}.")
    anchors = tuple(
        replace(a, pin_dofs=_AXES[supports[a.id]]) if a.role == "mount" else a for a in comp.anchors
    )
    frame = validated_frame(replace(comp, anchors=anchors))
    model = frame.model
    if get_pivot_grounded_dofs(model) or get_pivot_moment_springs(model):
        raise ValueError("Additional pivot grounding prevents named support reactions.")

    # Only constrained nodes can carry a mount reaction. Do not assign a shared
    # reaction to two mounts or guess between nearby constrained nodes.
    fixed_nodes = {name for name, _ in frame.fixed_dofs}
    model = _merge_uniform_spans(model, fixed_nodes | {frame.input_dof[0], frame.output_dof[0]})
    nodes: dict[str, str] = {}
    for key, mount in mounts.items():
        matches = [
            n.name
            for n in model.nodes
            if n.name in fixed_nodes
            and hypot(n.x_mm - mount.x_mm, n.y_mm - mount.y_mm) <= _SNAP_TOL_MM
        ]
        if len(matches) != 1 or matches[0] in nodes.values():
            raise ValueError("Each mount must resolve to a distinct support node.")
        nodes[key] = matches[0]

    try:
        dofs = _build_dof_map(model)
        strain = _strain_matrix(model, dofs)
        free = np.ones(strain.shape[1], dtype=bool)
        for node, axis in frame.fixed_dofs:
            free[dofs[node][axis]] = False
        drive, axis = frame.input_dof
        output, direction = frame.output_dof
        load = np.zeros(len(free))
        load[dofs[drive][axis]] = force_n
        u = np.zeros(len(free))
        # QR avoids squaring the condition number when stiff links meet thin blades.
        q, r = qr(strain[:, free], mode="economic")
        if r.shape[0] < r.shape[1] or np.linalg.matrix_rank(r) < r.shape[1]:
            raise LinearSolveError("Unrestrained frame")
        stress = solve_triangular(r, load[free], trans="T")
        u[free] = solve_triangular(r, stress)
        # Refine equilibrium and compatibility separately. Reusing the QR
        # factors avoids forming K when rigid links amplify cancellation.
        internal = q @ stress
        # A second correction also resolves the smaller axial motion
        # of symmetric slotted supports on rigid-sided frames.
        for _ in range(2):
            imbalance = _precise_residual(load[free], strain[:, free].T, internal)
            mismatch = _precise_residual(internal, strain, u)
            correction = solve_triangular(r, imbalance, trans="T")
            projected = q.T @ mismatch
            u[free] += solve_triangular(r, correction + projected)
            internal += q @ (correction + projected) - mismatch
        reactions = strain.T @ internal - load
    except (LinearSolveError, np.linalg.LinAlgError, ValueError) as exc:
        raise ValueError("Cannot solve the supported frame. Check for free motion.") from exc
    if not np.isfinite(u).all() or not np.isfinite(reactions).all():
        raise ValueError("Non-finite joint response.")

    results = {}
    for key, name in nodes.items():
        x, y, rz = dofs[name]
        results[key] = {
            "kind": supports[key],
            "x_mm": float(u[x]),
            "y_mm": float(u[y]),
            "rotation_rad": float(u[rz]),
            "fx_n": 0.0 if free[x] else float(reactions[x]),
            "fy_n": 0.0 if free[y] else float(reactions[y]),
            "moment_n_mm": 0.0 if free[rz] else float(reactions[rz]),
        }
    return {
        "force_n": float(force_n),
        "input_mm": float(u[dofs[drive][axis]]),
        "output_mm": float(u[dofs[output][direction]]),
        "supports": results,
    }


def rail_travel(
    comp: Composition,
    *,
    supports: Mapping[str, str],
    force_n: float,
    limits_mm: Mapping[str, tuple[float, float]],
) -> dict[str, Any]:
    """Ramp from zero to a signed load, stopping at first rail-end contact.

    Each pair gives nonnegative available travel toward negative and positive
    world coordinates, respectively. Omitted rails have unlimited travel.
    """
    if not limits_mm:
        raise ValueError("Specify travel allowances for at least one rail.")
    for key, pair in limits_mm.items():
        if supports.get(key) not in ("slider_x", "slider_y", "pin_slot_x", "pin_slot_y"):
            raise ValueError(f"{key} must name a slider or pin in a slot.")
        if (
            not isinstance(pair, (tuple, list))
            or len(pair) != 2
            or any(
                isinstance(v, bool) or not isinstance(v, Real) or not isfinite(v) or v < 0
                for v in pair
            )
        ):
            raise ValueError(f"Provide two finite nonnegative travel allowances for {key}.")

    response = joint_response(comp, supports=supports, force_n=force_n)
    force_n = float(force_n)
    # Before contact all displacements are proportional to the applied load.
    # Rotating a frame can leave a residual along a stationary rail. Scale
    # the noise floor with translations only, so tiny loads remain meaningful.
    scale = max(abs(response["input_mm"]), abs(response["output_mm"]))
    for support in response["supports"].values():
        scale = max(scale, abs(support["x_mm"]), abs(support["y_mm"]))
    fractions = {}
    for key, (negative, positive) in limits_mm.items():
        axis = supports[key][-1]
        travel = response["supports"][key][f"{axis}_mm"]
        if abs(travel) <= 1e-6 * scale:
            continue
        # A NumPy scalar can round travel to float32 during comparison.
        allowance = float(positive if travel > 0 else negative)
        if abs(travel) >= allowance or isclose(abs(travel), allowance, rel_tol=1e-12):
            fractions[key] = allowance / abs(travel)

    first = min(fractions.values(), default=1.0)
    if first < 1:
        response = joint_response(comp, supports=supports, force_n=force_n * first)
    return {
        "requested_force_n": force_n,
        "contacts": [key for key, f in fractions.items() if isclose(f, first, rel_tol=1e-12)],
        "response": response,
    }
