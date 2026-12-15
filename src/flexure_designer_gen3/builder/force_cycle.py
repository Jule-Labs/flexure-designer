"""Quasistatic displacement cycle of a guided toggle driven through a series spring.

x is downward apex displacement. At commanded drive travel y the reaction
k*(y-x) balances the toggle, any parallel spring and a constant resisting load.
The stable scalar branches have dy/dx > 0 and a stable held internal tangent.
"""

from __future__ import annotations

from itertools import pairwise
from math import fsum

from pydantic import Field
from scipy.optimize import minimize_scalar

from .force_design import _FAILURES, Geometry, Trace, _Fields


class CycleRequest(_Fields):
    geometry: Geometry
    drive_n_mm: float = Field(ge=0.1, le=5000)
    maximum_mm: float = Field(ge=0.01, le=60)
    load_n: float = Field(ge=0, le=500)


def _work(points):
    """Trapezoidal drive work in N mm (mJ), preserving the acquisition order."""
    return fsum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in pairwise(points))


def _sweep(request, trace, steps):
    """Follow at most two stable branches and a single pair of simple folds.

    Find the actual loss of stability and the opposite landing by root solves.
    Never integrate the intervening unstable equilibrium as a traveled path.
    """
    k = request.drive_n_mm
    parallel = request.geometry.spring_n_mm
    rise = request.geometry.rise_mm
    maximum = request.maximum_mm

    def command(p):
        return p.x + (p.force + parallel * p.x + request.load_n) / k

    def stiffness(p):
        return p.slope + parallel + k

    def at_command(a, b, y):
        return trace.root(a, b, lambda p: command(p) - y)

    # At zero command the payload can push the apex back above its unloaded
    # position. Follow the branch from rest while applying that load.
    rest = trace.at(0)
    start = rest
    if request.load_n:
        for i in range(1, steps + 1):
            p = trace.at(-rise * i / steps)
            if command(p) <= 0:
                start = at_command(p, start, 0)
                break
            start = p
        else:
            raise ValueError("The preload equilibrium lies outside the study range.")

    # Sample up to 2.4 rises, stopping on the first rising branch that reaches
    # the specified reversal. A fold itself is marginal, not a valid reversal.
    if command(rest) >= maximum:
        end = at_command(start, rest, maximum)
    else:
        prev = rest
        for i in range(1, int(2.4 * steps) + 1):
            p = trace.at(rise * i / steps)
            if stiffness(prev) > 0 >= stiffness(p):
                peak = trace.root(prev, p, stiffness)
                if abs(command(peak) - maximum) <= 1e-7:
                    raise ValueError("The reversal is at a marginal turning point.")
                if command(peak) > maximum:
                    end = at_command(prev, peak, maximum)
                    break
            if command(p) >= maximum and stiffness(p) > 0:
                end = at_command(prev, p, maximum)
                break
            prev = p
        else:
            raise ValueError("No reversal within 2.4 times the rise. Reduce the command.")

    # Keep trial Newton/root iterates out of the sampled trajectory. Include
    # subdivision points from continuation, plus a minimum short-stroke grid.
    if end.x - start.x < 0.5 * rise:
        for i in range(1, steps // 2):
            trace.at(start.x + (end.x - start.x) * i / (steps // 2))
    grid = {x: p for x, p in trace.samples.items() if start.x + 1e-8 < x < end.x - 1e-8}
    grid.update({start.x: start, end.x: end})

    def samples():
        return sorted(grid.values(), key=lambda p: p.x)

    # Probe positive local minima for a narrow unstable interval between
    # samples. A tangent touch is marginal and cannot be called a retrace.
    ordered = samples()
    for i, p in enumerate(ordered[1:-1], start=1):
        a, b = ordered[i - 1], ordered[i + 1]
        if 0 < stiffness(p) < stiffness(a) and stiffness(p) <= stiffness(b):
            probe = minimize_scalar(
                lambda x: stiffness(trace.at(x)),
                bounds=(a.x, b.x),
                method="bounded",
                options={"xatol": 1e-8},
            )
            if not probe.success or abs(probe.fun) <= 1e-7:
                raise ValueError("Marginal drive stiffness. Change the drive or reduce travel.")
            grid[probe.x] = trace.at(probe.x)

    folds = []
    for a, b in pairwise(samples()):
        if (stiffness(a) > 0) != (stiffness(b) > 0):
            folds.append(trace.root(a, b, stiffness))
    if len(folds) not in (0, 2):
        raise ValueError("The cycle could not be reduced to one pair of simple turning points.")
    if any(not p.held or stiffness(p) <= 1e-7 for p in (start, end)):
        raise ValueError("The starting or reversal equilibrium is unstable or marginal.")

    # Sample both legs on identical abscissae where they coincide. Pin y at
    # folds/landings to enforce the prescribed zero-command-increment jumps.
    fixed = {start.x: 0.0, end.x: maximum}
    switch = release = None
    internal_gap = False
    if folds:
        upper, lower = folds
        # A previous root search may have cached trial points arbitrarily
        # close to a limit. Retain the converged limit once.
        grid = {
            x: p
            for x, p in grid.items()
            if all(abs(x - f.x) > 1e-8 for f in folds) or p is start or p is end
        }
        grid.update({p.x: p for p in folds})
        switch, release = command(upper), command(lower)
        if not (1e-7 < release < switch - 1e-7 and switch < maximum - 1e-7):
            raise ValueError("The command does not close a full switch and release cycle.")
        first = [p for p in samples() if p.x <= upper.x]
        last = [p for p in samples() if p.x >= lower.x]

        def landing(branch, y):
            for a, b in pairwise(branch):
                if command(a) <= y <= command(b):
                    return at_command(a, b, y)
            raise ValueError("No stable landing found at the jump command.")

        high = landing(last, switch)
        low = landing(first, release)
        grid.update({high.x: high, low.x: low})
        fixed.update({upper.x: switch, high.x: switch, lower.x: release, low.x: release})
        internal_gap = any(not p.held for p in samples() if upper.x < p.x < lower.x)

    def branch(a, b):
        points = []
        for p in samples():
            if not a.x <= p.x <= b.x:
                continue
            if not p.held:
                raise ValueError("An internal mode loses stability on a traveled branch.")
            if not any(p is fold for fold in folds) and stiffness(p) <= 1e-7:
                raise ValueError("The drive cannot stabilize a traveled branch.")
            y = fixed.get(p.x, command(p))
            if points and y < points[-1][0] - 1e-8:
                raise ValueError("A branch reverses before the expected limit.")
            points.append([y, k * (y - p.x), p.x])
        return points

    if folds:
        loading = branch(start, upper) + branch(high, end)
        unloading = (branch(start, low) + branch(lower, end))[::-1]
    else:
        loading = branch(start, end)
        unloading = loading[::-1]
    work = _work(loading) + _work(unloading)
    if folds and work <= 0:
        raise ValueError("No positive loop work resolved for the proposed jumps.")
    return {
        "loading": loading,
        "unloading": unloading,
        "internal_gap": internal_gap,
        "metrics": {"switch_mm": switch, "release_mm": release, "work_mj": work},
    }


def simulate_cycle(request: CycleRequest) -> dict:
    """Withhold numerical claims if either mesh fails or the cycle topology changes."""
    notes = [
        "Uncalibrated guided beam model. Travel runs from 0 to the chosen command and back. "
        "Positive load opposes downward movement. The drive can push and pull.",
        "Jumps assume immediate settling onto the other stable branch at fixed command. "
        "Work is the closed integral of drive force over commanded travel. "
        "Dynamics, friction, material loss, contact and actuator hysteresis are omitted.",
        "Stability checks are sampled. These estimates apply to the guided model only.",
    ]
    try:
        coarse = _sweep(request, Trace(request.geometry, 16), 60)
        fine = _sweep(request, Trace(request.geometry, 32), 120)
        switched = fine["metrics"]["switch_mm"] is not None
        if switched != (coarse["metrics"]["switch_mm"] is not None):
            raise ValueError("The two meshes disagree about whether the mechanism switches.")
        if switched:
            m, f = coarse["metrics"], fine["metrics"]
            # Withhold the result if the two mesh estimates cannot separate
            # switch from release, or if work is smaller than its mesh change.
            if min(m["switch_mm"], f["switch_mm"]) <= max(m["release_mm"], f["release_mm"]):
                raise ValueError("Switch and release are indistinguishable across meshes.")
            if abs(m["work_mj"] - f["work_mj"]) >= min(m["work_mj"], f["work_mj"]):
                raise ValueError("Loop work is unresolved under mesh refinement.")
    except _FAILURES as exc:
        return {
            "kind": "simulation",
            "resolved": False,
            "reason": str(exc),
            "notes": notes,
            "loading": [],
            "unloading": [],
            "metrics": {"switch_mm": None, "release_mm": None, "work_mj": None},
        }
    m = coarse["metrics"]
    if switched:
        reason = "Two modeled jumps with assumed capture."
        notes.insert(
            0,
            f"32 elements per blade. With 16 elements, switch at {m['switch_mm']:.4g} mm, "
            f"release at {m['release_mm']:.4g} mm and work {m['work_mj']:.4g} mJ.",
        )
        if coarse["internal_gap"] or fine["internal_gap"]:
            notes.insert(
                0,
                "An internal mode is unstable between the branches skipped by the jumps. "
                "The landing assumption needs independent verification.",
            )
    else:
        reason = "Both meshes retrace a stable elastic path. No switch in this sweep."
    return {
        "kind": "simulation",
        "resolved": True,
        "capture_validated": False,
        "reason": reason,
        "notes": notes,
        "coarse_metrics": m,
        **fine,
    }
