"""Screen one-piece detent carriages with an external spring and midpoint drive.

Two equal, separated Vs per carriage share a rigid shuttle. On the symmetric
branch each carries half of the vertical force. Reuse the two-blade trace at
twice the real sheet depth and independently check the released shuttle modes.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite, pi

import numpy as np
from pydantic import Field

from ..nonlinear_stress_sampling import sample_element_stresses
from .detent import DetentGoal, ReferencePair, _reference, _report, _solve
from .detent_modes import assess_modes
from .detent_profile import build_profile, check_clearance
from .force_design import _FAILURES, _Fields


class Layout(_Fields):
    spacing_mm: float = Field(7, ge=0.25, le=50)
    shuttle_mm: float = Field(6, ge=1, le=50)
    opening_mm: float = Field(12, ge=0.1, le=100)
    margin_mm: float = Field(6, ge=0.1, le=50)
    frame_mm: float = Field(4, ge=1, le=30)
    clearance_mm: float = Field(0.4, gt=0, le=10)
    stress_mpa: float = Field(600, gt=0, le=5000)
    max_width_mm: float = Field(140, gt=0, le=400)
    max_depth_mm: float = Field(15, ge=0.5, le=30)
    stock_mm: float | None = Field(None, ge=0.5, le=30)


class PlateRequest(_Fields):
    goal: DetentGoal
    geometry: ReferencePair | None = None  # The single-row reference, before span compensation.
    layout: Layout = Layout()
    factor: float | None = Field(None, ge=1, le=3)


@dataclass
class _Snapshot:
    """The subset of a corotational history consumed by the stress sampler."""

    trajectory: list[np.ndarray]
    dof_map: dict


def _stress(response, points):
    # At imposed travel both N and M scale with depth, as do area and I.
    # Absolute axial + absolute bending gives the larger extreme fibre magnitude.
    trace = response.trace
    low = min(p.m - p.y for p in points)
    high = max(p.m + p.y for p in points)
    g = response.g
    return beam_stress(trace, low, high, g.depth_mm / 2, hypot(g.span_mm / 2, g.rise_mm))


def beam_stress(trace, low, high, sheet_mm, length):
    """Sample extreme fibres, and compare axial compression with a column estimate."""
    samples = [s for s in trace.samples.values() if low <= s.x <= high]
    history = _Snapshot([s.u for s in samples], trace.dofs)
    peak = -1.0
    for i, sample in enumerate(samples):
        for e in sample_element_stresses(trace.model, history, i):
            stress = e.axial_stress_proxy_mpa + e.max_bending_stress_proxy_mpa
            if not isfinite(stress):
                raise ValueError("Beam stress could not be resolved.")
            if stress > peak:
                peak, tip = stress, sample.x
    if peak < 0:
        raise ValueError("No blade stress samples on the working stroke.")
    # Check out-of-plane compression against even a fixed-fixed straight
    # column of the same length and actual sheet depth. This only rules out
    # grossly slender designs. It cannot certify 3D stability.
    modulus = trace.model.elements[0].E_mpa
    euler = pi**2 * modulus * sheet_mm**2 / (3 * length**2)
    dofs = np.array([trace.dofs[n.name][:2] for n in trace.model.nodes])
    xy = np.array([[n.x_mm, n.y_mm] for n in trace.model.nodes])
    nodes = {n.name: i for i, n in enumerate(trace.model.nodes)}
    a, b = np.array([(nodes[e.node_a], nodes[e.node_b]) for e in trace.model.elements]).T
    deformed = xy + np.array(history.trajectory)[:, dofs]
    relative = np.linalg.norm(deformed[:, a] - deformed[:, b], axis=2) / np.linalg.norm(
        xy[a] - xy[b], axis=1
    )
    compression = max(0.0, float(modulus * (1 - relative.min())))
    return {
        "stress_mpa": peak,
        "stress_q_mm": tip,
        "compression_mpa": compression,
        "euler_mpa": euler,
    }


def _screen(mesh, layout):
    _, points, response, _ = mesh
    modes = assess_modes(
        response,
        points,
        spacing_mm=layout.spacing_mm,
        shuttle_mm=layout.shuttle_mm,
        opening_mm=layout.opening_mm,
    )
    curve = [[p.y, p.force, p.m] for p in points]
    curve = [[-y, f * -1, m] for y, f, m in curve[:0:-1]] + curve
    gaps = check_clearance(response.g, layout, curve, response.shape_table())
    return {"modes": modes, "gap": gaps, **_stress(response, points)}


def _evaluate(reference, request, row):
    layout = request.layout
    factor = row["factor"]
    # For shallow leaves increasing length by s reduces stiffness approximately
    # as s^-3. Re-solve the actual longer beam rather than scaling the verdict.
    span = round(reference.span_mm * factor, 6)
    depth = layout.stock_mm or round(reference.depth_mm * factor**3 / 2, 6)
    width = span + layout.shuttle_mm + 2 * layout.frame_mm
    row.update(width_mm=width, depth_mm=depth, span_mm=span)
    if span > 200 or width > layout.max_width_mm:
        raise ValueError("Exceeds the span or plate width limit.")
    if not 0.5 <= depth <= layout.max_depth_mm:
        raise ValueError("Sheet depth outside the selected stock range.")
    g = reference.model_copy(update={"span_mm": span, "depth_mm": depth})
    profile = build_profile(g, layout)
    row["height_mm"] = profile.bounds[3] - profile.bounds[1]
    equivalent = g.model_copy(update={"depth_mm": 2 * depth})
    coarse = _solve(equivalent, 16)
    refined = _solve(equivalent, 32)
    result = _report(request.goal, g, coarse[0], refined)
    row.update(
        metrics=result["metrics"],
        coarse=_screen(coarse, layout),
        refined=_screen(refined, layout),
    )
    issues = [] if result["passed"] else [result["reason"]]
    for screen in (row["coarse"], row["refined"]):
        if not screen["modes"]["stable"]:
            issues.append(screen["modes"]["reason"] or "Unstable shuttle mode.")
        if not screen["gap"]["passed"]:
            issues.append(screen["gap"]["reason"] or "Insufficient clearance.")
        if screen["compression_mpa"] >= screen["euler_mpa"]:
            issues.append(
                "Compression reaches the out-of-plane Euler estimate. Increase sheet depth."
            )
        if screen["stress_mpa"] > layout.stress_mpa:
            issues.append("Beam stress exceeds the selected limit.")
    row["passed"] = not issues
    row["reason"] = " ".join(dict.fromkeys(issues)) or "Meets the sampled beam checks."
    return result, profile


def screen(request: PlateRequest):
    """Keep the first qualifying width, or the last computed diagnostic on failure."""
    reference = request.geometry or _reference(request.goal)
    report = {
        "reference": reference.model_dump(),
        "layout": request.layout.model_dump(),
        "attempts": [],
        "passed": False,
        "selected": None,
    }
    if request.factor is not None:
        factors = (request.factor,)
    elif request.layout.stock_mm is not None:
        # Invert the depth compensation for available stock. Clamp the span
        # to the editable range and let the original effort checks decide.
        estimated = (2 * request.layout.stock_mm / reference.depth_mm) ** (1 / 3)
        factors = (round(min(3.0, max(1.0, estimated)), 8),)
    else:
        factors = (1.0, 1.3, 1.6, 2.0)
    for factor in factors:
        row = {"factor": factor, "passed": False}
        report["attempts"].append(row)
        try:
            result, profile = _evaluate(reference, request, row)
        except _FAILURES as exc:
            row["reason"] = str(exc)
            continue
        report.update(
            selected=len(report["attempts"]) - 1,
            rings=[list(r.coords) for r in (profile.exterior, *profile.interiors)],
        )
        # Only a mechanically stable path may supply released states to the viewer.
        if all(
            row[k]["modes"]["stable"] and row[k]["compression_mpa"] < row[k]["euler_mpa"]
            for k in ("coarse", "refined")
        ):
            report["study"] = result
        else:
            report.pop("study", None)
        if row["passed"]:
            report["passed"] = True
            return report, profile
    return report, None
