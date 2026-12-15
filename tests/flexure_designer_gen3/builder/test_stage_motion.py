"""Clearance controls with prescribed T6 boundary motion and known gaps."""

import json
from itertools import pairwise

import numpy as np
import pytest
from shapely import box

from flexure_designer_gen3.builder.stage_motion import motion_report


def _t6_mesh(polygon, xs=(0, 1), ys=(0, 1)):
    """Split covered rectangular cells into two quadratic triangles."""
    nodes = {}
    triangles = []
    for x0, x1 in pairwise(xs):
        for y0, y1 in pairwise(ys):
            if not polygon.covers(box(x0, y0, x1, y1)):
                continue
            for corners in (
                ((x0, y0), (x1, y0), (x1, y1)),
                ((x0, y0), (x1, y1), (x0, y1)),
            ):
                midpoints = tuple(
                    ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    for a, b in zip(corners, (*corners[1:], corners[0]), strict=True)
                )
                ids = [nodes.setdefault(xy, len(nodes)) for xy in (*corners, *midpoints)]
                triangles.append(ids)
    return np.array(list(nodes)), np.array(triangles)


@pytest.mark.parametrize("direction", [-1, 1])
def test_reserved_space_collision_clears_at_both_ends(direction):
    plate = box(0, 0, 1, 1)
    points, conn = _t6_mesh(plate)
    stroke = np.broadcast_to([4 * direction, 0], points.shape)
    zone = box(2.1, 0.3, 2.4, 0.7)
    result = motion_report(plate, points, conn, stroke, zones=(zone,))
    assert result["status"] == "collision"
    assert result["kind"] == "keepout"
    assert result["obstacle_index"] == 0
    assert result["gap_mm"] == 0
    assert 0.25 < direction * result["fraction"] < 0.625
    assert result["collision_fractions"]
    assert all(0.25 < direction * t < 0.625 for t in result["collision_fractions"])
    assert {-1.0, 0.0, 1.0} <= set(result["samples"])
    assert 2.1 <= result["xy"][0] <= 2.4
    json.dumps(result, allow_nan=False)


def test_clear_control_reports_closest_position_with_load_offset():
    plate = box(0, 0, 1, 1)
    points, conn = _t6_mesh(plate)
    stroke = np.broadcast_to([4, 0], points.shape)
    zone = box(2.1, 1.5, 2.4, 1.8)
    offset = np.broadcast_to([0, 0.2], points.shape)
    result = motion_report(plate, points, conn, stroke, zones=(zone,), offset=offset)
    assert result["status"] == "clear"
    assert result["kind"] == "keepout"
    assert result["gap_mm"] == pytest.approx(0.3)
    assert 0.25 < result["fraction"] < 0.625
    assert result["xy"][1] == pytest.approx(1.35)


def test_mid_edge_displacement_can_reach_an_obstacle():
    plate = box(0, 0, 1, 1)
    points, conn = _t6_mesh(plate)
    stroke = np.zeros_like(points, dtype=float)
    stroke[(points == [0.5, 1]).all(axis=1), 1] = 0.4
    zone = box(0.45, 1.31, 0.55, 1.38)
    result = motion_report(plate, points, conn, stroke, zones=(zone,))
    assert result["status"] == "collision"
    assert result["kind"] == "keepout"
    assert 0.75 < result["fraction"] < 1


def test_clearance_below_boundary_approximation_error_is_unresolved():
    plate = box(0, 0, 1, 1)
    points, conn = _t6_mesh(plate)
    stroke = np.zeros_like(points, dtype=float)
    stroke[(points == [0.5, 1]).all(axis=1), 1] = 0.21
    zone = box(0.499, 1.2101, 0.501, 1.3)
    result = motion_report(plate, points, conn, stroke, zones=(zone,))
    assert result["status"] == "unresolved"
    assert "approximation error" in result["reason"]
    assert 0 < result["gap_mm"] < 0.0005
    assert result["fraction"] == 1


def test_self_gap_uses_opposing_faces_of_the_open_slot():
    plate = box(0, 0, 10, 12).difference(box(2, 2, 8, 6))
    points, conn = _t6_mesh(plate, xs=(0, 2, 4, 6, 8, 10), ys=(0, 2, 6, 12))
    stroke = np.zeros_like(points, dtype=float)
    stroke[:, 1] = np.interp(points[:, 1], [2, 6, 12], [0, -0.75, 0])
    result = motion_report(plate, points, conn, stroke)
    assert result["status"] == "clear"
    assert result["kind"] == "self"
    assert result["gap_mm"] == pytest.approx(3.25)
    assert result["fraction"] == 1
    assert result["xy"][1] == pytest.approx(3.625)
    result = motion_report(plate, points, conn, 5.5 * stroke)
    assert result["status"] == "collision"
    assert result["kind"] == "self"
    assert result["gap_mm"] == 0
    assert result["fraction"] > 0.9


def test_pocket_tracks_intentional_seat_contacts_and_checks_its_sides():
    plate = box(0, 0, 10, 8).difference(box(2, 2, 8, 6))
    points, conn = _t6_mesh(plate, xs=(0, 2, 4, 6, 8, 10), ys=(0, 2, 3, 5, 6, 8))
    pocket = box(2, 3, 8, 5)
    stroke = np.zeros_like(points, dtype=float)
    stroke[:, 0] = 0.05 * (points[:, 0] - 5)
    vertical = np.interp(points[:, 1], [2, 6, 8], [0, 1, 0])
    vertical *= np.interp(points[:, 0], [2, 4, 6, 8], [0, 1, 1, 0])
    stroke[:, 1] = 0.5 * vertical
    result = motion_report(plate, points, conn, stroke, pockets=(pocket,))
    assert result["status"] == "clear"
    assert result["kind"] == "pocket"
    assert result["gap_mm"] == pytest.approx(0.5)
    assert result["fraction"] == -1
    stroke[:, 1] = 1.2 * vertical
    result = motion_report(plate, points, conn, stroke, pockets=(pocket,))
    assert result["status"] == "collision"
    assert result["kind"] == "pocket"
    assert result["gap_mm"] == 0
    assert result["fraction"] < -0.8


def test_seated_stack_can_reach_a_keepout_even_when_plate_clears():
    plate = box(0, 0, 10, 8).difference(box(2, 2, 8, 6))
    points, conn = _t6_mesh(plate, xs=(0, 2, 4, 6, 8, 10), ys=(0, 2, 3, 5, 6, 8))
    stroke = np.broadcast_to([0.0, 0.4], points.shape)
    zone = box(4, 5.25, 6, 5.35)
    assert motion_report(plate, points, conn, stroke, zones=(zone,))["status"] == "clear"
    result = motion_report(plate, points, conn, stroke, (zone,), (box(2, 3, 8, 5),))
    assert result["status"] == "collision"
    assert result["kind"] == "stack-zone"
    assert result["fraction"] == pytest.approx(0.625)


def test_unresolved_motion_does_not_pass():
    plate = box(0, 0, 1, 1)
    points, conn = _t6_mesh(plate)
    result = motion_report(plate, points, conn, None)
    assert result["status"] == "unresolved"
    assert "motion solution" in result["reason"]
    assert result["gap_mm"] is None
    assert result["fraction"] is None
    assert not result["samples"]
    json.dumps(result, allow_nan=False)
