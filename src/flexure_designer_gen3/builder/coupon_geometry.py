"""Coupon fixture geometry — drive tab, frame slot, hard stops, nut pocket, shims.

Turns a sized composition (a `Composition` already scaled to a target gauge, see
`coupon.size_for_gauge`) into a single printable part with a drive tab that:

* exits the fabricated frame (`fabrication.refine_for_fdm`) through a slot cut
  through the frame band, in line with the drive anchor's motion axis;
* welds to the mechanism's own drive point over a short embed depth
  (``weld_depth_mm``);
* carries two hard-stop shoulders (a "pull" stop just inside the frame band and
  a "push" stop just outside it), each separated from the frame by EXACTLY the
  rated deflection — the gap a feeler gauge (or a caliper) measures to confirm
  the coupon deflects to spec before it clangs into its own hard stop;
* ends in a "head" carrying a through-pocket sized for a captive M6 nut plus a
  narrower shaft channel so an M6 screw (or the AIKOH gauge's M6 male shaft)
  can be threaded in from the tip.

``attach`` picks which anchor the drive welds to ("output", the default, or
"input"). ``indicator`` (an `IndicatorSpec`) adds a rigid target boss on the
anchor NOT used for the drive, for a lever-type test indicator or LVDT
approaching from above. ``drive`` picks the drive hardware: "tab" (the
default, described above) or "screw" — a display variant with no slot, no
stem/shoulders/head/shims, just a push pad the operator drives with a hand
screw, plus a hand-drilling pilot marker on the frame's outer face.

``base`` picks the fabrication substrate the coupon is cut from: ``"frame"``
(the default) builds on `fabrication.refine_for_fdm` — an envelope RING with
tabs routed to each mount, good for compact single-blade mechanisms.
``"plate"`` builds on `fabrication.refine_slot_plate` — solid stock with a
motion-sized moat carved around every moving body — which is the correct
substrate for mechanisms with several interior mounts (a ring frame would
need long carved slabs to reach them). Plate mode first calls
`tighten_envelope` to shrink the composition's envelope to the mechanism's
own footprint plus ``plate_margin_mm`` on every side, so the slot plate isn't
carrying a lot of unused stock.

Everything here is pure shapely post-processing on top of
`fabrication.refine_for_fdm` / `fabrication.refine_slot_plate` /
`fabrication.frame_region` and `export.composition_outline` — no file
writing, no protocol text.

Local frame
-----------
``v`` is the travel-axis unit vector, pointing from the anchor toward the
NEARER envelope edge along its motion axis (ties resolve to the
positive/outward direction); ``u`` is the lateral axis. The anchor sits at
``(u0, v0)`` in this frame. ``_box_world`` converts an axis-aligned box
expressed in ``(u, v)`` back to world (x, y) coordinates, swapping which world
axis is which and negating the travel axis when ``direction == -1``. Each
anchor used in a given build (drive anchor, and the indicator anchor when
``indicator`` is given) gets its own independent ``(axis, direction, u0, v0)``
frame — they need not share an axis or direction.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition


@dataclass(frozen=True)
class TabSpec:
    """Dimensions (mm) for the drive tab / hard-stop / nut-pocket geometry."""

    stem_width_mm: float = 8.0
    lateral_clearance_mm: float = 0.4
    shoulder_width_mm: float = 18.0
    shoulder_thickness_mm: float = 4.0
    head_length_mm: float = 14.0
    nut_across_flats_mm: float = 10.0
    # ISO 4032 M6 hex nut: 10.0 mm across flats, 5.2 mm thick.
    nut_thickness_mm: float = 5.2
    nut_clearance_mm: float = 0.4
    shaft_diameter_mm: float = 6.0
    shaft_clearance_mm: float = 0.6
    weld_depth_mm: float = 2.0
    frame_width_mm: float = 10.0
    shims_mm: tuple[float, ...] = (0.5, 1.0, 1.5)

    def frame_clearance_mm(self, rated_deflection_mm: float) -> float:
        """Frame-to-mechanism clearance (mm): rated deflection + the shoulder hard-stop's
        own thickness + a fixed 3.0 mm margin so the shoulder never touches the frame."""
        return rated_deflection_mm + self.shoulder_thickness_mm + 3.0


@dataclass(frozen=True)
class IndicatorSpec:
    """Dimensions (mm) for the optional indicator/LVDT target boss.

    Added on the anchor NOT used for the drive: a rigid rectangular boss,
    ``width_mm`` across (lateral) by up to ``length_mm`` long (along that
    anchor's motion axis), welded ``weld_depth_mm`` into the anchor's own
    stage and extending toward the nearer frame face. Its far face is flat
    and normal to the axis — the surface a lever-type test indicator or LVDT
    plunger approaches from above (z). ``standoff_mm`` is the minimum gap
    that must remain between that far face and the frame's inner face;
    ``length_mm`` shrinks (never below the standoff) to guarantee it.
    ``marker_d_mm`` is the diameter of a hand-drilling pilot half-disc cut
    into the frame band's outer face, on the target's axis line.
    """

    width_mm: float = 10.0
    length_mm: float = 4.0
    standoff_mm: float = 6.0
    marker_d_mm: float = 2.0


@dataclass(frozen=True)
class ScrewDriveSpec:
    """Dimensions (mm) for the "screw" drive variant's push pad.

    A rigid pad, ``pad_width_mm`` across (lateral) by up to ``pad_length_mm``
    long (along the travel axis), welded ``weld_depth_mm`` into the drive
    anchor's own stage and extending toward the nearer frame face, stopping
    at (never past) the frame's inner face — the same shrink-then-fail rule
    as `IndicatorSpec`, with a zero-mm standoff (the pad may reach right up
    to the frame band but must not cross into it). ``marker_d_mm`` is the
    diameter of a hand-drilling pilot half-disc cut into the frame band's
    outer face, on the drive axis — the screw bore itself is added in 3D
    later by the controller; in 2D the frame band stays continuous.
    """

    pad_width_mm: float = 8.0
    pad_length_mm: float = 3.0
    marker_d_mm: float = 2.0


@dataclass(frozen=True)
class CouponGeometry:
    """The fabricated coupon part plus its measurement metadata."""

    part: object                               # shapely Polygon, one piece
    shims: tuple[tuple[float, object], ...]     # (thickness_mm, U-shaped Polygon)
    travel_axis: str
    direction: int                              # +1 / -1 along the axis
    gap_push_mm: float | None
    gap_pull_mm: float | None                   # both == rated deflection by construction
    push_face_center: tuple[float, float] | None
    nut_pocket_center: tuple[float, float] | None
    frame_clearance_mm: float
    notes: tuple[str, ...]
    indicator_axis: str | None = None
    indicator_target_face_center: tuple[float, float] | None = None
    indicator_target_to_frame_gap_mm: float | None = None
    drill_marker_center: tuple[float, float] | None = None
    screw_axis_center: tuple[float, float] | None = None
    screw_pad_face_center: tuple[float, float] | None = None
    base: str = "frame"
    plate_offset_mm: tuple[float, float] | None = None
    plate_bounds: tuple[float, float, float, float] | None = None
    moat_mm: float | None = None
    mounting_holes: tuple[tuple[float, float, float], ...] | None = None
    dropped_mechanism_area_mm2: float | None = None
    dropped_mechanism_ids: tuple[str, ...] | None = None


# Fixed shim outline dimensions (mm) per the construction spec: a U-shaped
# washer, shoulder_width wide x 12 tall, with an 8-deep slot open on one long
# side sized to clear the stem plus 0.6 mm on each side.
_SHIM_HEIGHT_MM = 12.0
_SHIM_SLOT_DEPTH_MM = 8.0
_SHIM_SLOT_SIDE_CLEARANCE_MM = 0.6

# Guard tolerances for step 8 (see coupon_part's guard section for rationale).
_GUARD_V_SLACK_MM = 1.0
_GUARD_AREA_COVERAGE_FRACTION = 0.9

# Plate-mode (base="plate") constants — see `_coupon_part_plate`.
_PLATE_FRAME_WIDTH_MM = 8.0        # refine_slot_plate's frame band width
_PLATE_FRAME_CLEARANCE_MM = 4.0    # refine_slot_plate's frame<->mechanism gap
_PLATE_BAND_MIN_MM = 6.0           # minimum room between plate edge and the
                                    # pull-stop pocket's far wall (v_p1)
_PLATE_POCKET_EPS_MM = 0.01        # overlap epsilon so carved pockets/channels
                                    # cleanly join the moat they open into


def _anchor_by_role(comp: "Composition", role: str):
    matches = [a for a in comp.anchors if a.role == role]
    if not matches:
        raise ValueError(f"composition has no {role} anchor to build a drive tab from")
    return matches[0]


def _stage_module_at(comp: "Composition", x: float, y: float):
    """Return the ``ModuleInstance`` whose outline CONTAINS the world point
    ``(x, y)``, or ``None`` — "the anchor's own stage" for the M4 cut guard.
    When multiple modules overlap the point, the first by module order wins.
    """
    from shapely.geometry import Point
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    p = Point(x, y)
    for m in comp.modules:
        op, _hp = module_outline_and_hole_polys(m)
        for poly in op:
            if poly.buffer(1e-6).contains(p):
                return m
    return None


def _guard_stage_only_overlap(comp: "Composition", geom, mech, *, axis: str,
                              direction: int, anchor_v: float,
                              anchor_xy: "tuple[float, float]", tol: float,
                              label: str) -> None:
    """Raise ``ValueError`` if ``geom`` (a cut pocket/channel being subtracted,
    or a solid boss being added) overlaps mechanism material (``mech``) that
    belongs to a module OTHER than the anchor's own stage (the module whose
    outline contains the anchor point), or reaches beyond ``tol`` mm of the
    anchor along the travel axis.

    M4 (reviewer, 2026-09-08): the pull-stop pocket, stem channel, and
    indicator pocket/boss are only supposed to touch the drive/indicator
    anchor's OWN rigid stage. Before this guard, plate mode checked only an
    axial bound (and didn't check the indicator pocket at ALL) — an unrelated
    moving member or mount pad happening to sit inside the same footprint got
    silently cut (or fused, for an added solid) instead of failing loudly.
    """
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys

    overlap = geom.intersection(mech)
    if overlap.is_empty:
        return

    own_stage = _stage_module_at(comp, *anchor_xy)
    own_id = own_stage.instance_id if own_stage is not None else None
    for m in comp.modules:
        if m.instance_id == own_id:
            continue
        op, _hp = module_outline_and_hole_polys(m)
        if not op:
            continue
        outline = op[0] if len(op) == 1 else unary_union(op)
        if outline.intersection(geom).area > 1e-9:
            raise ValueError(
                f"{label} would cut {m.instance_id}: outside the drive stage's own footprint")

    lo, hi = _v_bounds(overlap.bounds, axis, direction)
    if lo < anchor_v - tol - 1e-6 or hi > anchor_v + tol + 1e-6:
        raise ValueError(f"{label} reaches beyond the drive stage's own face")


def _output_anchor(comp: "Composition"):
    return _anchor_by_role(comp, "output")


def _drive_anchor(comp: "Composition", attach: str):
    """Return (anchor, axis) for the anchor the drive welds to.

    ``attach="output"`` (default) uses the output anchor's ``motion_axis``;
    ``attach="input"`` uses the first ``role == "input"`` anchor and its
    ``force_axis`` as the travel axis.
    """
    if attach not in ("output", "input"):
        raise ValueError(f"unknown attach {attach!r}: expected 'output' or 'input'")
    anchor = _anchor_by_role(comp, attach)
    axis = anchor.motion_axis if attach == "output" else anchor.force_axis
    return anchor, axis


def _opposite_anchor(comp: "Composition", attach: str):
    """Return (anchor, axis) for the anchor NOT used for the drive."""
    other = "input" if attach == "output" else "output"
    anchor = _anchor_by_role(comp, other)
    axis = anchor.motion_axis if other == "output" else anchor.force_axis
    return anchor, axis


def _travel_frame(comp: "Composition", anchor, axis: str) -> tuple[str, int, float, float]:
    """Return (travel_axis, direction, u0, v0) for the local (u, v) frame."""
    if axis == "y":
        coord, lateral, centre = anchor.y_mm, anchor.x_mm, comp.envelope.height_mm / 2.0
    else:
        coord, lateral, centre = anchor.x_mm, anchor.y_mm, comp.envelope.width_mm / 2.0
    direction = 1 if coord >= centre else -1
    return axis, direction, lateral, direction * coord


def _v_extent(bounds, axis: str, direction: int) -> float:
    """The largest local-``v`` coordinate reached by a world bounding box."""
    minx, miny, maxx, maxy = bounds
    bmin, bmax = (miny, maxy) if axis == "y" else (minx, maxx)
    return max(direction * bmin, direction * bmax)

def _v_bounds(bounds, axis: str, direction: int) -> tuple[float, float]:
    """The (min, max) local-``v`` range spanned by a world bounding box."""
    minx, miny, maxx, maxy = bounds
    a, b = (direction * miny, direction * maxy) if axis == "y" else (direction * minx, direction * maxx)
    return (a, b) if a <= b else (b, a)


def _make_box_world(axis: str, direction: int):
    from shapely.geometry import box

    def _box_world(u_lo: float, u_hi: float, v_lo: float, v_hi: float):
        a0, a1 = direction * v_lo, direction * v_hi
        amin, amax = min(a0, a1), max(a0, a1)
        if axis == "y":
            return box(u_lo, amin, u_hi, amax)
        return box(amin, u_lo, amax, u_hi)

    return _box_world


def _point_world(axis: str, direction: int, u: float, v: float) -> tuple[float, float]:
    a = direction * v
    return (u, a) if axis == "y" else (a, u)


def _make_shim(shoulder_width_mm: float, stem_width_mm: float):
    """A U-shaped shim: shoulder_width x 12 outline, an 8-deep slot open on
    one long side, sized to clear the stem plus 0.6 mm each side."""
    from shapely.geometry import box

    outer = box(-shoulder_width_mm / 2.0, 0.0, shoulder_width_mm / 2.0, _SHIM_HEIGHT_MM)
    notch_half = stem_width_mm / 2.0 + _SHIM_SLOT_SIDE_CLEARANCE_MM
    notch = box(-notch_half, 0.0, notch_half, _SHIM_SLOT_DEPTH_MM)
    return outer.difference(notch)


def tighten_envelope(comp: "Composition", margin_mm: float) -> "tuple[Composition, tuple[float, float]]":
    """Translate every module, anchor, and mounting hole so the mechanism
    outline's bounding-box minimum corner lands at ``(margin_mm, margin_mm)``,
    and shrink the envelope to exactly the outline's bbox size plus
    ``2 * margin_mm``.

    Returns ``(new_comp, (dx, dy))``. ``(dx, dy)`` is the world-space
    translation applied — add it to any coordinate expressed in the
    ORIGINAL ``comp``'s frame to get that point's position in ``new_comp``'s
    (i.e. the returned coupon part's) frame.

    Never mutates ``comp``; every touched dataclass is frozen, so each
    updated instance is built with `dataclasses.replace`.
    """
    from flexure_designer_gen3.builder.composition import EnvelopeRect
    from flexure_designer_gen3.builder.export import composition_outline

    minx, miny, maxx, maxy = composition_outline(comp).bounds
    dx = margin_mm - minx
    dy = margin_mm - miny

    modules = tuple(
        replace(m, x_mm=m.x_mm + dx, y_mm=m.y_mm + dy) for m in comp.modules)
    anchors = tuple(
        replace(a, x_mm=a.x_mm + dx, y_mm=a.y_mm + dy) for a in comp.anchors)
    mounting_holes = tuple(
        replace(mh, x_mm=mh.x_mm + dx, y_mm=mh.y_mm + dy) for mh in comp.mounting_holes)

    new_comp = replace(
        comp,
        modules=modules,
        anchors=anchors,
        mounting_holes=mounting_holes,
        envelope=EnvelopeRect(
            width_mm=(maxx - minx) + 2.0 * margin_mm,
            height_mm=(maxy - miny) + 2.0 * margin_mm,
        ),
    )
    return new_comp, (dx, dy)


def coupon_part(comp: "Composition", *, rated_deflection_mm: float,
                tab: TabSpec = TabSpec(), attach: str = "output",
                indicator: IndicatorSpec | None = None, drive: str = "tab",
                screw: ScrewDriveSpec = ScrewDriveSpec(), base: str = "frame",
                plate_margin_mm: float = 18.0) -> CouponGeometry:
    """Build the one-piece coupon fixture part for ``comp``.

    ``base="frame"`` (default) builds on `fabrication.refine_for_fdm`;
    ``base="plate"`` builds on `fabrication.refine_slot_plate` after
    `tighten_envelope`-ing ``comp`` by ``plate_margin_mm``. See the module
    docstring for when to use which. All other keyword arguments have the
    same meaning in both modes.
    """
    if base == "frame":
        return _coupon_part_frame(
            comp, rated_deflection_mm=rated_deflection_mm, tab=tab, attach=attach,
            indicator=indicator, drive=drive, screw=screw)
    if base == "plate":
        return _coupon_part_plate(
            comp, rated_deflection_mm=rated_deflection_mm, tab=tab, attach=attach,
            indicator=indicator, drive=drive, screw=screw, plate_margin_mm=plate_margin_mm)
    raise ValueError(f"unknown base {base!r}: expected 'frame' or 'plate'")


def _coupon_part_frame(comp: "Composition", *, rated_deflection_mm: float,
                tab: TabSpec = TabSpec(), attach: str = "output",
                indicator: IndicatorSpec | None = None, drive: str = "tab",
                screw: ScrewDriveSpec = ScrewDriveSpec()) -> CouponGeometry:
    """Build the one-piece coupon fixture part for ``comp``.

    Raises ``ValueError`` (message contains "blocks") if the declared
    ``tab.stem_width_mm`` is not backed by real mechanism material at the
    drive anchor (either nothing to weld to, or the weld footprint is far
    narrower than the declared stem — a mis-sized tab whose material doesn't
    actually reach the mechanism it's supposed to drive), or if material
    reaches further from the anchor than the intended weld embed allows.
    Also raises ``ValueError`` if an indicator boss cannot fit within its
    required standoff, or if it would run into other mechanism material.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder import fabrication
    from flexure_designer_gen3.builder.export import composition_outline

    d = float(rated_deflection_mm)
    anchor, axis = _drive_anchor(comp, attach)
    axis, direction, u0, v0 = _travel_frame(comp, anchor, axis)

    # --- Step 1: fabricated base + frame, with room for the tab's hardware ---
    clearance = tab.frame_clearance_mm(d)
    base = fabrication.refine_for_fdm(comp, tab.frame_width_mm, clearance)
    if base.geom_type == "MultiPolygon":
        # A carved (blocked) mount tab can leave a tiny disconnected sliver
        # (see fabrication._route_mount_tab's "blocked" fallback) that has
        # nothing to do with the coupon's own drive hardware. Keep the main
        # body; a fixture whose grounding is otherwise sound shouldn't fail
        # to build over a cosmetic fragment from an unrelated mount tab.
        base = max(base.geoms, key=lambda g: g.area)
    frame = fabrication.frame_region(comp, tab.frame_width_mm, clearance)
    v_outer = _v_extent(frame.bounds, axis, direction)
    v_inner = v_outer - tab.frame_width_mm

    bw = _make_box_world(axis, direction)
    mech = composition_outline(comp)

    half_stem = tab.stem_width_mm / 2.0
    half_shoulder = tab.shoulder_width_mm / 2.0

    solids = [base]
    holes: list = []
    shims: tuple = ()
    gap_push_mm: float | None = d
    gap_pull_mm: float | None = d
    push_face_center = None
    nut_pocket_center = None
    screw_axis_center = None
    screw_pad_face_center = None
    notes = (
        "The push/pull gaps are exact by construction; measure the printed "
        "part's gaps with a feeler gauge before trusting the rated "
        "deflection stop — FDM tolerances shift both faces.",
    )

    if drive == "tab":
        # --- Step 2: slot through the frame band for the stem to pass through ---
        slot_half = half_stem + tab.lateral_clearance_mm
        slot = bw(u0 - slot_half, u0 + slot_half, v_inner - 0.05, v_outer + 0.05)
        base = base.difference(slot)
        solids[0] = base

        # --- Step 3: the stem — embeds weld_depth into the mechanism, passes
        # through the slot, and continues to the far end of the head. ---
        stem_top = v_outer + d + tab.shoulder_thickness_mm + tab.head_length_mm
        stem = bw(u0 - half_stem, u0 + half_stem, v0 - tab.weld_depth_mm, stem_top)

        # --- Step 8 guard: the mechanism must actually back the declared stem
        # width at the weld point, and nothing else of the mechanism may be in
        # the stem's path beyond the intended weld_depth embed. ---
        stem_clear = stem.intersection(mech)
        if stem_clear.is_empty:
            raise ValueError(
                "mechanism blocks the drive tab path: no mechanism material to "
                "weld the stem to at the drive anchor")
        sminx, sminy, smaxx, smaxy = stem_clear.bounds
        if axis == "y":
            v_lo, v_hi = direction * sminy, direction * smaxy
        else:
            v_lo, v_hi = direction * sminx, direction * smaxx
        v_lo, v_hi = min(v_lo, v_hi), max(v_lo, v_hi)
        tol = tab.weld_depth_mm + _GUARD_V_SLACK_MM
        # Area-based coverage check (not a bbox span): a bbox span can be
        # satisfied by two slivers at the stem's edges with open air between
        # them, which would still weld to almost nothing. Require the actual
        # overlap area to cover at least 90% of the expected weld footprint
        # (stem_width x weld_depth).
        expected_area = tab.stem_width_mm * tab.weld_depth_mm
        if (v_lo < v0 - tol - 1e-6 or v_hi > v0 + tol + 1e-6
                or stem_clear.area < _GUARD_AREA_COVERAGE_FRACTION * expected_area - 1e-6):
            raise ValueError("mechanism blocks the drive tab path")

        # --- Step 4/5: the hard-stop shoulders, each exactly `d` away from the
        # frame band on its own side. ---
        inner_shoulder = bw(u0 - half_shoulder, u0 + half_shoulder,
                            v_inner - d - tab.shoulder_thickness_mm, v_inner - d)
        outer_shoulder = bw(u0 - half_shoulder, u0 + half_shoulder,
                            v_outer + d, v_outer + d + tab.shoulder_thickness_mm)

        head_start = v_outer + d + tab.shoulder_thickness_mm
        head_end = head_start + tab.head_length_mm
        head = bw(u0 - half_shoulder, u0 + half_shoulder, head_start, head_end)

        # --- Step 6: nut pocket + shaft channel, both subtracted as holes. ---
        half_pocket = (tab.nut_across_flats_mm + tab.nut_clearance_mm) / 2.0
        pocket_v0 = head_start + 3.0
        pocket_v1 = pocket_v0 + tab.nut_thickness_mm + tab.nut_clearance_mm
        pocket = bw(u0 - half_pocket, u0 + half_pocket, pocket_v0, pocket_v1)

        half_channel = (tab.shaft_diameter_mm + tab.shaft_clearance_mm) / 2.0
        channel = bw(u0 - half_channel, u0 + half_channel, pocket_v1, head_end)

        solids += [stem, inner_shoulder, outer_shoulder, head]
        holes += [pocket, channel]

        push_face_center = _point_world(axis, direction, u0, head_end)
        nut_pocket_center = _point_world(
            axis, direction, u0, (pocket_v0 + pocket_v1) / 2.0)
        shims = tuple(
            (t, _make_shim(tab.shoulder_width_mm, tab.stem_width_mm))
            for t in tab.shims_mm
        )
    elif drive == "screw":
        # --- Push pad: welds weld_depth_mm into the drive anchor's stage and
        # extends toward the frame's inner face, never crossing it. ---
        v_start = v0 - tab.weld_depth_mm
        max_len = v_inner - v_start  # zero-mm standoff: may reach, not cross
        if max_len < 1.0 - 1e-9:
            raise ValueError(
                "screw drive push pad cannot fit: even a 1 mm pad would reach "
                "the frame band")
        eff_len = min(screw.pad_length_mm, max_len)
        v_end = v_start + eff_len
        half_pad = screw.pad_width_mm / 2.0
        pad = bw(u0 - half_pad, u0 + half_pad, v_start, v_end)
        solids.append(pad)

        # --- Drill marker: a half-disc pilot on the frame band's outer face,
        # centred on the drive axis line. The frame band itself is left
        # untouched otherwise (no slot) so it stays continuous. ---
        marker_center_world = _point_world(axis, direction, u0, v_outer)
        marker_circle = Point(*marker_center_world).buffer(
            screw.marker_d_mm / 2.0, quad_segs=32)
        holes.append(marker_circle)

        screw_axis_center = marker_center_world
        screw_pad_face_center = _point_world(axis, direction, u0, v_end)
        gap_push_mm = None
        gap_pull_mm = None
        notes = ("no hard stops: screw drive",)
    else:
        raise ValueError(f"unknown drive {drive!r}: expected 'tab' or 'screw'")

    # --- Optional indicator/LVDT target boss on the OTHER anchor. ---
    indicator_axis = None
    indicator_target_face_center = None
    indicator_target_to_frame_gap_mm = None
    drill_marker_center = None

    if indicator is not None:
        ind_anchor, ind_axis = _opposite_anchor(comp, attach)
        ind_axis, ind_direction, iu0, iv0 = _travel_frame(comp, ind_anchor, ind_axis)
        ind_v_outer = _v_extent(frame.bounds, ind_axis, ind_direction)
        ind_v_inner = ind_v_outer - tab.frame_width_mm
        ind_bw = _make_box_world(ind_axis, ind_direction)

        ind_v_start = iv0 - tab.weld_depth_mm
        ind_max_len = ind_v_inner - indicator.standoff_mm - ind_v_start
        if ind_max_len < 1.0 - 1e-9:
            raise ValueError(
                "indicator target cannot fit: even a 1 mm target would "
                "violate the required standoff from the frame")
        ind_eff_len = min(indicator.length_mm, ind_max_len)
        ind_v_end = ind_v_start + ind_eff_len

        half_w = indicator.width_mm / 2.0
        boss = ind_bw(iu0 - half_w, iu0 + half_w, ind_v_start, ind_v_end)

        # Guard (M4): the boss must not touch mechanism material belonging to
        # a module OTHER than its own stage, and must not reach further than
        # weld_depth + slack along the axis either.
        _guard_stage_only_overlap(
            comp, boss, mech, axis=ind_axis, direction=ind_direction, anchor_v=iv0,
            anchor_xy=(ind_anchor.x_mm, ind_anchor.y_mm),
            tol=tab.weld_depth_mm + _GUARD_V_SLACK_MM,
            label="the indicator target boss",
        )

        solids.append(boss)

        marker_center_world = _point_world(ind_axis, ind_direction, iu0, ind_v_outer)
        marker_circle = Point(*marker_center_world).buffer(
            indicator.marker_d_mm / 2.0, quad_segs=32)
        holes.append(marker_circle)

        indicator_axis = ind_axis
        indicator_target_face_center = _point_world(ind_axis, ind_direction, iu0, ind_v_end)
        indicator_target_to_frame_gap_mm = ind_v_inner - ind_v_end
        drill_marker_center = marker_center_world

    # --- Step 7: assemble. ---
    solid = unary_union(solids)
    part = solid.difference(unary_union(holes)) if holes else solid

    # Mounting holes are RE-CHECKED here, LAST (M4) -- `refine_for_fdm`
    # already cut them once while building `base`, but that happens BEFORE
    # the drive-tab hardware (stem/shoulders/head/indicator boss) exists, so
    # a later solid whose footprint crosses a hole's location silently
    # re-fills it (subtracting from empty space is a no-op, then the union
    # re-adds material there). Only actually cut again if a hole location is
    # currently NOT void -- an unconditional redundant `.difference()` is a
    # geometric no-op but still perturbs GEOS's exact output vertices, which
    # would needlessly change `part.wkt` for every existing, already-correct
    # kit. This makes the fix a true no-op (byte-identical) in that case and
    # the actual cut when a solid really did re-fill a hole.
    if comp.mounting_holes:
        hole_discs = fabrication.mounting_hole_circles(comp)
        # `.area` (not `.is_empty`) -- a hole disc already cut from `base`
        # shares its exact boundary with `part` there, so the intersection
        # is a zero-area touching geometry (a ring or sliver), not a truly
        # empty one; `is_empty` would be False even with nothing to fix.
        refilled = unary_union(hole_discs).intersection(part)
        if refilled.area > 1e-9:
            part = part.difference(unary_union(hole_discs))

    if not part.is_valid or part.geom_type != "Polygon":
        # Attempt the standard shapely self-intersection repair BEFORE
        # judging validity/single-piece-ness — a self-touching union can
        # come back as an invalid or MultiPolygon geometry that buffer(0)
        # resolves into one clean Polygon.
        part = part.buffer(0)
    if part.geom_type != "Polygon" or not part.is_valid:
        # Should not happen once the guard above has passed; fail loudly
        # rather than silently return a disconnected/invalid part.
        raise ValueError(
            "mechanism blocks the drive tab path: the assembled coupon is "
            "not a single connected piece")

    mounting_holes = (
        tuple((mh.x_mm, mh.y_mm, mh.diameter_mm) for mh in comp.mounting_holes)
        if comp.mounting_holes else None
    )

    dropped_report = fabrication.frame_dropped_report(comp, part)

    return CouponGeometry(
        part=part,
        shims=shims,
        travel_axis=axis,
        direction=direction,
        gap_push_mm=gap_push_mm,
        gap_pull_mm=gap_pull_mm,
        push_face_center=push_face_center,
        nut_pocket_center=nut_pocket_center,
        frame_clearance_mm=clearance,
        notes=notes,
        indicator_axis=indicator_axis,
        indicator_target_face_center=indicator_target_face_center,
        indicator_target_to_frame_gap_mm=indicator_target_to_frame_gap_mm,
        drill_marker_center=drill_marker_center,
        screw_axis_center=screw_axis_center,
        screw_pad_face_center=screw_pad_face_center,
        base="frame",
        plate_offset_mm=None,
        plate_bounds=None,
        moat_mm=None,
        mounting_holes=mounting_holes,
        dropped_mechanism_area_mm2=dropped_report["dropped_mechanism_area_mm2"],
        dropped_mechanism_ids=tuple(dropped_report["dropped_mechanism_ids"]),
    )


def _coupon_part_plate(comp: "Composition", *, rated_deflection_mm: float,
                tab: TabSpec = TabSpec(), attach: str = "output",
                indicator: IndicatorSpec | None = None, drive: str = "tab",
                screw: ScrewDriveSpec = ScrewDriveSpec(),
                plate_margin_mm: float = 18.0) -> CouponGeometry:
    """Build the coupon on a `fabrication.refine_slot_plate` base.

    See the module docstring for the overall design. In short: the
    composition is tightened to its own footprint + ``plate_margin_mm``,
    slot-plated (a solid stock plate with a motion-sized moat carved around
    every moving body), and the same drive-tab / hard-stop-shoulder / head /
    indicator-boss hardware as `_coupon_part_frame` is then cut into and
    welded onto that plate — except the "frame band" doesn't exist here, so
    each feature instead carves its own pocket/channel straight out of the
    solid plate stock, sized so the shoulders/boss land inside with the
    intended measurement gaps to the pocket's far wall.
    """
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder import fabrication
    from flexure_designer_gen3.builder.export import composition_outline

    d = float(rated_deflection_mm)
    comp_t, offset = tighten_envelope(comp, plate_margin_mm)

    base_geom, info = fabrication.refine_slot_plate(
        comp_t, process="fdm",
        frame_width_mm=_PLATE_FRAME_WIDTH_MM,
        frame_clearance_mm=_PLATE_FRAME_CLEARANCE_MM)
    if base_geom.geom_type == "MultiPolygon":
        # refine_slot_plate already keeps the largest component internally;
        # this is a defensive belt-and-suspenders check in case that ever
        # changes, mirroring _coupon_part_frame's own MultiPolygon guard.
        base_geom = max(base_geom.geoms, key=lambda g: g.area)
    moat = info["slot_width_mm"]
    plate_bounds = base_geom.bounds

    mh_specs = fabrication.default_mounting_holes(
        comp_t, frame_width_mm=_PLATE_FRAME_WIDTH_MM,
        frame_clearance_mm=_PLATE_FRAME_CLEARANCE_MM)
    mounting_holes = tuple((mh.x_mm, mh.y_mm, mh.diameter_mm) for mh in mh_specs)

    anchor, axis = _drive_anchor(comp_t, attach)
    axis, direction, u0, v0 = _travel_frame(comp_t, anchor, axis)
    env_bounds = (0.0, 0.0, comp_t.envelope.width_mm, comp_t.envelope.height_mm)
    v_edge = _v_extent(env_bounds, axis, direction)

    bw = _make_box_world(axis, direction)
    mech = composition_outline(comp_t)

    half_stem = tab.stem_width_mm / 2.0
    half_shoulder = tab.shoulder_width_mm / 2.0

    solids = [base_geom]
    holes: list = []
    shims: tuple = ()
    gap_push_mm: float | None = d
    gap_pull_mm: float | None = d
    push_face_center = None
    nut_pocket_center = None
    screw_axis_center = None
    screw_pad_face_center = None
    drill_marker_center = None
    notes = (
        "The push/pull gaps are exact by construction; measure the printed "
        "part's gaps with a feeler gauge before trusting the rated "
        "deflection stop — FDM tolerances shift both faces.",
    )

    if drive == "tab":
        # --- Pull-stop pocket: carved from the plate just past the moat on
        # the drive anchor's own side. The inner shoulder (below) sits inside
        # it, leaving a `d` gap to the pocket's far wall (the PULL gap). ---
        pocket_half = half_shoulder + tab.lateral_clearance_mm
        v_p1 = v0 + moat + tab.lateral_clearance_mm + tab.shoulder_thickness_mm + d
        pull_pocket = bw(u0 - pocket_half, u0 + pocket_half,
                          v0 + moat - _PLATE_POCKET_EPS_MM, v_p1)

        if v_edge - v_p1 < _PLATE_BAND_MIN_MM:
            raise ValueError(
                "plate margin too small for the pull-stop pocket; increase plate_margin_mm")

        # --- Stem channel: carved the full travel path so the (narrower)
        # stem can pass through the plate without touching stock. ---
        channel_half = half_stem + tab.lateral_clearance_mm
        stem_channel = bw(u0 - channel_half, u0 + channel_half,
                           v0, v_edge + _PLATE_POCKET_EPS_MM)

        # --- Guard (M4): the two cuts above must only eat into the drive
        # stage's OWN footprint — not some unrelated moving member or mount
        # pad that happens to sit inside the same axial band. ---
        cuts = unary_union([pull_pocket, stem_channel])
        _guard_stage_only_overlap(
            comp_t, cuts, mech, axis=axis, direction=direction, anchor_v=v0,
            anchor_xy=(anchor.x_mm, anchor.y_mm),
            tol=tab.weld_depth_mm + moat + 0.5,
            label="the pull-stop pocket or stem channel",
        )

        base_geom = base_geom.difference(cuts)
        solids[0] = base_geom

        # --- Stem / shoulders / head, same layout as frame mode with
        # `v_edge` standing in for `v_outer`. ---
        head_start = v_edge + d + tab.shoulder_thickness_mm
        head_end = head_start + tab.head_length_mm
        stem = bw(u0 - half_stem, u0 + half_stem, v0 - tab.weld_depth_mm, head_end)
        inner_shoulder = bw(u0 - half_shoulder, u0 + half_shoulder,
                            v0 + moat + tab.lateral_clearance_mm,
                            v0 + moat + tab.lateral_clearance_mm + tab.shoulder_thickness_mm)
        outer_shoulder = bw(u0 - half_shoulder, u0 + half_shoulder,
                            v_edge + d, v_edge + d + tab.shoulder_thickness_mm)
        head = bw(u0 - half_shoulder, u0 + half_shoulder, head_start, head_end)

        # --- Nut pocket + shaft channel, both holes, exactly as in frame mode. ---
        half_pocket = (tab.nut_across_flats_mm + tab.nut_clearance_mm) / 2.0
        pocket_v0 = head_start + 3.0
        pocket_v1 = pocket_v0 + tab.nut_thickness_mm + tab.nut_clearance_mm
        pocket = bw(u0 - half_pocket, u0 + half_pocket, pocket_v0, pocket_v1)

        half_channel = (tab.shaft_diameter_mm + tab.shaft_clearance_mm) / 2.0
        channel = bw(u0 - half_channel, u0 + half_channel, pocket_v1, head_end)

        solids += [stem, inner_shoulder, outer_shoulder, head]
        holes += [pocket, channel]

        push_face_center = _point_world(axis, direction, u0, head_end)
        nut_pocket_center = _point_world(
            axis, direction, u0, (pocket_v0 + pocket_v1) / 2.0)
        shims = tuple(
            (t, _make_shim(tab.shoulder_width_mm, tab.stem_width_mm))
            for t in tab.shims_mm
        )
    elif drive == "screw":
        # --- No channel, no stem/shoulders/head, no shims: the drive
        # stage's own face IS the pad; only a drill marker is cut. ---
        marker_center_world = _point_world(axis, direction, u0, v_edge)
        marker_circle = Point(*marker_center_world).buffer(
            screw.marker_d_mm / 2.0, quad_segs=32)
        holes.append(marker_circle)

        screw_axis_center = marker_center_world
        screw_pad_face_center = _point_world(axis, direction, u0, v0)
        drill_marker_center = marker_center_world
        gap_push_mm = None
        gap_pull_mm = None
        notes = (
            "no hard stops: screw drive",
            "the Ø3.4 bore and M3 nut trap are 3D features added at export",
        )
    else:
        raise ValueError(f"unknown drive {drive!r}: expected 'tab' or 'screw'")

    # --- Optional indicator/LVDT target boss on the OTHER anchor. ---
    indicator_axis = None
    indicator_target_face_center = None
    indicator_target_to_frame_gap_mm = None

    if indicator is not None:
        ind_anchor, ind_axis = _opposite_anchor(comp_t, attach)
        ind_axis, ind_direction, iu0, iv0 = _travel_frame(comp_t, ind_anchor, ind_axis)
        ind_env_bounds = (0.0, 0.0, comp_t.envelope.width_mm, comp_t.envelope.height_mm)
        ind_v_edge = _v_extent(ind_env_bounds, ind_axis, ind_direction)
        ind_bw = _make_box_world(ind_axis, ind_direction)

        half_w = indicator.width_mm / 2.0
        pocket_half_w = half_w + moat
        boss_v1 = iv0 + moat + indicator.length_mm
        pocket_v1i = boss_v1 + indicator.standoff_mm
        ind_pocket = ind_bw(iu0 - pocket_half_w, iu0 + pocket_half_w,
                             iv0 + moat - _PLATE_POCKET_EPS_MM, pocket_v1i)
        boss = ind_bw(iu0 - half_w, iu0 + half_w, iv0 - tab.weld_depth_mm, boss_v1)

        # --- Guard (M4): the indicator pocket had NO guard at all before —
        # an unrelated moving member or mount pad inside its footprint got
        # silently cut away. Same rule as the drive cuts above. ---
        _guard_stage_only_overlap(
            comp_t, ind_pocket, mech, axis=ind_axis, direction=ind_direction,
            anchor_v=iv0, anchor_xy=(ind_anchor.x_mm, ind_anchor.y_mm),
            tol=tab.weld_depth_mm + moat + 0.5,
            label="the indicator pocket",
        )

        base_geom = base_geom.difference(ind_pocket)
        solids[0] = base_geom
        solids.append(boss)

        marker_center_world = _point_world(ind_axis, ind_direction, iu0, ind_v_edge)
        marker_circle = Point(*marker_center_world).buffer(
            indicator.marker_d_mm / 2.0, quad_segs=32)
        holes.append(marker_circle)

        indicator_axis = ind_axis
        indicator_target_face_center = _point_world(ind_axis, ind_direction, iu0, boss_v1)
        indicator_target_to_frame_gap_mm = indicator.standoff_mm
        drill_marker_center = marker_center_world

    # --- Assemble. ---
    solid = unary_union(solids)
    part = solid.difference(unary_union(holes)) if holes else solid

    # Mounting holes are RE-CHECKED here, LAST (M4) -- `refine_slot_plate`
    # already cut its own default corner holes once while building
    # `base_geom` (`mounting_holes=True` by default), but that happens
    # BEFORE the drive-tab hardware (stem/shoulders/head/indicator boss)
    # exists, so a later solid whose footprint crosses a hole's location
    # silently re-fills it. Only actually cut again if a hole location is
    # currently NOT void -- see the matching comment in `_coupon_part_frame`
    # for why this must be conditional, not an unconditional redundant cut.
    if mh_specs:
        hole_discs = [
            Point(mh.x_mm, mh.y_mm).buffer(mh.diameter_mm / 2.0, quad_segs=32)
            for mh in mh_specs
        ]
        # `.area` (not `.is_empty`) -- see the matching comment in
        # `_coupon_part_frame`.
        refilled = unary_union(hole_discs).intersection(part)
        if refilled.area > 1e-9:
            part = part.difference(unary_union(hole_discs))

    if not part.is_valid or part.geom_type != "Polygon":
        part = part.buffer(0)
    if part.geom_type != "Polygon" or not part.is_valid:
        raise ValueError(
            "mechanism blocks the drive tab path: the assembled coupon is "
            "not a single connected piece")

    return CouponGeometry(
        part=part,
        shims=shims,
        travel_axis=axis,
        direction=direction,
        gap_push_mm=gap_push_mm,
        gap_pull_mm=gap_pull_mm,
        push_face_center=push_face_center,
        nut_pocket_center=nut_pocket_center,
        frame_clearance_mm=tab.frame_clearance_mm(d),
        notes=notes,
        indicator_axis=indicator_axis,
        indicator_target_face_center=indicator_target_face_center,
        indicator_target_to_frame_gap_mm=indicator_target_to_frame_gap_mm,
        drill_marker_center=drill_marker_center,
        screw_axis_center=screw_axis_center,
        screw_pad_face_center=screw_pad_face_center,
        base="plate",
        plate_offset_mm=offset,
        plate_bounds=plate_bounds,
        moat_mm=moat,
        mounting_holes=mounting_holes,
        dropped_mechanism_area_mm2=info["dropped_mechanism_area_mm2"],
        dropped_mechanism_ids=tuple(info["dropped_mechanism_ids"]),
    )
