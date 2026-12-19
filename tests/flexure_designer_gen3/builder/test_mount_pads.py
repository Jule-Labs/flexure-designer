"""Tests for the mount-pad burial fix in builder/fabrication.py.

Both `refine_for_fdm` and `refine_slot_plate` re-close the motion moat at
each mount anchor with a keep pad. Before this fix the pad was a bare round
disc, which extends ALONG a mount-clamped blade and buries its first few mm
in ground — the printed/plated blade is then shorter (stiffer) than the FE
model, which clamps exactly at the root/tip node. `mount_root_directions` +
`_mount_keep_region` clip the pad to a half-plane BEHIND the blade's own end
face, so the moat opens starting at s = 0 instead.

Covers:
- `mount_root_directions` on a hand-built composition (root mount, tip
  mount, rigid-island mount with no blade).
- Serpentine frame-path coupon: burial collapses from ~5.05 mm to <= 0.2 mm;
  the keep pad still welds behind the root and frees the blade ahead of it.
- Compound-reducer slot-plate coupon: burial collapses from ~3.6 mm to
  <= 0.2 mm on all six blades, and the two fusing gaps (cusps where the
  round pad met a moat wall) are gone.
- Parallel-guide frame path: burial was already 0 mm and stays 0 mm; the
  part stays a single valid Polygon.

H3 follow-up (reviewer, 2026-09-08) — two blind paths in the geometry gate:
- H3(a): `mount_root_directions` (tol 1.0 mm) and `blade_root_burial_mm`
  (tol 0.25 mm) used to disagree on which blade ends were "on" a mount; a
  root 0.5 mm away got a direction (keep pad clipped) but no burial row
  (nothing measured it), and the keep pad's half-plane was centred on the
  ANCHOR rather than the blade's own (offset) end face — severing the blade
  from ground. Both functions now share one tolerance + one matching helper,
  and the keep pad centres on the blade's own end face when it's offset.
- H3(b): a mount at the CENTRE of a big rigid island has no blade end nearby
  (`direction is None`), so the old round keep-disc (radius ~slot+2) never
  reached the island's own edges — the moat wrapped the whole island in an
  unbroken ring and it was dropped as a "trapped island" even though it IS
  ground by intent. `mount_island_ids` + the island-outline keep path fix
  this; `refine_slot_plate`'s `dropped_mechanism_area_mm2` /
  `dropped_mechanism_ids` report make a genuine drop visible either way.
"""
from __future__ import annotations

import dataclasses
import math

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.fabrication import (
    blade_root_burial_mm,
    default_mounting_holes,
    mount_island_ids,
    mount_root_directions,
    refine_for_fdm,
    refine_slot_plate,
)


# ---------------------------------------------------------------------------
# 1. mount_root_directions — hand-built composition
# ---------------------------------------------------------------------------

def _hand_built_comp():
    return Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
        anchors=(
            Anchor(id="m_root", role="mount", x_mm=10.0, y_mm=10.0),
            Anchor(id="m_tip", role="mount", x_mm=20.0, y_mm=40.0),
            Anchor(id="m_island", role="mount", x_mm=60.0, y_mm=60.0),
        ),
        modules=(
            # Root at the mount, rotation 0 -> tip at (40, 10). Direction
            # root->tip = (1, 0).
            ModuleInstance(
                instance_id="b_root", module_id="fixed_guided_blade",
                x_mm=10.0, y_mm=10.0, rotation_deg=0.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5},
            ),
            # Tip at the mount: root (20, 10), rotation 90 -> tip (20, 40).
            # Direction tip->root = (0, -1).
            ModuleInstance(
                instance_id="b_tip", module_id="fixed_guided_blade",
                x_mm=20.0, y_mm=10.0, rotation_deg=90.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5},
            ),
            # No blade end anywhere near m_island — a rigid island instead.
            ModuleInstance(
                instance_id="isl", module_id="rigid_island",
                x_mm=60.0, y_mm=60.0, rotation_deg=0.0,
                parameters={},
            ),
        ),
    )


def test_mount_root_directions_root_mount():
    d = mount_root_directions(_hand_built_comp())
    dx, dy = d["m_root"]
    assert dx == pytest.approx(1.0, abs=1e-9)
    assert dy == pytest.approx(0.0, abs=1e-9)


def test_mount_root_directions_tip_mount():
    d = mount_root_directions(_hand_built_comp())
    dx, dy = d["m_tip"]
    assert dx == pytest.approx(0.0, abs=1e-9)
    assert dy == pytest.approx(-1.0, abs=1e-9)


def test_mount_root_directions_rigid_island_is_none():
    d = mount_root_directions(_hand_built_comp())
    assert d["m_island"] is None


# ---------------------------------------------------------------------------
# 2. Serpentine frame coupon (refine_for_fdm path)
# ---------------------------------------------------------------------------

def _serpentine_coupon_part():
    """Build the serpentine coupon exactly the way the kit builder does."""
    from flexure_designer_gen3.builder import coupon, coupon_geometry

    s = coupon.size_for_gauge(
        coupon.RECIPES["serpentine"]("pla", 5.0),
        rated_deflection_mm=2.0, depth_mm=5.0, reference="output",
    )
    holes = default_mounting_holes(
        s.comp, diameter_mm=3.4, frame_width_mm=10.0, frame_clearance_mm=9.0,
    )
    comp = dataclasses.replace(s.comp, mounting_holes=holes)
    g = coupon_geometry.coupon_part(comp, rated_deflection_mm=2.0)
    return g, comp


def test_serpentine_coupon_burial_collapses():
    g, comp = _serpentine_coupon_part()
    burials = blade_root_burial_mm(g.part, comp)
    assert burials, "expected at least one mount-clamped blade"
    for row in burials:
        assert row["buried_mm"] <= 0.2, (
            f"{row['instance_id']} at {row['mount_id']} buried "
            f"{row['buried_mm']} mm (was ~5.05 mm before the fix)"
        )


def test_serpentine_coupon_root_stays_welded_and_frees_ahead():
    """Behind the root (into ground) must stay solid; a bit ahead of the root
    along the blade, at the blade's lateral extent, must be free (open moat)."""
    g, comp = _serpentine_coupon_part()
    directions = mount_root_directions(comp)
    blade_by_id = {m.instance_id: m for m in comp.modules
                   if m.module_id in ("fixed_guided_blade", "fixed_fixed_blade")}
    burials = blade_root_burial_mm(g.part, comp)
    assert burials
    for row in burials:
        mount_id = row["mount_id"]
        direction = directions.get(mount_id)
        assert direction is not None, f"expected a direction for {mount_id}"
        anchor = next(a for a in comp.anchors if a.id == mount_id)
        ax, ay = anchor.x_mm, anchor.y_mm
        dx, dy = direction

        # 0.4 mm BEHIND the root (into ground) is welded. Buffered by 1e-6
        # like every other containment check in this codebase's fabrication
        # tests (e.g. test_fabrication.py's test_frame_contains_every_mount)
        # — anchor-adjacent points routinely land exactly ON a boundary edge
        # from the buffer/union construction, where plain `.contains` is a
        # coin flip on floating-point boundary membership.
        behind = (ax - 0.4 * dx, ay - 0.4 * dy)
        assert g.part.buffer(1e-6).contains(_point(behind)), (
            f"mount {mount_id}: 0.4 mm behind the root should stay welded"
        )

        # 0.5 mm along the blade, at the lateral extent, is free.
        m = blade_by_id[row["instance_id"]]
        t = float(m.parameters.get("thickness_mm", 0.5))
        half = t / 2.0 + 0.25
        px, py = -dy, dx
        cx, cy = ax + 0.5 * dx, ay + 0.5 * dy
        p1 = (cx + half * px, cy + half * py)
        p2 = (cx - half * px, cy - half * py)
        assert not g.part.contains(_point(p1)), (
            f"mount {mount_id}: 0.5 mm ahead, +lateral should be free"
        )
        assert not g.part.contains(_point(p2)), (
            f"mount {mount_id}: 0.5 mm ahead, -lateral should be free"
        )


def _point(xy):
    from shapely.geometry import Point
    return Point(xy)


# ---------------------------------------------------------------------------
# 3. Compound-reducer slot plate (refine_slot_plate path)
# ---------------------------------------------------------------------------

def _compound_reducer_plate():
    from flexure_designer_gen3.builder import coupon, coupon_geometry, materials

    comp = coupon.set_flexure_thickness(
        materials.with_material(
            coupon.load_recipe_composition("compound_reducer_v1"), "pla",
        ),
        2.234, 8.0,
    )
    ct, _ = coupon_geometry.tighten_envelope(comp, 18.0)
    plate, info = refine_slot_plate(
        ct, process="fdm", frame_width_mm=8.0, frame_clearance_mm=4.0,
    )
    return plate, info, ct


def test_compound_reducer_plate_fusing_gaps_not_worsened_by_pad_fix():
    """The mount-pad flat-cut fix must not introduce NEW fusing gaps.

    Investigation note (verified 2026-09-08, controller): at these exact
    frame parameters the compound_reducer_v1 plate has 2 fusing gaps both
    BEFORE and AFTER this fix, with bit-identical bounds in both cases.
    Root-caused: each gap is a pinch between a non-mount coupler blade's own
    motion moat (`fixed_guided_blade_7` / `_4`, neither end on any mount)
    and a mount-adjacent blade's moat (`_10` / `_11`) — and both pinch
    points sit strictly on the "behind" (ground / kept) side of that
    mount's keep pad, where a round disc and the new half-plane-clipped
    disc are IDENTICAL by construction (the clip only removes the "ahead"
    side, s > 0). So this specific pair of gaps is a pre-existing,
    unrelated blade-to-blade proximity defect — exactly the "gap between
    two moving members, not a moving member and stock" case
    `refine_slot_plate`'s own docstring already calls out ("widening the
    moat cannot fix a fusing gap ... the design needs a geometry fix").
    It is NOT the round-pad-vs-moat-wall cusp this task fixes. Left as a
    known, separate finding rather than force-adjusted to pass; the guard
    below only pins that the pad fix does not make the gap COUNT worse.

    UPDATE 2026-11-10 (Q-COUPON-3): the "pre-existing, unrelated" diagnosis above was incomplete. The
    pinch points were slivers of moat trapped between the ROUND part of the keep pad and the
    intermediate stage's corner -- the same pad that welded that stage to ground. Once the pad is
    clipped to its own root feature (`fabrication._root_clip_region`) the gaps are gone at 2.234 mm
    too (see the 2.234 mm test below, which also proves the detector is live).
    """
    plate, info, ct = _compound_reducer_plate()
    assert len(info["fusing_gaps"]) <= 2, (
        f"the mount-pad fix must not introduce fusing gaps beyond the 2 "
        f"pre-existing, unrelated ones; got {len(info['fusing_gaps'])}: "
        f"{info['fusing_gaps']}"
    )


def test_compound_reducer_plate_burial_collapses():
    plate, info, ct = _compound_reducer_plate()
    burials = blade_root_burial_mm(plate, ct)
    assert len(burials) == 6, f"expected 6 mount-clamped blades, got {len(burials)}"
    for row in burials:
        assert row["buried_mm"] <= 0.2, (
            f"{row['instance_id']} at {row['mount_id']} buried "
            f"{row['buried_mm']} mm (was ~3.6 mm before the fix)"
        )


def test_compound_reducer_plate_mount_count():
    plate, info, ct = _compound_reducer_plate()
    assert info["mount_count"] == 6


def test_compound_reducer_plate_is_single_polygon():
    plate, info, ct = _compound_reducer_plate()
    # May still drop trapped islands to reach a single connected component —
    # that is expected (refine_slot_plate's largest-component keep step).
    assert plate.geom_type == "Polygon", (
        f"expected a single connected Polygon, got {plate.geom_type}"
    )
    assert plate.is_valid


# ---------------------------------------------------------------------------
# 4. Parallel guide (frame path) — burial was already 0, stays 0
# ---------------------------------------------------------------------------

def test_parallel_guide_burial_stays_zero_and_single_polygon():
    from flexure_designer_gen3.builder.examples import get_example

    comp = get_example("parallel_guide")
    part = refine_for_fdm(comp)
    assert part.geom_type == "Polygon"
    assert part.is_valid
    burials = blade_root_burial_mm(part, comp)
    assert burials, "expected at least one mount-clamped blade"
    for row in burials:
        assert row["buried_mm"] <= 0.2, (
            f"{row['instance_id']} at {row['mount_id']} buried "
            f"{row['buried_mm']} mm (was 0 mm before the fix — must not regress)"
        )


def _point_xy(x, y):
    from shapely.geometry import Point
    return Point(x, y)


# ---------------------------------------------------------------------------
# 5. H3(a) — mount 0.5 mm from its blade's own root face (offset root)
# ---------------------------------------------------------------------------

def _offset_root_comp():
    """A mount anchor 0.5 mm from its blade's OWN root face -- the H3(a)
    mismatched-tolerance scenario. `mount_root_directions` (tol 1.0 mm)
    matched this pair even before the fix; `blade_root_burial_mm` (tol
    0.25 mm, before the fix) did NOT, and the OLD `_mount_keep_region`
    centred its half-plane on the ANCHOR (10, 10) rather than the blade's
    own root face (10.5, 10) -- leaving the 0.5 mm sliver between them
    uncovered by the keep pad and part of the moat, severing the blade's
    local stock island from the rest of the plate entirely (controller-
    verified against the pre-fix code: `components_dropped == 1`,
    `blade_root_burial_mm` returns `[]`)."""
    return Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
        anchors=(Anchor(id="m_off", role="mount", x_mm=10.0, y_mm=10.0),),
        modules=(
            ModuleInstance(
                instance_id="b_off", module_id="fixed_guided_blade",
                x_mm=10.5, y_mm=10.0, rotation_deg=0.0,
                parameters={"length_mm": 30.0, "thickness_mm": 0.5},
            ),
        ),
    )


def test_offset_root_keep_centres_on_blade_end_not_severed():
    comp = _offset_root_comp()
    part, info = refine_slot_plate(comp, process="fdm", frame_width_mm=8.0, frame_clearance_mm=1.0)

    assert part.geom_type == "Polygon", (
        f"blade must stay connected to the plate, got {part.geom_type} "
        f"(pre-fix: dropped as a trapped island, components_dropped=1)"
    )
    assert info["components_dropped"] == 0

    burials = blade_root_burial_mm(part, comp)
    assert len(burials) == 1, "pre-fix this was [] -- the mismatched tolerance hid the match entirely"
    row = burials[0]
    assert row["root_offset_mm"] == pytest.approx(0.5, abs=1e-6)
    assert row["buried_mm"] <= 0.2, (
        f"blade should free almost immediately at its OWN root face, "
        f"got buried_mm={row['buried_mm']}"
    )

    # 0.3 mm behind the blade's OWN root face (x=10.2) sits strictly between
    # the anchor (x=10.0) and the root (x=10.5) -- exactly the sliver the OLD
    # anchor-centred half-plane left uncovered. Must be solid (welded) now.
    assert part.buffer(1e-6).contains(_point_xy(10.2, 10.0)), (
        "0.3 mm behind the blade's own root face (between the anchor and the "
        "root) must stay welded to the plate"
    )


# ---------------------------------------------------------------------------
# 6. H3(b) — mount at the centre of a rigid island
# ---------------------------------------------------------------------------

def _island_mount_comp():
    """A mount at the CENTRE of a 20x20 mm rigid island with a blade attached
    to the island's edge. No blade end is within tolerance of the mount
    itself (`direction is None`) -- the OLD round keep-disc (radius
    ~slot_width + 2, a few mm) never reached the island's own edges (10 mm
    away in every direction), so the moat formed an unbroken ring around the
    WHOLE island+blade lump and it was dropped as a "trapped island" even
    though the island IS ground by intent (controller-verified against the
    pre-fix code: `components_dropped == 1`)."""
    return Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
        anchors=(Anchor(id="m_isl", role="mount", x_mm=50.0, y_mm=50.0),),
        modules=(
            ModuleInstance(
                instance_id="isl", module_id="rigid_island",
                x_mm=50.0, y_mm=50.0, rotation_deg=0.0,
                parameters={"width_mm": 20.0, "height_mm": 20.0},
            ),
            ModuleInstance(
                instance_id="b_isl", module_id="fixed_guided_blade",
                x_mm=60.0, y_mm=50.0, rotation_deg=0.0,
                parameters={"length_mm": 20.0, "thickness_mm": 0.5},
            ),
        ),
    )


def test_mount_island_ids_finds_the_island_under_the_mount():
    comp = _island_mount_comp()
    ids = mount_island_ids(comp)
    assert ids["m_isl"] == "isl"
    # mount_root_directions still reports None for this mount (no blade end
    # nearby) -- the island match is a SEPARATE, additional lookup.
    assert mount_root_directions(comp)["m_isl"] is None


def test_island_mount_stays_connected_and_blade_stays_compliant():
    comp = _island_mount_comp()
    part, info = refine_slot_plate(comp, process="fdm", frame_width_mm=8.0, frame_clearance_mm=1.0)

    assert part.geom_type == "Polygon", (
        f"the island (ground by intent) must stay connected to the plate, "
        f"got {part.geom_type} (pre-fix: dropped as a trapped island)"
    )
    assert info["components_dropped"] == 0
    assert info["dropped_mechanism_area_mm2"] == 0.0

    # The blade attached to the island's edge must NOT become one solid
    # rigid blob with the island: its far end (well beyond the keep pad's
    # buffer radius, slot_width + 2 mm) stays free (open moat) on both
    # lateral sides. The weld itself (near the island edge, within roughly
    # the keep radius) is intentionally solid by construction -- the fix
    # buffers the WHOLE island outline by `radius` per H3(b), so the blade's
    # own compliant length starts a few mm past its geometric root, not
    # literally at its root face (unlike the direct blade<->mount case in
    # H3a, which clips a half-plane instead of an isotropic buffer).
    root_x = 60.0
    half = 0.5 / 2.0 + 0.3
    far_x = root_x + info["slot_width_mm"] + 2.0 + 1.0  # 1 mm past the keep radius
    p1 = _point_xy(far_x, 50.0 + half)
    p2 = _point_xy(far_x, 50.0 - half)
    assert not part.contains(p1) and not part.contains(p2), (
        "the blade must retain open compliant length beyond the island's "
        "keep-pad buffer, not be fused solid along its entire length"
    )


# ---------------------------------------------------------------------------
# 7. Reducer fusing-gap regression — exact counts (L2: was `<= 2`, a weak
#    bound that a disabled detector would also satisfy).
# ---------------------------------------------------------------------------

def test_reducer_fusing_gaps_zero_at_1_9mm_blades():
    """Controller-verified 2026-09-08: 1.9 mm blades / 12 mm depth (the
    promoted canonical thickness) -> 0 fusing gaps. A disabled fusing-gap
    detector (`_find_fusing_gaps` always returning `[]`) would ALSO pass this
    one alone -- see the paired 2.234 mm test below, which expects exactly 2
    and would catch that."""
    from flexure_designer_gen3.builder import coupon, materials

    comp = coupon.set_flexure_thickness(
        materials.with_material(
            coupon.load_recipe_composition("compound_reducer_v1"), "pla"),
        1.9, 12.0,
    )
    from flexure_designer_gen3.builder.coupon_geometry import tighten_envelope
    ct, _ = tighten_envelope(comp, 18.0)
    _plate, info = refine_slot_plate(ct, process="fdm", frame_width_mm=8.0, frame_clearance_mm=4.0)
    assert len(info["fusing_gaps"]) == 0, info["fusing_gaps"]


def test_reducer_fusing_gaps_zero_at_2_234mm_blades_two_without_pad_clip():
    """Controller-verified 2026-09-08: 2.234 mm blades / 8 mm depth (the
    unconstrained size_for_gauge result, since capped) -> exactly 2 fusing
    gaps (the pre-existing, unrelated blade-to-blade proximity defect
    `test_compound_reducer_plate_fusing_gaps_not_worsened_by_pad_fix`
    documents). Exact equality (not `<= 2`) so a disabled detector -- which
    would report 0 here -- fails loudly."""
    from flexure_designer_gen3.builder import coupon, materials

    comp = coupon.set_flexure_thickness(
        materials.with_material(
            coupon.load_recipe_composition("compound_reducer_v1"), "pla"),
        2.234, 8.0,
    )
    from flexure_designer_gen3.builder.coupon_geometry import tighten_envelope
    ct, _ = tighten_envelope(comp, 18.0)
    _plate, info = refine_slot_plate(ct, process="fdm", frame_width_mm=8.0, frame_clearance_mm=4.0)
    # 2026-11-10 (Q-COUPON-3 fix): the two voids this test used to pin at (33.6-34.9, 58.5-59.4)
    # and (64.9-67.2, 58.2-59.1) were NOT a blade-to-blade proximity defect -- they were sub-floor
    # slivers of moat left between a mount keep pad and the intermediate stage's corner (the same
    # over-reaching pad that welded the stage to ground). With the pad clipped to its own root
    # feature they no longer exist.
    assert len(info["fusing_gaps"]) == 0, info["fusing_gaps"]
    # Detector-liveness (the reason the old test demanded an exact count): with the clip disabled
    # -- the pre-fix geometry -- the detector must still see exactly those 2 voids.
    from flexure_designer_gen3.builder import fabrication as _fab
    orig = _fab._root_clip_region
    _fab._root_clip_region = lambda *a, **k: None
    try:
        _plate_old, info_old = refine_slot_plate(
            ct, process="fdm", frame_width_mm=8.0, frame_clearance_mm=4.0)
    finally:
        _fab._root_clip_region = orig
    assert len(info_old["fusing_gaps"]) == 2, info_old["fusing_gaps"]


# ---------------------------------------------------------------------------
# 8. dropped_mechanism_area_mm2 report — a mount with nothing at all under it
# ---------------------------------------------------------------------------

def test_dropped_mechanism_area_reported_for_ungrounded_mechanism():
    """A mount anchor sitting at a bare point in space (no blade end, no
    island) cannot ground anything -- the ONLY mechanism piece in this
    composition has no mount near it at all, so it is (correctly) dropped as
    a trapped island. `dropped_mechanism_area_mm2` / `dropped_mechanism_ids`
    must surface this as data instead of a silent drop."""
    comp = Composition(
        envelope=EnvelopeRect(width_mm=100.0, height_mm=100.0),
        anchors=(Anchor(id="m_bare", role="mount", x_mm=90.0, y_mm=90.0),),
        modules=(
            ModuleInstance(
                instance_id="isl_float", module_id="rigid_island",
                x_mm=30.0, y_mm=30.0, rotation_deg=0.0,
                parameters={"width_mm": 10.0, "height_mm": 10.0},
            ),
        ),
    )
    _plate, info = refine_slot_plate(comp, process="fdm", frame_width_mm=8.0, frame_clearance_mm=1.0)
    assert info["dropped_mechanism_area_mm2"] == pytest.approx(100.0, abs=1e-6)
    assert info["dropped_mechanism_ids"] == ["isl_float"]


# ---------------------------------------------------------------------------
# 9. D1 (2026-11-10): lever / notch hinges at a mounted pivot are roots like blades
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nom", [5.0, 10.0, 77.0])
@pytest.mark.parametrize("process", ["fdm", "wire_edm"])
def test_lever_hinge_not_buried_as_built(nom, process):
    """A plain lever's pivot mount used to fall back to a round keep disc (radius slot + 2) that buried
    the hinge: a designed 0.8 mm hinge became a ~3.5 mm solid neck. The hinge root is now matched like
    a blade root (half-plane behind it), burial 0."""
    from flexure_designer_gen3.builder.materials import with_material
    from flexure_designer_gen3.builder.recipes import build_lever

    comp = with_material(build_lever({"input_arm_mm": nom, "output_arm_mm": 1.0,
                                      "hinge_len_mm": 4.0, "hinge_t_mm": 0.8}), "pla")
    part, info = refine_slot_plate(comp, process=process)
    rows = blade_root_burial_mm(part, comp)
    assert [(r["kind"], r["mount_id"]) for r in rows] == [("lever_hinge", "base")]
    assert rows[0]["buried_mm"] <= 0.05, rows
    assert info["components_dropped"] == 0
    assert mount_root_directions(comp)["base"] == pytest.approx((0.0, 1.0))


def test_lever_hinge_burial_helper_detects_the_old_round_pad(monkeypatch):
    """Discriminator: with the hinge match disabled (the pre-fix behaviour) the same helper reports the
    ~3 mm burial that motivated the fix -- so a 0 above is a measurement, not a blind spot."""
    from flexure_designer_gen3.builder import fabrication as fab
    from flexure_designer_gen3.builder.materials import with_material
    from flexure_designer_gen3.builder.recipes import build_lever

    comp = with_material(build_lever({"input_arm_mm": 5.0, "output_arm_mm": 1.0,
                                      "hinge_len_mm": 4.0, "hinge_t_mm": 0.8}), "pla")
    new_part, _ = refine_slot_plate(comp, process="fdm")
    monkeypatch.setattr(fab, "_root_features",
                        lambda c: [r for r in _orig_root_features(c) if r["kind"] != "lever_hinge"])
    old_part, _ = refine_slot_plate(comp, process="fdm")
    monkeypatch.undo()
    # measure BOTH parts with the hinge-aware helper
    assert blade_root_burial_mm(new_part, comp)[0]["buried_mm"] <= 0.05
    assert blade_root_burial_mm(old_part, comp)[0]["buried_mm"] >= 2.0


from flexure_designer_gen3.builder import fabrication as _fab_mod  # noqa: E402
_orig_root_features = _fab_mod._root_features


def test_notch_hinge_end_on_mount_is_a_root_feature():
    """A notch hinge whose lug-A end sits on a mount is matched (pad direction = lug axis) and its
    burial is measured over the compliant strip, not the rigid lug."""
    comp = Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=40.0),
        anchors=(Anchor(id="m", role="mount", x_mm=10.0, y_mm=20.0),),
        modules=(ModuleInstance(
            instance_id="nh", module_id="notch_hinge", x_mm=10.0, y_mm=20.0, rotation_deg=0.0,
            parameters={"lug_length_mm": 6.0, "notch_length_mm": 3.0, "notch_thickness_mm": 0.6,
                        "out_of_plane_thickness_mm": 3.0}),),
    )
    assert mount_root_directions(comp)["m"] == pytest.approx((1.0, 0.0))
    part, _info = refine_slot_plate(comp, process="fdm")
    rows = blade_root_burial_mm(part, comp)
    assert [r["kind"] for r in rows] == ["notch_hinge"]
    assert rows[0]["buried_mm"] <= 0.05, rows


# ---------------------------------------------------------------------------
# 10. Issue #11: the other members' moat may not thin the stock behind a root
# ---------------------------------------------------------------------------

def _point_guide(thickness, w, h, a, b, inp, out):
    from flexure_designer_gen3.builder.studio import Brief, Selection

    def pt(p):
        return {"x": float(p[0]), "y": float(p[1])}

    spec = Brief(kind="auto", axis="y", width=float(w), height=float(h), stroke=1.0, ratio=1.0,
                 tolerance=5.0, max_force=1000.0, min_cross=1.0, min_z=1.0, max_drift=5.0,
                 max_stress=500.0,
                 points={"a": pt(a), "b": pt(b), "input": pt(inp), "output": pt(out)})
    return Selection(spec=spec, thickness=thickness, depth=3.0).build()


_ISSUE_11_GUIDES = [
    # Point design guide, 1 mm Y stroke, wire EDM: the 1.75 mm stage slot reached 0.05 mm (0.6 mm
    # blades) and 0.15 mm (0.8 mm blades) into the outer blades' root strips.
    (0.6, (150, 90, (100, 65), (100, 25), (70, 45), (125, 45))),
    (0.8, (110, 70, (65, 50), (65, 20), (40, 35), (85, 35))),
]


@pytest.mark.parametrize("thickness, layout", _ISSUE_11_GUIDES)
def test_point_guide_web_keeps_the_blade_thickness_at_the_root(monkeypatch, thickness, layout):
    """Issue #11: the narrowest web between cut loops is the blade thickness, not 0.55 / 0.65 mm.

    The restored root strip only re-closes stock that the stage's moat removed behind the root.
    It comes no closer to the stage than the blade's end face already is (2 mm from the blade
    axis), and the plate keeps the same cut loops and the same single connected part."""
    from shapely.geometry import Point

    from flexure_designer_gen3.builder import fabrication as fab

    comp = _point_guide(thickness, *layout)
    part, info = refine_slot_plate(comp, process="wire_edm")
    assert part.geom_type == "Polygon" and part.is_valid
    assert fab.minimum_web_between_loops(part) == pytest.approx(thickness, abs=1e-9)

    monkeypatch.setattr(fab, "_root_strip", lambda *a, **k: None)
    old, old_info = refine_slot_plate(comp, process="wire_edm")
    monkeypatch.undo()
    assert fab.minimum_web_between_loops(old) == pytest.approx(
        {0.6: 0.55, 0.8: 0.65}[thickness], abs=1e-9)

    # Only stock is added, all of it behind the two outer roots, and no loop is split or closed.
    added = part.difference(old)
    assert old.difference(part).area <= 1e-9
    assert 0.0 < added.area < 1.2
    assert len(part.interiors) == len(old.interiors)
    assert info["components_dropped"] == old_info["components_dropped"]
    # Clearance: the added stock is as far from every other member as the blade's end face is.
    matches = fab._mount_blade_match(comp)
    face_gap = 2.0 - thickness / 2.0
    for m in (matches["mA"], matches["mB"]):
        _root, others = fab._root_and_others(comp, m)
        near = added.intersection(Point(m["near_xy"]).buffer(info["slot_width_mm"] + 2.0))
        assert not near.is_empty
        assert near.distance(others) >= face_gap - 1e-9
        assert near.distance(others) < info["slot_width_mm"]


def test_root_strip_not_restored_where_it_would_narrow_a_slot():
    """The 1.9 mm compound reducer kit: the intermediate stage's moat notches four root strips, but
    restoring them would put ground stock 1.22-1.68 mm from the moving stage, inside the 1.84 mm
    slot (the end faces are 2.67-2.96 mm away). The notches sit in thick stock, so no web between
    cut loops is thinner than the blade. The plate stays as pinned in test_coupon_geometry."""
    from flexure_designer_gen3.builder import coupon, materials
    from flexure_designer_gen3.builder import fabrication as fab
    from flexure_designer_gen3.builder.coupon_geometry import tighten_envelope

    comp, _ = tighten_envelope(coupon.set_flexure_thickness(
        materials.with_material(coupon.load_recipe_composition("compound_reducer_v1"), "pla"),
        1.9, 12.0), 18.0)
    slot = refine_slot_plate(comp, process="fdm")[1]["slot_width_mm"]
    matches = fab._mount_blade_match(comp)
    notched = 0
    for m in matches.values():
        if m is None:
            continue
        keep = fab._mount_keep_region(m["near_xy"], slot + 2.0, m["direction"])
        clipped = keep.difference(fab._root_clip_region(comp, m, slot))
        assert fab._root_strip(comp, m, keep, clipped, slot) is None
        unguarded = fab._root_strip(comp, m, keep, clipped, 0.0)
        if unguarded is not None:
            notched += 1
            assert unguarded.distance(fab._root_and_others(comp, m)[1]) < slot
    assert notched == 4


def test_root_strip_never_joins_a_member_that_touches_the_root_face(monkeypatch):
    """A lever with a 1.0 mm hinge: its own arm wraps around the hinge root, so the root's end face
    touches another member. A strip behind that root would weld the lever to ground and bury the
    whole hinge. It is not restored, and the plate stays as before: the lever is dropped and the
    realized checks fail closed (test_realized_fea)."""
    from flexure_designer_gen3.builder import fabrication as fab
    from flexure_designer_gen3.builder.materials import with_material
    from flexure_designer_gen3.builder.recipes import build_lever

    comp = with_material(build_lever({"input_arm_mm": 5.0, "output_arm_mm": 1.0,
                                      "hinge_len_mm": 1.0, "hinge_t_mm": 0.8}), "pla")
    part, info = refine_slot_plate(comp, process="wire_edm")
    monkeypatch.setattr(fab, "_root_strip", lambda *a, **k: None)
    old, _ = refine_slot_plate(comp, process="wire_edm")
    monkeypatch.undo()
    assert part.equals_exact(old, 0.0)
    assert info["dropped_mechanism_ids"] == ["lever"]
    # The clip does cut this root strip (the hinge is 0.8 mm wide at x = 19.6-20.4 mm, its face at
    # y = 10 mm), so it is the touching-face rule that keeps the strip out.
    from shapely.geometry import box

    m = fab._mount_blade_match(comp)["base"]
    slot = info["slot_width_mm"]
    keep = fab._mount_keep_region(m["near_xy"], slot + 2.0, m["direction"])
    clipped = keep.difference(fab._root_clip_region(comp, m, slot))
    assert box(19.6, 10.0 - slot, 20.4, 10.0).difference(clipped).area > 0.1
    assert fab._root_and_others(comp, m)[1].distance(box(19.6, 9.999, 20.4, 10.0)) == 0.0
    assert fab._root_strip(comp, m, keep, clipped, slot) is None
