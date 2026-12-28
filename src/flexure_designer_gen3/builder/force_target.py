"""Score a single monotone branch of a Freeform force trace against a saved target."""
from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class TargetPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_mm: Number
    force_n: Number
    tolerance_n: Number | None = Field(default=None, ge=0)


class ForceTarget(BaseModel):
    """Piecewise linear force and optional symmetric error band in drive coordinates."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    displacement_unit: Literal["mm"] = "mm"
    force_unit: Literal["N"] = "N"
    direction: int = Field(strict=True)
    interval_mm: tuple[Number, Number]
    points: tuple[TargetPoint, ...] = Field(min_length=2)
    branch: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode="after")
    def check_curve(self) -> Self:
        if self.direction not in (-1, 1):
            raise ValueError("direction must be +1 or -1")
        if any(a.input_mm >= b.input_mm for a, b in pairwise(self.points)):
            raise ValueError("target displacements must be strictly increasing")
        lo, hi = self.interval_mm
        if not self.points[0].input_mm <= lo < hi <= self.points[-1].input_mm:
            raise ValueError("interval must have positive width within the target points")
        if len({p.tolerance_n is None for p in self.points}) > 1:
            raise ValueError("specify tolerance_n on every point or omit it throughout")
        return self


def _branches(samples):
    """Keep acquisition order. Adjacent branches share a turning point."""
    start = 0
    increasing = None
    for i, (a, b) in enumerate(pairwise(samples)):
        if a[0] == b[0]:
            # A vertical jump separates two different forces at one displacement.
            yield samples[start:i + 1]
            start = i + 1
            increasing = None
        else:
            rising = b[0] > a[0]
            if increasing is not None and rising != increasing:
                yield samples[start:i + 1]
                start = i
            increasing = rising
    if start < len(samples):
        yield samples[start:]


def score_trace(target: ForceTarget, trace: dict) -> dict:
    """Compare signed input forces over the entire interval, without extrapolating.

    RMS is integrated over displacement, so adding collinear points cannot improve
    a score. A missing interval has no score. Eligibility describes the target
    alone, independently of stability and other design checks.
    """
    unmet = []
    report = {
        "eligible": False, "unmet": unmet, "branch": target.branch, "branches_mm": [],
        "covered_mm": None, "rms_error_n": None, "max_error_n": None,
    }
    if trace.get("ok") is not True:
        unmet.append(trace.get("reason") or "Trace unavailable")
        return report
    if trace.get("ended") != "stroke":
        unmet.append("Incomplete trace stopped before the declared stroke")
    if (trace.get("step_check") or {}).get("status") != "ok":
        unmet.append("Half-step check changed or could not confirm the peak")
    if type(trace.get("direction")) is not int or trace["direction"] != target.direction:
        unmet.append("Drive direction differs from the target")
        return report

    samples = []
    try:
        for point in trace["points"]:
            pair = point["input_mm"], point["force_n"]
            if not all(type(v) in (float, int) and np.isfinite(float(v)) for v in pair):
                raise ValueError
            if not samples or samples[-1] != pair:
                samples.append(pair)
    except (KeyError, TypeError, ValueError, OverflowError):
        unmet.append("Trace needs finite input_mm and force_n values")
        return report

    if "stroke_mm" in trace:
        stroke = trace["stroke_mm"]
        if (
            type(stroke) not in (int, float)
            or not 0 < stroke < float("inf")
            or not samples
            or not np.isclose(samples[-1][0], float(stroke), rtol=1e-9, atol=0)
        ):
            unmet.append("Final sample does not confirm the declared stroke")

    branches = list(_branches(samples))
    report["branches_mm"] = [[b[0][0], b[-1][0]] for b in branches]
    if len(branches) > 1 and target.branch is None:
        unmet.append("Select a branch for this folded trace")
        return report
    index = target.branch or 0
    if index >= len(branches):
        unmet.append("Requested branch is unavailable")
        return report
    report["branch"] = index
    branch = branches[index]
    if branch[0][0] > branch[-1][0]:
        branch = branch[::-1]
    x, force = np.asarray(branch, dtype=float).T
    lo, hi = target.interval_mm
    left, right = max(lo, float(x[0])), min(hi, float(x[-1]))
    if left <= right:
        report["covered_mm"] = [left, right]
    if left > lo or right < hi:
        unmet.append("Branch does not cover the full target interval")
        return report

    # Between consecutive knots of either curve the error is linear. Its
    # absolute maximum and any band violation occur at one of the endpoints.
    tx = np.array([p.input_mm for p in target.points])
    knots = np.union1d(x, tx)
    grid = np.r_[lo, knots[(knots > lo) & (knots < hi)], hi]
    actual = np.interp(grid, x, force)
    requested = np.interp(grid, tx, [p.force_n for p in target.points])
    error = actual - requested
    peak = float(np.max(np.abs(error)))
    widths = np.diff(grid)
    if not np.isfinite(peak) or not np.isfinite(hi - lo):
        unmet.append("Force error or displacement range exceeds numeric limits")
        return report
    # Normalize before squaring to avoid overflow. On each segment the mean
    # square of a linear function with endpoints a and b is (a² + ab + b²)/3.
    scaled = error / peak if peak else error
    a, b = scaled[:-1], scaled[1:]
    mean_square = np.average((a * a + a * b + b * b) / 3, weights=widths)
    report["rms_error_n"] = float(peak * np.sqrt(mean_square))
    report["max_error_n"] = peak
    if target.points[0].tolerance_n is not None:
        band = np.interp(grid, tx, [p.tolerance_n for p in target.points])
        excess = np.abs(error) - band
        worst = int(np.argmax(excess))
        if excess[worst] > 1e-12:
            report["tolerance_miss"] = {
                "input_mm": float(grid[worst]),
                "force_n": float(actual[worst]),
                "target_n": float(requested[worst]),
                "tolerance_n": float(band[worst]),
                "excess_n": float(excess[worst]),
            }
            unmet.append(
                f"Force tolerance exceeded by {excess[worst]:.6g} N at {grid[worst]:.6g} mm"
            )
    report["eligible"] = not unmet
    return report
