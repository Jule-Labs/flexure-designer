"""Pure-geometry "reference-likeness" scorecard.

A genuinely compact, folded flexure (good) and a long stretched lever bar (bad)
can share a similar bbox aspect ratio, so aspect alone is insufficient — a
reviewer noted a 3.35:1 bar must not be celebrated as "compact." This scorecard
combines several cheap geometric cues so the generator can tell the two apart:

    - bbox aspect (how stretched the silhouette is),
    - material fill (how much of the bbox is solid),
    - longest near-colinear member run (a "long stretched lever chain" proxy),
    - number of distinct member orientation buckets (a "folds / direction
      changes" proxy),
    - whether the structure wraps >180° around the output anchor (a "supports /
      cradles the output pad" proxy).

This is **pure geometry — no FE**. It reads the rest-state outline
(`composition_outline`) and the per-member centerlines (`render_members`).

Public API:
    reference_likeness(comp) -> dict
        Returns the scorecard dict described in `reference_likeness`'s docstring.
        Outline-derived fields degrade to None if shapely / the outline is
        unavailable; member-derived fields degrade to neutral defaults.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from flexure_designer_gen3.builder.render_members import render_members

# Members within this many degrees collapse to one orientation bucket.
_ORIENT_BUCKET_DEG = 15.0
# Members must share a perpendicular offset (within this, mm) to count as the
# SAME colinear run for the longest-span metric.
_COLINEAR_PERP_TOL_MM = 3.0
# Number of points sampled along each member when measuring angular coverage.
_COVERAGE_SAMPLES = 5
# Locality radius for `wraps_output`, expressed as a multiple of the OUTPUT-
# LOCAL member scale (see `_locality_radius_mm`). A member only contributes to
# the angular-coverage measurement if its NEAREST point to the output anchor is
# within this radius. This stops a distant/disconnected enclosing frame or
# unrelated support loop from being counted as "cradling" the output when only
# the functional stage actually surrounds it.
#
# Heuristic: the local scale is the closest member's nearest-distance to the
# output anchor (the functional stage hugs the output), and the radius is
# `_LOCALITY_RADIUS_K` times that. A genuine cradle sits within a few stage-
# widths of the output (counted); a distant frame is many multiples away
# (excluded). `_LOCALITY_RADIUS_K` is a generous floor so a true wrapping stage
# whose members vary a bit in proximity still all count.
_LOCALITY_RADIUS_K = 6.0
# Absolute floor (mm) so the radius never collapses when the nearest member sits
# right on the output anchor (nearest-distance ~ 0).
_LOCALITY_RADIUS_FLOOR_MM = 5.0


def _outline_geometry(comp):
    """Return the composition outline shapely geometry, or None if unavailable."""
    try:
        from flexure_designer_gen3.builder.export import composition_outline
    except Exception:
        return None
    try:
        geom = composition_outline(comp)
    except Exception:
        return None
    if geom is None or getattr(geom, "is_empty", True):
        return None
    return geom


def _member_axes(comp):
    """Yield ``(centerline, angle_deg_mod180)`` for every member with a centerline."""
    asm = render_members(comp)
    for m in asm.members:
        cl = m.centerline
        if cl is None:
            continue
        coords = list(cl.coords)
        if len(coords) < 2:
            continue
        (x0, y0), (x1, y1) = coords[0], coords[-1]
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0
        yield cl, ang


def _orientation_bucket(angle_deg: float) -> float:
    """Round an angle (mod 180) to the nearest orientation bucket."""
    return (round(angle_deg / _ORIENT_BUCKET_DEG) * _ORIENT_BUCKET_DEG) % 180.0


def _longest_straight_span_mm(comp) -> float:
    """Longest near-colinear run of members projected onto its own axis (mm).

    Members are grouped by orientation bucket AND perpendicular offset bucket so
    only members lying on the SAME line combine into one run. The run's span is
    the spread of all its endpoints along the shared axis direction — a proxy
    for "long stretched lever chain."
    """
    groups: dict[tuple, list] = defaultdict(list)
    for cl, ang in _member_axes(comp):
        bucket = _orientation_bucket(ang)
        th = math.radians(bucket)
        ux, uy = math.cos(th), math.sin(th)
        coords = list(cl.coords)
        mx = sum(p[0] for p in coords) / len(coords)
        my = sum(p[1] for p in coords) / len(coords)
        perp = -mx * uy + my * ux
        perp_bucket = round(perp / _COLINEAR_PERP_TOL_MM)
        groups[(bucket, perp_bucket)].append((coords, ux, uy))

    best = 0.0
    for members in groups.values():
        projs: list[float] = []
        for coords, ux, uy in members:
            for x, y in coords:
                projs.append(x * ux + y * uy)
        if projs:
            best = max(best, max(projs) - min(projs))
    return best


def _n_orientation_buckets(comp) -> int:
    """Count distinct member orientation buckets (proxy for 2D direction changes)."""
    buckets = {_orientation_bucket(ang) for _cl, ang in _member_axes(comp)}
    return len(buckets)


def _locality_radius_mm(members, out_pt) -> float:
    """Radius (mm) around the output within which a member counts as "local".

    Heuristic: anchor the local scale to the CLOSEST member's nearest-distance
    to the output anchor (the functional output stage hugs the output), then
    take ``_LOCALITY_RADIUS_K`` times that, floored at
    ``_LOCALITY_RADIUS_FLOOR_MM``. Members whose nearest point lies beyond the
    result are treated as a distant frame / unrelated support and excluded from
    the wrap measurement. Anchoring on the nearest member (rather than the full
    member-cloud bbox) keeps the radius from being inflated by the very frame
    we want to exclude.
    """
    dists = [cl.distance(out_pt) for cl, _ang in members]
    if not dists:
        return 0.0
    return max(_LOCALITY_RADIUS_FLOOR_MM, _LOCALITY_RADIUS_K * min(dists))


def _wraps_output(comp) -> bool:
    """True if LOCAL members span >180° of angular coverage from the output anchor.

    Samples points along each member's centerline, takes their bearing from the
    output anchor, and measures angular coverage as 360° minus the largest gap
    between consecutive bearings. Coverage > 180° means the structure wraps
    around / cradles the output. Returns False if there's no output anchor or
    too few samples.

    Only members whose nearest point to the output anchor falls within the
    locality radius (see ``_locality_radius_mm``) contribute — a distant
    enclosing frame or unrelated support loop must not be read as cradling the
    output.
    """
    out = None
    for a in comp.anchors:
        if a.role == "output":
            out = (a.x_mm, a.y_mm)
            break
    if out is None:
        return False

    members = list(_member_axes(comp))

    from shapely.geometry import Point  # noqa: PLC0415

    out_pt = Point(out[0], out[1])
    radius = _locality_radius_mm(members, out_pt)

    bearings: list[float] = []
    for cl, _ang in members:
        # Locality filter: skip members whose nearest point is beyond the radius.
        if radius > 0.0 and cl.distance(out_pt) > radius:
            continue
        for i in range(_COVERAGE_SAMPLES):
            t = i / (_COVERAGE_SAMPLES - 1) if _COVERAGE_SAMPLES > 1 else 0.0
            p = cl.interpolate(t, normalized=True)
            dx, dy = p.x - out[0], p.y - out[1]
            if abs(dx) < 1e-9 and abs(dy) < 1e-9:
                continue
            bearings.append(math.degrees(math.atan2(dy, dx)) % 360.0)

    if len(bearings) < 2:
        return False
    bearings.sort()
    gaps = [bearings[i + 1] - bearings[i] for i in range(len(bearings) - 1)]
    gaps.append(360.0 - bearings[-1] + bearings[0])
    coverage = 360.0 - max(gaps)
    return coverage > 180.0


def reference_likeness(comp) -> dict[str, Any]:
    """Pure-geometry scorecard distinguishing compact folded flexures from bars.

    Returns a dict with:
        bbox_w_mm, bbox_h_mm: outline bounding-box width / height (mm), or None.
        bbox_aspect: max(w, h) / min(w, h), >= 1 (1.0 = square), or None.
        material_fill: outline.area / bbox_area in 0..1, or None.
        longest_straight_span_mm: longest near-colinear member run length (mm).
        n_orientation_buckets: count of distinct 15°-rounded member orientations.
        n_direction_changes: alias of ``n_orientation_buckets`` (WATT-plan name).
        wraps_output: True if LOCAL members cover >180° around the output anchor.

    Outline-derived fields (bbox_*, material_fill) are None when shapely or the
    outline is unavailable; member-derived fields keep working from centerlines.
    """
    geom = _outline_geometry(comp)
    if geom is not None:
        minx, miny, maxx, maxy = geom.bounds
        w = maxx - minx
        h = maxy - miny
        bbox_w_mm: float | None = w
        bbox_h_mm: float | None = h
        lo, hi = (min(w, h), max(w, h))
        bbox_aspect: float | None = (hi / lo) if lo > 0 else None
        bbox_area = w * h
        material_fill: float | None = (geom.area / bbox_area) if bbox_area > 0 else None
    else:
        bbox_w_mm = bbox_h_mm = bbox_aspect = material_fill = None

    n_buckets = _n_orientation_buckets(comp)
    return {
        "bbox_w_mm": bbox_w_mm,
        "bbox_h_mm": bbox_h_mm,
        "bbox_aspect": bbox_aspect,
        "material_fill": material_fill,
        "longest_straight_span_mm": _longest_straight_span_mm(comp),
        "n_orientation_buckets": n_buckets,
        # WATT-plan alias — same value, kept alongside the original key.
        "n_direction_changes": n_buckets,
        "wraps_output": _wraps_output(comp),
    }
