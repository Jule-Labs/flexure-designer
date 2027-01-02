"""Fabrication refiner — turn a composition into fab-ready geometry.

Phase 1 (this module): a generated frame (envelope-border ring + solid tabs to
each mount anchor) and mounting holes, unioned with the mechanism outline into a
complete FDM part. See docs/superpowers/specs/2026-05-29-builder-fabrication-refiner-design.md.

Wire-EDM slot inversion is Phase 2 and lives elsewhere.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

logger = logging.getLogger(__name__)

# Extra buffer (mm) beyond the frame band + clearance, so the envelope->bbox
# fallback fires before tight-fit geometry surprises the frame.
_FALLBACK_SAFETY_MM = 2.0

# Shared blade-root/tip <-> mount-anchor matching tolerance (mm). Reviewer H3(a):
# `mount_root_directions` and `blade_root_burial_mm` used to run this SAME match
# at two DIFFERENT tolerances (1.0 mm vs 0.25 mm) -- a blade root sitting between
# them got a direction (so the keep pad clipped a half-plane) but no burial row
# (so nothing detected it), and the half-plane was centred on the ANCHOR rather
# than the blade's own (offset) end face, silently severing the blade from
# ground. Both functions -- and every `_mount_keep_region` caller -- now share
# ONE tolerance and ONE matching helper (`_mount_blade_match`).
MOUNT_MATCH_TOL_MM = 1.0

# Lateral probe margin (mm) added to a blade's own half-thickness when walking
# `blade_root_burial_mm`'s free/buried probe. Independent of MOUNT_MATCH_TOL_MM
# (a match-distance tolerance) -- this is a geometric probe-placement constant.
_BURIAL_LATERAL_MARGIN_MM = 0.25

# A matched blade end farther than this from its mount anchor is considered
# "offset": the keep-pad half-plane centres on the blade's own end face rather
# than the anchor point (H3a fix). Anchors and blade ends usually coincide
# exactly (offset ~ 0), so this only fires for genuinely offset compositions.
_MOUNT_OFFSET_CENTER_TOL_MM = 0.05
# A flexure end this close to (or inside) a grounded link's outline is "attached" to that link.
_ISLAND_ATTACH_TOL_MM = 0.5

# Keep-pad half-plane overlap past the blade end face (mm); see _mount_keep_region.
_KEEP_FACE_OVERLAP_MM = 1e-3


def _frame_outer(comp: "Composition", frame_width_mm: float, frame_clearance_mm: float):
    """The frame's outer boundary box.

    Default: the user's envelope rectangle (origin-anchored at (0,0)). Fallback:
    the mechanism bounding box + margin, when the mechanism does not fit inside
    the envelope with room for the frame band + clearance.
    """
    from shapely.geometry import box
    from flexure_designer_gen3.builder.export import composition_outline

    w, h = comp.envelope.width_mm, comp.envelope.height_mm
    outer = box(0.0, 0.0, w, h)
    margin = frame_width_mm + frame_clearance_mm + _FALLBACK_SAFETY_MM
    mech = composition_outline(comp)
    if not mech.is_empty:
        minx, miny, maxx, maxy = mech.bounds
        if minx < margin or miny < margin or maxx > w - margin or maxy > h - margin:
            outer = box(minx - margin, miny - margin, maxx + margin, maxy + margin)
            logger.warning(
                "Frame outer boundary fell back to the mechanism bbox + margin: the "
                "%.0fx%.0f mm envelope is too small for the mechanism.", w, h)
    # Every mount must be enclosed by `outer`, else its tab cannot reach the ring
    # and unary_union would leave a disconnected stub (MultiPolygon).
    ox0, oy0, ox1, oy1 = outer.bounds
    nx0, ny0, nx1, ny1 = ox0, oy0, ox1, oy1
    for a in comp.anchors:
        if a.role != "mount":
            continue
        if a.x_mm < ox0 or a.x_mm > ox1 or a.y_mm < oy0 or a.y_mm > oy1:
            nx0, ny0 = min(nx0, a.x_mm - margin), min(ny0, a.y_mm - margin)
            nx1, ny1 = max(nx1, a.x_mm + margin), max(ny1, a.y_mm + margin)
    if (nx0, ny0, nx1, ny1) != (ox0, oy0, ox1, oy1):
        outer = box(nx0, ny0, nx1, ny1)
        logger.warning("Frame outer boundary expanded to enclose mount anchor(s) "
                       "outside the envelope.")
    return outer


def frame_fallback_provenance(comp: "Composition", frame_width_mm: float | None = None,
                              frame_clearance_mm: float = 1.0) -> dict:
    """Structured report of whether the frame outer boundary grew BEYOND the
    declared envelope, returned as DATA rather than a log line.

    ``_frame_outer`` can enlarge the realized frame in TWO ways, and a fixed-area
    claim is only honest when NEITHER fired (the declared envelope actually
    contained the whole part):

    * ``fell_back`` — the mechanism bbox + margin did not fit inside the envelope,
      so the outer boundary fell back to the mechanism bbox (the first warn).
    * ``expanded_for_mounts`` — a ``mount`` anchor sits outside the (post-fallback)
      outer boundary, so the boundary expanded to enclose it (the second warn).
      Mirrors ``_frame_outer`` lines ~47-58 — without this, a comp with a mount
      outside the envelope grows the realized part while ``fell_back`` stays False.

    Mirrors ``_frame_outer`` so the two agree, in the same parallel-reporter
    spirit as ``blocked_mount_tabs``.

    Returns ``{"fell_back": bool, "expanded_for_mounts": bool,
               "envelope_mm": (w, h),
               "mechanism_bounds": (minx, miny, maxx, maxy) | None,
               "final_frame_bounds": (x0, y0, x1, y1), "margin_mm": float}``.
    """
    from shapely.geometry import box
    from flexure_designer_gen3.builder.export import composition_outline

    if frame_width_mm is None:
        frame_width_mm = _scaled_frame_width(comp)
    w, h = comp.envelope.width_mm, comp.envelope.height_mm
    margin = frame_width_mm + frame_clearance_mm + _FALLBACK_SAFETY_MM

    outer = box(0.0, 0.0, w, h)
    mech = composition_outline(comp)
    fell_back = False
    mech_bounds = None
    if not mech.is_empty:
        minx, miny, maxx, maxy = mech.bounds
        mech_bounds = (minx, miny, maxx, maxy)
        if minx < margin or miny < margin or maxx > w - margin or maxy > h - margin:
            outer = box(minx - margin, miny - margin, maxx + margin, maxy + margin)
            fell_back = True

    # Mount-anchor expansion (mirrors _frame_outer): a mount outside the
    # post-fallback boundary grows the frame to reach it.
    ox0, oy0, ox1, oy1 = outer.bounds
    nx0, ny0, nx1, ny1 = ox0, oy0, ox1, oy1
    for a in comp.anchors:
        if a.role != "mount":
            continue
        if a.x_mm < ox0 or a.x_mm > ox1 or a.y_mm < oy0 or a.y_mm > oy1:
            nx0, ny0 = min(nx0, a.x_mm - margin), min(ny0, a.y_mm - margin)
            nx1, ny1 = max(nx1, a.x_mm + margin), max(ny1, a.y_mm + margin)
    expanded_for_mounts = (nx0, ny0, nx1, ny1) != (ox0, oy0, ox1, oy1)

    return {"fell_back": bool(fell_back),
            "expanded_for_mounts": bool(expanded_for_mounts),
            "envelope_mm": (w, h),
            "mechanism_bounds": mech_bounds,
            "final_frame_bounds": (nx0, ny0, nx1, ny1),
            "margin_mm": margin}


def _route_mount_tab(a, outer_bounds, mech_blocking, frame_width_mm: float,
                     frame_clearance_mm: float):
    """Route the solid mount tab for one mount anchor ``a``.

    Tabs must not bulldoze through the mechanism: interior mounts (e.g. a blade
    fixed-end mid-design) previously got a straight strip to the NEAREST edge
    regardless of what was in the way (user-reported: mounting pillars through
    the flexure). Pick the shortest of the four directions whose strip does NOT
    cross the mechanism (a small disc around the mount itself is exempt — the
    tab legitimately meets the grounded member there).

    Returns ``(tab_polygon, blocked)``. ``blocked`` is True when EVERY one of
    the four directions crosses the mechanism (the carve-and-warn fallback
    case): there is no legal path to ground the blade root in solid frame
    material. When blocked, ``tab_polygon`` is the least-bad direction's strip
    with the mechanism + clearance carved out of it (so frame_region's geometry
    is unchanged), and the caller decides whether to warn or hard-fail.
    """
    from shapely.geometry import LineString

    ox0, oy0, ox1, oy1 = outer_bounds
    candidates = sorted([
        (a.x_mm - ox0, (ox0, a.y_mm)),
        (ox1 - a.x_mm, (ox1, a.y_mm)),
        (a.y_mm - oy0, (a.x_mm, oy0)),
        (oy1 - a.y_mm, (a.x_mm, oy1)),
    ])
    for _dist, target in candidates:
        tab = LineString([(a.x_mm, a.y_mm), target]).buffer(
            frame_width_mm / 2.0, cap_style=2)
        if mech_blocking.is_empty or tab.intersection(mech_blocking).area < 0.05:
            return tab, False
    # No clear direction: take the least-crossing (shortest) one and CARVE the
    # mechanism + clearance out of it. blocked=True.
    _dist, target = candidates[0]
    tab = LineString([(a.x_mm, a.y_mm), target]).buffer(
        frame_width_mm / 2.0, cap_style=2)
    carved = tab.difference(mech_blocking.buffer(frame_clearance_mm))
    return carved, True


def _scaled_frame_width(comp: "Composition") -> float:
    """A frame/tab width PROPORTIONAL to the mechanism (clamped [2, 8] mm).

    A fixed 8 mm tab is huge on a compact ~25 mm mechanism — it oversizes the
    grounding beams and overlaps the moving parts (user-reported). Scaling to the
    mechanism's smaller bbox span keeps the beams proportionate while staying
    structurally sound and above the process floors.
    """
    from flexure_designer_gen3.builder.export import composition_outline  # noqa: PLC0415
    try:
        o = composition_outline(comp)
        if o.is_empty:
            return 8.0
        minx, miny, maxx, maxy = o.bounds
        span = min(maxx - minx, maxy - miny)
        return max(2.0, min(8.0, span * 0.15))
    except Exception:
        return 8.0


def frame_region(comp: "Composition", frame_width_mm: float | None = None,
                 frame_clearance_mm: float = 1.0):
    """Return the generated frame as a shapely geometry (ring + mount tabs).

    The ring is a border of width ``frame_width_mm`` inside the outer boundary.
    Each ``mount`` anchor gets a solid tab of width ``frame_width_mm`` running
    from the anchor to the nearest outer edge, anchoring that blade root in
    solid frame material. ``frame_width_mm=None`` (default) scales the width to
    the mechanism (clamped [2, 8] mm) so the grounding beams aren't oversized on
    compact parts.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import composition_outline

    if frame_width_mm is None:
        frame_width_mm = _scaled_frame_width(comp)
    outer = _frame_outer(comp, frame_width_mm, frame_clearance_mm)
    inner = outer.buffer(-frame_width_mm)
    ring = outer.difference(inner) if not inner.is_empty else outer

    parts = [ring]
    mech = composition_outline(comp)
    for a in comp.anchors:
        if a.role != "mount":
            continue
        exempt = Point(a.x_mm, a.y_mm).buffer(frame_width_mm / 2.0 + 1.0)
        mech_blocking = mech.difference(exempt) if not mech.is_empty else mech
        tab, blocked = _route_mount_tab(
            a, outer.bounds, mech_blocking, frame_width_mm, frame_clearance_mm)
        if blocked:
            logger.warning(
                "mount tab for anchor %r crosses the mechanism in every "
                "direction; carved the mechanism out of it — check the part "
                "is still grounded (consider the slot_plate export instead).",
                a.id)
        parts.append(tab)

    return unary_union(parts)


def blocked_mount_tabs(comp: "Composition", frame_width_mm: float = 8.0,
                       frame_clearance_mm: float = 1.0) -> list[str]:
    """Return the ids of mount anchors whose every tab route crosses the
    mechanism (no legal path to ground the blade root in solid frame material).

    Rebuilds the same outer boundary / mechanism / per-mount exempt disc that
    ``frame_region`` uses and calls the shared ``_route_mount_tab`` helper, so
    the report and the frame geometry agree on which mounts are blocked
    (reviewer Part-2 F2 — a blocked route is a HARD manufacturability defect,
    not a silent carve-and-warn).
    """
    from shapely.geometry import Point
    from flexure_designer_gen3.builder.export import composition_outline

    outer = _frame_outer(comp, frame_width_mm, frame_clearance_mm)
    mech = composition_outline(comp)
    blocked: list[str] = []
    for a in comp.anchors:
        if a.role != "mount":
            continue
        exempt = Point(a.x_mm, a.y_mm).buffer(frame_width_mm / 2.0 + 1.0)
        mech_blocking = mech.difference(exempt) if not mech.is_empty else mech
        _tab, is_blocked = _route_mount_tab(
            a, outer.bounds, mech_blocking, frame_width_mm, frame_clearance_mm)
        if is_blocked:
            blocked.append(a.id)
    return blocked


def default_mounting_holes(comp: "Composition", diameter_mm: float = 3.2,
                           frame_width_mm: float = 8.0, frame_clearance_mm: float = 1.0):
    """Four holes, one per corner, centered in the frame band.

    Centering at ``frame_width_mm / 2`` from each outer edge keeps an M3-class
    hole fully inside an 8 mm band with symmetric edge clearance.
    """
    from flexure_designer_gen3.builder.composition import MountingHole

    outer = _frame_outer(comp, frame_width_mm, frame_clearance_mm)
    ox0, oy0, ox1, oy1 = outer.bounds
    c = frame_width_mm / 2.0
    corners = [
        (ox0 + c, oy0 + c), (ox1 - c, oy0 + c),
        (ox1 - c, oy1 - c), (ox0 + c, oy1 - c),
    ]
    return tuple(
        MountingHole(id=f"mh_{i}", x_mm=round(x, 3), y_mm=round(y, 3), diameter_mm=diameter_mm)
        for i, (x, y) in enumerate(corners)
    )


def mounting_hole_circles(comp: "Composition"):
    """Return a shapely disc for each mounting hole on the composition."""
    from shapely.geometry import Point

    return [
        Point(mh.x_mm, mh.y_mm).buffer(mh.diameter_mm / 2.0, quad_segs=32)
        for mh in comp.mounting_holes
    ]


def _mount_blade_match(
    comp: "Composition", tol_mm: float = MOUNT_MATCH_TOL_MM
) -> "dict[str, dict | None]":
    """For each ``mount`` anchor, find the ``fixed_guided_blade`` /
    ``fixed_fixed_blade`` end (root or tip) -- or, since 2026-11-10, a ``lever``
    hinge root / ``notch_hinge`` end (see ``_root_features``) -- within
    ``tol_mm``, first match by module order wins (mirrors the historical
    per-anchor scan). ``None`` when no root feature end is on the anchor (the
    mount is on a rigid island instead).

    This is the SINGLE shared matching routine behind both
    ``mount_root_directions`` and ``blade_root_burial_mm`` (H3a) — before this
    fix the two functions ran the same match at two DIFFERENT tolerances and
    could disagree on whether a given mount had a blade at all.

    A blade's own local frame always has its "root" at the module's placed
    ``(x_mm, y_mm)`` and its "tip" at ``(x + L cos theta, y + L sin theta)``
    (``theta = rotation_deg``, ``L = length_mm``, default 30.0) — true for
    BOTH ``fixed_guided_blade`` (``fixed_end`` -> ``guided_end``) and
    ``fixed_fixed_blade`` (``end_a`` -> ``end_b``); which physical role each
    end plays doesn't matter for locating which end sits on a mount.

    Returns ``dict[mount_id] -> match | None`` where ``match`` is::

        {"instance_id": str,
         "near_xy": (x, y),          # the blade's OWN end point (root or tip)
         "far_xy": (x, y),           # the blade's other end
         "direction": (ux, uy),      # unit vector near_xy -> far_xy
         "root_offset_mm": float,    # distance from the mount anchor to near_xy
         "kind": "blade" | "lever_hinge" | "notch_hinge",
         "thickness_mm": float,      # compliant feature thickness (burial probe width)
         "length_mm": float,         # compliant feature length (burial probe range)
         "probe_xy": (x, y), "probe_dir": (ux, uy)}   # where/which way the burial walk goes

    ``near_xy`` need not coincide with the anchor's own ``(x_mm, y_mm)`` —
    ``root_offset_mm`` is how far apart they are (usually ~0; up to ``tol_mm``
    for a genuinely offset composition).
    """
    import math

    roots = _root_features(comp)
    result: "dict[str, dict | None]" = {}
    for a in comp.anchors:
        if a.role != "mount":
            continue
        match = None
        for rf_ in roots:
            ends = rf_["ends"]
            picked = None
            for (near, far, direction, probe_xy, probe_dir) in ends:
                d = math.hypot(a.x_mm - near[0], a.y_mm - near[1])
                if d <= tol_mm:
                    picked = (near, far, direction, probe_xy, probe_dir, d)
                    break
            if picked is None:
                continue
            near, far, direction, probe_xy, probe_dir, offset = picked
            match = {
                "instance_id": rf_["instance_id"],
                "near_xy": near,
                "far_xy": far,
                "direction": direction,
                "root_offset_mm": offset,
                "kind": rf_["kind"],
                "thickness_mm": rf_["thickness_mm"],
                "length_mm": rf_["length_mm"],
                "probe_xy": probe_xy,
                "probe_dir": probe_dir,
            }
            break
        result[a.id] = match
    return result


def _root_features(comp: "Composition") -> list:
    """The modules whose end can be CLAMPED by a mount, in module order.

    * ``fixed_guided_blade`` / ``fixed_fixed_blade`` — root or tip end of the blade axis.
    * ``lever`` — the hinge root ``(x, y)`` (the pivot mount); the hinge runs along the module's
      local +y for ``hinge_length_mm`` with thickness ``hinge_thickness_mm``. (Its other end is the
      lever body, never a mount site.)
    * ``notch_hinge`` — lug-A end (``n0``) or lug-B tip (``n3``); the compliant strip of
      ``notch_thickness_mm`` x ``notch_length_mm`` starts ``lug_length_mm`` in from either end.

    Each entry: ``{instance_id, kind, thickness_mm, length_mm, ends}`` with ``ends`` a list of
    ``(near_xy, far_xy, pad_direction, probe_xy, probe_dir)``: ``pad_direction`` is the unit vector
    from the clamped end INTO the feature (what the keep pad's half-plane stops at); the
    ``probe_*`` pair is where the burial walk starts and which way it goes (for blades/levers the
    clamped end itself; for notch hinges the start of the compliant strip, since the rigid lug is
    not a burial) over ``length_mm`` of COMPLIANT feature.
    """
    import math

    out: list = []
    for m in comp.modules:
        th = math.radians(m.rotation_deg)
        c, s = math.cos(th), math.sin(th)
        if m.module_id in ("fixed_guided_blade", "fixed_fixed_blade"):
            L = float(m.parameters.get("length_mm", 30.0))
            root = (m.x_mm, m.y_mm)
            tip = (m.x_mm + L * c, m.y_mm + L * s)
            ends = []
            for near, far, label in ((root, tip, "root"), (tip, root, "tip")):
                dx, dy = far[0] - near[0], far[1] - near[1]
                n = math.hypot(dx, dy)
                if n < 1e-12:
                    continue
                u = (dx / n, dy / n)
                ends.append((near, far, u, near, u))
            out.append({"instance_id": m.instance_id, "kind": "blade",
                        "thickness_mm": float(m.parameters.get("thickness_mm", 0.5)),
                        "length_mm": L, "ends": ends})
        elif m.module_id == "lever":
            h = float(m.parameters.get("hinge_length_mm", 4.0))
            root = (m.x_mm, m.y_mm)
            d = (-s, c)                                   # local +y, rotated
            far = (root[0] + h * d[0], root[1] + h * d[1])
            out.append({"instance_id": m.instance_id, "kind": "lever_hinge",
                        "thickness_mm": float(m.parameters.get("hinge_thickness_mm", 0.5)),
                        "length_mm": h, "ends": [(root, far, d, root, d)]})
        elif m.module_id == "notch_hinge":
            from flexure_designer_gen3.builder.modules.notch_hinge import _key_points
            n0, n1, n2, n3 = _key_points(m.parameters)

            def _w(p, m=m, c=c, s=s):
                return (m.x_mm + c * p[0] - s * p[1], m.y_mm + s * p[0] + c * p[1])
            w0, w1, w2, w3 = _w(n0), _w(n1), _w(n2), _w(n3)

            def _unit(p, q):
                dx, dy = q[0] - p[0], q[1] - p[1]
                n = math.hypot(dx, dy)
                return (dx / n, dy / n) if n > 1e-12 else None
            lug_a, notch, lug_b = _unit(w0, w1), _unit(w1, w2), _unit(w2, w3)
            if None in (lug_a, notch, lug_b):
                continue
            # pad direction = the LUG axis at the clamped end (the face the pad must stop at);
            # probe = the compliant strip walked away from the clamp.
            out.append({"instance_id": m.instance_id, "kind": "notch_hinge",
                        "thickness_mm": float(m.parameters.get("notch_thickness_mm", 0.4)),
                        "length_mm": float(m.parameters.get("notch_length_mm", 3.0)),
                        "ends": [(w0, w3, lug_a, w1, notch),
                                 (w3, w0, (-lug_b[0], -lug_b[1]), w2, (-notch[0], -notch[1]))]})
    return out


def mount_root_directions(
    comp: "Composition", tol_mm: float = MOUNT_MATCH_TOL_MM
) -> "dict[str, tuple[float, float] | None]":
    """For each ``mount`` anchor, the unit vector pointing from the anchor
    INTO the ``fixed_guided_blade`` / ``fixed_fixed_blade`` whose root or tip
    end sits there (within ``tol_mm``); ``None`` when no blade end is on the
    anchor (the mount is on a rigid island instead).

    When the ROOT is on the anchor, the returned direction is root->tip
    (pointing along the blade away from the clamp, into its free length).
    When the TIP is on the anchor instead, the direction is tip->root.
    Either way the vector points from the anchor INTO the blade material —
    the axis a round keep-pad must stop biting into past the end face.

    Thin wrapper over ``_mount_blade_match`` (see there for the full matching
    contract, including the offset case).
    """
    matches = _mount_blade_match(comp, tol_mm)
    return {mid: (m["direction"] if m is not None else None) for mid, m in matches.items()}


def mount_island_ids(comp: "Composition") -> "dict[str, str | None]":
    """For each ``mount`` anchor, the ``instance_id`` of the ``rigid_island`` /
    ``rigid_link_straight`` module whose outline contains the anchor (or comes
    within 0.5 mm of it), or ``None`` when no such module is found there.

    H3(b): a mount at the CENTRE of a big rigid island has no blade end nearby
    (``mount_root_directions`` returns ``None`` for it), so the OLD keep pad
    was a small round disc that never reached the island's own edges — the
    moat then formed an unbroken ring around the whole island (+ anything
    hanging off it) and it got dropped as a "trapped island" even though it
    IS ground by intent. Callers use this to grow the keep region to the
    island's own outline instead of a small disc.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    island_module_ids = {"rigid_island", "rigid_link_straight"}
    islands = [m for m in comp.modules if m.module_id in island_module_ids]
    result: "dict[str, str | None]" = {}
    for a in comp.anchors:
        if a.role != "mount":
            continue
        found = None
        p = Point(a.x_mm, a.y_mm)
        for m in islands:
            op, _hp = module_outline_and_hole_polys(m)
            if not op:
                continue
            outline = op[0] if len(op) == 1 else unary_union(op)
            if outline.buffer(0.5).contains(p):
                found = m.instance_id
                break
        result[a.id] = found
    return result


def _mount_keep_region(center_xy: "tuple[float, float]", radius: float,
                       direction: "tuple[float, float] | None",
                       island_outline=None):
    """The moat-re-closing keep pad for one mount anchor.

    ``direction is None`` -> no blade end face to protect. When
    ``island_outline`` is given (H3b: the mount sits inside a
    ``rigid_island`` / ``rigid_link_straight`` with no blade end nearby),
    the keep region is that module's OWN outline buffered by ``radius`` — big
    enough to reach past the island's real edges and breach the moat ring
    that would otherwise wrap it — so the whole island becomes ground.
    Otherwise (no island either) it's the round disc exactly as before.

    Otherwise (``direction`` given) the disc intersected with the closed
    half-plane BEHIND the blade's root/tip end face: ``{p : (p - c) .
    direction <= 0}``. The keep then covers the moat on the CLAMPED side of
    the end face (welding it to ground, as before) while the moat alongside
    the blade's free length — ahead of the end face, in +direction — opens
    starting at s = 0 instead of being paved over for ``radius`` mm.

    ``center_xy`` is normally the mount anchor's own point, EXCEPT when the
    matched blade end sits more than a hair away from it (H3a): the caller
    then passes the blade's own end face instead, so the half-plane's origin
    is the blade's ACTUAL root, not a point that may be on the wrong side of
    it.
    """
    from shapely.geometry import Point, Polygon

    if direction is None:
        if island_outline is not None and not island_outline.is_empty:
            return island_outline.buffer(radius, join_style=1)
        return Point(center_xy).buffer(radius, join_style=1)

    disc = Point(center_xy).buffer(radius, join_style=1)
    ax, ay = center_xy
    dx, dy = direction
    px, py = -dy, dx
    side = 100.0 * radius
    half = side / 2.0
    # A square of side `side`, spanning t in [-side, 0] along `direction`
    # (behind the anchor) and p in [-half, half] along the perpendicular —
    # comfortably larger than `disc` (radius << half) so the intersection
    # with the disc is exact.
    # The pad's straight edge is nudged `_KEEP_FACE_OVERLAP_MM` AHEAD of the
    # end face. For a blade whose axis is not axis-aligned the face and the
    # pad edge are computed through sin/cos and can disagree by ~1e-14 mm,
    # leaving a hair-thin sliver of moat between blade and pad that severs the
    # blade from ground (whole mechanism dropped as a "trapped island"). A 1 um
    # overlap closes it; far below the 0.05 mm burial-probe step.
    # Axis-aligned faces are exact already, so they get no nudge: the plates
    # of the preregistered coupon kits stay byte-identical (pinned by hash).
    axis_aligned = min(abs(dx), abs(dy)) < 1e-12
    o = 0.0 if axis_aligned else _KEEP_FACE_OVERLAP_MM
    corners = [
        (ax + o * dx + half * px, ay + o * dy + half * py),
        (ax - side * dx + half * px, ay - side * dy + half * py),
        (ax - side * dx - half * px, ay - side * dy - half * py),
        (ax + o * dx - half * px, ay + o * dy - half * py),
    ]
    half_plane = Polygon(corners)
    return disc.intersection(half_plane)


def _root_clip_region(comp: "Composition", match: dict, slot_mm: float):
    """The moat that does NOT belong to a mount's own root feature: the other members' (and the
    same module's other sub-polygons') outlines buffered by the slot width.

    Q-COUPON-3 (2026-11-10): a keep pad is a radius ``slot + 2`` disc, so on a compact mechanism it
    also reached the moat around NEIGHBOURING bodies (the 30 x 37 mm intermediate stage of the
    compound reducer sits 2-3 mm diagonally from each root) and welded their corners to ground.
    The pad may only re-close the moat of its OWN root feature, so ``pad -= clip`` where ``clip`` is
    everything-but-the-root, buffered like the moat itself. ``None`` when nothing else exists.
    """
    _root, others = _root_and_others(comp, match)
    if others is None:
        return None
    return others.buffer(slot_mm, join_style=1)


def _root_and_others(comp: "Composition", match: dict):
    """``(root, others)`` for a mount's root feature: the sub-polygon of the matched module
    nearest its clamped end, and the union of every other outline (other modules, and the same
    module's other sub-polygons such as a lever's arms or a notch hinge's far lug). Either may be
    ``None``.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    near = Point(match["near_xy"])
    root = None
    others: list = []
    for m in comp.modules:
        op, _hp = module_outline_and_hole_polys(m)
        if not op:
            continue
        if m.instance_id != match["instance_id"]:
            others.extend(op)
            continue
        # the matched module: its sub-polygon nearest the clamped end IS the root feature; any
        # other sub-polygon (a lever's arms, a notch hinge's far lug) is "another member".
        nearest = min(range(len(op)), key=lambda i: op[i].distance(near))
        root = op[nearest]
        others.extend(g for i, g in enumerate(op) if i != nearest)
    return root, (unary_union(others) if others else None)


def _root_strip(comp: "Composition", match: dict, keep, clipped, slot_mm: float):
    """The root strip of a mount pad, to add back after ``_root_clip_region``, or ``None``.

    The root strip is the band behind the root's end face that is exactly as wide as the root
    feature at that face (blade thickness, lever hinge thickness, notch-hinge lug width), limited to
    the pad ``keep``. ``_root_clip_region`` removes the moat of every OTHER member from the pad.
    Where that moat reaches into the root strip, the web beside the root is narrower than the root
    feature (issue #11: 0.55 mm for 0.6 mm blades and 0.65 mm for 0.8 mm blades in a Point design
    guide).

    ``None`` when the clipped pad ``clipped`` still holds the whole strip, so those plates stay
    byte-identical. Also ``None`` when the root's end face touches another member, or when the strip
    would come closer to another member than that face already is (capped at ``slot_mm``): the
    restored stock then never narrows a gap that the clamped root does not already have, and it
    cannot join a moving member to ground.
    """
    import shapely
    from shapely.geometry import LineString, Polygon

    root, others = _root_and_others(comp, match)
    if root is None:
        return None
    nx, ny = match["near_xy"]
    dx, dy = match["direction"]
    px, py = -dy, dx
    reach = root.length + keep.length + 1.0
    # The root's cross-section just ahead of its end face, as offsets across the axis.
    ahead = LineString([(nx + 1e-6 * dx - reach * px, ny + 1e-6 * dy - reach * py),
                        (nx + 1e-6 * dx + reach * px, ny + 1e-6 * dy + reach * py)])
    face = ahead.intersection(root)
    if face.is_empty:
        return None
    offsets = [(x - nx) * px + (y - ny) * py for x, y in shapely.get_coordinates(face)]
    lo, hi = min(offsets), max(offsets)
    if hi - lo <= 1e-9:
        return None
    strip = Polygon([
        (nx + lo * px, ny + lo * py),
        (nx - reach * dx + lo * px, ny - reach * dy + lo * py),
        (nx - reach * dx + hi * px, ny - reach * dy + hi * py),
        (nx + hi * px, ny + hi * py),
    ]).intersection(keep)
    if strip.is_empty or strip.difference(clipped).area <= 1e-9:
        return None
    if others is not None:
        face_seg = LineString([(nx + lo * px, ny + lo * py), (nx + hi * px, ny + hi * py)])
        face_gap = face_seg.distance(others)
        # A root face that touches another member (a lever arm wrapped around its own short hinge)
        # has no clearance to keep. The strip would join that member to ground there.
        if face_gap <= 1e-6:
            return None
        if strip.distance(others) < min(slot_mm, face_gap) - 1e-9:
            return None
    return strip


def _island_attached_flexure_clip(comp: "Composition", island_outline, slot_mm: float):
    """The motion clearance (slot) of every flexure that is attached to a grounded link/island.

    RULE (Q-GROUND-STEM-PAD-BURIAL, option A, 2026-11-10): a keep pad that welds a rigid link to the
    frame must stop at the link's OWN outline along any flexure rooted on that link. The flexure
    (blade, lever hinge, notch hinge) keeps its full slot -- its own outline buffered by the slot
    width -- right up to the face where it meets the link, so its free length on the plate equals its
    designed length. This is the link-mount counterpart of ``_root_clip_region``: there the pad is
    clipped to the root's end face, here to everything that is the attached flexure's moat.

    A flexure counts as attached when either end of its root feature lies within
    ``_ISLAND_ATTACH_TOL_MM`` of the link outline (inside it counts: ``distance == 0``). ``None``
    when no flexure is attached (the pad is then unchanged, byte for byte).
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    by_id = {m.instance_id: m for m in comp.modules}
    attached: set = set()
    for rf_ in _root_features(comp):
        for (near, _far, _dir, _pxy, _pdir) in rf_["ends"]:
            if island_outline.distance(Point(near)) <= _ISLAND_ATTACH_TOL_MM:
                attached.add(rf_["instance_id"])
                break
    polys: list = []
    for iid in sorted(attached):
        op, _hp = module_outline_and_hole_polys(by_id[iid])
        polys.extend(op)
    if not polys:
        return None
    return unary_union(polys).buffer(slot_mm, join_style=1)


def _build_mount_keeps(comp: "Composition", mounts, radius: float,
                       slot_mm: float | None = None) -> list:
    """Build the keep-pad geometry for each mount anchor in ``mounts``,
    sharing the SAME blade-match (H3a) + island-match (H3b) logic between
    ``refine_for_fdm`` and ``refine_slot_plate`` — the two previously carried
    independent (and, pre-fix, inconsistent) copies of this construction.

    A mount matched to a root feature (blade, lever hinge, notch-hinge end) gets a pad that stops
    at the root plane AND may not occupy the moat of any other member (``_root_clip_region``;
    ``slot_mm`` defaults to ``radius - 2``, the convention every caller uses), except for the strip
    directly behind the root that is as wide as the root itself (``_root_strip``). A mount inside a
    rigid island keeps the island-sized pad (the island is welded to ground on purpose).
    """
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    if slot_mm is None:
        slot_mm = max(radius - 2.0, 0.0)
    matches = _mount_blade_match(comp)
    islands = mount_island_ids(comp)
    island_geom_cache: dict[str, object] = {}
    keeps = []
    for a in mounts:
        anchor_xy = (a.x_mm, a.y_mm)
        match = matches.get(a.id)
        if match is not None:
            center = (match["near_xy"]
                      if match["root_offset_mm"] > _MOUNT_OFFSET_CENTER_TOL_MM
                      else anchor_xy)
            keep = _mount_keep_region(center, radius, match["direction"])
            clip = _root_clip_region(comp, match, slot_mm)
            if clip is not None:
                clipped = keep.difference(clip)
                # Issue #11: where the other members' moat reaches into the root strip, add the
                # strip back so the web beside the root keeps the root's full width.
                strip = _root_strip(comp, match, keep, clipped, slot_mm)
                keep = clipped if strip is None else clipped.union(strip)
            keeps.append(keep)
            continue
        island_id = islands.get(a.id)
        island_outline = None
        if island_id is not None:
            if island_id not in island_geom_cache:
                inst = next((mi for mi in comp.modules if mi.instance_id == island_id), None)
                op, _hp = module_outline_and_hole_polys(inst) if inst is not None else ([], [])
                island_geom_cache[island_id] = unary_union(op) if op else None
            island_outline = island_geom_cache[island_id]
        keep = _mount_keep_region(anchor_xy, radius, None, island_outline=island_outline)
        if island_outline is not None and not island_outline.is_empty:
            clip = _island_attached_flexure_clip(comp, island_outline, slot_mm)
            if clip is not None:
                keep = keep.difference(clip)
        keeps.append(keep)
    return keeps


def blade_root_burial_mm(
    part, comp: "Composition", tol_mm: float = MOUNT_MATCH_TOL_MM
) -> list:
    """Measure how far ``part`` actually buries each mount-clamped blade end
    beyond its modelled clamp point.

    For every ``mount`` anchor matched to a blade end (within ``tol_mm`` —
    via the SAME ``_mount_blade_match`` helper ``mount_root_directions``
    uses, H3a), walk from that end (not the anchor — they may be up to
    ``tol_mm`` apart) along the blade's own axis in 0.05 mm steps. At each
    step probe BOTH lateral points at offset
    ``thickness_mm / 2 + _BURIAL_LATERAL_MARGIN_MM`` off the centerline; the
    first step where BOTH probes fall outside ``part`` is where the blade is
    free of solid material on both sides — ``buried_mm``. A blade that never
    frees along its own length reports ``buried_mm == length_mm``.

    The FE model clamps the blade exactly at its root/tip node, so any
    burial beyond ~0 mm here means the printed/plated part is stiffer than
    modelled — this is the controller's manual measurement, productised.

    Since 2026-11-10 this also measures LEVER hinge roots and NOTCH-hinge
    clamped ends (``kind`` = ``"lever_hinge"`` / ``"notch_hinge"``; for a notch
    hinge the walk starts at the compliant strip, not the rigid lug).

    Returns a list of ``{"instance_id", "mount_id", "length_mm",
    "buried_mm", "root_offset_mm", "kind"}`` dicts, one per matched
    (root feature, mount) pair. ``root_offset_mm`` is how far the mount anchor sits from the
    blade's actual end face (usually ~0).
    """
    import math
    from shapely.geometry import Point

    step = 0.05
    results: list = []

    matches = _mount_blade_match(comp, tol_mm)
    for mount_id, match in matches.items():
        if match is None:
            continue
        L = float(match["length_mm"])
        t = float(match["thickness_mm"])
        mount_end = match["probe_xy"]
        ux, uy = match["probe_dir"]
        px, py = -uy, ux
        half = t / 2.0 + _BURIAL_LATERAL_MARGIN_MM

        buried = L
        n_steps = int(math.ceil(L / step))
        for i in range(n_steps + 1):
            s = min(i * step, L)
            cx, cy = mount_end[0] + ux * s, mount_end[1] + uy * s
            p1 = Point(cx + px * half, cy + py * half)
            p2 = Point(cx - px * half, cy - py * half)
            if not part.contains(p1) and not part.contains(p2):
                buried = s
                break

        results.append({
            "instance_id": match["instance_id"],
            "mount_id": mount_id,
            "length_mm": L,
            "buried_mm": buried,
            "root_offset_mm": match["root_offset_mm"],
            "kind": match["kind"],
        })

    return results


def cut_fdm_mounting_holes(comp: "Composition", part, mech):
    """Cut complete holes only after assembling the frame and any coupon hardware."""
    import math

    from shapely.geometry import Point
    from shapely.ops import unary_union

    if not comp.mounting_holes:
        return part
    boundary = part.boundary
    for i, hole in enumerate(comp.mounting_holes):
        x, y, diameter = hole.x_mm, hole.y_mm, hole.diameter_mm
        label = f"Mounting hole {hole.id!r}"
        if not all(math.isfinite(v) for v in (x, y, diameter)) or diameter <= 0:
            raise ValueError(f"{label} needs finite coordinates and positive diameter")
        center = Point(x, y)
        radius = diameter / 2
        if not mech.is_empty and mech.distance(center) <= radius:
            raise ValueError(f"{label} touches the mechanism. Move it onto the frame.")
        if not part.contains(center) or boundary.distance(center) <= radius:
            raise ValueError(f"{label} must fit entirely inside the frame, clear of its edges.")
        for other in comp.mounting_holes[:i]:
            if math.hypot(x - other.x_mm, y - other.y_mm) <= radius + other.diameter_mm / 2:
                raise ValueError(f"Mounting holes {other.id!r} and {hole.id!r} overlap or touch")
    return part.difference(unary_union(mounting_hole_circles(comp)))


def refine_for_fdm(comp: "Composition", frame_width_mm: float = 8.0,
                   frame_clearance_mm: float = 1.0, min_slot_mm: float | None = None):
    """Mechanism outline ∪ frame, minus mounting holes — the complete FDM part.

    The frame ring + mount tabs are *added* material, so a tab routed to the
    nearest outer edge can run alongside — and fuse to — a NON-grounded moving
    member (e.g. a bell-crank arm whose body sits next to its blade-root mount).
    That weld grounds the moving body bypassing the flexures entirely, printing
    a RIGID part (user-reported "blades fused to the central island"). Unlike
    ``refine_for_wire_edm`` / ``refine_slot_plate``, which carve a motion-sized
    moat AROUND the moving outline, the bare FDM union never separates the
    moving body from the frame except where the geometry happens not to touch.

    Fix: carve a process-floor clearance moat (``mech.buffer(c) - mech``) out of
    the FRAME ONLY, keeping a disc at each mount so the grounded blade root stays
    welded. The mechanism solid (and its blades) are never cut, so the part stays
    one connected piece JOINED TO GROUND ONLY THROUGH THE FLEXING BLADES — the
    same grounding contract the wire-EDM path enforces.

    ``min_slot_mm`` replaces the built-in FDM floor for that moat.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import composition_outline

    mech = composition_outline(comp)
    frame = frame_region(comp, frame_width_mm, frame_clearance_mm)
    # Separate the frame from any moving member it merely runs beside, so the
    # only frame<->mechanism welds are the intended mount-pocket roots.
    if not mech.is_empty and not frame.is_empty:
        floor = _PROCESS_FLOOR_MM["fdm"] if min_slot_mm is None else min_slot_mm
        clearance = max(wire_edm_clearance(comp), floor)
        moat = mech.buffer(clearance).difference(mech)
        mounts = [a for a in comp.anchors if a.role == "mount"]
        if mounts:
            keep = unary_union(_build_mount_keeps(comp, mounts, clearance + 2.0))
            moat = moat.difference(keep)
        frame = frame.difference(moat)
    solids = [g for g in (mech, frame) if not g.is_empty]
    part = unary_union(solids) if solids else mech
    return cut_fdm_mounting_holes(comp, part, mech)


def frame_dropped_report(comp: "Composition", part) -> dict:
    """Report of mechanism area/instance-ids lost between
    ``composition_outline(comp)`` and the final FDM ``part``.

    ``refine_for_fdm`` never explicitly drops a discrete island the way
    ``refine_slot_plate`` can (it only ever *adds* frame material, then cuts
    a motion moat + mounting holes), but a bad mount-tab route or an
    over-aggressive carve can still leave part of the mechanism outline
    uncovered by the returned ``part``. This computes
    ``composition_outline(comp) - part`` and reports the same two fields
    ``refine_slot_plate``'s ``info`` dict does, so a caller (e.g.
    ``write_kit``'s manufacturability gate) can apply ONE rule regardless of
    which fabrication path built the part.

    Returns ``{"dropped_mechanism_area_mm2": float, "dropped_mechanism_ids":
    list[str]}``.
    """
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import (
        composition_outline, module_outline_and_hole_polys,
    )

    mech = composition_outline(comp)
    if mech.is_empty:
        return {"dropped_mechanism_area_mm2": 0.0, "dropped_mechanism_ids": []}
    dropped = mech.difference(part)
    if dropped.is_empty:
        return {"dropped_mechanism_area_mm2": 0.0, "dropped_mechanism_ids": []}

    ids: list = []
    for m in comp.modules:
        op, _hp = module_outline_and_hole_polys(m)
        if not op:
            continue
        outline = op[0] if len(op) == 1 else unary_union(op)
        if outline.intersection(dropped).area > 1e-9:
            ids.append(m.instance_id)

    return {"dropped_mechanism_area_mm2": dropped.area, "dropped_mechanism_ids": ids}


def wire_edm_clearance(comp: "Composition", safety: float = 1.5,
                       kerf_mm: float = 0.25, default_mm: float = 0.5) -> float:
    """Uniform slot clearance (mm) from the mechanism's motion.

    Solve the composition at unit load, scale so the input travels its declared
    ``max_stroke_mm``, take the largest node translation over the whole
    mechanism, and return ``max_travel * safety + kerf_mm``. Falls back to
    ``default_mm`` when the composition has no solvable input stroke.
    """
    import math
    try:
        from flexure_designer_gen3.builder.lowering import lower_composition_to_model
        from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

        stroke = max((a.max_stroke_mm for a in comp.anchors if a.role == "input"), default=0.0)
        if stroke <= 0:
            return default_mm
        lo = lower_composition_to_model(comp)
        in_node, in_dof = lo.input_dof
        if not in_node:
            return default_mm
        res = solve_linear_frame(
            lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
            moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
        )
        u, dm = res.displacements_mm, res.dof_map
        in_disp = abs(u[dm[in_node][in_dof]])
        if in_disp < 1e-15:
            return default_mm
        scale = stroke / in_disp
        max_travel = max(math.hypot(u[idx[0]], u[idx[1]]) for idx in dm.values()) * scale
        return max_travel * safety + kerf_mm
    except Exception:
        return default_mm


def refine_for_wire_edm(comp: "Composition", clearance_mm: float | None = None,
                        frame_width_mm: float = 8.0, frame_clearance_mm: float = 1.0):
    """Wire-EDM part: solid stock minus a motion-sized clearance moat carved
    AROUND the flexure, re-closed at the mounts so the result is one connected
    monolith joined to ground only through the flexing blades.

    Never ``stock - flexure`` — the flexure and frame stay solid; only the thin
    moat (sized by ``wire_edm_clearance`` when ``clearance_mm`` is None) is cut.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import composition_outline

    moving = composition_outline(comp)
    if moving.is_empty:
        return moving
    clearance = clearance_mm if clearance_mm is not None else wire_edm_clearance(comp)
    stock = _frame_outer(comp, frame_width_mm, frame_clearance_mm)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    if not mounts:
        # No ground: cutting the full moat would free the flexure as a loose piece
        # (exactly what we must never do). Return un-slotted stock + warn.
        logger.warning("wire-EDM slot inversion needs at least one mount to ground the "
                       "flexure; none found — returning un-slotted stock (no cut).")
        return stock
    moat = moving.buffer(clearance).difference(moving)
    keep = unary_union([Point(a.x_mm, a.y_mm).buffer(clearance + 2.0) for a in mounts])
    moat = moat.difference(keep)
    return stock.difference(moat)


# ---------------------------------------------------------------------------
# Process floors for refine_slot_plate
# ---------------------------------------------------------------------------

_PROCESS_FLOOR_MM: dict[str, float] = {
    "fdm": 0.8,
    "wire_edm": 0.35,
    "laser": 0.6,  # Nominal screening assumption, not cutter-specific kerf.
}

_WIRE_START_HOLE_DIAMETER_MM = 1.0
_WIRE_START_HOLE_MIN_AREA_MM2 = 5.0
_FUSING_GAP_MIN_AREA_MM2 = 0.05


def minimum_web_between_loops(plate):
    """Minimum material separating distinct cut loops, including the frame.

    This does not measure local constrictions between edges of a single loop.
    """
    pair = closest_cut_loops(plate)
    return pair[0] if pair is not None else None


def closest_cut_loops(plate):
    """Return (distance, ring, other ring) for one closest pair, or None."""
    rings = [plate.exterior, *plate.interiors]
    return min(
        ((ring.distance(other), ring, other) for i, ring in enumerate(rings)
         for other in rings[:i]),
        key=lambda pair: pair[0],
        default=None,
    )


def refine_slot_plate(
    comp: "Composition",
    *,
    process: str = "fdm",
    clearance_mm: float | None = None,
    min_slot_mm: float | None = None,
    frame_width_mm: float = 8.0,
    frame_clearance_mm: float = 1.0,
    mounting_holes: bool = True,
    wire_start_holes: bool = False,
    limits=None,
) -> "tuple[object, dict]":
    """Dense-plate fabrication output — solid stock with compliance defined by
    rounded slots carved AROUND each moving body.

    Design language
    ---------------
    The output is **solid by default**.  Rigidity is the baseline; compliance
    comes only from the thin material webs that remain between the slot walls
    and neighbouring solid regions.  This mirrors classic monolithic EDM flexure
    plates: a flat billet with narrow rounded slots whose end-caps (produced by
    round buffer joins) prevent stress concentration at slot tips.

    The slot width is sized from actual mechanism motion so that no moving
    member contacts stock during the rated stroke.  Two process floors prevent
    the slot from being so narrow the process cannot cut (or print) it cleanly:

    * ``"fdm"`` — 0.8 mm minimum (typical FDM nozzle diameter).
    * ``"laser"`` — 0.6 mm nominal screening floor, without kerf compensation.
    * ``"wire_edm"`` — 0.35 mm minimum (wire diameter + typical kerf margin).

    The ``min_slot_mm`` parameter lets callers impose a tighter floor (e.g. for
    a coarser printer).  The effective slot width is always the maximum of the
    motion-derived clearance, the process floor, and ``min_slot_mm``.

    Fusing gaps
    -----------
    The ``fusing_gaps`` entry in the returned report lists any interior voids
    (gaps between differentially-moving members) whose width is below the
    process floor — the process will fuse those surfaces shut.  **Widening the
    moat cannot fix a fusing gap**: the gap exists BETWEEN two moving members,
    not between a moving member and stock.  The design needs a geometry fix
    (wider blade spacing, longer rigid coupling, etc.).

    Parameters
    ----------
    comp:
        The Composition to refine.
    process:
        ``"fdm"``, ``"laser"`` or ``"wire_edm"``.  Governs the minimum slot width floor and
        whether ``wire_start_holes`` is meaningful.
    clearance_mm:
        Override the motion-derived slot clearance.  When *None* (default) the
        clearance is computed by ``wire_edm_clearance``.
    min_slot_mm:
        Additional minimum slot width (e.g. 0.9 for a 0.9 mm nozzle).  Applied
        on top of the process floor via ``max()``.
    frame_width_mm:
        Width of the outer frame band (mm).
    frame_clearance_mm:
        Gap between the mechanism envelope and the inner edge of the frame band.
    mounting_holes:
        When True, use explicit holes or fall back to four M3-class corner holes.
    wire_start_holes:
        When True (meaningful for ``process="wire_edm"``), subtract a 1.0 mm
        diameter pilot hole at the centroid of each interior slot loop whose
        area exceeds 5 mm².  EDM requires an entry hole to thread the wire.
    limits:
        Optional ``process_limits.ProcessLimits``. Its ``min_slot_mm`` replaces
        the built-in process floor, also when it is smaller.

    Returns
    -------
    (geometry, report)
        ``geometry`` — a shapely Polygon (single connected part), or a MultiPolygon
        when bolted ground islands are kept (see ``ground_islands``).
        ``report`` — dict with keys:

        * ``slot_width_mm`` — effective slot half-gap used.
        * ``components_dropped`` — number of island polygons removed to ensure
          a single connected result.
        * ``dropped_polys`` — list of the shapely Polygon island pieces removed
          (empty when none dropped). Lets the manufacturability gate classify a
          benign interior slug vs lost functional structure.
        * ``fusing_gaps`` — list of ``(minx, miny, maxx, maxy)`` bounds tuples
          of interior holes that would be fused shut by the process.  Non-empty
          means the design has sub-minimum air gaps — a geometry fix is needed.
        * ``single_component`` — True when the plate is one connected Polygon
          without island removal.
        * ``mount_count`` — number of mount anchors found.
        * ``area_mm2`` — area of the returned plate geometry (mm²).
        * ``ground_islands`` — one entry per ``ground="bolted"`` mount (issue #28):
          ``anchor_id``, ``status`` (``"bolted"`` when the piece around the mount is kept
          with its holes, else ``"rejected"`` and the piece is dropped as before),
          ``reasons``, ``holes``, ``head_diameter_mm``, ``edge_mm``, ``island_bounds_mm``,
          ``island_area_mm2``, ``max_hole_diameter_mm`` and the shapely ``ground_region``.
          With an accepted island ``geometry`` is a MultiPolygon: the frame plate plus
          each bolted island.
    """
    from shapely.geometry import MultiPolygon
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import (
        composition_outline, module_outline_and_hole_polys,
    )

    # --- process floor -------------------------------------------------------
    if process not in _PROCESS_FLOOR_MM:
        raise ValueError(
            f"refine_slot_plate: unknown process {process!r}. "
            f"Choose from {list(_PROCESS_FLOOR_MM)!r}."
        )
    floor = limits.min_slot_mm if limits is not None else _PROCESS_FLOOR_MM[process]
    raw_clearance = clearance_mm if clearance_mm is not None else wire_edm_clearance(comp)
    slot_width = max(raw_clearance, floor, min_slot_mm or 0.0)

    # --- geometry ------------------------------------------------------------
    moving = composition_outline(comp)
    stock = _frame_outer(comp, frame_width_mm, frame_clearance_mm)

    mounts = [a for a in comp.anchors if a.role == "mount"]
    if not mounts:
        logger.warning(
            "refine_slot_plate: no mount anchors found — returning un-slotted stock."
        )

    moat = None
    if moving.is_empty:
        part = stock
    else:
        # Round join_style=1 (round) gives rounded slot ends and caps.
        moat = moving.buffer(slot_width, join_style=1).difference(moving)

        # Re-close at mount anchors (same pattern as refine_for_wire_edm) using
        # round-buffered pads so mount pocket transitions are also rounded —
        # but stop the pad at the blade's own end face (H3a) or grow it to
        # the whole rigid-island outline when the mount has no blade end
        # nearby (H3b) — see `_build_mount_keeps`.
        if mounts:
            keep = unary_union(_build_mount_keeps(comp, mounts, slot_width + 2.0))
            moat = moat.difference(keep)

        part = stock.difference(moat)

    # --- mounting holes ------------------------------------------------------
    if mounting_holes:
        # An empty tuple preserves the historical generated corner holes. Once
        # a composition supplies holes, those coordinates are authoritative.
        holes = comp.mounting_holes or default_mounting_holes(
            comp, frame_width_mm=frame_width_mm, frame_clearance_mm=frame_clearance_mm
        )
        from dataclasses import replace as _replace
        import math

        for h in holes:
            if h.diameter_mm <= 0 or not all(
                math.isfinite(v) for v in (h.x_mm, h.y_mm, h.diameter_mm)
            ):
                raise ValueError(f"Mounting hole {h.id!r} needs finite coordinates and positive diameter")
        hole_discs = mounting_hole_circles(_replace(comp, mounting_holes=holes))
        if comp.mounting_holes:
            for i, disc in enumerate(hole_discs):
                if not stock.contains_properly(disc):
                    raise ValueError(f"Mounting hole {holes[i].id!r} touches or lies outside the stock boundary")
                if disc.intersects(moving):
                    raise ValueError(f"Mounting hole {holes[i].id!r} intersects the mechanism")
                if moat is not None and disc.intersects(moat):
                    raise ValueError(f"Mounting hole {holes[i].id!r} intersects a slot")
                for j in range(i):
                    if disc.intersects(hole_discs[j]):
                        raise ValueError(f"Mounting holes {holes[j].id!r} and {holes[i].id!r} overlap or touch")
        if hole_discs:
            part = part.difference(unary_union(hole_discs))

    # --- wire start holes ----------------------------------------------------
    if wire_start_holes:
        # Collect all interior rings of the current part that are large enough
        # to warrant a start hole.
        start_hole_discs = []
        _collect_interiors(part, start_hole_discs, _WIRE_START_HOLE_MIN_AREA_MM2)
        if start_hole_discs:
            part = part.difference(unary_union(start_hole_discs))

    # --- bolted ground islands (issue #28) ----------------------------------
    # A mount the user set to ground="bolted" keeps the plate piece around it, with its bolt
    # holes, when every hole passes the checks in _bolted_ground_islands. A rejected island
    # is dropped below exactly as before, so the original failure stays visible.
    ground_islands: list = []
    kept_islands: list = []
    bolted = [a for a in mounts if a.ground == "bolted"]
    if bolted:
        frame_hole_discs = hole_discs if mounting_holes else []
        part, ground_islands, kept_islands = _bolted_ground_islands(
            comp, part, moving, slot_width, bolted, frame_hole_discs, mounts)

    # --- island removal (keep largest area component) -----------------------
    components_dropped = 0
    single_component_before = True
    dropped_polys: list = []
    if part.geom_type == "MultiPolygon":
        single_component_before = False
        polys = list(part.geoms)
        kept = [g for g in polys if any(g.contains(p) for p in kept_islands)]
        rest = [g for g in polys if not any(g is k for k in kept)]
        largest = max(rest, key=lambda g: g.area) if rest else None
        # Capture the dropped pieces' geometry so the manufacturability gate's
        # slug classifier can distinguish a benign interior slug (no overlap with
        # any rendered member's rest footprint) from genuinely lost functional
        # structure (overlaps a member). Additive/behavior-preserving: the kept
        # `part` is unchanged; this only records what was removed.
        dropped_polys = [g for g in rest if g is not largest]
        components_dropped = len(dropped_polys)
        keep_polys = ([largest] if largest is not None else []) + kept
        part = keep_polys[0] if len(keep_polys) == 1 else MultiPolygon(keep_polys)
        if components_dropped:
            logger.warning(
                "refine_slot_plate: dropped %d trapped island(s) from the plate. "
                "Consider widening blade spacing or increasing frame clearance.",
                components_dropped,
            )
    elif part.geom_type != "Polygon":
        # Unexpected geometry type — return as-is, warn.
        logger.warning(
            "refine_slot_plate: unexpected geometry type %r after subtraction.",
            part.geom_type,
        )

    # --- fusing gap detection ------------------------------------------------
    fusing_gaps = _find_fusing_gaps(part, floor)
    if fusing_gaps:
        logger.warning(
            "refine_slot_plate: %d fusing gap(s) detected (interior voids narrower "
            "than the %s process floor %.2f mm). These gaps will be fused shut by "
            "the process — the design needs a geometry fix, not a bigger buffer.",
            len(fusing_gaps), process, floor,
        )

    # --- dropped-mechanism report (H3) ---------------------------------------
    # Which dropped island(s) actually overlap the MECHANISM outline (not just
    # any solid stock crumb) -- e.g. `write_kit`'s manufacturability gate can
    # refuse a kit that silently discarded part of the mechanism it was
    # supposed to fabricate, distinct from a benign dropped stock sliver.
    dropped_mechanism_area_mm2 = 0.0
    dropped_mechanism_ids: list = []
    if dropped_polys and not moving.is_empty:
        dropped_union = unary_union(dropped_polys)
        dropped_mech = dropped_union.intersection(moving)
        dropped_mechanism_area_mm2 = dropped_mech.area
        for m in comp.modules:
            op, _hp = module_outline_and_hole_polys(m)
            if not op:
                continue
            outline = op[0] if len(op) == 1 else unary_union(op)
            # Test against the dropped MECHANISM material (islands ∩ moving), not
            # the whole dropped island: a module's outline can be its full
            # bounding plate, which encloses benign waste slugs (e.g. between
            # crossing blades) that carry no mechanism material.
            if outline.intersection(dropped_mech).area > 1e-9:
                dropped_mechanism_ids.append(m.instance_id)

    # --- report --------------------------------------------------------------
    report: dict = {
        "slot_width_mm": slot_width,
        "components_dropped": components_dropped,
        "dropped_polys": dropped_polys,
        "fusing_gaps": fusing_gaps,
        "single_component": single_component_before and part.geom_type == "Polygon",
        "mount_count": len(mounts),
        "area_mm2": part.area,
        "dropped_mechanism_area_mm2": dropped_mechanism_area_mm2,
        "dropped_mechanism_ids": dropped_mechanism_ids,
        "ground_islands": ground_islands,
    }
    return part, report


# ---------------------------------------------------------------------------
# Bolted ground islands (issue #28)
# ---------------------------------------------------------------------------

def _island_ground_region(comp, component, moving, anchor):
    """The ground material of the plate piece ``component`` around ``anchor``.

    That is the piece minus the moving mechanism, except a rigid island the mount sits in
    (that island is welded to ground on purpose, see ``_build_mount_keeps``). Of what is
    left, only the connected part nearest the anchor counts: stock that reaches the anchor
    only through a moving member is not bolted down with it.
    """
    from shapely.geometry import Point, Polygon

    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    moving_here = moving
    if _mount_blade_match(comp).get(anchor.id) is None:
        island_id = mount_island_ids(comp).get(anchor.id)
        inst = next((m for m in comp.modules if m.instance_id == island_id), None)
        if inst is not None:
            op, _hp = module_outline_and_hole_polys(inst)
            for poly in op:
                moving_here = moving_here.difference(poly)
    region = component.difference(moving_here)
    pieces = list(getattr(region, "geoms", [region]))
    pieces = [g for g in pieces if g.geom_type == "Polygon" and g.area > 0]
    if not pieces:
        return Polygon(), moving_here
    p = Point(anchor.x_mm, anchor.y_mm)
    return min(pieces, key=lambda g: g.distance(p)), moving_here


def _check_bolt_holes(anchor, ground, moving, slot_width, frame_hole_discs) -> list[str]:
    """Reasons the bolt holes of ``anchor`` do not fit ``ground`` (empty list: they fit).

    Checks, per hole: a finite position and positive diameter; at least ``bolt_edge_mm`` of
    island material all round the hole (edge distance, and the hole stays out of the slots
    and the moving members); the head or washer disc at least one slot width from every
    moving member at rest, the same clearance the slots give; no contact with a frame hole
    (with the same ligament). The spacing between bolt holes is checked for the whole plate
    piece in ``_check_bolt_hole_spacing``, because several mounts can share one piece.
    """
    import math

    from shapely.geometry import Point

    reasons: list[str] = []
    edge = anchor.bolt_edge_mm
    head = anchor.bolt_head_diameter_mm
    if not anchor.bolt_holes:
        reasons.append("no bolt holes are set")
    if not (math.isfinite(edge) and edge >= 0):
        reasons.append(f"edge distance {edge} mm is not a number of mm >= 0")
        return reasons
    if not (math.isfinite(head) and head > 0):
        reasons.append("the bolt head or washer diameter is not set, so its clearance to the "
                       "moving parts cannot be checked")
    if ground.is_empty:
        reasons.append("there is no ground material around the mount, only moving parts")
        return reasons
    for h in anchor.bolt_holes:
        if not (all(math.isfinite(v) for v in (h.x_mm, h.y_mm, h.diameter_mm))
                and h.diameter_mm > 0):
            reasons.append(f"hole {h.id!r} needs a finite position and a positive diameter")
            continue
        c = Point(h.x_mm, h.y_mm)
        disc = c.buffer(h.diameter_mm / 2.0, quad_segs=32)
        if not ground.buffer(1e-6).contains(disc.buffer(edge, quad_segs=32)):
            room = ground.boundary.distance(c) - h.diameter_mm / 2.0 if ground.contains(c) else None
            have = f"{room:.2f} mm" if room is not None else "none (centre is off the island)"
            reasons.append(f"hole {h.id!r} (Ø{h.diameter_mm:g} mm at {h.x_mm:g}, {h.y_mm:g}) "
                           f"needs {edge:g} mm of island material round it; it has {have}")
        if head > 0 and not moving.is_empty:
            gap = Point(h.x_mm, h.y_mm).distance(moving) - max(head, h.diameter_mm) / 2.0
            if gap < slot_width - 1e-9:
                reasons.append(f"hole {h.id!r}: a Ø{head:g} mm head or washer comes "
                               f"{max(gap, 0.0):.2f} mm from a moving part; it needs the "
                               f"slot width, {slot_width:.2f} mm")
        for fd in frame_hole_discs:
            gap = disc.distance(fd)
            if gap <= 1e-9:
                reasons.append(f"hole {h.id!r} overlaps or touches a frame mounting hole")
            elif gap < edge - 1e-9:
                reasons.append(f"hole {h.id!r} is closer than {edge:g} mm to a frame mounting hole")
    return reasons


def _check_bolt_hole_spacing(items) -> None:
    """Check every pair of bolt holes on one plate piece, also holes of different mounts.

    ``items`` holds the ``(anchor, entry)`` pairs of the bolted mounts on that piece. The gap
    is the centre distance minus both radii, so it is negative when the holes overlap. It must
    be at least the larger ``bolt_edge_mm`` of the two mounts, and more than zero even when
    that is zero. A failing pair is added to the reasons of both mounts. Values that are not
    usable numbers are skipped: ``_check_bolt_holes`` has already rejected them.
    """
    import math

    holes = [(a, e, h) for a, e in items
             if math.isfinite(a.bolt_edge_mm) and a.bolt_edge_mm >= 0
             for h in a.bolt_holes
             if all(math.isfinite(v) for v in (h.x_mm, h.y_mm, h.diameter_mm))
             and h.diameter_mm > 0]
    for j, (a2, e2, h2) in enumerate(holes):
        for a1, e1, h1 in holes[:j]:
            edge = max(a1.bolt_edge_mm, a2.bolt_edge_mm)
            gap = (math.hypot(h2.x_mm - h1.x_mm, h2.y_mm - h1.y_mm)
                   - (h1.diameter_mm + h2.diameter_mm) / 2.0)
            if gap > 1e-9 and gap >= edge - 1e-9:
                continue
            pair = f"holes {h1.id!r} ({a1.id}) and {h2.id!r} ({a2.id})"
            if gap < -1e-9:
                reason = f"{pair} overlap: the gap between them is {gap:.2f} mm"
            elif gap <= 1e-9:
                reason = f"{pair} touch: the gap between them is 0.00 mm"
            else:
                reason = f"{pair} are too close: the gap between them is {gap:.2f} mm"
            need = f"at least {edge:g} mm" if edge > 0 else "more than 0 mm"
            reason += f"; it must be {need}"
            e1["reasons"].append(reason)
            if e2 is not e1:
                e2["reasons"].append(reason)


def _bolted_ground_islands(comp, part, moving, slot_width, bolted, frame_hole_discs, all_mounts):
    """Check and cut the bolt holes of each ``ground="bolted"`` mount.

    Returns ``(part, entries, keep_points)``: the plate with the accepted holes cut, one
    report entry per bolted mount, and a point inside each accepted island so the caller
    keeps that piece instead of dropping it. A piece holding several bolted mounts is kept
    only when all of them pass and all their holes are far enough from each other.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union

    polys = list(part.geoms) if part.geom_type == "MultiPolygon" else [part]
    entries: list[dict] = []
    by_piece: dict[int, list] = {}
    for a in bolted:
        p = Point(a.x_mm, a.y_mm)
        idx = min(range(len(polys)), key=lambda i: polys[i].distance(p)) if polys else None
        entry: dict = {
            "anchor_id": a.id, "status": "rejected", "reasons": [],
            "holes": [{"id": h.id, "x_mm": h.x_mm, "y_mm": h.y_mm,
                       "diameter_mm": h.diameter_mm} for h in a.bolt_holes],
            "head_diameter_mm": a.bolt_head_diameter_mm, "edge_mm": a.bolt_edge_mm,
            "island_bounds_mm": None, "island_area_mm2": 0.0,
            "max_hole_diameter_mm": 0.0, "ground_region": None, "moving_near": None,
            "mount_ids_on_island": [],
        }
        entries.append(entry)
        if idx is None or polys[idx].distance(p) > slot_width:
            entry["reasons"].append("the mount is not on the plate")
            continue
        ground, moving_here = _island_ground_region(comp, polys[idx], moving, a)
        entry["ground_region"] = ground
        entry["moving_near"] = moving_here
        if not ground.is_empty:
            import shapely
            r = shapely.maximum_inscribed_circle(ground, tolerance=0.01).length
            entry["max_hole_diameter_mm"] = max(0.0, 2.0 * (r - a.bolt_edge_mm))
            entry["island_bounds_mm"] = tuple(float(v) for v in polys[idx].bounds)
            entry["island_area_mm2"] = float(polys[idx].area)
        entry["reasons"] = _check_bolt_holes(a, ground, moving_here, slot_width, frame_hole_discs)
        by_piece.setdefault(idx, []).append((a, entry))

    holes = []
    keep_points = []
    for idx, items in by_piece.items():
        _check_bolt_hole_spacing(items)
        if all(not e["reasons"] for _a, e in items):
            piece_holes = [Point(h.x_mm, h.y_mm).buffer(h.diameter_mm / 2.0, quad_segs=32)
                           for a, _e in items for h in a.bolt_holes]
            holes.extend(piece_holes)
            keep_points.append(polys[idx].difference(unary_union(piece_holes)).representative_point())
            # Every mount on the kept piece is grounded through its bolts, also a frame mount.
            on_piece = [m.id for m in all_mounts
                        if polys[idx].distance(Point(m.x_mm, m.y_mm)) <= slot_width]
            for _a, e in items:
                e["status"] = "bolted"
                e["mount_ids_on_island"] = on_piece
        else:
            for _a, e in items:
                if not e["reasons"]:
                    e["reasons"].append(
                        "another bolted mount on the same plate piece failed its checks")
    if holes:
        part = part.difference(unary_union(holes))
    return part, entries, keep_points


def suggest_bolt_holes(
    comp: Composition, anchor_id: str, *, process: str = "laser",
    hole_diameter_mm: float = 3.2, head_diameter_mm: float,
    edge_mm: float | None = None, count: int = 2,
) -> dict:
    """Propose bolt holes for turning mount ``anchor_id`` into a bolted ground island.

    Nothing in ``comp`` changes: the caller shows the result and applies it only when the
    user approves it. The hole diameter defaults to the 3.2 mm of the generated frame holes
    (``MountingHole``). ``head_diameter_mm`` (head or washer) has no default and must be
    given. Up to ``count`` holes (1 or 2) are placed: the first where the island is widest,
    the second as far from it as the checks allow, so two bolts also hold the island
    against rotation.

    Returns ``{"anchor_id", "fits", "holes", "max_hole_diameter_mm", "reasons",
    "status"}``; ``fits`` is True only when ``refine_slot_plate`` accepts the suggested
    holes.
    """
    from dataclasses import replace

    from shapely.geometry import Point
    from shapely.ops import polylabel

    from flexure_designer_gen3.builder.composition import DEFAULT_BOLT_EDGE_MM, MountingHole

    anchor = next((a for a in comp.anchors if a.id == anchor_id), None)
    if anchor is None or anchor.role != "mount":
        raise ValueError(f"{anchor_id!r} is not a mount anchor")
    if count not in (1, 2):
        raise ValueError("count must be 1 or 2")
    if not (hole_diameter_mm > 0 and head_diameter_mm > 0):
        raise ValueError("hole and head diameters must be positive")
    edge = DEFAULT_BOLT_EDGE_MM if edge_mm is None else float(edge_mm)
    head = max(head_diameter_mm, hole_diameter_mm)

    def with_holes(holes):
        a2 = replace(anchor, ground="bolted", bolt_holes=tuple(holes),
                     bolt_head_diameter_mm=head_diameter_mm, bolt_edge_mm=edge)
        return replace(comp, anchors=tuple(a2 if a.id == anchor_id else a for a in comp.anchors))

    _part, report = refine_slot_plate(with_holes(()), process=process)
    entry = next(e for e in report["ground_islands"] if e["anchor_id"] == anchor_id)
    out = {"anchor_id": anchor_id, "fits": False, "holes": [],
           "max_hole_diameter_mm": round(entry["max_hole_diameter_mm"], 2),
           "reasons": [], "status": "rejected"}
    ground = entry.get("ground_region")
    if ground is None or ground.is_empty:
        out["reasons"] = [r for r in entry["reasons"] if "no bolt holes" not in r]
        return out
    r = hole_diameter_mm / 2.0
    centres = ground.buffer(-(r + edge))
    moving = entry.get("moving_near")
    if moving is not None and not moving.is_empty:
        centres = centres.difference(moving.buffer(report["slot_width_mm"] + head / 2.0))
    # Frame holes and the other bolted mounts are checked by the refine_slot_plate run below.
    if centres.is_empty:
        out["reasons"] = [f"no room for a Ø{hole_diameter_mm:g} mm hole with {edge:g} mm of "
                          f"material round it and a Ø{head:g} mm head clear of the moving parts; "
                          f"the island fits at most Ø{out['max_hole_diameter_mm']:g} mm"]
        return out
    pieces = list(centres.geoms) if centres.geom_type == "MultiPolygon" else [centres]
    pieces = [g for g in pieces if g.geom_type == "Polygon"]
    best = max(pieces, key=lambda g: g.area)
    c1 = polylabel(best, tolerance=0.01) if best.area > 1e-6 else best.representative_point()
    pts = [c1]
    if count == 2:
        rest = centres.difference(c1.buffer(2 * r + edge))
        if not rest.is_empty:
            cand = []
            for g in (list(rest.geoms) if hasattr(rest, "geoms") else [rest]):
                if g.geom_type == "Polygon":
                    cand.extend(Point(xy) for xy in g.exterior.coords)
            if cand:
                pts.append(max(cand, key=lambda q: q.distance(c1)))
    holes = [MountingHole(id=f"{anchor_id}_bolt_{i + 1}", x_mm=round(p.x, 2), y_mm=round(p.y, 2),
                          diameter_mm=hole_diameter_mm) for i, p in enumerate(pts)]
    _part, report2 = refine_slot_plate(with_holes(holes), process=process)
    entry2 = next(e for e in report2["ground_islands"] if e["anchor_id"] == anchor_id)
    out.update(fits=entry2["status"] == "bolted", status=entry2["status"],
               reasons=list(entry2["reasons"]),
               holes=[{"id": h.id, "x_mm": h.x_mm, "y_mm": h.y_mm, "diameter_mm": h.diameter_mm}
                      for h in holes])
    if out["fits"] and len(holes) < count:
        out["reasons"].append("only one hole fits; a single bolt holds the island against "
                              "rotation by friction only")
    return out


# ---------------------------------------------------------------------------
# Internal helpers for refine_slot_plate
# ---------------------------------------------------------------------------

def _collect_interiors(geom, out_discs: list, min_area: float) -> None:
    """Collect 1.0 mm radius discs at the representative point of each
    interior ring (hole) in *geom* whose area exceeds *min_area*."""
    from shapely.geometry import Point, Polygon

    if geom.geom_type == "Polygon":
        polys = [geom]
    elif geom.geom_type == "MultiPolygon":
        polys = list(geom.geoms)
    else:
        return

    r = _WIRE_START_HOLE_DIAMETER_MM / 2.0
    for poly in polys:
        for ring in poly.interiors:
            hole = Polygon(ring)
            if hole.area > min_area:
                rp = hole.representative_point()
                out_discs.append(Point(rp.x, rp.y).buffer(r, quad_segs=16))


def _find_fusing_gaps(geom, floor_mm: float) -> list:
    """Return the bounds tuples of interior holes (in *geom*) that vanish under
    an inward erosion of ``floor_mm / 2 - 0.01`` mm — i.e. their width is less
    than the process floor and the process will fuse them shut."""
    from shapely.geometry import Polygon

    erode = floor_mm / 2.0 - 0.01
    if erode <= 0:
        return []

    if geom.geom_type == "Polygon":
        polys = [geom]
    elif geom.geom_type == "MultiPolygon":
        polys = list(geom.geoms)
    else:
        return []

    gaps = []
    for poly in polys:
        for ring in poly.interiors:
            hole = Polygon(ring)
            if hole.area <= _FUSING_GAP_MIN_AREA_MM2:
                continue
            eroded = hole.buffer(-erode)
            if eroded.is_empty:
                gaps.append(hole.bounds)
    return gaps
