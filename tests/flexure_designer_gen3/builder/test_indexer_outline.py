import json
from dataclasses import dataclass

import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon

from flexure_designer_gen3.builder.indexer_outline import build, clearance, pose


@dataclass
class Dimensions:
    span_mm: float = 55.0
    rise_mm: float = 1.4
    blade_t_mm: float = 0.35
    shuttle_mm: float = 6.0
    spacing_mm: float = 10.0
    gap_mm: float = 6.0
    rail_mm: float = 6.0
    frame_mm: float = 4.0


def shape(g, q=0.0):
    u = np.linspace(0.0, 1.0, 33)
    return np.column_stack((u * g.span_mm / 2, u * (g.rise_mm - q) + 0.1 * np.sin(2 * np.pi * u)))


def test_build_produces_one_plate_with_closed_moving_window():
    g = Dimensions()
    plate, info = build(g, shape(g))

    assert isinstance(plate, Polygon) and plate.is_valid
    assert len(plate.interiors) == 8
    assert plate.bounds == pytest.approx((-46.5, -70.4, 46.5, 14.4))
    assert info["fixed_x_mm"] == pytest.approx(46.5)
    assert info["width_mm"] == pytest.approx(93.0)
    assert info["height_mm"] == pytest.approx(84.8)
    assert info["fork_crossbar_bounds_mm"] == pytest.approx([-36.5, -22, 36.5, -16])
    assert info["fork_lower_tie_bounds_mm"] == pytest.approx([-36.5, -60.4, 36.5, -54.4])
    assert info["drive_xy"] == pytest.approx([0.0, -45.4])
    assert info["drive_bounds_mm"] == pytest.approx([-3.0, -48.4, 3.0, -42.4])
    assert info["tip_mid_spacing_mm"] == pytest.approx(30.8)
    assert info["drive_offset_mm"] == pytest.approx(11.0)
    assert plate.contains(Point(*info["drive_xy"]))
    assert plate.contains(Point(0, -57))
    assert not plate.covers(Point(0, -51))
    json.dumps(info, allow_nan=False)

    # Gmsh consumes these rings as straight mesh edges.
    for ring in (plate.exterior, *plate.interiors):
        lengths = np.linalg.norm(np.diff(ring.coords, axis=0), axis=1)
        assert lengths.min() > 0.1


def test_pose_keeps_all_four_rows_seated_as_fork_and_output_translate():
    g = Dimensions()
    a, z = 1.4, 0.6
    drawn = pose(g, a, z, shape(g, a), shape(g, z))
    json.dumps(drawn, allow_nan=False)
    assert {p["group"] for p in drawn} == {"fixed", "fork", "output", "a", "b"}
    polygons = {p["name"]: Polygon(p["polygon"], p["holes"]) for p in drawn}

    assert polygons["fixed frame"].bounds == pytest.approx((-46.5, -70.4, 46.5, 14.4))
    assert polygons["fork lower tie"].bounds == pytest.approx((-36.5, -61.8, 36.5, -55.8))
    assert polygons["B output shuttle"].bounds == pytest.approx((-3.0, -49.2, 3.0, -27.2))
    for cell in ("A", "B"):
        for row, offset in (("upper", 0), ("lower", g.spacing_mm)):
            for side, sign in (("left", -1), ("right", 1)):
                leaf = polygons[f"{cell} {row} {side} leaf"]
                if cell == "A":
                    root, tip = -offset, -offset + g.rise_mm - a
                    mount, shuttle = f"A {row} {side} mount", "A shuttle"
                else:
                    root = -28 - a - offset
                    tip = root - g.rise_mm + z
                    mount, shuttle = f"{side} fork rail", "B output shuttle"
                for x, y, body in ((30.5, root, mount), (3.0, tip, shuttle)):
                    contact = leaf.intersection(LineString([(sign * x, -60), (sign * x, 10)]))
                    assert contact.centroid.y == pytest.approx(y)
                    assert leaf.intersection(polygons[body]).area > 0


@pytest.mark.parametrize(
    ("a", "z", "gap", "pair"),
    [
        (0.0, -5.85, 0.15, "fork lower tie and B output shuttle"),
        (0.0, -6.1, 0.0, "fork lower tie and B output shuttle"),
        (6.1, 0.0, 0.0, "fixed frame and fork lower tie"),
        (0.0, 5.0, 0.0, "fork crossbar and B output shuttle"),
        (-3.6, 0.0, 0.0, "A lower left mount and fork crossbar"),
    ],
)
def test_clearance_tracks_the_limiting_sample_and_bodies(a, z, gap, pair):
    g = Dimensions()
    rest = shape(g)
    report = clearance(g, [(0, 0, rest, rest), (a, z, shape(g, a), shape(g, z))])

    assert report["samples"] == 2
    assert report["min_gap_mm"] == pytest.approx(gap)
    assert report["at_mm"] == pytest.approx(a - z)
    assert report["pair"] == pair


def test_leaf_seats_do_not_hide_contact_with_the_fork_crossbar():
    g = Dimensions()
    interfering = np.array([[0, 0], [g.span_mm / 4, -8], [g.span_mm / 2, g.rise_mm]])
    result = clearance(g, [(0, 0, interfering, shape(g))])

    assert result["min_gap_mm"] == 0.0
    assert result["pair"] == "fork crossbar and A lower left leaf"
    with pytest.raises(ValueError, match="unintended contact"):
        build(g, interfering)


def test_fork_rail_contact_outside_the_root_seat_is_reported():
    g = Dimensions()
    interfering = np.array([[0, 0], [0.07, 1.0], [g.span_mm / 2, g.rise_mm]])
    result = clearance(g, [(0, 0, shape(g), interfering)])

    assert result["min_gap_mm"] == 0.0
    assert result["pair"] == "left fork rail and B upper left leaf"


def test_rejects_unsampled_clearance_and_inconsistent_shape_endpoints():
    g = Dimensions()
    rest = shape(g)
    with pytest.raises(ValueError, match="at least one sampled pose"):
        clearance(g, [])
    with pytest.raises(ValueError, match="displaced tip"):
        pose(g, 0, 1, rest, rest)
