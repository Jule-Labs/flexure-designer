"""Nominal wire EDM stage profiles and a planar kerf accessibility screen."""

from __future__ import annotations

import math

from shapely.geometry import Polygon, box
from shapely.ops import polylabel

from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes

_BUFFER_SEGMENTS = 32


def _screen_waste(waste, nominal, label, radius, errors, warnings, *, exterior=False):
    """Erode the waste to find wire centers, then check what their sweep misses."""
    epsilon = max(1e-9, radius * 1e-8)
    centers = waste.buffer(-(radius + epsilon), quad_segs=_BUFFER_SEGMENTS)
    if centers.is_empty:
        errors.append(f"{label} vanishes at the specified kerf.")
        return None
    if centers.geom_type != "Polygon" or len(centers.interiors) != int(exterior):
        errors.append(f"{label} has disconnected access or a pinched channel at this kerf.")
        return None

    # A missing recess deeper than one additional radius indicates an
    # inaccessible feature, including blind channels that simply disappear.
    reach = centers.buffer(2 * radius + epsilon, quad_segs=_BUFFER_SEGMENTS)
    if nominal.difference(reach).area > epsilon**2:
        errors.append(f"{label} has a recess inaccessible at the specified kerf.")
        return None

    # Allow for polygonized round buffers and tiny facets in sampled arcs.
    swept = centers.buffer(radius * 1.01 + epsilon, quad_segs=_BUFFER_SEGMENTS)
    if nominal.difference(swept).area > epsilon**2:
        warnings.append(f"{label} may require internal radii below the kerf radius.")
    return centers


def drawing_info(polygon, kerf_mm) -> dict:
    """Summarize profiles, threading suggestions, and kerf screening in world mm.

    Each starter is inside its nominal waste hole, with at least the kerf
    radius of boundary clearance. The caller must size and approve threading
    holes for its machining setup.
    """
    info = {
        "eligible": False,
        "perimeter_count": 0,
        "hole_count": 0,
        "cut_profile_count": 0,
        "starter_positions": [],
        "warnings": [],
        "errors": [],
        "kerf_mm": None,
    }
    errors = info["errors"]
    warnings = info["warnings"]
    try:
        kerf = float(kerf_mm)
    except (TypeError, ValueError, OverflowError):
        kerf = math.nan
    if not math.isfinite(kerf) or kerf <= 0:
        errors.append("Kerf must be a positive finite value in mm.")
    else:
        info["kerf_mm"] = kerf

    if not isinstance(polygon, Polygon) or polygon.is_empty:
        errors.append("The drawing requires a single nonempty stage polygon.")
        return info
    rings = [polygon.exterior, *polygon.interiors]
    if (
        any(
            len(point) != 2 or not all(map(math.isfinite, point))
            for ring in rings
            for point in ring.coords
        )
        or not polygon.is_valid
        or not math.isfinite(polygon.area)
        or polygon.area <= 0
    ):
        errors.append("The drawing requires valid finite 2D stage geometry.")
        return info
    info.update(perimeter_count=1, hole_count=len(polygon.interiors), cut_profile_count=len(rings))
    if any(ring.intersects(other) for i, ring in enumerate(rings) for other in rings[:i]):
        errors.append("Cut profiles touch each other.")
    if errors:
        return info

    radius = kerf / 2
    min_x, min_y, max_x, max_y = polygon.bounds
    # Pad the exterior domain so the box cannot limit approach to the part,
    # and keep its artificial corners out of the swept coverage checks.
    pad = 4 * kerf
    workspace_bounds = (min_x - pad, min_y - pad, max_x + pad, max_y + pad)
    if not all(map(math.isfinite, workspace_bounds)):
        errors.append("Stage bounds and kerf exceed the drawing screen’s numeric range.")
        return info
    workspace = box(*workspace_bounds)
    perimeter = Polygon(polygon.exterior)
    exterior_waste = workspace.difference(perimeter)
    nearby_exterior = box(min_x - radius, min_y - radius, max_x + radius, max_y + radius)
    _screen_waste(
        exterior_waste,
        exterior_waste.intersection(nearby_exterior),
        "Exterior profile",
        radius,
        errors,
        warnings,
        exterior=True,
    )
    for index, interior in enumerate(polygon.interiors, 1):
        hole = Polygon(interior)
        label = f"Hole {index}"
        centers = _screen_waste(hole, hole, label, radius, errors, warnings)
        if centers is None:
            continue
        # Prefer the roomiest location for threading. Fall back to a
        # verified center for a slot barely wider than the wire.
        point = polylabel(hole, tolerance=0.025)
        if not centers.covers(point):
            point = centers.representative_point()
        clearance = hole.boundary.distance(point)
        if not hole.contains(point) or clearance < radius:
            errors.append(f"{label} has no verified threading start position.")
            continue
        info["starter_positions"].append(
            {
                "hole_index": index,
                "x_mm": point.x,
                "y_mm": point.y,
                "clearance_mm": clearance,
            }
        )
    info["eligible"] = not errors
    return info


def drawing_bytes(polygon, kerf_mm, fmt: str) -> bytes:
    """Write nominal closed cut profiles in millimetres for CAM review."""
    if fmt not in ("dxf", "svg"):
        raise ValueError(f"Unknown drawing format {fmt!r}. Expected dxf or svg.")
    info = drawing_info(polygon, kerf_mm)
    if not info["eligible"]:
        raise ValueError(" ".join(info["errors"]))
    if fmt == "dxf":
        return geometry_to_dxf_bytes(polygon)

    min_x, min_y, max_x, max_y = polygon.bounds
    margin = 1.0
    width = max_x - min_x + 2 * margin
    height = max_y - min_y + 2 * margin
    paths = []
    for ring in [polygon.exterior, *polygon.interiors]:
        points = " L ".join(f"{x} {y}" for x, y in list(ring.coords)[:-1])
        paths.append(f'    <path d="M {points} Z" />')
    body = "\n".join(paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{width}mm" height="{height}mm" '
        f'viewBox="{min_x - margin} {-max_y - margin} {width} {height}">\n'
        '  <g id="CUT" transform="scale(1 -1)" fill="none" stroke="#37474f" stroke-width="0.05">\n'
        f"{body}\n"
        "  </g>\n"
        "</svg>\n"
    ).encode()
