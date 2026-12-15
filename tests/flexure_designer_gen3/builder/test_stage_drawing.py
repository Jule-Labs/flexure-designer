import io
import xml.etree.ElementTree as ET

import ezdxf
import pytest
from shapely import affinity
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from flexure_designer_gen3.builder.stage_drawing import drawing_bytes, drawing_info


def test_stage_drawing_round_trips_nominal_world_coordinates():
    plate = box(0, 0, 20, 10)
    capsule = box(2, 4, 6, 5).buffer(0.5)
    circle = Point(14, 5).buffer(1.0)
    stage = affinity.translate(
        affinity.rotate(plate.difference(unary_union([capsule, circle])), 17),
        xoff=11.123456789,
        yoff=-30.987654321,
    )
    info = drawing_info(stage, 0.25)
    assert info["eligible"]
    assert info["warnings"] == []
    assert info["perimeter_count"] == 1
    assert info["hole_count"] == 2
    assert info["cut_profile_count"] == 3

    rings = [stage.exterior, *stage.interiors]
    starters = zip(info["starter_positions"], stage.interiors, strict=True)
    for index, (starter, interior) in enumerate(starters, 1):
        point = Point(starter["x_mm"], starter["y_mm"])
        assert starter["hole_index"] == index
        assert Polygon(interior).contains(point)
        assert interior.distance(point) == pytest.approx(starter["clearance_mm"])
        assert starter["clearance_mm"] >= 0.125
    assert len(info["starter_positions"]) == 2

    doc = ezdxf.read(io.StringIO(drawing_bytes(stage, 0.25, "dxf").decode()))
    assert doc.units == ezdxf.units.MM
    entities = list(doc.modelspace())
    assert len(entities) == 3
    for entity, ring in zip(entities, rings, strict=True):
        assert entity.dxftype() == "LWPOLYLINE"
        assert entity.closed
        assert entity.dxf.layer == "CUT"
        assert entity.get_points("xy") == list(ring.coords)[:-1]
        assert all(bulge == 0 for (bulge,) in entity.get_points("b"))

    svg = ET.fromstring(drawing_bytes(stage, 0.25, "svg"))
    x, y, width, height = map(float, svg.attrib["viewBox"].split())
    assert x < stage.bounds[0]
    assert y < -stage.bounds[3]
    assert float(svg.attrib["width"].removesuffix("mm")) == width
    assert float(svg.attrib["height"].removesuffix("mm")) == height
    (group,) = list(svg)
    assert group.attrib["id"] == "CUT"
    assert group.attrib["transform"] == "scale(1 -1)"
    assert len(group) == 3
    for path, ring in zip(group, rings, strict=True):
        commands = path.attrib["d"].split()
        assert commands[0] == "M"
        assert commands[-1] == "Z"
        points = [(float(x), float(y)) for x, y in zip(commands[1::3], commands[2::3], strict=True)]
        assert points == list(ring.coords)[:-1]


def test_stage_drawing_warns_about_sharp_internal_corners():
    stage = box(0, 0, 10, 10).difference(box(2, 2, 8, 8))
    info = drawing_info(stage, 0.25)
    assert info["eligible"]
    assert "internal radii" in info["warnings"][0]
    assert drawing_bytes(stage, 0.25, "svg")


@pytest.mark.parametrize(
    ("void", "message"),
    [
        (box(3, 3, 7, 3.2), "vanishes"),
        (box(3, 3, 7, 3.25), "vanishes"),
        (
            unary_union([box(2, 2, 4, 4), box(4, 2.9, 6, 3.1), box(6, 2, 8, 4)]),
            "disconnected access",
        ),
        (unary_union([box(2, 2, 4, 4), box(4, 2.9, 8, 3.1)]), "inaccessible"),
    ],
)
def test_stage_drawing_rejects_inaccessible_holes(void, message):
    stage = box(0, 0, 10, 10).difference(void)
    info = drawing_info(stage, 0.25)
    assert not info["eligible"]
    assert info["starter_positions"] == []
    with pytest.raises(ValueError, match=f"Hole 1.*{message}"):
        drawing_bytes(stage, 0.25, "dxf")


def test_stage_drawing_rejects_inaccessible_exterior_pocket():
    pocket = unary_union([box(3, 3, 7, 7), box(4.9, 7, 5.1, 11)])
    stage = box(0, 0, 10, 10).difference(pocket)
    assert len(stage.interiors) == 0
    assert not drawing_info(stage, 0.25)["eligible"]
    with pytest.raises(ValueError, match="Exterior profile.*disconnected access"):
        drawing_bytes(stage, 0.25, "svg")


@pytest.mark.parametrize("kerf", [0, -0.25, float("nan"), float("inf"), "bad", None])
def test_stage_drawing_rejects_invalid_kerf(kerf):
    with pytest.raises(ValueError, match="positive finite"):
        drawing_bytes(box(0, 0, 10, 10), kerf, "svg")


@pytest.mark.parametrize(
    "stage",
    [
        Polygon(),
        MultiPolygon([box(0, 0, 1, 1), box(2, 2, 3, 3)]),
        Polygon([(0, 0), (1, 1), (0, 1), (1, 0)]),
        Polygon([(0, 0, 0), (1, 0, 0), (0, 1, 1)]),
    ],
)
def test_stage_drawing_rejects_invalid_stage(stage):
    assert not drawing_info(stage, 0.25)["eligible"]
    with pytest.raises(ValueError):
        drawing_bytes(stage, 0.25, "svg")


def test_stage_drawing_rejects_touching_cut_profiles():
    plate = box(0, 0, 10, 10)
    touching_hole = Polygon([(0, 5), (3, 4), (3, 6)])
    stage = Polygon(plate.exterior, [touching_hole.exterior])
    assert stage.is_valid
    with pytest.raises(ValueError, match="Cut profiles touch"):
        drawing_bytes(stage, 0.25, "svg")


def test_stage_drawing_rejects_unknown_file_format():
    with pytest.raises(ValueError, match="Unknown drawing format"):
        drawing_bytes(box(0, 0, 10, 10), 0.25, "pdf")
