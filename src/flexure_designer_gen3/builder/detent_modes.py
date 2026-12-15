"""In-plane stability of the detent's two-row rigid shuttles."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np

from ..nonlinear_corotational import corotational_internal_force_and_tangent
from ..nonlinear_linear_solve import _build_dof_map
from .force_design import _FAILURES, Sample, Trace

if TYPE_CHECKING:
    from .detent import Point, _Response


class _HalfBlade:
    """Keep the original clamped left blade and its solved displacement field."""

    def __init__(self, trace: Trace):
        apex = trace.model.input_port
        x_apex = next(n.x_mm for n in trace.model.nodes if n.name == apex)
        nodes = tuple(n for n in trace.model.nodes if n.x_mm <= x_apex)
        names = {n.name for n in nodes}
        elements = tuple(e for e in trace.model.elements if e.node_a in names and e.node_b in names)
        self.model = replace(trace.model, nodes=nodes, elements=elements)
        self.source = np.array([i for n in nodes for i in trace.dofs[n.name]])
        self.interior = np.flatnonzero(np.isin(self.source, trace.free))
        self.tip = np.array(_build_dof_map(self.model)[apex])

    def endpoint(self, sample: Sample) -> tuple[np.ndarray, np.ndarray]:
        force, tangent = corotational_internal_force_and_tangent(self.model, sample.u[self.source])
        interior, tip = self.interior, self.tip
        # Relax the clamped blade's interior while prescribing the three tip DOFs.
        coupling = tangent[np.ix_(interior, tip)]
        condensed = tangent[np.ix_(tip, tip)] - coupling.T @ np.linalg.solve(
            tangent[np.ix_(interior, interior)], coupling
        )
        return force[tip], condensed


def _shuttle_tangent(
    force: np.ndarray, tangent: np.ndarray, spacing_mm: float, shuttle_mm: float
) -> np.ndarray:
    """Transform the four tip tangents to centre translation and rotation."""
    result = np.zeros((3, 3))
    for side in (-1, 1):
        x = side * shuttle_mm / 2
        # Reflect the left blade on the right, reversing horizontal force and moment.
        reflection = np.array([-side, 1, -side])
        endpoint = reflection * tangent * reflection[:, None]
        reaction = reflection * force
        for z in (-spacing_mm / 2, spacing_mm / 2):
            jacobian = np.array([[1, 0, -z], [0, 1, x], [0, 0, 1]])
            result += jacobian.T @ endpoint @ jacobian
            # The tip position's second derivative in rotation is -(x, z).
            result[2, 2] -= reaction[:2] @ [x, z]
    return result


def _spring_penalty(thrust: float, length: float, arm: float) -> np.ndarray:
    """Bound the destabilising tangent of a pin-ended compressed spring per shuttle.

    In the lower shuttle's coordinates, the pin moves sideways by dx - arm*dtheta.
    The spring's lateral term is -P/L times the squared relative pin displacement.
    (a-b)^2 <= 2(a^2+b^2) gives independent conservative tests for both shuttles.
    Rotating each face also lengthens the spring by arm*dtheta^2/2.
    """
    lateral = np.array([1.0, 0.0, -arm])
    return (2 * thrust / length) * np.outer(lateral, lateral) + np.diag([0, 0, thrust * arm])


def assess_modes(
    response: _Response,
    points: Sequence[Point],
    *,
    spacing_mm: float,
    shuttle_mm: float,
    opening_mm: float | None = None,
) -> dict:
    """Check released lateral and rotational modes on the sampled working stroke.

    The external drive acts through the centre. With an opening, account for a
    compressed spring pinned to the two facing edges. Without one, return the
    bare blade stiffness for comparison. Reflection separates vertical motion
    from lateral and rotational modes on the symmetric branch.
    """
    result = {
        "stable": False,
        "min_lateral_n_mm": None,
        "min_rotation_nmm_rad": None,
        "critical_q_mm": None,
        "samples": 0,
        "reason": "",
    }
    if not np.all(np.isfinite([spacing_mm, shuttle_mm])) or min(spacing_mm, shuttle_mm) < 0:
        return {**result, "reason": "The shuttle offsets are invalid."}
    if not points:
        return {**result, "reason": "The working stroke is unresolved."}

    trace = response.trace
    q_min = float(min(p.m - p.y for p in points))
    q_max = float(max(p.m + p.y for p in points))
    penalty = np.zeros((3, 3))
    if opening_mm is not None:
        if not np.isfinite(opening_mm) or opening_mm <= 0:
            return {**result, "reason": "The installed spring opening must be positive."}
        # Use the shortest spring and highest thrust over the sampled path.
        penalty = _spring_penalty(
            max(p.spring for p in points),
            opening_mm + 2 * min(p.m for p in points),
            spacing_mm / 2 + max(1.0, response.g.blade_t_mm),
        )
    half = _HalfBlade(trace)
    lateral = []
    rotation = []
    q = q_min
    try:
        # The two displacement ranges meet at the centre state. Use the existing
        # continuation grid within their union, including the exact stroke ends.
        trace.at(q_min)
        q = q_max
        trace.at(q_max)
        samples = sorted(
            (s for s in trace.samples.values() if q_min <= s.x <= q_max), key=lambda s: s.x
        )
        for sample in samples:
            q = sample.x
            result["samples"] += 1
            if not sample.held:
                raise ValueError("An internal blade mode is unstable.")
            force, tangent = half.endpoint(sample)
            # The reference trace uses 3 mm depth. Each row contributes half
            # of the total equivalent depth.
            shuttle = _shuttle_tangent(force, tangent, spacing_mm, shuttle_mm) * response.depth / 2
            shuttle -= penalty
            if not np.all(np.isfinite(shuttle)):
                raise ValueError("The shuttle tangent is non-finite.")
            k_lateral = float(shuttle[0, 0])
            lateral.append((k_lateral, q))
            if k_lateral > 0:
                k_rotation = float(shuttle[2, 2] - shuttle[2, 0] ** 2 / k_lateral)
                if not np.isfinite(k_rotation):
                    raise ValueError("The relaxed rotation tangent is non-finite.")
                rotation.append((k_rotation, q))
    except _FAILURES as exc:
        return {**result, "critical_q_mm": q, "reason": f"{exc} Carriage travel was {q:.4g} mm."}

    min_lateral, q_lateral = min(lateral)
    min_rotation, q_rotation = min(rotation, default=(None, None))
    q_critical = q_rotation
    reason = ""
    if min_lateral <= 1e-6:
        q_critical = q_lateral
        reason = "Positive lateral stiffness could not be established over the stroke."
    elif min_rotation <= 1e-6:
        reason = "Positive rotational stiffness could not be established over the stroke."
    return {
        **result,
        "stable": not reason,
        "min_lateral_n_mm": min_lateral,
        "min_rotation_nmm_rad": min_rotation,
        "critical_q_mm": q_critical,
        "reason": reason,
    }
