"""Small-displacement Freeform frame with ideal grounded joints (#29)."""

from collections.abc import Mapping
from dataclasses import replace
from math import hypot, isfinite
from typing import Any, Literal

import numpy as np
from scipy.linalg import cho_factor, cho_solve

from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, _assemble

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
        k, dofs, _ = _assemble(model, None)
        free = np.ones(len(k), dtype=bool)
        for node, axis in frame.fixed_dofs:
            free[dofs[node][axis]] = False
        drive, axis = frame.input_dof
        output, direction = frame.output_dof
        load = np.zeros(len(k))
        load[dofs[drive][axis]] = force_n
        u = np.zeros(len(k))
        factor = cho_factor(k[np.ix_(free, free)])
        u[free] = cho_solve(factor, load[free])
        reactions = k @ u - load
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
