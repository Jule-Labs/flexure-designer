"""One-piece, opposed, serial bistables. Positive travel points down.

The movable frame descends a, and the output rises z relative to the frame.
At fixed output y=a-z, the internal coordinate balances f(a)+f(z)=0.
The two cells are identical. Following the root near rest in the passive
cell gives the centre-connected path, with no spring or averaging link.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import cos, pi, sin
from typing import Literal

import numpy as np
from pydantic import Field, field_validator
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import brentq

from .detent_modes import _HalfBlade, _shuttle_tangent
from .detent_plate import beam_stress
from .force_design import _FAILURES, Geometry, Trace, _Fields


class Brief(_Fields):
    pitch_mm: float = Field(2, ge=0.6, le=6)
    tolerance_mm: float = Field(0.1, gt=0, le=2)
    effort_n: float = Field(8, ge=0.2, le=200)
    tolerance_n: float = Field(1.2, gt=0, le=100)
    hold_n: float = Field(1, ge=0, le=100)
    depth_mm: float = Field(3, ge=0.5, le=30)
    width_mm: float = Field(125, ge=20, le=400)
    height_mm: float = Field(110, ge=20, le=400)
    stress_mpa: float = Field(600, gt=0, le=3000)
    min_leaf_mm: float = Field(0.25, ge=0.1, le=3)
    clearance_mm: float = Field(0.5, ge=0.05, le=8)
    young_gpa: float = Field(200, ge=1, le=400)
    width_error_mm: float = Field(0, ge=0, le=0.1)

    @field_validator("width_error_mm")
    @classmethod
    def check_error(cls, value):
        if 0 < value < 0.001:
            raise ValueError("Choose zero for nominal widths or at least 0.001 mm.")
        return value


class Cell(_Fields):
    closed: bool = True
    span_mm: float = Field(ge=25, le=200)
    rise_mm: float = Field(ge=0.25, le=8)
    blade_t_mm: float = Field(ge=0.15, le=3)
    shuttle_mm: float = Field(6, ge=3, le=18)
    spacing_mm: float = Field(9, ge=1, le=30)
    gap_mm: float = Field(5.5, ge=1, le=25)
    rail_mm: float = Field(9, ge=2, le=25)
    frame_mm: float = Field(4, ge=2, le=25)
    camber: float = Field(ge=0, le=0.15)
    shoulder: float = Field(ge=0, le=1.5)


class Request(_Fields):
    brief: Brief = Brief()
    family: Literal["wave", "soft", "arch", "open", "wide"] = "wave"
    geometry: Cell | None = None


# Reference solves at 1.1 mm rise, 60 mm span, 3 mm sheet, 200 GPa.
# Ratio, shoulder blend, crown fraction, step and sizing force. The wide
# profile shortens the span slightly to offset frame losses. These estimates
# only propose dimensions. Every candidate is evaluated from scratch.
_FAMILIES = {
    "wide": (3.1, 0.9, 0.015, 1.96042, 11.066853),
    "open": (3.5, 1.0, 0.025, 2.056, 8.296),
    "wave": (3.5, 1.0, 0.025, 2.056, 8.296),
    "soft": (3.5, 0.65, 0.035, 1.871, 7.262),
    "arch": (3.0, 1.35, 0.025, 2.164, 12.988),
}


def size(request):
    if request.geometry:
        return request.geometry
    brief = request.brief
    ratio, shoulder, camber, step, force = _FAMILIES[request.family]
    scale = brief.pitch_mm / step
    length = 60 * (
        scale**4 * force / brief.effort_n * brief.depth_mm / 3 * brief.young_gpa / 200
    ) ** (1 / 3)
    try:
        return Cell(
            closed=request.family != "open",
            rail_mm=14 if request.family == "wide" else 9,
            spacing_mm=10 if request.family == "wide" else 9,
            span_mm=round(length, 5),
            rise_mm=round(1.1 * scale, 5),
            blade_t_mm=round(1.1 * scale / ratio, 5),
            camber=camber,
            shoulder=shoulder,
        )
    except ValueError as exc:
        raise ValueError(
            f"The estimate needs {length:.2f} mm span and {1.1 * scale / ratio:.3f} mm leaves."
            " Change stock, step or effort to fit the study range."
        ) from exc


def _beam(g, segments, young_gpa):
    trace = Trace(
        Geometry(span_mm=g.span_mm, rise_mm=g.rise_mm, blade_t_mm=g.blade_t_mm, spring_n_mm=0),
        segments,
    )
    start = min(n.x_mm for n in trace.model.nodes)

    def bend(node):
        x = 1 - abs((node.x_mm - start) * 2 / g.span_mm - 1)
        offset = g.shoulder * ((1 - cos(pi * x)) / 2 - x) + g.camber * sin(pi * x) ** 2
        return replace(node, y_mm=node.y_mm + g.rise_mm * offset)

    trace.model = replace(
        trace.model,
        nodes=tuple(bend(n) for n in trace.model.nodes),
        elements=tuple(replace(e, E_mpa=young_gpa * 1000) for e in trace.model.elements),
    )
    return trace


def _shape(trace, sample, segments):
    lines = trace.shape("", sample)["lines"][:segments]
    x0, y0 = lines[0][0]
    return np.array([[x - x0, y - y0] for x, y in [lines[0][0], *[end for _, end in lines]]])


@dataclass
class Sweep:
    metrics: dict
    positions: list
    rest: np.ndarray
    poses: list


def _rotational_margin(ka, kb, load, z, distance, offset):
    """Held output, free x and rotation. Eliminate both translations.

    A and B rotate by alpha and beta relative to their supports. With B's
    transverse travel x in the moving frame, y = a + (D-z)*cos(alpha) - D
    - x*sin(alpha) + e*(cos(alpha+beta)-1). Use Hessian(U-load*y).
    """
    k = np.zeros((4, 4))
    k[:2, :2] = ka
    k[2:, 2:] = kb * [[1, -1], [-1, 1]]  # B has reversed vertical axis
    k[1, 1] += load * (distance - z)
    k[1, 2] += load
    k[2, 1] += load
    k[1::2, 1::2] += load * offset
    horizontal = np.diag(k)[::2]
    if np.min(horizontal) <= 1e-6:
        raise ValueError(
            "A shuttle loses transverse stiffness. Increase row spacing or leaf width."
        )
    coupling = k[::2, 1::2]
    relaxed = k[1::2, 1::2] - coupling.T @ (coupling / horizontal[:, None])
    return float(np.linalg.eigvalsh(relaxed)[0])


def solve(g, brief, n):
    if g.span_mm / 2 < 12 * g.blade_t_mm or g.span_mm < 8 * g.rise_mm:
        raise ValueError("This geometry exceeds the slender, shallow leaf model.")
    trace = _beam(g, n, brief.young_gpa)
    scale = 2 * brief.depth_mm / 3
    r = g.rise_mm
    samples = [trace.at(x) for x in np.linspace(0, 2.1 * r, 5 * n + 1)]
    samples += [trace.at(x) for x in np.linspace(0, -0.45 * r, n + 1)[1:]]
    samples.sort(key=lambda p: p.x)
    law = CubicHermiteSpline(
        [p.x for p in samples],
        [p.force for p in samples],
        [p.slope for p in samples],
        extrapolate=False,
    )
    roots = [x for x in law.roots(extrapolate=False) if x > 1e-5 * r]
    if len(roots) != 2:
        raise ValueError(
            "The leaf does not give a second resting position with a barrier."
            " Try a thinner leaf or more rise."
        )

    def confirm(x, field):
        i = int(np.searchsorted(law.x, x))
        return trace.root(samples[i - 1], samples[i], lambda p: getattr(p, field))

    saddle, end = [confirm(x, "force") for x in roots]
    turns = [
        confirm(x, "slope") for x in law.derivative().roots(extrapolate=False) if 0 < x < end.x
    ]
    if not end.released or saddle.slope >= -1e-6 or not trace.at(0).released or len(turns) != 2:
        raise ValueError(
            "The second rest or the intervening energy barrier is unstable or unresolved."
        )
    peak, back = turns
    if not 0 < peak.x < saddle.x < back.x < end.x or min(peak.force, -back.force) <= 1e-6:
        raise ValueError("Unresolved force extrema.")
    if any(not p.held for p in samples if 0 <= p.x <= end.x):
        raise ValueError(
            "An internal leaf mode is unstable during switching."
            " Increase the crown or change the profile."
        )

    half = _HalfBlade(trace)
    arm = g.spacing_mm + 2 * g.gap_mm + g.rail_mm + 2 * r
    drive_offset = g.spacing_mm / 2 + g.shuttle_mm

    def stiffness(p):
        return (
            _shuttle_tangent(*half.endpoint(p), g.spacing_mm, g.shuttle_mm)[::2, ::2]
            * brief.depth_mm
            / 3
        )

    def passive(active):
        # The passive cell stays on its first positive-tangent branch.
        z = brentq(lambda z: law(z) + active.force, law.x[0], peak.x, xtol=1e-12)
        for _ in range(6):
            p = trace.at(z)
            if p.slope <= 1e-6 or not p.held or not law.x[0] <= z < peak.x:
                break
            if abs(p.force + active.force) * scale < 1e-5:
                return p
            z -= (p.force + active.force) / p.slope
        raise ValueError(
            "The passive cell cannot balance the active cell near its initial position."
        )

    rest = _shape(trace, trace.at(0), n)
    energy = law.antiderivative()
    margin, internal = float("inf"), float("inf")
    positive, negative = [], []
    positive_poses, negative_poses = [], []
    loop = [p for p in samples if 0 < p.x < end.x] + [trace.at(0), saddle, end, peak, back]
    previous = -1
    for a in sorted({p.x: p for p in loop}.values(), key=lambda p: p.x):
        z = trace.at(0) if a.x in (0, saddle.x, end.x) else passive(a)
        y = a.x - z.x
        if not a.held or not z.held or y <= previous or a.slope + z.slope <= 1e-6:
            raise ValueError("The moving frame is unstable on the position-controlled path.")
        previous = y
        internal = min(internal, (a.slope + z.slope) * scale)
        ka, kz = stiffness(a), stiffness(z)
        load = a.force * scale
        for first, second, force, travel in ((ka, kz, load, z.x), (kz, ka, -load, a.x)):
            margin = min(
                margin, _rotational_margin(first, second, force, travel, arm, drive_offset)
            )
        if not np.isfinite(margin) or margin <= 1e-6:
            raise ValueError(
                "A free rotation loses stiffness during travel. Increase the row spacing."
            )
        u = float((energy(a.x) + energy(z.x) - 2 * energy(0)) * scale)
        positive.append([y, load, u, a.x, z.x])
        negative.append([-y, -load, u, z.x, a.x])
        sa, sz = _shape(trace, a, n), _shape(trace, z, n)
        positive_poses.append((a.x, z.x, sa, sz))
        negative_poses.append((z.x, a.x, sz, sa))
    low = min(p[4] for p in positive)
    if any(not p.held for p in trace.samples.values() if low <= p.x <= end.x):
        raise ValueError("An internal leaf mode could not stay stable over the full stroke.")
    length = float(np.linalg.norm(np.diff(rest, axis=0), axis=1).sum())
    stress = beam_stress(trace, low, end.x, brief.depth_mm, length)
    barrier = float((energy(saddle.x) - energy(0)) * scale)
    return_barrier = float((energy(saddle.x) - energy(end.x)) * scale)
    if min(barrier, return_barrier) <= 1e-6:
        raise ValueError("One of the energy barriers is unresolved.")
    metrics = dict(
        pitch_mm=end.x,
        saddle_mm=saddle.x,
        effort_n=peak.force * scale,
        hold_n=-back.force * scale,
        barrier_mj=barrier,
        return_barrier_mj=return_barrier,
        internal_n_mm=internal,
        rotation_nmm_rad=margin,
        centre_n_mm=trace.at(0).slope * scale / 2,
        outer_n_mm=scale / (1 / trace.at(0).slope + 1 / end.slope),
        **stress,
    )
    return Sweep(metrics, negative[:0:-1] + positive, rest, negative_poses[:0:-1] + positive_poses)


def _check(g, brief, sweep):
    from .indexer_outline import clearance

    m = sweep.metrics
    issues = []
    if abs(m["pitch_mm"] - brief.pitch_mm) > brief.tolerance_mm:
        issues.append("Step outside tolerance. Adjust the rise.")
    if abs(m["effort_n"] - brief.effort_n) > brief.tolerance_n:
        issues.append("Push force outside tolerance. A longer span reduces effort.")
    if m["hold_n"] < brief.hold_n:
        issues.append("The outer position releases too easily. Compare the other profiles.")
    if m["stress_mpa"] > brief.stress_mpa:
        issues.append(
            "Peak beam stress exceeds the limit."
            " Try longer leaves or thicker stock with a fresh search."
        )
    if m["compression_mpa"] >= m["euler_mpa"]:
        issues.append("Compression reaches the fixed-end out-of-plane column estimate.")
    gap = clearance(g, sweep.poses)
    if gap["min_gap_mm"] < brief.clearance_mm:
        issues.append(
            f"The {gap['pair']} approach within the required gap."
            " Increase the frame gaps or reduce step."
        )
    return {**m, "gap": gap}, issues


def _render(g, sweep):
    """Use one real solved pose per displayed sample, keeping all critical points."""
    from .indexer_outline import pose

    n = len(sweep.positions)
    ids = set(np.linspace(0, n - 1, 65).round().astype(int).tolist())
    loads = np.asarray([p[1] for p in sweep.positions])
    ids.update(np.flatnonzero(abs(loads) < 1e-5).tolist())
    ids.update((np.flatnonzero(np.diff(np.sign(np.diff(loads)))) + 1).tolist())

    def frame(p):
        parts = pose(g, *p)
        return [
            [
                [round(x, 6), round(y, 6)]
                for x, y in next(part["polygon"] for part in parts if part["group"] == group)
            ]
            for group in ("a", "b")
        ]

    middle = pose(g, *sweep.poses[n // 2])
    fixed = [item for item in middle if item["group"] not in ("a", "b")]
    # Only the left upper leaf of each cell is needed. The others are exact
    # reflections and vertical translations.
    return {
        "parts": fixed,
        "frames": [
            {"point": sweep.positions[i], "leaves": frame(sweep.poses[i])} for i in sorted(ids)
        ],
    }


def profile(g):
    from .indexer_outline import build

    t = _beam(g, 32, 200)
    return build(g, _shape(t, t.at(0), 32))


def evaluate(request):
    """Return a dimensioned candidate on both meshes, retaining explicit misses."""
    from .indexer_outline import clearance

    brief = request.brief
    result = {
        "passed": False,
        "resolved": False,
        "family": request.family,
        "brief": brief.model_dump(),
        "issues": [],
    }
    issues = result["issues"]
    try:
        g = size(request)
        result["geometry"] = g.model_dump()
        plate, info = profile(g)
        result["layout"] = info
        if info["width_mm"] > brief.width_mm or info["height_mm"] > brief.height_mm:
            issues.append(
                f"Needs {info['width_mm']:.2f} × {info['height_mm']:.2f} mm of sheet."
                " Enlarge the blank or reduce the step."
            )
        if g.blade_t_mm < brief.min_leaf_mm:
            issues.append(
                f"Leaf width {g.blade_t_mm:.4g} mm is below the requested minimum."
                " Compare thicker profiles."
            )
        if issues:
            return result
        coarse = solve(g, brief, 16)
        fine = solve(g, brief, 32)
        result["coarse"], first = _check(g, brief, coarse)
        result["metrics"], second = _check(g, brief, fine)
        issues.extend(dict.fromkeys(first + second))
        initial, refined = coarse.metrics, fine.metrics
        for key in ("pitch_mm", "effort_n", "hold_n", "stress_mpa"):
            if abs(initial[key] - refined[key]) > 0.05 * refined[key]:
                issues.append("Beam meshes differ by more than 5% on " + key.split("_")[0] + ".")
        # A fourth configuration can have the same nominal centre readout.
        end = fine.poses[-1]
        both = (end[0], end[0], end[2], end[2])
        result["alternate_centre_gap"] = clearance(g, [both])
        result["windows"] = len(plate.interiors)
        result.update(_render(g, fine))
        result["curve"] = fine.positions
        result.update(passed=not issues, resolved=True)
    except _FAILURES as exc:
        issues.append(str(exc))
    return result
