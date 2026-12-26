"""Issue #40: a width below the process limits fails manufacturability, next to the mechanical
result. The limits are editable, and simulation and export continue with a warning.
"""

import asyncio
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import server
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM, refine_slot_plate
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.process_limits import resolve_limits
from flexure_designer_gen3.builder.realized_fea import (
    REASON_GEOMETRY_UNREALIZABLE,
    _acquire_manufacturable_geometry,
)
from flexure_designer_gen3.builder.tolerance import tolerance_analysis

ROOT = Path(__file__).resolve().parents[3]
WARNING = "X-Flexure-Limit-Warning"
client = TestClient(server.app)


def guide(blade_mm):
    """The PETG parallel guide of the issue: two 50 mm blades, a rigid stage and a 1 mm stroke."""
    project = json.loads((ROOT / "examples/printed-parallel-guide-petg.flexure.json").read_text())
    comp = composition_from_dict(project["designs"][0]["data"]["composition"])
    return replace(
        comp,
        anchors=tuple(
            replace(a, max_stroke_mm=1.0) if a.role == "input" else a for a in comp.anchors
        ),
        modules=tuple(
            replace(
                m,
                parameters={
                    **m.parameters,
                    "thickness_mm": blade_mm,
                    "out_of_plane_thickness_mm": 6.0,
                },
            )
            if m.module_id == "fixed_guided_blade"
            else m
            for m in comp.modules
        ),
    )


def post(path, comp, **params):
    return client.post(f"/api/builder/{path}", json=composition_to_dict(comp), params=params)


def misses(gate):
    return [
        (f["offending_ids"], f["measured_mm"], f["limit_mm"])
        for f in gate["failures"]
        if f["check_id"] == "min_feature_thickness"
    ]


@pytest.mark.parametrize("process", sorted(_PROCESS_FLOOR_MM))
def test_below_limit_fails_manufacturing_and_not_mechanics(process):
    floor = _PROCESS_FLOOR_MM[process]
    thin = audit_composition(guide(floor - 0.05), process=process)
    assert thin.badge == "audit-valid"
    assert thin.manufacturing_ready is False
    gate = thin.manufacturability_gate
    assert (gate["passed"], gate["geometry_passed"], gate["process_limits_passed"]) == (
        False,
        True,
        False,
    )
    assert misses(gate) == [
        (["left_blade"], floor - 0.05, floor),
        (["right_blade"], floor - 0.05, floor),
    ]
    assert sum("not manufacturing-ready" in w for w in thin.composition_warnings) >= 2

    at_limit = audit_composition(guide(floor), process=process)
    assert (at_limit.badge, at_limit.manufacturing_ready) == ("audit-valid", True)


def test_validate_route_reports_the_width_and_the_limit():
    d = post("validate", guide(0.5), process="fdm").json()
    assert (d["badge"], d["manufacturing_ready"]) == ("audit-valid", False)
    assert misses(d["manufacturability_gate"])[0] == (["left_blade"], 0.5, 0.8)
    assert "0.5 mm" in d["manufacturability_gate"]["failures"][0]["message"]
    assert post("validate", guide(0.5)).json()["manufacturing_ready"] is True  # wire EDM, 0.35 mm


def test_process_does_not_change_the_mechanical_result():
    results = [post("validate", guide(0.5), process=p).json() for p in sorted(_PROCESS_FLOOR_MM)]
    for key in ("badge", "coupled_signed_ratio", "max_sum_stress_mpa", "coupled_actuation_force_n"):
        assert len({r[key] for r in results}) == 1, key


def test_user_limits_replace_the_built_in_ones_in_both_directions():
    finer = post("validate", guide(0.5), process="fdm", min_feature_mm=0.45).json()
    assert finer["manufacturing_ready"] is True
    assert finer["manufacturability_gate"]["limits"] == {
        "min_feature_mm": 0.45,
        "min_slot_mm": 0.8,
        "custom": True,
    }
    coarser = post("validate", guide(1.0), process="fdm", min_feature_mm=1.2).json()
    assert coarser["manufacturing_ready"] is False
    assert misses(coarser["manufacturability_gate"])[0] == (["left_blade"], 1.0, 1.2)


@pytest.mark.parametrize("value", ["0", "-1", "11", "nan", "inf", "abc"])
def test_unusable_limits_are_refused(value):
    assert post("validate", guide(1.0), min_feature_mm=value).status_code == 422
    assert post("export/dxf", guide(1.0), min_slot_mm=value).status_code == 422


@pytest.mark.parametrize("value", [0, -1, 11, float("nan"), float("inf"), "0.5", True])
def test_resolve_limits_rejects(value):
    with pytest.raises(ValueError):
        resolve_limits("fdm", min_slot_mm=value)


def test_overlay_marks_the_thin_blades_and_follows_the_limits():
    r = post("manufacturability_overlay", guide(0.5), process="fdm")
    assert r.status_code == 200
    assert r.text.count('stroke="red"') == 2
    assert (
        post("manufacturability_overlay", guide(0.5), process="fdm", min_feature_mm=0.5).status_code
        == 204
    )


def test_min_slot_sets_the_slot_plate():
    comp = guide(1.0)
    widths = {}
    for slot in (None, 1.5, 3.0):
        _plate, report = refine_slot_plate(
            comp, process="fdm", limits=resolve_limits("fdm", None, slot)
        )
        widths[slot] = report["slot_width_mm"]
    assert widths[None] >= 0.8
    assert widths[3.0] == 3.0 and widths[1.5] == max(1.5, widths[None])


def test_a_narrow_gap_reports_its_width():
    from shapely.geometry import box

    from flexure_designer_gen3.builder import manufacturability_gate as mg

    comp = guide(1.0)
    ctx = mg._ctx_full(comp, "fdm")
    gap = box(30, 20, 30.4, 40)
    ctx = replace(
        ctx,
        plate_geom=box(0, 0, 70, 85).difference(gap),
        plate_report={"fusing_gaps": [gap.bounds]},
    )
    (failure,) = mg._check_min_gap(ctx)
    assert failure.check_id == "min_gap"
    assert failure.measured_mm == pytest.approx(0.4, abs=0.01)
    assert failure.limit_mm == 0.8


def test_geometry_failures_still_demote_the_badge():
    comp = guide(1.0)
    left = comp.modules[0]
    crossing = replace(left, instance_id="stray", x_mm=10.0, y_mm=30.0, rotation_deg=0.0)
    result = gate_manufacturability(replace(comp, modules=(*comp.modules, crossing)), "fdm")
    assert not result.geometry_passed and result.process_limits_passed


def test_plate_solver_stays_strict_unless_asked():
    comp = guide(0.5)
    assert _acquire_manufacturable_geometry(comp, "fdm") == (None, REASON_GEOMETRY_UNREALIZABLE)
    plate, reason = _acquire_manufacturable_geometry(comp, "fdm", enforce_limits=False)
    assert reason is None and plate.area > 0


# Call the solving routes directly because gmsh needs the main thread.
def test_plate_ratio_solves_the_drawn_part_and_names_the_misses():
    body = {"composition": composition_to_dict(guide(0.5)), "process": "fdm"}
    d = asyncio.run(server.builder_plate_ratio(body))
    assert d["ok"] is True and d["plate_ratio"] == pytest.approx(1.0, abs=0.1)
    assert misses({"failures": d["limit_failures"]})[0] == (["left_blade"], 0.5, 0.8)
    body["limits"] = {"min_feature_mm": 0.5}
    assert asyncio.run(server.builder_plate_ratio(body))["limit_failures"] == []


def test_viewer_and_modal_solve_the_drawn_part():
    comp = composition_to_dict(guide(0.5))
    d = asyncio.run(server.builder_realized_deformation({"composition": comp, "process": "fdm"}))
    assert "error" not in d and len(d["limit_failures"]) == 2
    m = asyncio.run(server.builder_modal(dict(comp), process="fdm"))
    assert m["ok"] is True and m["process"] == "fdm" and len(m["limit_failures"]) == 2


def test_bad_body_limits_are_refused():
    body = {"composition": composition_to_dict(guide(1.0)), "process": "fdm"}
    for limits in ([1], {"min_feature_mm": "x"}, {"min_slot_mm": 0}):
        assert (
            client.post("/api/builder/plate_ratio", json={**body, "limits": limits}).status_code
            == 422
        )


@pytest.mark.parametrize("fmt", ["dxf", "svg", "3mf", "print", "stl"])
def test_export_below_the_limits_succeeds_with_a_warning(fmt):
    r = post(f"export/{fmt}", guide(0.5), technique="slot_plate_fdm")
    assert r.status_code == 200 and r.content
    assert (
        "left_blade" in r.headers[WARNING]
        and "0.5 mm" in r.headers[WARNING]
        and "0.8 mm" in r.headers[WARNING]
    )
    assert WARNING not in post(f"export/{fmt}", guide(1.0), technique="slot_plate_fdm").headers
    assert (
        WARNING
        not in post(
            f"export/{fmt}", guide(0.5), technique="slot_plate_fdm", min_feature_mm=0.5
        ).headers
    )


def test_raw_export_uses_the_selected_process():
    assert WARNING in post("export/dxf", guide(0.5), technique="raw", process="fdm").headers
    assert (
        WARNING not in post("export/dxf", guide(0.5), technique="raw", process="wire_edm").headers
    )
    assert WARNING not in post("export/dxf", guide(0.5), technique="raw").headers


def test_wire_edm_skeleton_warns_about_its_slot():
    r = post("export/dxf", guide(0.5), technique="wire_edm", min_slot_mm=5)
    assert r.status_code == 200 and "minimum slot (5 mm)" in r.headers[WARNING]


def test_yield_uses_the_user_limits():
    comp = guide(0.5)
    built_in = tolerance_analysis(comp, "fdm", n_samples=10)
    assert built_in["yield_frac"] == 0.0 and built_in["fail_breakdown"]["min_feature"] == 10
    assert "gate" not in built_in["fail_breakdown"]
    own = tolerance_analysis(comp, "fdm", n_samples=10, limits=resolve_limits("fdm", 0.3))
    assert own["spec"]["min_feature_mm"] == 0.3 and "min_feature" not in own["fail_breakdown"]


def test_page_defaults_match_the_server():
    html = (ROOT / "src/flexure_designer_gen3/static/builder.html").read_text(encoding="utf-8")
    literal = re.search(r"const PROCESS_LIMIT_DEFAULTS = \{([^}]*)\}", html).group(1)
    assert {
        k.strip(): float(v) for k, v in (p.split(":") for p in literal.split(","))
    } == _PROCESS_FLOOR_MM


@pytest.mark.parametrize("fmt", ["dxf", "svg"])
@pytest.mark.parametrize("width", [0.5, 1.0])
def test_laser_review_matches_download_and_preserves_width_warnings(fmt, width):
    import io
    import xml.etree.ElementTree as ET

    import ezdxf

    r = post(f"export/{fmt}", guide(width), technique="slot_plate_laser")
    assert r.status_code == 200
    assert (WARNING in r.headers) == (width < 0.6)
    # This plate has one exterior. Count the actual closed contours in the file.
    if fmt == "dxf":
        model = ezdxf.read(io.StringIO(r.text)).modelspace()
        rings = sum(e.closed for e in model.query("LWPOLYLINE"))
    else:
        paths = ET.fromstring(r.content).findall(".//{*}path")
        rings = sum(path.attrib["d"].count("Z") for path in paths)
    assert rings > 1
    review = r.headers["X-Flexure-Laser-Review"]
    assert f"{rings - 1} internal contours" in review
    assert "No kerf compensation" in review and "lead-ins" in review


@pytest.mark.parametrize("technique", ["raw", "slot_plate_fdm", "slot_plate_edm"])
def test_other_outlines_do_not_get_laser_plate_notes(technique):
    r = post("export/dxf", guide(1.0), technique=technique, process="laser")
    assert r.status_code == 200
    assert "X-Flexure-Laser-Review" not in r.headers


@pytest.mark.parametrize("fmt", ["svg", "dxf"])
def test_laser_smallest_contour_uses_enclosed_area_and_plate_coordinates(monkeypatch, fmt):
    from shapely import MultiPolygon, Polygon, box

    # The triangle encloses 6 mm² but its bounding box is larger than the 8 mm² rectangle.
    left = Polygon(box(-10, 0, 0, 20).exterior, [box(-8, 3, -6, 7).exterior])
    right = Polygon(box(1, 0, 15, 20).exterior, [[(4, 2), (8, 2), (4, 5)]])
    plate = MultiPolygon([left, right])
    monkeypatch.setattr(server, "_builder_fab_geometry", lambda *_: plate)
    response = post(f"export/{fmt}", guide(1.0), technique="slot_plate_laser")
    assert response.status_code == 200
    note = response.headers["X-Flexure-Laser-Review"]
    assert "2 internal contours" in note
    assert "Smallest encloses 6 mm^2" in note
    assert "Cut bounds in plate XY (mm): (4, 2) to (8, 5)" in note
    if fmt == "svg":
        # The file mirrors Y about the center of the plate, unlike the review note.
        assert "M4.0000 18.0000 L8.0000 18.0000 L4.0000 15.0000" in response.text
    else:
        import io

        import ezdxf

        model = ezdxf.read(io.StringIO(response.text)).modelspace()
        rings = [Polygon(e.get_points("xy")) for e in model.query("LWPOLYLINE")]
        assert len(rings) == 4
        assert min(rings, key=lambda p: p.area).bounds == (4, 2, 8, 5)


def test_laser_review_omits_empty_detail_and_breaks_area_ties_by_bounds():
    from shapely import Polygon, box

    outer = box(0, 0, 20, 20)
    assert "Smallest" not in server._laser_review(outer)
    holes = [box(12, 4, 14, 6).exterior, box(2, 4, 4, 6).exterior]
    for order in (holes, holes[::-1]):
        assert "(2, 4) to (4, 6)" in server._laser_review(Polygon(outer.exterior, order))


@pytest.mark.parametrize("fmt", ["dxf", "svg"])
@pytest.mark.parametrize(("example", "count", "detail"), [
    ("plywood-parallel-guide-3mm", 6, "(21, 12) to (79, 102)"),
    ("printed-cross-pivot-petg", 7, "(30.007, 19.3) to (49.993, 29.293)"),
    ("indexer-wide", 4, "Only mounting holes."),
])
def test_laser_review_separates_frame_holes_from_other_cuts(fmt, example, count, detail):
    project = json.loads((ROOT / "examples" / f"{example}.flexure.json").read_text())
    comp = composition_from_dict(project["designs"][0]["data"]["composition"])
    response = post(f"export/{fmt}", comp, technique="slot_plate_laser")
    assert response.status_code == 200
    note = response.headers["X-Flexure-Laser-Review"]
    assert f"{count} internal contours" in note
    assert "Smallest (mounting hole)" in note
    assert "(2.4, 2.4) to (5.6, 5.6)" in note
    assert ("Smallest other cut" in note) == (count > 4)
    assert detail in note


def test_laser_review_uses_supplied_hole_geometry(monkeypatch):
    from shapely import Point, box

    from flexure_designer_gen3.builder.composition import MountingHole

    # Both cuts have the same diameter. Only the first is a declared mounting hole.
    hole = MountingHole(id="custom", x_mm=6, y_mm=7, diameter_mm=2)
    comp = replace(guide(1.0), mounting_holes=(hole,))
    plate = box(0, 0, 20, 20)
    for x in (6, 14):
        plate = plate.difference(Point(x, 7).buffer(1, quad_segs=32))
    monkeypatch.setattr(server, "_builder_fab_geometry", lambda *_: plate)
    response = post("export/dxf", comp, technique="slot_plate_laser")
    assert response.status_code == 200
    note = response.headers["X-Flexure-Laser-Review"]
    assert "Smallest (mounting hole)" in note and "(5, 6) to (7, 8)" in note
    assert "Smallest other cut" in note and "(13, 6) to (15, 8)" in note
