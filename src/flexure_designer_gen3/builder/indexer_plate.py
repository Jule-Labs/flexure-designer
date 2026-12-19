"""Independent, two-resolution cross-check of the unloaded indexer outline."""

from __future__ import annotations

import ast
import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Literal

import numpy as np
import shapely
from scipy.interpolate import CubicHermiteSpline

from .indexer import Request, profile, size
from .plate_limits import PlateLimits

EXAMPLES = Path(__file__).with_name("indexer_examples")
FAMILIES = ("wave", "soft", "arch", "open", "wide")
# The outline is cut on a 1e-8 mm grid. Many points fall exactly between two grid
# lines, and the last bit of the platform's arithmetic decides which one they take.
OUTLINE_TOL_MM = 1.5e-8  # One grid step on both axes, including diagonal motion.


@cache
def _recorded_outlines():
    """The exact outlines behind the recorded traces."""
    paths = sorted(EXAMPLES.glob("*.json"))
    return [shapely.from_wkt(json.loads(p.read_text())[0]["outline"]) for p in paths]


def outline(plate):
    """Normalized outline for the signature.

    A plate that is point for point within OUTLINE_TOL_MM of a recorded outline
    is that outline. Rounding instead would only move the ties to another grid.
    """
    plate = plate.normalize()
    for known in _recorded_outlines():
        if shapely.equals_exact(plate, known, OUTLINE_TOL_MM):
            return known
    return plate


def used_source(text, names):
    """Source of the module-level definitions that `names` need, in file order."""
    nodes = {}
    for node in ast.parse(text).body:
        targets = getattr(node, "targets", None) or [getattr(node, "target", node)]
        for target in targets:
            name = getattr(target, "name", None) or getattr(target, "id", None)
            if name:
                nodes.setdefault(name, []).append(node)
    wanted, found = list(names), {}
    while wanted:
        name = wanted.pop()
        if name in found or name not in nodes:
            continue
        found[name] = nodes[name]
        wanted += [n.id for d in nodes[name] for n in ast.walk(d) if isinstance(n, ast.Name)]
    used = sorted((n for group in found.values() for n in group), key=lambda n: n.lineno)
    # A segment starts at `def` or `class`, so add the decorators.
    return "\n".join(
        ast.get_source_segment(text, part)
        for node in used
        for part in (*getattr(node, "decorator_list", ()), node)
    )


@cache
def solver_source():
    """Everything in the plate solver, and the parts of the mesher that it uses."""
    motion = Path(__file__).with_name("plane_motion.py").read_text(encoding="utf-8")
    mesher = Path(__file__).with_name("realized_mesh.py").read_text(encoding="utf-8")
    names = [
        alias.name
        for node in ast.walk(ast.parse(motion))
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("realized_mesh")
        for alias in node.names
    ]
    return motion + used_source(mesher, names)


def inputs(req):
    g = size(req)
    plate, info = profile(g)
    # A manually sized design can have a valid rest outside 110% of the
    # requested step. Include the admissible band up to the beam study's
    # travel limit, with headroom to observe a positive force beyond it.
    upper = min(2.1 * g.rise_mm, req.brief.pitch_mm + req.brief.tolerance_mm)
    pitch = max(req.brief.pitch_mm, upper / 1.07)
    targets = np.arange(23) * (pitch / 20)
    options = {
        "depth_mm": float(req.brief.depth_mm),
        "young_mpa": float(req.brief.young_gpa * 1000),
        "drive_xy": info["drive_xy"],
        "drive_radius_mm": min(1.5, g.shuttle_mm / 4),
        "fixed_x_mm": info["fixed_x_mm"],
        "targets_mm": np.r_[targets, -targets].tolist(),
        "poisson": 0.3,
    }
    # Re-evaluate acceptance every time. A change to the physical model,
    # plate geometry or boundary conditions must never reuse the old trace.
    key = hashlib.sha256()
    # Only absorb grid noise for identical design dimensions.
    key.update(json.dumps(g.model_dump(mode="json"), sort_keys=True).encode())
    shape = outline(plate)
    for ring in (shape.exterior, *shape.interiors):
        key.update((np.asarray(ring.coords, dtype="<f8") + 0.0).tobytes())  # no negative zero
    key.update(json.dumps(options, sort_keys=True).encode())
    key.update(solver_source().encode())
    return plate, options, key.hexdigest()


def geometry_limit_detail(plate, limits: PlateLimits | None = None) -> str:
    """Name the outline limits of `plane_motion.trace_plate` that `plate` exceeds."""
    return "; ".join((limits or PlateLimits.from_env()).outline_excess(plate))


def compute(req, level, limits: PlateLimits | None = None):
    """One mesh level. The limits come from the environment unless given."""
    from .plane_motion import trace_plate

    plate, options, signature = inputs(req)
    limits = limits or PlateLimits.from_env()
    raw = trace_plate(plate, **options, resolution=level, limits=limits)
    return {"signature": signature, "resolution": level, **raw}


def direction(samples, sign):
    """Find both crossings and effort extrema on the centre-connected path."""
    x = sign * np.array([p["travel_mm"] for p in samples])
    f = sign * np.array([p["force_n"] for p in samples])
    slopes = np.array([p["tangent_n_per_mm"] for p in samples])
    if len(x) != 23 or not np.isfinite(np.r_[x, f, slopes]).all() or min(np.diff(x)) <= 0:
        raise ValueError("The plate sweep is incomplete.")
    if abs(f[0]) > 1e-5 or slopes[0] <= 0:
        raise ValueError("The as-cut centre is unresolved.")
    spline = CubicHermiteSpline(x, f, slopes, extrapolate=False)
    roots = [float(v) for v in spline.roots(extrapolate=False) if v > x[-1] * 1e-6]
    if len(roots) != 2 or spline(roots[0], 1) >= 0 or spline(roots[1], 1) <= 0:
        raise ValueError("The plate sweep did not recover an outer rest and a barrier.")
    saddle, end = roots
    peaks = [float(v) for v in spline.derivative().roots(extrapolate=False) if 0 < v < end]
    # Require direct force observations of both signs, and an observed
    # positive return to the stable side. Do not rely on a spline overshoot.
    if len(peaks) != 2 or not peaks[0] < saddle < peaks[1] or min(f) >= 0 or f[-1] <= 0:
        raise ValueError("The plate force peaks need a finer sweep.")
    return {
        "pitch_mm": end,
        "saddle_mm": saddle,
        "effort_n": float(spline(peaks[0])),
        "hold_n": float(-spline(peaks[1])),
        "outer_n_mm": float(spline(end, 1)),
        "barrier_mj": float(spline.integrate(0, saddle)),
        "return_barrier_mj": float(-spline.integrate(saddle, end)),
    }


def assess(req, records, source: Literal["recorded", "fresh"]):
    plate, options, signature = inputs(req)
    brief = req.brief
    limits = PlateLimits.from_env()
    issues = []
    levels = []
    # Cost notes only. They never change `resolved` or `passed`.
    warnings = [
        w for i, raw in enumerate(records, 1) for w in limits.usage_warnings(raw, f"Mesh {i}")
    ]
    result = {
        "source": source,
        "signature": signature,
        "levels": levels,
        "resolved": False,
        "passed": False,
        # Both meshes ran to the end. A finished check that is not `passed` is a miss,
        # even when `resolved` is False because the sweep found no outer rest.
        "finished": len(records) == 2 and all(raw["resolved"] for raw in records),
        "warnings": warnings,
    }
    if not records or len(records) > 2 or (len(records) < 2 and records[-1]["resolved"]):
        raise ValueError("Both plate meshes are required.")
    missing = []
    for i, raw in enumerate(records, 1):
        if raw["signature"] != signature or raw["resolution"] != i:
            raise ValueError("The simulation does not match this outline and load.")
        if not raw["resolved"]:
            if raw["reason"] == "geometry_limit":
                detail = geometry_limit_detail(plate, limits)
            else:
                detail = limits.stop_detail(raw)
            detail = f" ({detail})" if detail else ""
            result["reason"] = (
                f"Mesh {i} stopped. {raw['reason'].replace('_', ' ')}{detail}. "
                "Plate response unresolved."
            )
            return result
        samples = raw["samples"]
        if any(
            not np.isfinite(p[k]) or p[k] < 0
            for p in samples
            for k in ("stress_mpa", "peak_stress_mpa", "residual_n")
        ):
            raise ValueError("The plate stress or residual is invalid.")
        if len(samples) != 46 or not np.allclose(
            [p["travel_mm"] for p in samples], options["targets_mm"], atol=1e-9, rtol=0
        ):
            raise ValueError("The plate paths are incomplete.")
        level = {
            "nodes": raw["nodes"],
            "elements": raw["elements"],
            "curve": [[p["travel_mm"], p["force_n"]] for p in samples],
            "stress_mpa": max(p["stress_mpa"] for p in samples),
            "peak_stress_mpa": max(p["peak_stress_mpa"] for p in samples),
            "max_residual_n": max(p["residual_n"] for p in samples),
        }
        levels.append(level)
        if level["peak_stress_mpa"] > brief.stress_mpa:
            issues.append("The sampled local plate stress exceeds the limit.")
        for name, sign, path in [("down", 1, samples[:23]), ("up", -1, samples[23:])]:
            try:
                level[name] = m = direction(path, sign)
            except ValueError as exc:
                missing.append(f"Mesh {i}, {name}. {exc}")
                continue
            if abs(m["pitch_mm"] - brief.pitch_mm) > brief.tolerance_mm:
                issues.append(f"The {name} step misses its tolerance.")
            if abs(m["effort_n"] - brief.effort_n) > brief.tolerance_n:
                issues.append(f"The {name} push force misses its tolerance.")
            if m["hold_n"] < brief.hold_n:
                issues.append(f"The {name} position releases below the requested load.")
    if missing:
        result["reason"] = " ".join(missing)
        return result
    first, fine = levels
    if first["nodes"] >= fine["nodes"]:
        result["reason"] = "The second mesh did not refine the plate."
        return result
    for name in ("up", "down"):
        for key in ("pitch_mm", "effort_n", "hold_n"):
            if abs(first[name][key] - fine[name][key]) > 0.05 * fine[name][key]:
                issues.append(f"Meshes disagree by more than 5% on {name} {key.split('_')[0]}.")
    for key in ("stress_mpa", "peak_stress_mpa"):
        if abs(first[key] - fine[key]) > 0.1 * fine[key]:
            issues.append("Mesh refinement changed a plate stress estimate by over 10%.")
    result.update(
        resolved=True,
        passed=not issues,
        reason=" ".join(dict.fromkeys(issues))
        or "Both plate meshes meet the sampled motion, effort and stress limits.",
    )
    return result


def width_case(request: Request, delta: float) -> Request:
    nominal = size(request)
    g = nominal.model_copy(update={"blade_t_mm": round(nominal.blade_t_mm + delta, 12)})
    return request.model_copy(update={"geometry": g})


def recorded(req):
    """Reuse only an identical cut, material, load and solver, regardless of UI label."""
    signature = inputs(req)[2]
    for path in EXAMPLES.glob("*.json"):
        data = json.loads(path.read_text())
        if data[0]["signature"] == signature:
            return assess(req, data, "recorded")
    return None


if __name__ == "__main__":
    import sys

    # Separate process so Gmsh owns its main thread and its global state.
    print(
        json.dumps(
            compute(Request.model_validate_json(sys.stdin.read()), int(sys.argv[1])),
            allow_nan=False,
        )
    )
