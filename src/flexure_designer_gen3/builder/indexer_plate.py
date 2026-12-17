"""Independent, two-resolution cross-check of the unloaded indexer outline."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.interpolate import CubicHermiteSpline

from .indexer import Request, profile, size

EXAMPLES = Path(__file__).with_name("indexer_examples")
FAMILIES = ("wave", "soft", "arch", "open", "wide")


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
    key = hashlib.sha256(plate.normalize().wkb)
    key.update(json.dumps(options, sort_keys=True).encode())
    for name in ("plane_motion.py", "realized_mesh.py"):
        key.update(Path(__file__).with_name(name).read_bytes())
    return plate, options, key.hexdigest()


def geometry_limit_detail(plate) -> str:
    """Name the outline limits of `plane_motion.trace_plate` that `plate` exceeds.

    The thresholds repeat the ones in `trace_plate`. They are not imported because
    the plate signature hashes plane_motion.py, and editing it would invalidate the
    recorded plate traces.
    """
    xmin, ymin, xmax, ymax = plate.bounds
    extent = max(xmax - xmin, ymax - ymin)
    vertices = len(plate.exterior.coords) + sum(len(ring.coords) for ring in plate.interiors)
    exceeded = []
    if extent > 250:
        exceeded.append(f"largest extent {extent:.1f} mm exceeds 250 mm")
    if vertices > 3000:
        exceeded.append(f"outline has {vertices} vertices, more than 3000")
    if plate.length > 2200:
        exceeded.append(f"outline perimeter {plate.length:.0f} mm exceeds 2200 mm")
    return "; ".join(exceeded)


def compute(req, level):
    from .plane_motion import trace_plate

    plate, options, signature = inputs(req)
    raw = trace_plate(plate, **options, resolution=level)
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
    issues = []
    levels = []
    result = {
        "source": source,
        "signature": signature,
        "levels": levels,
        "resolved": False,
        "passed": False,
    }
    if not records or len(records) > 2 or (len(records) < 2 and records[-1]["resolved"]):
        raise ValueError("Both plate meshes are required.")
    missing = []
    for i, raw in enumerate(records, 1):
        if raw["signature"] != signature or raw["resolution"] != i:
            raise ValueError("The simulation does not match this outline and load.")
        if not raw["resolved"]:
            detail = geometry_limit_detail(plate) if raw["reason"] == "geometry_limit" else ""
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
