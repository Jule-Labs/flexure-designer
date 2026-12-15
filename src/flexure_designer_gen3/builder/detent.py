"""Opposed spring-biased toggle pair with a guided midpoint output.

The two identical apexes move outwards by q1=m+y and q2=m-y. The output
position y is imposed by an ideal equal-arm averaging linkage. A compression spring
between the apexes pushes each outwards with force B - 2 k m. Both toggle
mount lines are fixed. Symmetry maps every positive stroke onto its negative.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from pydantic import Field
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import brentq

from .force_design import _FAILURES, Geometry, Trace, _Fields


class DetentGoal(_Fields):
    pitch_mm: float = Field(ge=0.55, le=4)
    pitch_tol_mm: float = Field(gt=0, le=4)
    peak_n: float = Field(ge=0.1, le=500)
    force_tol_n: float = Field(gt=0, le=500)
    capacity_n: float = Field(gt=0, le=5000)
    travel_mm: float = Field(gt=0, le=50)


class ReferencePair(_Fields):
    span_mm: float = Field(ge=25, le=200)
    rise_mm: float = Field(ge=0.25, le=12)
    blade_t_mm: float = Field(ge=0.15, le=3)
    depth_mm: float = Field(gt=0, le=1000)
    spring_n_mm: float = Field(gt=0, le=5000)
    preload_n: float = Field(ge=0, le=5000)


class Pair(ReferencePair):
    depth_mm: float = Field(ge=0.5, le=30)


class DetentRequest(_Fields):
    goal: DetentGoal
    geometry: Pair | None = None


def _reference(goal):
    # Similar in-plane dimensions scale travel. At fixed shape, beam forces
    # scale with depth times the in-plane scale. Scale the bias spring too.
    scale = goal.pitch_mm / 1.28
    force = goal.peak_n / 18.5
    depth = 3 * force / scale
    return ReferencePair(
        span_mm=round(60.4247951 * scale, 6),
        rise_mm=round(2.1126761 * scale, 6),
        blade_t_mm=round(0.84507044 * scale, 6),
        depth_mm=round(depth, 6),
        spring_n_mm=round(28 * force / scale, 6),
        preload_n=round(102 * force, 6),
    )


def _size(goal):
    reference = _reference(goal)
    if not 0.5 <= reference.depth_mm <= 30:
        raise ValueError(
            f"This family would need {reference.depth_mm:.3g} mm depth outside its "
            "0.5–30 mm study range. Adjust pitch or peak force."
        )
    return Pair(**reference.model_dump())


@dataclass
class Point:
    y: float
    m: float
    force: float
    slope: float
    spring: float
    slope_difference: float


class _Response:
    def __init__(self, g, segments):
        self.g = g
        self.segments = segments
        geom = Geometry(
            span_mm=g.span_mm, rise_mm=g.rise_mm, blade_t_mm=g.blade_t_mm, spring_n_mm=0
        )
        self.trace = Trace(geom, segments)
        self.upper = 1.7 * g.rise_mm
        self.samples = [self.trace.at(q) for q in np.linspace(0, self.upper, 6 * segments + 1)]
        self.depth = g.depth_mm / 3
        self.law = CubicHermiteSpline(
            [p.x for p in self.samples],
            [p.force * self.depth for p in self.samples],
            [p.slope * self.depth for p in self.samples],
            extrapolate=False,
        )
        # Requiring f' + 2k > 0 on the interpolation domain ensures the
        # internal spread coordinate has a unique, stable root for each y.
        candidates = np.r_[self.law.x, self.law.derivative(2).roots(extrapolate=False)]
        if np.min(self.law(candidates, 1)) + 2 * g.spring_n_mm <= 1e-6:
            raise ValueError(
                "The spring is too soft to certify a unique internal separation. "
                "Increase its rate or resize the pair."
            )

    def at(self, y):
        k = self.g.spring_n_mm
        b = self.g.preload_n

        def balance(m):
            return self.law(min(self.upper, m + y)) + self.law(max(0, m - y)) + 4 * k * m - 2 * b

        if balance(y) > 0 or balance(self.upper - y) < 0:
            return None
        m = brentq(balance, y, self.upper - y, xtol=1e-12)
        a, c = self.law(m + y, 1), self.law(m - y, 1)
        slope = a + c - (a - c) ** 2 / (a + c + 4 * k)
        return Point(
            float(y),
            m,
            float(self.law(m + y) - self.law(m - y)),
            float(slope),
            b - 2 * k * m,
            float(a - c),
        )

    def direct(self, y):
        """Correct the tabulated balance on the actual beams, retaining the held modes."""
        guess = self.at(y)
        if guess is None:
            raise ValueError("A critical position is outside the tabulated branch.")
        m = guess.m
        k = self.g.spring_n_mm
        for _ in range(8):
            a, b = self.trace.at(m + y), self.trace.at(m - y)
            da, db = a.slope * self.depth, b.slope * self.depth
            tangent = da + db + 4 * k
            if tangent <= 1e-6 or not (a.held and b.held):
                raise ValueError("A guided blade or the internal separation loses stability.")
            spring = self.g.preload_n - 2 * k * m
            residual = (a.force + b.force) * self.depth - 2 * spring
            if abs(residual) < 1e-6:
                return Point(
                    y,
                    m,
                    (a.force - b.force) * self.depth,
                    da + db - (da - db) ** 2 / tangent,
                    spring,
                    da - db,
                )
            m -= residual / tangent
        raise ValueError("The coupled beam equilibrium did not converge.")

    def refine(self, p, field):
        # The spline locates a small bracket. Its interpolated effort never
        # decides the drive capacity or the released-state verdict.
        h = self.g.rise_mm * 1e-4

        def value(y):
            return getattr(self.direct(y), field)

        if p.y <= h:
            raise ValueError("Critical positions too close to the centre to distinguish.")
        try:
            y = brentq(value, p.y - h, p.y + h, xtol=1e-10)
        except ValueError as exc:
            raise ValueError("The direct beam check could not confirm a turning point.") from exc
        point = self.direct(y)
        if field == "force" and (
            abs(point.force) > 1e-5 or point.slope * p.slope <= 0 or abs(point.slope) < 1e-6
        ):
            raise ValueError("The released-state stability is unresolved.")
        return point

    def shape_table(self):
        # One half of the V suffices for both symmetric cells. Use physical
        # coordinates relative to the mount, independent of builder margins.
        result = []
        for p in self.samples[::3]:
            lines = self.trace.shape("", p)["lines"][: self.segments]
            x0, y0 = lines[0][0]
            result.append(
                [p.x, [[x - x0, y - y0] for x, y in [lines[0][0], *[end for _, end in lines]]]]
            )
        return result


def _solve(g, segments):
    response = _Response(g, segments)
    path = []
    for y in np.linspace(0, 0.84 * g.rise_mm, 8 * segments + 1):
        p = response.at(float(y))
        if p is None or p.spring <= 0:
            break
        path.append(p)
    if not path or path[0].slope <= 1e-6:
        raise ValueError("No stable centre position with this spring preload.")

    def roots(points, field):
        def value(y):
            return getattr(response.at(y), field)

        return [
            response.at(brentq(value, a.y, b.y, xtol=1e-11))
            for a, b in pairwise(points)
            if (getattr(a, field) > 0) != (getattr(b, field) > 0)
        ]

    peaks = roots(path, "slope")
    points = sorted(path + peaks, key=lambda p: p.y)
    zeros = roots(points[1:], "force")
    if len(zeros) != 2 or zeros[0].slope >= -1e-6 or zeros[1].slope <= 1e-6:
        raise ValueError(
            "The sweep did not resolve three stable positions separated by two "
            "unstable positions. Check the spring preload and dimensions."
        )
    zeros = [response.refine(p, "force") for p in zeros]
    saddle, outer = zeros
    peaks = [p for p in peaks if p.y < outer.y]
    if len(peaks) != 2 or not (peaks[0].force > 0 > peaks[1].force):
        raise ValueError("Expected one force maximum and minimum between adjacent detents.")
    peaks = [response.refine(p, "slope") for p in peaks]
    centre = response.direct(0.0)
    if centre.slope <= 1e-6 or not (0 < peaks[0].y < saddle.y < peaks[1].y < outer.y):
        raise ValueError("The beam recheck did not confirm the detent sequence.")
    # Spring force is stationary when the tangent slopes of the two toggles
    # are equal. Include bracketed extrema between the displayed samples.
    spring_extrema = roots(path[1:], "slope_difference")
    points = sorted(
        [p for p in path + spring_extrema if 0 < p.y < outer.y] + [centre, *peaks, *zeros],
        key=lambda p: p.y,
    )
    qmax = max(p.m + p.y for p in points)
    qmin = min(p.m - p.y for p in points)
    if any(not p.held for p in response.trace.samples.values() if qmin <= p.x <= qmax):
        raise ValueError("An internal blade mode is unstable on the position-driven stroke.")
    if min(p.spring for p in points) <= 1e-5:
        raise ValueError("The compression spring loses contact on the stroke.")
    energy = response.law.antiderivative()

    def stored(p):
        return float(energy(p.m + p.y) + energy(p.m - p.y) + p.spring**2 / (2 * g.spring_n_mm))

    centre_work = stored(saddle) - stored(centre)
    outer_work = stored(saddle) - stored(outer)
    if min(centre_work, outer_work) <= 0:
        raise ValueError("The energy barriers could not be resolved.")
    metrics = {
        "centre_barrier_mj": centre_work,
        "outer_barrier_mj": outer_work,
        "pitch_mm": outer.y,
        "barrier_mm": saddle.y,
        "out_n": peaks[0].force,
        "return_n": -peaks[1].force,
        "centre_n_mm": points[0].slope,
        "outer_n_mm": outer.slope,
        "barrier_n_mm": saddle.slope,
        "min_spring_n": min(p.spring for p in points),
    }
    return metrics, points, response, [stored(p) - stored(centre) for p in points]


def study(request: DetentRequest):
    goal = request.goal
    g = request.geometry or _size(goal)
    result = {
        "geometry": g.model_dump(),
        "goal": goal.model_dump(),
        "passed": False,
        "resolved": False,
        "states": [],
        "transitions": [],
        "curve": [],
    }
    try:
        coarse = _solve(g, 16)[0]
        refined = _solve(g, 32)
    except _FAILURES as exc:
        return {**result, "reason": str(exc)}
    return _report(goal, g, coarse, refined)


def _report(goal, g, coarse, refined):
    """Apply the same bidirectional requirements to each supported construction."""
    fine, points, response, energy = refined
    result = {
        "goal": goal.model_dump(),
        "geometry": g.model_dump(),
        "resolved": True,
        "metrics": fine,
        "coarse": coarse,
        "transitions": [],
    }
    result["states"] = [
        {
            "position_mm": sign * fine["pitch_mm"],
            "stiffness_n_mm": fine["outer_n_mm" if sign else "centre_n_mm"],
        }
        for sign in (-1, 0, 1)
    ]
    result["curve"] = [[-p.y, -p.force, p.m] for p in points[:0:-1]] + [
        [p.y, p.force, p.m] for p in points
    ]
    result["shapes"] = response.shape_table()
    result["energy_mj"] = energy[:0:-1] + energy
    meshes = (coarse, fine)
    travel_ok = max(m["pitch_mm"] for m in meshes) <= goal.travel_mm
    force_ok = max(max(m["out_n"], m["return_n"]) for m in meshes) <= goal.capacity_n
    for start, end in ((0, 1), (1, 2), (2, 1), (1, 0)):
        outward = start == 1
        result["transitions"].append(
            {
                "start": start,
                "end": end,
                "drive_n": fine["out_n" if outward else "return_n"],
                "brake_n": fine["return_n" if outward else "out_n"],
                "reachable": travel_ok and force_ok,
            }
        )
    issues = []
    if not travel_ok:
        issues.append("The drive cannot reach both outer positions.")
    if not force_ok:
        issues.append("The drive lacks push-pull capacity to drive and brake every move.")
    for name, m in zip(("Initial", "Refined"), meshes, strict=True):
        if abs(m["pitch_mm"] - goal.pitch_mm) > goal.pitch_tol_mm:
            issues.append(f"{name} pitch misses the requested tolerance.")
        if max(abs(m[key] - goal.peak_n) for key in ("out_n", "return_n")) > goal.force_tol_n:
            issues.append(f"{name} drive effort misses the requested tolerance.")
    result.update(
        passed=not issues,
        reason=" ".join(issues)
        or "Three stable positions and all four controlled moves meet the brief on both meshes.",
    )
    return result
