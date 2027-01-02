"""Bolted ground islands for interior mounts on slot plates (issue #28).

The fixture is a central post: two guided blades leave the post east and west and carry a
closed stage ring (two side bars joined by a top and a bottom link). No frame tab can reach
the two blade-root mounts, so the slot plate cuts the post and the whole mechanism free and
drops it. The stock between the blade roots and inside the ring stays connected to the post
and is the ground material for the bolts.
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from shapely.geometry import Point, Polygon

from flexure_designer_gen3.builder.composition import (
    DEFAULT_BOLT_EDGE_MM,
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
    MountingHole,
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.fabrication import refine_slot_plate, suggest_bolt_holes
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability

PROCESS = "laser"
SHEET = {"out_of_plane_thickness_mm": 3.0}
# Head or washer diameter used by these tests. A test input, not a fastener recommendation.
HEAD_MM = 6.0


def _post(m1: dict | None = None, m2: dict | None = None, *, gap_mm: float = 3.0) -> Composition:
    """Central post; the blade roots sit ``gap_mm`` either side of x = 60."""
    blade = {"length_mm": 30.0, "thickness_mm": 0.8, **SHEET}
    xe, xw = 60.0 + gap_mm, 60.0 - gap_mm
    modules = (
        ModuleInstance("b_e", "fixed_guided_blade", xe, 60.0, 0.0, blade),
        ModuleInstance("b_w", "fixed_guided_blade", xw, 60.0, 180.0, blade),
        ModuleInstance("st_e", "rigid_island", xe + 35.0, 60.0, 0.0,
                       {"width_mm": 10.0, "height_mm": 40.0, **SHEET}),
        ModuleInstance("st_w", "rigid_island", xw - 35.0, 60.0, 0.0,
                       {"width_mm": 10.0, "height_mm": 40.0, **SHEET}),
        ModuleInstance("top", "rigid_link_straight", xw - 35.0, 80.0, 0.0,
                       {"length_mm": 70.0 + 2 * gap_mm, "link_width_mm": 4.0, **SHEET}),
        ModuleInstance("bot", "rigid_link_straight", xw - 35.0, 40.0, 0.0,
                       {"length_mm": 70.0 + 2 * gap_mm, "link_width_mm": 4.0, **SHEET}),
    )
    anchors = (
        Anchor("mount_1", "mount", xe, 60.0, **(m1 or {})),
        Anchor("mount_2", "mount", xw, 60.0, **(m2 or {})),
        Anchor("input_1", "input", xe + 40.0, 60.0, force_n=1.0, force_axis="y", max_stroke_mm=0.5),
        Anchor("output_1", "output", xw - 40.0, 60.0),
    )
    return Composition(envelope=EnvelopeRect(130.0, 120.0), anchors=anchors, modules=modules,
                       label="central post")


def _bolted(holes, head=HEAD_MM, edge=DEFAULT_BOLT_EDGE_MM) -> dict:
    return {"ground": "bolted", "bolt_holes": tuple(holes), "bolt_head_diameter_mm": head,
                "bolt_edge_mm": edge}


@pytest.fixture(scope="module")
def suggestion():
    return suggest_bolt_holes(_post(), "mount_1", process=PROCESS, head_diameter_mm=HEAD_MM)


@pytest.fixture(scope="module")
def good_holes(suggestion):
    return tuple(MountingHole(**h) for h in suggestion["holes"])


def _island(report, anchor_id="mount_1"):
    return next(e for e in report["ground_islands"] if e["anchor_id"] == anchor_id)


def _checks(res, severity=None):
    return [f.check_id for f in res.failures if severity is None or f.severity == severity]


# --- before: the failure in the issue ------------------------------------------------------

def test_interior_post_is_dropped_without_bolts():
    plate, report = refine_slot_plate(_post(), process=PROCESS)
    assert plate.geom_type == "Polygon"
    assert report["ground_islands"] == []
    assert set(report["dropped_mechanism_ids"]) == {"b_e", "b_w", "st_e", "st_w", "top", "bot"}
    res = gate_manufacturability(_post(), process=PROCESS, make_overlay=False)
    assert not res.passed
    assert "dropped_piece" in _checks(res, "fail")
    assert _checks(res, "warn").count("mount_tab_blocked") == 2


# --- data model ----------------------------------------------------------------------------

def test_frame_mount_json_is_unchanged():
    d = composition_to_dict(_post())
    for a in d["anchors"]:
        assert not {"ground", "bolt_holes", "bolt_head_diameter_mm", "bolt_edge_mm"} & set(a)


def test_bolted_mount_round_trips(good_holes):
    comp = _post(m1=_bolted(good_holes, edge=3.0))
    back = composition_from_dict(composition_to_dict(comp))
    assert back.anchors == comp.anchors


def test_unknown_ground_is_rejected():
    d = composition_to_dict(_post())
    d["anchors"][0]["ground"] = "glued"
    with pytest.raises(ValueError, match="ground"):
        composition_from_dict(d)


# --- suggestion ----------------------------------------------------------------------------

def test_suggestion_fits_two_holes_and_changes_nothing(suggestion):
    comp = _post()
    assert suggestion["fits"] is True and suggestion["status"] == "bolted"
    assert len(suggestion["holes"]) == 2
    assert all(h["diameter_mm"] == 3.2 for h in suggestion["holes"])
    assert suggestion["max_hole_diameter_mm"] > 3.2
    # The composition is not touched: the mount is still frame-grounded.
    assert comp.anchors[0].ground == "frame" and comp.anchors[0].bolt_holes == ()


def test_suggestion_without_ground_material_does_not_fit():
    # Blade roots meeting in one point leave no stock round the mount to bolt.
    out = suggest_bolt_holes(_post(gap_mm=0.0), "mount_1", process=PROCESS,
                             head_diameter_mm=HEAD_MM)
    assert out["fits"] is False and out["holes"] == []
    assert any("no ground material" in r for r in out["reasons"])


def test_suggestion_needs_a_head_diameter():
    with pytest.raises(ValueError):
        suggest_bolt_holes(_post(), "mount_1", process=PROCESS, head_diameter_mm=0.0)
    with pytest.raises(ValueError):
        suggest_bolt_holes(_post(), "input_1", process=PROCESS, head_diameter_mm=HEAD_MM)


# --- accepted island -----------------------------------------------------------------------

def test_accepted_island_is_kept_with_its_holes(good_holes):
    plate, report = refine_slot_plate(_post(m1=_bolted(good_holes)), process=PROCESS)
    isl = _island(report)
    assert isl["status"] == "bolted", isl["reasons"]
    assert set(isl["mount_ids_on_island"]) == {"mount_1", "mount_2"}
    assert plate.geom_type == "MultiPolygon" and len(plate.geoms) == 2
    assert report["components_dropped"] == 0
    assert report["dropped_mechanism_ids"] == []
    island = Polygon(min(plate.geoms, key=lambda g: g.area).exterior)
    for h in good_holes:
        assert not plate.contains(Point(h.x_mm, h.y_mm))  # the hole is cut
        # ... and it sits in the island piece, not in the frame piece.
        assert island.contains(Point(h.x_mm, h.y_mm).buffer(h.diameter_mm / 2))


def test_accepted_island_passes_the_gate_and_replaces_the_tab_warning(good_holes):
    res = gate_manufacturability(_post(m1=_bolted(good_holes)), process=PROCESS,
                                 make_overlay=False)
    assert res.passed, [f.to_dict() for f in res.failures]
    assert "mount_tab_blocked" not in _checks(res)  # both mounts are on the bolted island
    notes = [f for f in res.failures if f.check_id == "bolted_ground"]
    assert [(f.severity, f.offending_ids) for f in notes] == [("warn", ("mount_1",))]
    assert "bolted_ground" in res.checks_run


def test_realized_fea_declines_a_bolted_island(good_holes):
    from flexure_designer_gen3.builder.realized_fea import (
        REASON_BOLTED_ISLAND,
        _acquire_manufacturable_geometry,
    )
    geom, reason = _acquire_manufacturable_geometry(_post(m1=_bolted(good_holes)), PROCESS)
    assert geom is None and reason == REASON_BOLTED_ISLAND


# --- rejected islands keep the original failure visible ------------------------------------

def _rejected(comp, anchor_id="mount_1"):
    plate, report = refine_slot_plate(comp, process=PROCESS)
    isl = _island(report, anchor_id)
    assert isl["status"] == "rejected"
    assert plate.geom_type == "Polygon"
    assert report["dropped_mechanism_ids"]
    res = gate_manufacturability(comp, process=PROCESS, make_overlay=False)
    assert not res.passed
    assert "dropped_piece" in _checks(res, "fail")
    assert "mount_tab_blocked" in _checks(res, "warn")
    assert "bolted_ground" in _checks(res, "fail")
    return isl["reasons"]


def test_no_holes_is_rejected():
    reasons = _rejected(_post(m1=_bolted(())))
    assert "no bolt holes are set" in reasons


def test_missing_head_diameter_is_rejected(good_holes):
    reasons = _rejected(_post(m1=_bolted(good_holes, head=0.0)))
    assert any("head or washer diameter is not set" in r for r in reasons)


def test_hole_without_edge_distance_is_rejected(good_holes):
    h = good_holes[0]
    reasons = _rejected(_post(m1=_bolted((replace(h, diameter_mm=20.0),))))
    assert any("of island material round it" in r for r in reasons)


def test_hole_on_a_moving_part_is_rejected(good_holes):
    on_stage = MountingHole("on_stage", 98.0, 60.0, 3.2)  # centre of the east side bar
    reasons = _rejected(_post(m1=_bolted((on_stage,))))
    assert any("centre is off the island" in r for r in reasons)


def test_head_too_close_to_a_moving_part_is_rejected(good_holes):
    reasons = _rejected(_post(m1=_bolted(good_holes, head=30.0)))
    assert any("from a moving part" in r for r in reasons)


def test_overlapping_holes_are_rejected(good_holes):
    h = good_holes[0]
    twin = replace(h, id="twin", x_mm=h.x_mm + 1.0)
    reasons = _rejected(_post(m1=_bolted((h, twin))))
    assert any("twin" in r and "overlap" in r and "-2.20 mm" in r for r in reasons)


def test_one_failing_mount_rejects_the_shared_island(good_holes):
    comp = _post(m1=_bolted(good_holes), m2=_bolted(()))
    _plate, report = refine_slot_plate(comp, process=PROCESS)
    assert {e["anchor_id"]: e["status"] for e in report["ground_islands"]} == {
        "mount_1": "rejected", "mount_2": "rejected"}
    assert any("another bolted mount" in r for r in _island(report)["reasons"])


# --- holes of different mounts on one island ------------------------------------------------

def _pair_reasons(reasons):
    return [r for r in reasons if r.startswith("holes ")]


@pytest.mark.parametrize("edge", [DEFAULT_BOLT_EDGE_MM, 0.0])
def test_overlapping_holes_of_two_mounts_reject_the_shared_island(good_holes, edge):
    second = [replace(h, id="second" + h.id, x_mm=h.x_mm - 0.1) for h in good_holes]
    comp = _post(m1=_bolted(good_holes, edge=edge), m2=_bolted(second, edge=edge))
    for anchor_id in ("mount_1", "mount_2"):
        pairs = _pair_reasons(_rejected(comp, anchor_id))
        for h in good_holes:
            # Centres 0.1 mm apart, two 1.6 mm radii: the gap is 0.1 - 3.2 = -3.1 mm.
            assert any(repr(h.id) in r and repr("second" + h.id) in r and "-3.10 mm" in r
                       for r in pairs), pairs


def test_well_spaced_holes_of_two_mounts_share_the_island(good_holes):
    a, b = good_holes
    comp = _post(m1=_bolted([a]), m2=_bolted([b]))
    plate, report = refine_slot_plate(comp, process=PROCESS)
    for anchor_id in ("mount_1", "mount_2"):
        isl = _island(report, anchor_id)
        assert isl["status"] == "bolted" and isl["reasons"] == []
    assert plate.geom_type == "MultiPolygon" and len(plate.geoms) == 2
    for h in (a, b):
        assert not plate.contains(Point(h.x_mm, h.y_mm))
    res = gate_manufacturability(comp, process=PROCESS, make_overlay=False)
    assert res.passed, [f.to_dict() for f in res.failures]


def test_two_mounts_use_the_larger_edge_distance(good_holes):
    h = good_holes[0]
    near = replace(h, id="near", y_mm=h.y_mm + (1.0 if h.y_mm < 60.0 else -1.0) * (3.2 + 1.0))
    # 1 mm of material between the holes: enough for mount_2 (0.5 mm), not for mount_1 (2.4 mm).
    comp = _post(m1=_bolted([h]), m2=_bolted([near], edge=0.5))
    for anchor_id in ("mount_1", "mount_2"):
        pairs = _pair_reasons(_rejected(comp, anchor_id))
        assert len(pairs) == 1 and "1.00 mm" in pairs[0] and "2.4 mm" in pairs[0], pairs


@pytest.mark.parametrize("dx, gap", [(1.0, "-2.20 mm"), (3.2, "0.00 mm")])
def test_overlapping_or_touching_holes_fail_at_zero_edge_distance(good_holes, dx, gap):
    h = good_holes[0]
    twin = replace(h, id="twin", x_mm=h.x_mm + dx)
    pairs = _pair_reasons(_rejected(_post(m1=_bolted((h, twin), edge=0.0))))
    assert len(pairs) == 1 and gap in pairs[0], pairs


# --- server route --------------------------------------------------------------------------

@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app
    return TestClient(app)


def test_suggest_route(client, suggestion):
    body = {"composition": composition_to_dict(_post()), "anchor_id": "mount_1",
            "process": PROCESS, "head_diameter_mm": HEAD_MM}
    r = client.post("/api/builder/bolted_island/suggest", json=body)
    assert r.status_code == 200
    assert r.json()["holes"] == suggestion["holes"]
    r = client.post("/api/builder/bolted_island/suggest", json={**body, "head_diameter_mm": None})
    assert r.status_code == 422
    r = client.post("/api/builder/bolted_island/suggest", json={**body, "process": "plasma"})
    assert r.status_code == 400


@pytest.mark.parametrize("technique", ["raw", "wire_edm", "fdm"])
@pytest.mark.parametrize("frame", [False, True])
def test_export_reports_skipped_bolts(client, good_holes, technique, frame):
    from dataclasses import replace
    from flexure_designer_gen3.builder.fabrication import default_mounting_holes

    comp = _post(m1=_bolted(good_holes))
    if frame:
        comp = replace(comp, mounting_holes=default_mounting_holes(comp))
    response = client.post(f"/api/builder/export/dxf?technique={technique}",
                           json=composition_to_dict(comp))
    assert response.status_code == 200, response.text
    skipped = len(good_holes) + (0 if technique == "fdm" else len(comp.mounting_holes))
    assert response.headers["X-Flexure-Omitted-Holes"] == str(skipped)


def test_export_cuts_both_pieces(client, good_holes):
    body = composition_to_dict(_post(m1=_bolted(good_holes)))
    r = client.post("/api/builder/export/dxf?technique=slot_plate_laser", json=body)
    assert r.status_code == 200
    assert "X-Flexure-Omitted-Holes" not in r.headers
    import io

    import ezdxf
    doc = ezdxf.read(io.StringIO(r.content.decode()))
    loops = [e for e in doc.modelspace() if e.dxftype() == "LWPOLYLINE"]
    # Two outer outlines (frame plate and island) plus their holes and slots.
    frame_only = client.post("/api/builder/export/dxf?technique=slot_plate_laser",
                             json=composition_to_dict(_post()))
    before = [e for e in ezdxf.read(io.StringIO(frame_only.content.decode())).modelspace()
              if e.dxftype() == "LWPOLYLINE"]
    assert len(loops) >= len(before) + 1 + len(good_holes)
