"""Guided shallow toggle design, with an optional parallel linear spring.

Travel is positive downwards. Both mounts are clamped. An ideal carriage fixes
lateral displacement and rotation at the common apex. The vertical DOF is
prescribed for the force trace and released to test unloaded latch states.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from scipy.optimize import brentq

from ..nonlinear_corotational import _build_dof_map, corotational_internal_force_and_tangent
from ..nonlinear_linear_solve import LinearSolveError
from .bistable_toggle import build_bistable_toggle
from .composition import composition_to_dict
from .lowering import lower_composition_to_model


class _Fields(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)


class _Goal(_Fields):
    force_n: float = Field(ge=0.01, le=5000)
    tolerance_n: float = Field(gt=0, le=5000)


class Latch(_Goal):
    kind: Literal["latch"]
    spacing_mm: float = Field(ge=0.1, le=30)
    spacing_tol_mm: float = Field(gt=0, le=30)


class Clamp(_Goal):
    kind: Literal["clamp"]
    start_mm: float = Field(ge=0, lt=20)
    end_mm: float = Field(gt=0, le=20)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_mm <= self.start_mm:
            raise ValueError("End travel must exceed start travel.")
        return self


class Geometry(_Fields):
    span_mm: float = Field(ge=25, le=200)
    rise_mm: float = Field(ge=0.25, le=12)
    blade_t_mm: float = Field(ge=0.15, le=3)
    spring_n_mm: float = Field(ge=0, le=5000)


class DesignRequest(_Fields):
    goal: Latch | Clamp = Field(discriminator="kind")
    geometry: Geometry | None = None

    @model_validator(mode="after")
    def compatible(self):
        if isinstance(self.goal, Latch) and self.geometry and self.geometry.spring_n_mm:
            raise ValueError("The latch requires a toggle without a parallel spring.")
        return self


@dataclass
class Sample:
    x: float
    force: float
    slope: float
    held: bool
    u: np.ndarray
    predictor: np.ndarray

    @property
    def released(self):
        # Schur complement of the held tangent in the full free tangent.
        return self.held and self.slope > 1e-7


class Trace:
    def __init__(self, geometry, segments):
        self.comp = build_bistable_toggle(
            span_mm=geometry.span_mm,
            rise_mm=geometry.rise_mm,
            blade_t_mm=geometry.blade_t_mm,
            n_seg=segments,
        )
        lowered = lower_composition_to_model(self.comp)
        self.model = lowered.model
        self.dofs = _build_dof_map(self.model)
        apex = lowered.input_dof[0]
        self.drive = self.dofs[apex][1]
        constrained = {self.dofs[node][dof] for node, dof in lowered.fixed_dofs}
        constrained.update(self.dofs[apex])
        self.n = 3 * len(self.dofs)
        self.free = np.setdiff1d(np.arange(self.n), list(constrained))
        self.samples = {}

    def at(self, x, retries=5):
        """Correct the closest tangent predictor at a specified apex displacement."""
        x = float(x)
        if x in self.samples:
            return self.samples[x]
        u = np.zeros(self.n)
        idx = self.free
        if self.samples:
            prev = min(self.samples.values(), key=lambda p: abs(p.x - x))
            u[:] = prev.u
            u[idx] += (x - prev.x) * prev.predictor
        u[self.drive] = -x
        predicted = u.copy()
        for _ in range(25):
            force, tangent = corotational_internal_force_and_tangent(self.model, u)
            k = tangent[np.ix_(idx, idx)]
            if np.linalg.norm(force[idx]) < 1e-6:
                break
            u[idx] -= np.linalg.solve(k, force[idx])
        else:
            raise ValueError(f"Unresolved equilibrium at {x:.4g} mm.")
        if self.samples:
            # A small residual alone can also describe a different branch.
            # Retry a large translational correction in smaller increments.
            correction = np.max(np.abs((u - predicted).reshape(-1, 3)[:, :2]))
            if correction > max(1e-6, 2 * abs(x - prev.x)):
                if not retries:
                    raise ValueError(f"Lost the local equilibrium branch at {x:.4g} mm.")
                self.at((x + prev.x) / 2, retries - 1)
                return self.at(x, retries - 1)
        coupling = tangent[idx, self.drive]
        predictor = np.linalg.solve(k, coupling)
        slope = float(tangent[self.drive, self.drive] - coupling @ predictor)
        if not np.isfinite(slope) or not np.isfinite(force[self.drive]):
            raise ValueError("Non-finite beam response.")
        # Congruent diagonal scaling keeps the sign test independent of units.
        diag = np.sqrt(np.maximum(np.abs(k.diagonal()), 1e-14))
        held = bool(np.linalg.eigvalsh(k / diag[:, None] / diag)[0] > 1e-10)
        point = Sample(x, -float(force[self.drive]), slope, held, u, predictor)
        self.samples[x] = point
        return point

    def shape(self, name, sample):
        def xy(key):
            node = nodes[key]
            i, j, _ = self.dofs[key]
            return [node.x_mm + float(sample.u[i]), node.y_mm + float(sample.u[j])]

        nodes = {node.name: node for node in self.model.nodes}
        return {"name": name, "lines": [[xy(e.node_a), xy(e.node_b)] for e in self.model.elements]}

    def root(self, a, b, field):
        x = brentq(lambda value: field(self.at(value)), a.x, b.x, xtol=1e-9)
        return self.at(x)


def _path(g, goal, refinement):
    trace = Trace(g, 16 * refinement)
    if isinstance(goal, Latch):
        grid = np.linspace(0, 1.8 * g.rise_mm, 108 * refinement + 1)
    else:
        # Cover the approach from rest and the full working interval, including
        # very short bands. Bound work for malformed or implausible replays.
        if goal.end_mm > 2.5 * g.rise_mm:
            raise ValueError("The requested interval exceeds the toggle study range.")
        grid = np.unique(
            np.r_[
                np.linspace(0, goal.start_mm, 40 * refinement + 1),
                np.linspace(goal.start_mm, goal.end_mm, 80 * refinement + 1),
            ]
        )
    for x in grid:
        trace.at(x)
    return trace, sorted(trace.samples.values(), key=lambda p: p.x)


def _latch(trace, path, goal):
    peak, second = None, None
    for a, b in zip(path, path[1:], strict=False):
        if peak is None and a.slope > 0 >= b.slope:
            peak = trace.root(a, b, lambda p: p.slope)
        if peak and a.force < 0 <= b.force:
            second = trace.root(a, b, lambda p: p.force)
            break
    rest = path[0]
    # Require the force-controlled branch to stay locally stable up to the
    # first limit. The subsequent dynamic jump is not simulated.
    reachable = bool(peak and peak.held and all(p.released for p in path if p.x < peak.x - 1e-8))
    spacing = second.x if second else None
    peak_force = peak.force if peak else None
    e1 = abs(spacing - goal.spacing_mm) if second else None
    e2 = abs(peak_force - goal.force_n) if peak else None
    metrics = {
        "peak_mm": peak.x if peak else None,
        "peak_n": peak_force,
        "spacing_mm": spacing,
        "spacing_error_mm": e1,
        "force_error_n": e2,
        "stable_rest": rest.released,
        "stable_second": second.released if second else None,
        "reachable": reachable,
    }
    shapes = [trace.shape("Rest", rest)]
    if second:
        shapes.append(trace.shape("Second equilibrium", second))
    if not second:
        reason = "No second unloaded position resolved on this path."
    elif not second.released or not rest.released:
        reason = "An unloaded position failed the local stability check."
    elif not reachable:
        reason = (
            "An internal mode loses stability before the force peak. Switching force unresolved."
        )
    elif e1 > goal.spacing_tol_mm or e2 > goal.tolerance_n:
        reason = "The guided latch falls outside the requested tolerances."
    else:
        reason = ""
    points = [p for p in path if not second or p.x < second.x]
    points.extend(p for p in (peak, second) if p)
    points.sort(key=lambda p: p.x)
    return metrics, shapes, [[p.x, p.force] for p in points], [], reason


def _best_spring(x, f, target):
    """Minimize the larger of the two opposite signed errors for k >= 0."""
    lo, hi = 0.0, 5000.0
    for _ in range(44):
        k = (lo + hi) / 2
        y = f + k * x - target
        if y.min() + y.max() >= 0:
            hi = k
        else:
            lo = k
    return (lo + hi) / 2


def _extrema(trace, work, k):
    # Between successive sample points, resolve each bracketed stationary
    # point by re-solving the structure at the root of dF/dx + k.
    return [
        trace.root(a, b, lambda p: p.slope + k)
        for a, b in zip(work, work[1:], strict=False)
        if (a.slope + k) * (b.slope + k) < 0
    ]


def _clamp(trace, path, goal, k):
    work = [p for p in path if p.x >= goal.start_mm]
    extrema = _extrema(trace, work, k) + _extrema(trace, work, 0.0)
    points = sorted(path + extrema, key=lambda p: p.x)
    region = work + extrema

    def load(p):
        return p.force + k * p.x

    worst = max(region, key=lambda p: abs(load(p) - goal.force_n))
    error = abs(load(worst) - goal.force_n)
    baseline = max(abs(p.force - goal.force_n) for p in region)
    reachable = all(p.held for p in trace.samples.values())
    metrics = {
        "min_n": min(map(load, region)),
        "max_n": max(map(load, region)),
        "worst_n": error,
        "worst_mm": worst.x,
        "baseline_worst_n": baseline,
        "reachable": reachable,
    }
    if not reachable:
        reason = "An unstable internal mode interrupts the position-driven path from rest."
    elif error > goal.tolerance_n:
        reason = "The force leaves the requested band inside the working interval."
    else:
        reason = ""
    shapes = [trace.shape("Rest", path[0]), trace.shape("End of interval", path[-1])]
    return (
        metrics,
        shapes,
        [[p.x, load(p)] for p in points],
        [[p.x, p.force] for p in points],
        reason,
    )


def _solve(goal, g, *, fit_spring=False, refinement=1):
    trace, path = _path(g, goal, refinement)
    if isinstance(goal, Latch):
        metrics, shapes, curve, baseline, reason = _latch(trace, path, goal)
        note = (
            "The path peak estimates the ideal force-control limit. The curve includes "
            "unstable equilibria. Jump dynamics and capture in the second well are unverified."
        )
    else:
        if fit_spring:
            region = [p for p in path if p.x >= goal.start_mm]
            k = _best_spring(
                np.array([p.x for p in region]), np.array([p.force for p in region]), goal.force_n
            )
            g = g.model_copy(update={"spring_n_mm": round(k, 6)})
        metrics, shapes, curve, baseline, reason = _clamp(trace, path, goal, g.spring_n_mm)
        note = (
            "Force is the drive reaction at the position-controlled apex. "
            "An ideal parallel spring acts from zero travel. "
            "The bare curve excludes the spring. Both spring and guide are external."
        )
    return {
        "goal": goal.model_dump(),
        "geometry": g.model_dump(),
        "composition": composition_to_dict(trace.comp),
        "passed": not reason,
        "reason": reason or "The guided beam model meets the requested tolerances.",
        "metrics": metrics,
        "shapes": shapes,
        "curve": curve,
        "baseline": baseline,
        "notes": [
            "Experimental nonlinear beams, 16 elements per blade, 3 mm depth. Fixed mounts. "
            "An ideal vertical guide prevents apex rotation and sideways motion.",
            note,
            "Stability is checked at sampled positions. Yield, fatigue, contact, "
            "full-stroke clearance and nonlinear plate behaviour remain unverified.",
        ],
    }


def _trial(rise, ratio, span):
    # Stay in the shallow-toggle family. These are search bounds, not a
    # manufacturing envelope or a validation of beam slenderness.
    rise = min(12.0, 3 * ratio, max(0.25, 0.15 * ratio, rise))
    return Geometry(
        rise_mm=round(rise, 7),
        blade_t_mm=round(rise / ratio, 7),
        span_mm=round(min(200.0, max(25.0, 6 * rise, span)), 7),
        spring_n_mm=0.0,
    )


def _seeds(goal):
    # Seed with representative rise/thickness ratios. Similar in-plane
    # scalings at fixed depth scale travel and force together. At fixed rise
    # use inverse-cube span scaling as an initial estimate only.
    if isinstance(goal, Latch):
        for ratio, spacing_factor in [(3.4, 1.32), (3.25, 1.26), (3.55, 1.37)]:
            rise = goal.spacing_mm / spacing_factor
            yield ratio, _trial(rise, ratio, 35 * rise * (11 * rise / goal.force_n) ** (1 / 3))
    else:
        mid = (goal.start_mm + goal.end_mm) / 2
        # Start the working interval near the inflection in the declining
        # part of the bare curve. Reference levels include slope compensation.
        for ratio, location, level in [(2.5, 0.75, 16.0), (2.0, 0.79, 8.7), (2.8, 0.71, 21.8)]:
            rise = mid / location
            scale = rise / (ratio * 0.5)
            yield ratio, _trial(rise, ratio, 60 * scale * (level * scale / goal.force_n) ** (1 / 3))


def _refine(goal, ratio, g, result):
    if isinstance(goal, Latch):
        m = result["metrics"]
        if not m["spacing_mm"] or not m["peak_n"]:
            return None
        scale = goal.spacing_mm / m["spacing_mm"]
        level = m["peak_n"]
    else:
        scale = 1.0
        bare = dict(result["baseline"])
        a, b = goal.start_mm, goal.end_mm
        # A spring cancelling the secant makes both endpoints carry this
        # same load. Refine span for that level, then refit k on the full grid.
        level = bare[b] + b * max(0.0, (bare[a] - bare[b]) / (b - a))
    if level <= 0:
        return None
    return _trial(
        g.rise_mm * scale, ratio, g.span_mm * scale * (scale * level / goal.force_n) ** (1 / 3)
    )


def _rank(goal, result):
    m = result["metrics"]
    if isinstance(goal, Latch):
        if not (m["stable_rest"] and m["stable_second"]):
            return 3, float("inf")
        error = max(
            m["force_error_n"] / goal.tolerance_n, m["spacing_error_mm"] / goal.spacing_tol_mm
        )
    else:
        error = m["worst_n"] / goal.tolerance_n
    return (0 if result["passed"] else 1 if m["reachable"] else 2), error


_FAILURES = (ValueError, ArithmeticError, LinearSolveError, np.linalg.LinAlgError)


def _confirm(goal, result):
    """A passing finalist must also pass with twice the elements and travel steps."""
    if not result["passed"]:
        return result
    try:
        refined = _solve(goal, Geometry(**result["geometry"]), refinement=2)
    except _FAILURES as exc:
        result.update(passed=False, reason=f"Mesh refinement unresolved. {exc}")
        return result
    result["refinement"] = {
        "segments": 32,
        "metrics": refined["metrics"],
        "passed": refined["passed"],
    }
    if not refined["passed"]:
        result.update(passed=False, reason="Refined mesh. " + refined["reason"])
    return result


def design(request: DesignRequest) -> dict:
    """Search a small deterministic family or replay a specified geometry exactly."""
    goal = request.goal
    if request.geometry:
        try:
            return _confirm(goal, dict(_solve(goal, request.geometry), evaluated=1))
        except _FAILURES as exc:
            raise ValueError(f"Could not recheck this geometry. {exc}") from exc
    seen = set()
    results = []
    for ratio, g in _seeds(goal):
        for _ in range(3):
            if g is None or g in seen:
                break
            seen.add(g)
            try:
                result = _solve(goal, g, fit_spring=True)
            except _FAILURES:
                break
            results.append(result)
            if result["passed"] and _rank(goal, result)[1] < 0.05:
                break
            g = _refine(goal, ratio, g, result)
    if not results:
        raise ValueError("No candidate path could be resolved within the toggle search bounds.")
    winner = min(results, key=lambda result: _rank(goal, result))
    if len(seen) > len(results):
        winner["notes"].append(
            f"{len(seen) - len(results)} additional geometries could not be resolved."
        )
    return _confirm(goal, dict(winner, evaluated=len(results)))
