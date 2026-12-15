import csv
import json
from io import BytesIO, StringIO
from xml.etree import ElementTree
from zipfile import ZipFile

import ezdxf
import pytest
from shapely.geometry import Point, Polygon

from flexure_designer_gen3.builder.indexer import Cell, Request, profile, size
from flexure_designer_gen3.builder.indexer_pack import pack


@pytest.fixture
def report():
    request = Request()
    g = size(request)
    return {
        "passed": True,
        "family": request.family,
        "brief": request.brief.model_dump(),
        "geometry": g.model_dump(),
        "metrics": {
            "pitch_mm": 2.0,
            "effort_n": 7.99,
            "hold_n": 2.18,
            "stress_mpa": 588.3,
            "gap": {"min_gap_mm": 1.57},
        },
        "issues": [],
        "curve": [
            [-2.0, 0.0, 5.96, 0.0, 2.0],
            [0.0, 0.0, 0.0, 0.0, 0.0],
            [2.0, 0.0, 5.96, 2.0, 0.0],
        ],
    }


@pytest.mark.parametrize(("closed", "window_count"), [(True, 8), (False, 7)])
def test_dxf_and_threading_points_match_nominal_profile(report, closed, window_count):
    report["geometry"]["closed"] = closed
    outline, layout = profile(Cell(**report["geometry"]))

    with ZipFile(BytesIO(pack(report))) as archive:
        dxf = ezdxf.read(StringIO(archive.read("nominal-mm.dxf").decode()))
        recipe = json.loads(archive.read("recipe.json"))
        drawing = ElementTree.fromstring(archive.read("workshop-drawing.svg"))

    assert dxf.units == ezdxf.units.MM
    entities = list(dxf.modelspace())
    assert len(entities) == 1 + window_count
    assert all(p.dxftype() == "LWPOLYLINE" and p.closed and p.dxf.layer == "CUT" for p in entities)
    rings = [list(p.get_points("xy")) for p in entities]
    assert Polygon(rings[0], rings[1:]).equals_exact(outline, 1e-8)

    assert recipe["status"] == "nominal_research"
    assert recipe["report"]["layout"] == layout
    repeat = Request(**recipe["request"])
    assert repeat.geometry == Cell(**report["geometry"])
    windows = [Polygon(ring) for ring in outline.interiors]
    centres = recipe["illustrative_threading_centres_mm"]
    assert len(centres) == window_count
    used = set()
    svg_text = {text.strip() for text in drawing.itertext() if text.strip()}
    for i, site in enumerate(centres, start=1):
        mark = f"W{i:02d}"
        assert site["window"] == mark
        assert mark in svg_text
        point = Point(site["x_mm"], site["y_mm"])
        ids = [idx for idx, polygon in enumerate(windows) if polygon.contains(point)]
        assert len(ids) == 1
        assert ids[0] not in used
        used.add(ids[0])
        assert site["nearest_cut_edge_mm"] == pytest.approx(point.distance(outline.boundary))

    assert drawing.attrib["width"] == "210mm"
    assert drawing.attrib["height"] == "297mm"
    assert "Clamp both outside edges" in svg_text
    assert "Drive land · vertical in-plane hand load" in svg_text
    ns = {"s": "http://www.w3.org/2000/svg"}
    marks = drawing.findall(".//s:g[@id='leaf-locations']/s:circle", ns)
    assert len(marks) == 8
    left, bottom, right, top = outline.bounds
    scale = min(1.0, 142 / (right - left), 102 / (top - bottom))
    for mark in marks:
        x = (float(mark.attrib["cx"]) - 110) / scale + (left + right) / 2
        y = (109 - float(mark.attrib["cy"])) / scale + (bottom + top) / 2
        assert outline.contains(Point(x, y))


def test_pack_measurement_handoff_and_evidence_labels(report):
    with ZipFile(BytesIO(pack(report))) as archive:
        assert set(archive.namelist()) == {
            "nominal-mm.dxf",
            "workshop-drawing.svg",
            "recipe.json",
            "trace.csv",
            "measurement-template.csv",
            "shop-checklist.txt",
        }
        recipe = json.loads(archive.read("recipe.json"))
        trace = list(csv.reader(StringIO(archive.read("trace.csv").decode())))
        template = list(csv.reader(StringIO(archive.read("measurement-template.csv").decode())))
        checklist = archive.read("shop-checklist.txt").decode()
        assert "Beam model only" in archive.read("workshop-drawing.svg").decode()

    assert recipe["evidence"] == "Beam model only"
    assert "plate_check" not in recipe["report"]
    assert trace[0] == ["travel_mm", "force_n", "energy_mj", "a_mm", "z_mm"]
    assert [[float(x) for x in row] for row in trace[1:]] == report["curve"]
    assert template[0] == ["travel_mm", "force_n"]
    assert len(template) == 22
    assert all(force == "" for _, force in template[1:])
    travel = [float(position) for position, _ in template[1:]]
    assert travel == sorted(set(travel))
    assert (travel[0], travel[10], travel[-1]) == (-2.0, 0.0, 2.0)
    assert "Measure the two legs from zero" in checklist
    assert "Positive travel and applied force\n   both point down" in checklist


def test_pack_gates_beam_and_plate_and_records_supplied_comparison(report):
    with pytest.raises(ValueError, match="passing beam report"):
        pack({"passed": False})
    failed = {"passed": False, "reason": "Branch interrupted."}
    with pytest.raises(ValueError, match="plate comparison must pass"):
        pack(report, failed)
    with pytest.raises(ValueError, match="plate comparison must pass"):
        pack({**report, "plate_check": failed})

    comparison = {"passed": True, "reason": "Agreement achieved.", "levels": [{"nodes": 12000}]}
    with ZipFile(BytesIO(pack(report, comparison))) as archive:
        recipe = json.loads(archive.read("recipe.json"))
        assert recipe["report"]["plate_check"] == comparison
        assert "nonlinear plate comparison" in archive.read("workshop-drawing.svg").decode()
        checklist = " ".join(archive.read("shop-checklist.txt").decode().split())
        assert comparison["reason"] in checklist
