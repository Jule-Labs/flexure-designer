import dataclasses
import json
from importlib import resources

import pytest
import shapely
from shapely.geometry import Point
from flexure_designer_gen3.builder.coupon_geometry import (
    coupon_part, TabSpec, CouponGeometry, IndicatorSpec, tighten_envelope,
)
from flexure_designer_gen3.builder.composition import ModuleInstance, composition_from_dict
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.serpentine import build_serpentine
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.export import (
    geometry_to_dxf_bytes, geometry_to_svg_bytes, composition_outline,
)

D = 2.0


def _reducer():
    d = json.loads(
        resources.files("flexure_designer_gen3.builder")
        .joinpath("recipes_data/compound_reducer_v1.json").read_text())
    return with_material(composition_from_dict(d), "pla")


def _serp_sized():
    return with_material(build_serpentine({"n_folds": 3, "blade_len_mm": 24.0, "blade_t_mm": 1.5,
                         "pitch_mm": 10.0, "strand_sep_mm": 18.0, "out_of_plane_mm": 5.0}), "pla")


def _probe(part, x, y):
    return part.contains(Point(x, y))


def test_serpentine_coupon_is_one_piece_with_stops_at_the_rated_deflection():
    g = coupon_part(_serp_sized(), rated_deflection_mm=D)
    assert g.part.is_valid and g.part.geom_type == "Polygon"
    assert g.travel_axis == "y" and g.direction == +1
    assert g.gap_push_mm == pytest.approx(D) and g.gap_pull_mm == pytest.approx(D)
    # push gap: just outside the frame's outer face, on the tab's shoulder line, is EMPTY for D mm
    x, y = g.push_face_center
    # nut pocket is a hole: its centre is not material, the head around it is
    px, py = g.nut_pocket_center
    assert not _probe(g.part, px, py)
    assert _probe(g.part, px + 7.0, py)        # head material beside the pocket (shoulder_width/2 - nut_af/2 > 3)
    assert len(g.shims) == 3 and [t for t, _ in g.shims] == [0.5, 1.0, 1.5]
    for _, shim in g.shims:
        assert shim.is_valid and shim.geom_type == "Polygon"


def test_frame_slot_gaps_measure_exactly_the_rated_deflection():
    g = coupon_part(_serp_sized(), rated_deflection_mm=D)
    minx, miny, maxx, maxy = g.part.bounds
    x0 = g.push_face_center[0]
    # walk up the tab centre-offset line (beside the stem, under the shoulders) and find the empty runs
    xs = x0 + TabSpec().stem_width_mm / 2 + TabSpec().lateral_clearance_mm + 1.0
    ys = [miny + i * 0.01 for i in range(int((maxy - miny) / 0.01))]
    inside = [_probe(g.part, xs, y) for y in ys]
    runs, start = [], None
    for y, on in zip(ys, inside):
        if not on and start is None: start = y
        if on and start is not None: runs.append((start, y)); start = None
    gaps = sorted(round(b - a, 2) for a, b in runs if 0.5 < (b - a) < 10.0)
    assert any(abs(g - D) <= 0.02 for g in gaps), gaps   # push and pull gaps both equal the rated deflection (0.01 mm sampling)


def test_parallel_guide_coupon_exits_along_x_and_exports():
    comp = with_material(get_example("parallel_guide"), "pla")
    g = coupon_part(comp, rated_deflection_mm=D)
    assert g.travel_axis == "x" and g.part.geom_type == "Polygon"
    assert len(geometry_to_dxf_bytes(g.part)) > 500 and geometry_to_svg_bytes(g.part).startswith(b"<")


def test_blocked_tab_path_raises():
    comp = _serp_sized()
    with pytest.raises(ValueError, match="blocks"):
        # a tab 80 mm wide would run into the strands
        coupon_part(comp, rated_deflection_mm=D, tab=TabSpec(stem_width_mm=80.0, shoulder_width_mm=90.0))


def test_member_in_tab_path_raises():
    comp = _serp_sized()
    anchor = [a for a in comp.anchors if a.role == "output"][0]
    obstacle = ModuleInstance(
        instance_id="obstacle", module_id="rigid_island",
        x_mm=anchor.x_mm, y_mm=anchor.y_mm + 6.0,
        parameters={"width_mm": 12.0, "height_mm": 6.0},
    )
    blocked_comp = dataclasses.replace(comp, modules=comp.modules + (obstacle,))
    with pytest.raises(ValueError, match="blocks"):
        coupon_part(blocked_comp, rated_deflection_mm=D)


def test_push_and_pull_gaps_are_empty_on_their_own_sides():
    # F11: the existing gap test only accepts ANY ONE sampled 2mm void along
    # the scan line and never distinguishes which gap (push vs pull) it hit.
    # This test derives the push-gap and pull-gap midpoints ANALYTICALLY from
    # public CouponGeometry fields (push_face_center, gap_push_mm/gap_pull_mm,
    # frame_clearance_mm) + TabSpec()'s own fields, and probes each
    # independently -- plus confirms a point 0.5 mm further, into the
    # neighboring shoulder, IS material (so a missing/misplaced shoulder
    # would fail this, not just "some 2mm gap exists somewhere").
    #
    # Local-frame arithmetic (see coupon_geometry.py's construction, which
    # this test deliberately re-derives from PUBLIC fields only, not the
    # private helpers, so it exercises the same contract callers see):
    #   push_face_center is the world point at local v = head_end, where
    #     head_end = v_outer + d + shoulder_thickness_mm + head_length_mm
    #   => v_outer = head_end - head_length_mm - (d + shoulder_thickness_mm)
    #              = head_end - head_length_mm - (frame_clearance_mm - 3.0)
    #     [TabSpec.frame_clearance_mm(d) = d + shoulder_thickness_mm + 3.0]
    #   v_inner = v_outer - frame_width_mm
    #   PUSH gap:  v in (v_outer, v_outer + d), midpoint v_outer + d/2
    #   PULL gap:  v in (v_inner - d, v_inner), midpoint v_inner - d/2
    # Converting a local-v offset to world uses `a = direction * v`, so a
    # local step of +delta from head_end becomes a world-axis step of
    # +direction*delta from push_face_center's axis coordinate.
    tab = TabSpec()
    g = coupon_part(_serp_sized(), rated_deflection_mm=D)
    axis, direction, d = g.travel_axis, g.direction, g.gap_push_mm
    assert d == pytest.approx(g.gap_pull_mm)

    axis_i, lateral_i = (1, 0) if axis == "y" else (0, 1)
    head_end_axis = g.push_face_center[axis_i]
    u0 = g.push_face_center[lateral_i]

    outer_face_axis = head_end_axis - direction * (tab.head_length_mm + (g.frame_clearance_mm - 3.0))
    inner_face_axis = outer_face_axis - direction * tab.frame_width_mm

    # Lateral probe offset: outside the stem's slot cut (half_stem +
    # lateral_clearance) by 1mm margin, same construction as the existing
    # frame-slot-gap scan -- inside the (wider) shoulder footprint, so the
    # probe sits over solid frame/shoulder material everywhere except the
    # two intentional gaps.
    u_probe = u0 + tab.stem_width_mm / 2 + tab.lateral_clearance_mm + 1.0

    def _pt(a):
        return (u_probe, a) if axis == "y" else (a, u_probe)

    push_gap_mid = outer_face_axis + direction * (d / 2)
    pull_gap_mid = inner_face_axis - direction * (d / 2)
    push_beyond_into_shoulder = outer_face_axis + direction * (d + 0.5)
    pull_beyond_into_shoulder = inner_face_axis - direction * (d + 0.5)

    assert not _probe(g.part, *_pt(push_gap_mid)), "push gap must be empty (outside the part)"
    assert not _probe(g.part, *_pt(pull_gap_mid)), "pull gap must be empty (outside the part)"
    assert _probe(g.part, *_pt(push_beyond_into_shoulder)), "0.5mm past the push gap must be the outer shoulder (inside the part)"
    assert _probe(g.part, *_pt(pull_beyond_into_shoulder)), "0.5mm past the pull gap must be the inner shoulder (inside the part)"


def test_negative_direction_tab():
    # F11: the existing coupon tests only exercise direction == +1 (output
    # anchor on the far/positive side of the envelope centre). Move the
    # parallel_guide's output anchor to the stage's LEFT edge (still on the
    # x motion axis) so `_travel_frame` picks direction == -1, and confirm
    # the coupon still builds as one valid piece with the head correctly
    # placed on the -x side, beyond the frame.
    comp = with_material(get_example("parallel_guide"), "pla")
    out_anchor = [a for a in comp.anchors if a.role == "output"][0]
    moved_anchors = tuple(
        dataclasses.replace(a, x_mm=10.0) if a.role == "output" else a
        for a in comp.anchors
    )
    comp = dataclasses.replace(comp, anchors=moved_anchors)

    g = coupon_part(comp, rated_deflection_mm=D)
    assert g.direction == -1
    assert g.part.is_valid and g.part.geom_type == "Polygon"
    # The head (drive tab tip) must lie beyond the frame on the -x side: well
    # past the leftmost module in the mechanism, not just "somewhere on the
    # left half" -- a 10mm margin rules out the head landing inside the
    # frame band or clearance zone by construction error.
    assert g.push_face_center[0] < min(m.x_mm for m in comp.modules) - 10


def test_reducer_tab_attaches_at_the_input_and_exits_downward():
    reducer = _reducer()
    g = coupon_part(reducer, rated_deflection_mm=1.2, attach="input")
    assert g.travel_axis == "y" and g.direction == -1
    assert g.part.is_valid and g.part.geom_type == "Polygon"
    assert g.push_face_center[1] < 49.5 - 10


def test_reducer_indicator_target_on_the_output_side():
    reducer = _reducer()
    g = coupon_part(reducer, rated_deflection_mm=1.2, attach="input",
                    indicator=IndicatorSpec())
    assert g.indicator_axis == "y"
    assert g.indicator_target_face_center[1] > 126.1
    assert g.indicator_target_to_frame_gap_mm >= 6.0

    mx, my = g.drill_marker_center
    assert my == pytest.approx(g.part.bounds[3], abs=0.01)
    # A point 0.5mm inside the outer face at the marker centre is drilled
    # away (not material); a point 3mm sideways at the same depth is intact
    # frame material.
    assert not _probe(g.part, mx, my - 0.5)
    assert _probe(g.part, mx + 3.0, my - 0.5)


def test_reducer_screw_drive_variant_keeps_the_frame_continuous():
    reducer = _reducer()
    g = coupon_part(reducer, rated_deflection_mm=1.2, attach="input", drive="screw",
                    indicator=IndicatorSpec())
    assert g.part.is_valid and g.part.geom_type == "Polygon"
    assert g.shims == ()
    assert g.gap_push_mm is None and g.gap_pull_mm is None

    frame_width = TabSpec().frame_width_mm
    x0, y_outer = g.screw_axis_center
    y_mid = y_outer - g.direction * (frame_width / 2.0)
    assert _probe(g.part, x0 + 6.0, y_mid)
    assert _probe(g.part, x0 - 6.0, y_mid)

    in_anchor = [a for a in reducer.anchors if a.role == "input"][0]
    y_inner = y_outer - g.direction * frame_width
    assert y_inner < g.screw_pad_face_center[1] < in_anchor.y_mm


def test_existing_kits_unchanged_by_new_defaults():
    comp = _serp_sized()
    g1 = coupon_part(comp, rated_deflection_mm=D)
    g2 = coupon_part(comp, rated_deflection_mm=D, attach="output", drive="tab",
                     indicator=None)
    assert g1.part.wkt == g2.part.wkt
    assert [s.wkt for _, s in g1.shims] == [s.wkt for _, s in g2.shims]


# ---------------------------------------------------------------------------
# R4: tighten_envelope + base="plate" (slot-plate coupons for many-mount
# mechanisms like the compound-lever reducer, where a ring frame would need
# unusable long carved slabs to reach the interior mounts).
# ---------------------------------------------------------------------------

def test_tighten_envelope_moves_bbox_to_margin_and_returns_offset():
    comp = _reducer()
    outline = composition_outline(comp)
    minx, miny, maxx, maxy = outline.bounds
    margin = 18.0

    comp_t, offset = tighten_envelope(comp, margin)

    assert offset == pytest.approx((margin - minx, margin - miny))

    outline_t = composition_outline(comp_t)
    tminx, tminy, tmaxx, tmaxy = outline_t.bounds
    assert (tminx, tminy) == pytest.approx((margin, margin))
    assert (tmaxx - tminx, tmaxy - tminy) == pytest.approx((maxx - minx, maxy - miny))

    assert comp_t.envelope.width_mm == pytest.approx((maxx - minx) + 2 * margin)
    assert comp_t.envelope.height_mm == pytest.approx((maxy - miny) + 2 * margin)

    # every module and anchor moved by exactly (dx, dy); comp itself untouched.
    dx, dy = offset
    for m0, m1 in zip(comp.modules, comp_t.modules):
        assert (m1.x_mm, m1.y_mm) == pytest.approx((m0.x_mm + dx, m0.y_mm + dy))
    for a0, a1 in zip(comp.anchors, comp_t.anchors):
        assert (a1.x_mm, a1.y_mm) == pytest.approx((a0.x_mm + dx, a0.y_mm + dy))
    assert composition_outline(comp).bounds == (minx, miny, maxx, maxy)


def test_reducer_plate_gauge_variant():
    reducer = _reducer()
    in_anchor = [a for a in reducer.anchors if a.role == "input"][0]
    out_anchor = [a for a in reducer.anchors if a.role == "output"][0]

    g = coupon_part(reducer, rated_deflection_mm=1.0, attach="input",
                    indicator=IndicatorSpec(), base="plate")

    assert g.part.is_valid and g.part.geom_type == "Polygon"
    assert g.base == "plate"
    assert g.direction == -1  # input sits at the bottom of the reducer

    # plate footprint stays compact (this is the whole point of base="plate":
    # no long carved ring-frame slabs to reach interior mounts).
    pminx, pminy, pmaxx, pmaxy = g.plate_bounds
    assert (pmaxx - pminx) <= 130.0 and (pmaxy - pminy) <= 130.0

    # 4 corner mounting holes: hole centre is drilled away (not material), a
    # point 4mm inward (toward the plate centre) is intact plate material.
    assert len(g.mounting_holes) == 4
    cx, cy = (pminx + pmaxx) / 2.0, (pminy + pmaxy) / 2.0
    for hx, hy, hd in g.mounting_holes:
        assert hd > 0
        assert not g.part.contains(Point(hx, hy))
        vx, vy = cx - hx, cy - hy
        n = (vx ** 2 + vy ** 2) ** 0.5
        inward = Point(hx + vx / n * 4.0, hy + vy / n * 4.0)
        assert g.part.contains(inward)

    tab = TabSpec()
    axis, direction, d = g.travel_axis, g.direction, g.gap_push_mm
    assert d == pytest.approx(g.gap_pull_mm)
    axis_i, lateral_i = (1, 0) if axis == "y" else (0, 1)

    # v_edge, derived from push_face_center the same way F11 derives v_outer.
    head_end_world = g.push_face_center[axis_i]
    u0 = g.push_face_center[lateral_i]
    head_end_local = direction * head_end_world
    v_edge = head_end_local - (tab.head_length_mm + tab.shoulder_thickness_mm + d)

    # v0, derived from the ORIGINAL (untightened) anchor position + the
    # public plate_offset_mm translation -- no private helpers needed.
    dx, dy = g.plate_offset_mm
    tx, ty = in_anchor.x_mm + dx, in_anchor.y_mm + dy
    assert (u0,) == pytest.approx((tx if axis == "y" else ty,))
    coord = ty if axis == "y" else tx
    v0 = direction * coord

    moat = g.moat_mm

    def _pt(u, v):
        w = direction * v
        return (u, w) if axis == "y" else (w, u)

    u_probe = u0 + tab.stem_width_mm / 2 + tab.lateral_clearance_mm + 1.0
    push_gap_mid = v_edge + d / 2
    pull_gap_mid = v0 + moat + tab.lateral_clearance_mm + tab.shoulder_thickness_mm + d / 2
    push_beyond = v_edge + d + 0.5
    pull_beyond = (v0 + moat + tab.lateral_clearance_mm + tab.shoulder_thickness_mm) - 0.5

    assert not g.part.contains(Point(*_pt(u_probe, push_gap_mid))), "push gap must be empty"
    assert not g.part.contains(Point(*_pt(u_probe, pull_gap_mid))), "pull gap must be empty"
    assert g.part.contains(Point(*_pt(u_probe, push_beyond))), "0.5mm past push gap is the outer shoulder"
    assert g.part.contains(Point(*_pt(u_probe, pull_beyond))), "0.5mm past pull gap is the inner shoulder"

    # Indicator target on the output anchor (the one NOT used for the drive).
    assert g.indicator_axis == "y"
    ind_axis = g.indicator_axis
    ind_axis_i, ind_lateral_i = (1, 0) if ind_axis == "y" else (0, 1)
    boss_far_world = g.indicator_target_face_center[ind_axis_i]
    u1 = g.indicator_target_face_center[ind_lateral_i]
    otx, oty = out_anchor.x_mm + dx, out_anchor.y_mm + dy
    ind_coord = oty if ind_axis == "y" else otx
    assert (u1,) == pytest.approx((otx if ind_axis == "y" else oty,))
    ind_direction = 1 if boss_far_world >= ind_coord else -1
    boss_v1_local = ind_direction * boss_far_world
    standoff = g.indicator_target_to_frame_gap_mm
    assert standoff == pytest.approx(IndicatorSpec().standoff_mm)

    def _ind_pt(u, v):
        w = ind_direction * v
        return (u, w) if ind_axis == "y" else (w, u)

    standoff_mid = boss_v1_local + standoff / 2
    boss_face_in = boss_v1_local - 0.5
    assert not g.part.contains(Point(*_ind_pt(u1, standoff_mid))), "indicator standoff must be empty"
    assert g.part.contains(Point(*_ind_pt(u1, boss_face_in))), "just inside the boss face must be solid"


def test_reducer_plate_screw_variant():
    reducer = _reducer()
    g = coupon_part(reducer, rated_deflection_mm=1.0, attach="input", drive="screw", base="plate")

    assert g.part.is_valid and g.part.geom_type == "Polygon"
    assert g.shims == ()
    assert g.gap_push_mm is None and g.gap_pull_mm is None
    assert len(g.mounting_holes) == 4
    assert g.drill_marker_center is not None

    axis, direction = g.travel_axis, g.direction
    u0, v0 = g.screw_pad_face_center[0 if axis == "y" else 1], direction * g.screw_pad_face_center[1 if axis == "y" else 0]
    v_edge = direction * (g.drill_marker_center[1] if axis == "y" else g.drill_marker_center[0])
    v_mid = (v0 + g.moat_mm + v_edge) / 2.0
    w = direction * v_mid
    probe = (u0, w) if axis == "y" else (w, u0)
    assert g.part.contains(Point(*probe)), "no channel: the plate stays solid on the drive axis"

    # drill marker sits on the plate edge
    pminx, pminy, pmaxx, pmaxy = g.plate_bounds
    mx, my = g.drill_marker_center
    assert pminx - 1e-6 <= mx <= pmaxx + 1e-6
    assert pminy - 1e-6 <= my <= pmaxy + 1e-6


def test_plate_band_too_small_raises():
    reducer = _reducer()
    with pytest.raises(ValueError, match="margin"):
        coupon_part(reducer, rated_deflection_mm=1.0, attach="input",
                   base="plate", plate_margin_mm=8.0)


def test_frame_mode_unchanged():
    comp = _serp_sized()
    g_default = coupon_part(comp, rated_deflection_mm=1.5)
    g_explicit = coupon_part(comp, rated_deflection_mm=1.5, base="frame")
    assert g_default.part.wkt == g_explicit.part.wkt
    assert g_default.base == "frame" and g_explicit.base == "frame"


# ---------------------------------------------------------------------------
# M4 (reviewer, 2026-09-08): plate-mode cuts had only an axial-bounds guard
# for the drive cuts and NONE for the indicator pocket; mounting holes were
# cut BEFORE the drive-tab hardware (stem/shoulders/head/boss) was unioned
# in, so a later solid could silently re-fill a hole its footprint crossed.
# ---------------------------------------------------------------------------

def test_plate_stop_gaps_equal_exactly_the_rated_deflection():
    """L2: the existing plate-stop test only checks push==pull and a loose
    [d/2 void, d+0.5 solid] bound -- never that either gap equals the
    REQUESTED `d` to within a tight tolerance. Probe each gap's far wall at
    d - 0.05 mm (still inside the gap -> void) and d + 0.05 mm (just past
    the far wall -> solid)."""
    reducer = _reducer()
    d = 1.0
    g = coupon_part(reducer, rated_deflection_mm=d, attach="input",
                    indicator=IndicatorSpec(), base="plate")
    tab = TabSpec()
    axis, direction = g.travel_axis, g.direction
    axis_i, lateral_i = (1, 0) if axis == "y" else (0, 1)

    # v_edge, derived from push_face_center the same way F11/R4 already do.
    head_end_world = g.push_face_center[axis_i]
    u0 = g.push_face_center[lateral_i]
    head_end_local = direction * head_end_world
    v_edge = head_end_local - (tab.head_length_mm + tab.shoulder_thickness_mm + d)

    in_anchor = [a for a in reducer.anchors if a.role == "input"][0]
    dx, dy = g.plate_offset_mm
    tx, ty = in_anchor.x_mm + dx, in_anchor.y_mm + dy
    coord = ty if axis == "y" else tx
    v0 = direction * coord
    moat = g.moat_mm

    def _pt(u, v):
        w = direction * v
        return (u, w) if axis == "y" else (w, u)

    u_probe = u0 + tab.stem_width_mm / 2 + tab.lateral_clearance_mm + 1.0
    inner_shoulder_far = v0 + moat + tab.lateral_clearance_mm + tab.shoulder_thickness_mm

    push_void = v_edge + d - 0.05
    push_solid = v_edge + d + 0.05
    pull_void = inner_shoulder_far + d - 0.05
    pull_solid = inner_shoulder_far + d + 0.05

    assert not g.part.contains(Point(*_pt(u_probe, push_void))), "push gap must still be open at d - 0.05 mm"
    assert g.part.contains(Point(*_pt(u_probe, push_solid))), "push gap must be closed by d + 0.05 mm (not wider than requested)"
    assert not g.part.contains(Point(*_pt(u_probe, pull_void))), "pull gap must still be open at d - 0.05 mm"
    assert g.part.contains(Point(*_pt(u_probe, pull_solid))), "pull gap must be closed by d + 0.05 mm (not wider than requested)"


def test_plate_indicator_pocket_guard_raises_on_unrelated_module():
    """M4: the indicator pocket cut had NO guard at all -- an unrelated
    rigid_island sitting inside its footprint got silently cut away instead
    of raising. Obstacle placement controller-verified (against the pre-fix
    code) to sit inside the indicator pocket's footprint for `_reducer()` +
    attach="input" + indicator=IndicatorSpec() + base="plate" +
    rated_deflection_mm=1.0, while NOT overlapping the output anchor's own
    stage (rigid_island_1)."""
    reducer = _reducer()
    obstacle = ModuleInstance(
        instance_id="stray_island", module_id="rigid_island",
        x_mm=85.04879272460937, y_mm=131.23767280578613, rotation_deg=0.0,
        parameters={"width_mm": 4.0, "height_mm": 4.0},
    )
    comp = dataclasses.replace(reducer, modules=reducer.modules + (obstacle,))
    with pytest.raises(ValueError, match="stray_island"):
        coupon_part(comp, rated_deflection_mm=1.0, attach="input",
                   indicator=IndicatorSpec(), base="plate")


def test_frame_mode_mounting_hole_under_the_head_stays_cut():
    """M4: in frame mode, mounting holes used to be cut INSIDE
    `refine_for_fdm`, before the drive-tab hardware (stem/shoulders/head) was
    unioned on top -- a hole placed where the head lands was a no-op cut
    against empty space (the head solid doesn't exist yet at that point),
    then the head paved right over it, silently un-cutting the hole.
    Controller-verified against the pre-fix code: a hole placed at
    (nut_pocket_center + (7, 0)) -- head material beside the pocket, the same
    point the 'head material beside the pocket' probe in
    `test_serpentine_coupon_is_one_piece_with_stops_at_the_rated_deflection`
    already uses -- stayed SOLID after the union (the bug)."""
    from flexure_designer_gen3.builder.composition import MountingHole

    comp = _serp_sized()
    g0 = coupon_part(comp, rated_deflection_mm=D)
    px, py = g0.nut_pocket_center
    hx, hy = px + 7.0, py
    assert _probe(g0.part, hx, hy), "sanity: head material with no hole declared there yet"

    hole = MountingHole(id="mh_test", x_mm=hx, y_mm=hy, diameter_mm=3.2)
    comp2 = dataclasses.replace(comp, mounting_holes=(hole,))
    g = coupon_part(comp2, rated_deflection_mm=D)
    assert not _probe(g.part, hx, hy), (
        "hole under the head must stay cut after every hardware solid is unioned in"
    )


def test_dropped_mechanism_fields_exposed_on_coupon_geometry():
    """Required changes #2: `dropped_mechanism_area_mm2` /
    `dropped_mechanism_ids` surface on `CouponGeometry` in both fabrication
    modes -- 0 / empty for a clean build."""
    g_frame = coupon_part(_serp_sized(), rated_deflection_mm=D)
    assert g_frame.dropped_mechanism_area_mm2 == pytest.approx(0.0, abs=1e-6)
    assert g_frame.dropped_mechanism_ids == ()

    g_plate = coupon_part(_reducer(), rated_deflection_mm=1.0, attach="input",
                          indicator=IndicatorSpec(), base="plate")
    assert g_plate.dropped_mechanism_area_mm2 == pytest.approx(0.0, abs=1e-6)
    assert g_plate.dropped_mechanism_ids == ()


def _assert_plate(part, name, sha256):
    """``part`` is the recorded plate ``name`` to within 1e-8 mm, on any platform.

    The fixture holds the exact coordinates that ``sha256`` was recorded from. The built plate is compared
    by shape, not by bytes: other platforms round some coordinates differently and can keep a
    different number of vertices on the same curve.
    """
    import hashlib
    from pathlib import Path

    from shapely import from_wkt

    recorded = from_wkt((Path(__file__).parent / "fixtures/coupon_plates" / f"{name}.wkt").read_text())
    assert hashlib.sha256(recorded.wkt.encode()).hexdigest() == sha256, "the recorded plate was edited"
    assert part.is_valid and part.geom_type == "Polygon"
    assert len(part.interiors) == len(recorded.interiors)
    assert part.boundary.hausdorff_distance(recorded.boundary) <= 1e-8  # mm
    assert part.symmetric_difference(recorded).area <= 1e-6  # mm²


def _kit_part(name):
    """The plate of a PRINTED kit recipe, built exactly as ``write_kit`` builds it."""
    from flexure_designer_gen3.builder import coupon, coupon_geometry

    cap = {}
    orig = coupon_geometry.coupon_part

    def _wrap(*a, **k):
        g = orig(*a, **k)
        cap["g"] = g
        return g

    import tempfile
    coupon_geometry.coupon_part = _wrap
    try:
        with tempfile.TemporaryDirectory() as d:
            coupon.write_kit(name, d + "/kit", measurements_base=d + "/meas", force=True)
    finally:
        coupon_geometry.coupon_part = orig
    return cap["g"].part


# PHYSICALLY PRINTED kits (user printed them with preregistered predictions): their plate must
# never move. Baselines recorded 2026-11-10 on the tree BEFORE the mount-pad fix (and unchanged by it).
_PRINTED_SERPENTINE_V2_WKT_SHA256 = "424c7a87b0d19103d5be13e4da3c5f5a3be5684125a92db2bdc1c4cd91e9a941"
_PRINTED_PARALLEL_GUIDE_WKT_SHA256 = "1fe0ddcfc7f1425c10a2fc97b5ae6082c0d5dc120ff6869b861237920f66590b"


def test_printed_kit_plate_unchanged_serpentine_v2():
    """The printed serpentine-v2 kit (artifacts/coupons/serpentine-aikoh-v2) plate is pinned."""
    part = _kit_part("serpentine")
    _assert_plate(part, "serpentine", _PRINTED_SERPENTINE_V2_WKT_SHA256)
    moved = shapely.transform(part, lambda xy: xy + [1e-7, 0.0])
    with pytest.raises(AssertionError, match="hausdorff"):
        _assert_plate(moved, "serpentine", _PRINTED_SERPENTINE_V2_WKT_SHA256)


def test_printed_kit_plate_unchanged_parallel_guide():
    """The printed parallel-guide kit (artifacts/coupons/parallel-guide-aikoh) plate is pinned."""
    _assert_plate(_kit_part("parallel_guide"), "parallel_guide", _PRINTED_PARALLEL_GUIDE_WKT_SHA256)


def test_reducer_kits_wkt_unchanged_by_reducer_fixA():
    """Regression pin for the two compound-reducer coupon plates (artifacts/coupons/
    compound-reducer-aikoh, 1.9mm blades / 12mm depth, and -display, 0.5mm / 8mm).

    HISTORY. reducer-fixA (2026-09-08): these two shipped kits had to produce byte-identical
    `part.wkt` before and after the H3/M4 fixes; hashes recorded from the pre-fix code:
      aikoh:   sha256 2310d78ead3f0174dc2b1c564758516b4577773818a3640ab491ae232fe6a0b2
      display: sha256 6cfe867d734a8914573e08aad142608d2bab653825943b72f75a47859be55af0
    Q-COUPON-3 (2026-09-08) then found those plates were FUSED: the mount keep pads (radius
    slot + 2 mm) reached the moat around the 30 x 37 mm intermediate stage and welded its corners
    to ground (the 2D gates cannot see that). The kits were marked DO-NOT-PRINT.

    NOW (mount-pad fix, 2026-11-10, user-approved): the reducer plate is SUPPOSED to change. A keep
    pad may only re-close the moat of its OWN root feature (`fabrication._root_clip_region`), so the
    stage corners are free. The hashes below are the plates AFTER that fix (the kit artifact folders
    still hold the old fused geometry and must be regenerated before printing). The two PRINTED kits
    (serpentine v2, parallel guide) are pinned above.
    """
    from flexure_designer_gen3.builder import coupon, materials

    def _build(thickness, depth, rated_defl, drive, tab):
        comp = coupon.set_flexure_thickness(
            materials.with_material(
                coupon.load_recipe_composition("compound_reducer_v1"), "pla"),
            thickness, depth)
        return coupon_part(comp, rated_deflection_mm=rated_defl, tab=tab, attach="input",
                           indicator=IndicatorSpec(), drive=drive, base="plate",
                           plate_margin_mm=18.0)

    g_aikoh = _build(1.9, 12.0, 1.0, "tab", dataclasses.replace(TabSpec(), shims_mm=(0.3, 0.6)))
    g_display = _build(0.5, 8.0, 2.0, "screw", TabSpec())

    _assert_plate(g_aikoh.part, "aikoh",
                  "1550257a13162cba5f9088ccfa3d7dfdef63dd8b9abe26c8a508825a145cf1a7")
    _assert_plate(g_display.part, "display",
                  "8316a1e045e09e0ce601aa33badb40488331b87e9ba572df18a004e75a5aa543")
