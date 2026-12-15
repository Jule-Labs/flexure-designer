"""Checks applied to slotted finalists, independently of the ranking objective."""

from dataclasses import replace
from math import isfinite

from shapely import Polygon, box
from shapely.errors import GEOSException

from flexure_designer_gen3.builder.stage_interfaces import zones
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_search import limits


def clearance_callback(spec, layout):
    from flexure_designer_gen3.builder.stage_motion import motion_report

    exclusions = tuple(zones(spec))
    pockets = tuple(Polygon(t.corners) for t in layout.actuators)
    if layout.stack:
        pockets += (box(*layout.stack),)

    def evaluate(polygon, points, connectivity, displacement, offset=None):
        try:
            result = motion_report(
                polygon, points, connectivity, displacement, exclusions, pockets, offset=offset
            )
            if result.get("xy") is not None:
                result["xy"] = list(spec.world(*result["xy"]))
            return result
        except (ArithmeticError, ValueError, RuntimeError, GEOSException) as exc:
            return {"status": "unresolved", "reason": str(exc)}

    return evaluate


def assess(spec, plate, failed, *, screen_only=False):
    """Annotate both command directions. Missing evidence never qualifies a finalist."""
    unknown = []
    usage = limits(spec, plate)
    usage["neck stress"] = (
        max(
            plate["neck_stress"],
            plate.get("convergence", {}).get("coarse", {}).get("neck_stress", 0),
        )
        / spec.max_stress
    )
    motion = plate.get("motion") or {}
    if not screen_only:
        if motion.get("status") == "collision":
            failed.append("motion clearance")
        elif motion.get("status") != "clear":
            unknown.append("motion clearance")

    combined = plate.get("combined") or {}
    piezo = spec.drive == "piezo"
    requested = spec.payload_n > 0 or (piezo and spec.max_seat_rotation > 0)
    if piezo:
        peak = max(abs(t["force"]) for t in plate.get("stacks", [plate]))
        usage["preload"] = peak / max(spec.preload, 1e-12)

    if requested and not screen_only and not combined.get("converged"):
        unknown.append("combined load mesh agreement")

    def assess_endpoint(case, direction, *, coarse=False):
        if not case:
            unknown.append(f"{direction} under load")
            return
        if piezo:
            forces = [t["force"] for t in case["stacks"]]
            if not forces:
                unknown.append(f"{direction} actuator forces")
                return
            case["compression_n"] = spec.preload + min(forces)
            if case["compression_n"] <= 0 and requested:
                failed.append(f"{direction} stack compression")
            usage["preload"] = max(usage["preload"], -min(forces) / max(spec.preload, 1e-12))
        if not requested:
            return

        def check(name, value, limit):
            if not limit:
                return
            key = f"{direction} {name}"
            if value is None or not isfinite(value):
                unknown.append(key)
            else:
                usage[key] = max(usage.get(key, 0), abs(value) / limit)
                if abs(value) > limit:
                    failed.append(key + (" on coarse mesh" if coarse else ""))

        check("force", case["force"], spec.max_force)
        check("face tilt", case["tilt"], spec.max_tilt)
        check("bow", case["bow"], spec.max_bow)
        if spec.payload_n:
            check("neck stress", case.get("neck_stress"), spec.max_stress)
            if case.get("stress_xy") is not None:
                case["stress_xy"] = list(spec.world(*case["stress_xy"]))
        if piezo:
            check("seat rotation", case["seat_rotation_mrad"], spec.max_seat_rotation)
            check("seat gap", case["seat_skew"], spec.max_seat_skew)
            check(
                "seat motion",
                max(abs(t["face_side_um"]) for t in case["stacks"]),
                spec.max_stack_side,
            )
        else:
            check("drive motion", case["input_side_um"], 10 * spec.stroke * spec.max_input_drift)

    coarse = plate.get("convergence", {}).get("coarse", {}).get("combined", {})
    for direction in ("extension", "contraction"):
        if combined or requested:
            assess_endpoint(combined.get(direction), direction)
        if requested and not screen_only:
            assess_endpoint(coarse.get(direction), direction, coarse=True)
    failed[:] = dict.fromkeys(failed)
    unknown = list(dict.fromkeys(unknown))
    return unknown, {k: v for k, v in usage.items() if isfinite(v)}


def offset_webs(spec, pattern, profile, bias_mm):
    """Apply a common finished-width error, including necks widened by a profile floor."""
    layout = build(spec, pattern)
    widths = [path[2] for path in layout.web_paths(spec.depth)]
    offsets = pattern.web_offsets or (0.0,) * len(widths)
    targets = [max(width, profile.waist_floor) + bias_mm for width in widths]
    if min(targets) < spec.min_web - 1e-9:
        raise ValueError("The perturbed neck falls below the requested minimum web.")
    changed = replace(
        pattern,
        web_offsets=tuple(
            original + target - width
            for original, target, width in zip(offsets, targets, widths, strict=True)
        ),
    )
    return changed, profile.model_copy(update={"waist_floor": 0.0})
