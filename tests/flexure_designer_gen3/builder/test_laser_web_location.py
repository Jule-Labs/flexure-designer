"""Location of the narrowest web between distinct laser cut loops."""

import json
from pathlib import Path
from xml.etree import ElementTree

import pytest
from shapely.geometry import Polygon, box

from flexure_designer_gen3.builder.fabrication import closest_cut_loops, minimum_web_between_loops
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.process_limits import resolve_limits
from flexure_designer_gen3.builder.studio import Selection


def test_frame_web_in_plate_coordinates():
    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["spec"]["holes"] = [{"x": 1.1, "y": 5, "diameter": 2}]
    comp = Selection(spec=saved["spec"], **saved["size"]).build()
    result = gate_manufacturability(comp, process="laser")
    failure = next(f for f in result.failures if f.check_id == "min_web")
    assert failure.measured_mm == pytest.approx(0.1)
    assert failure.limit_mm == 0.6
    assert failure.to_dict()["bbox_mm"] == pytest.approx((0, 5, 0.1, 5))
    assert "(0.1, 5)" in failure.message and "(0, 5)" in failure.message

    # The hole is outside the assembly. SVG flips y across the 90 mm plate.
    svg = ElementTree.fromstring(result.overlay_svg)
    left, top, width, height = map(float, svg.get("viewBox").split())
    mark = svg.find(".//{*}rect[@stroke='red']")
    x = float(mark.get("x")) + float(mark.get("width")) / 2
    y = float(mark.get("y")) + float(mark.get("height")) / 2
    assert (x, y) == pytest.approx((0.05, 85))
    assert left < x < left + width and top < y < top + height

    limits = resolve_limits("laser", min_feature_mm=0.1)
    allowed = gate_manufacturability(comp, process="laser", limits=limits)
    assert all(f.check_id != "min_web" for f in allowed.failures)


def test_closest_loops_include_tied_interior_pairs():
    frame = box(0, 0, 20, 20)
    assert minimum_web_between_loops(frame) is None
    holes = [box(x, 5, x + 1, 6).exterior for x in (4, 5.25, 6.5)]
    plate = Polygon(frame.exterior, holes)
    width, first, second = closest_cut_loops(plate)
    assert width == minimum_web_between_loops(plate) == 0.25
    assert first.distance(second) == width
