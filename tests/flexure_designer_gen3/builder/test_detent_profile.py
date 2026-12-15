"""The cut profile and stroke check share a physical layout."""

import io
from dataclasses import dataclass, replace
from math import hypot

import ezdxf
import pytest
from shapely.geometry import LineString, Point

from flexure_designer_gen3.builder.detent import Pair
from flexure_designer_gen3.builder.detent_profile import build_profile, check_clearance
from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes


@dataclass(frozen=True)
class Layout:
    spacing_mm: float = 7
    shuttle_mm: float = 6
    opening_mm: float = 12
    margin_mm: float = 6
    frame_mm: float = 4
    clearance_mm: float = 0.4


GEOMETRY = Pair(
    span_mm=60, rise_mm=2.1, blade_t_mm=0.85, depth_mm=1.5, spring_n_mm=28, preload_n=102
)


def test_as_cut_profile_has_rectangular_frame_seven_windows_and_exact_leaf_width():
    profile = build_profile(GEOMETRY, Layout())
    assert profile.is_valid
    assert len(profile.interiors) == 7
    assert profile.bounds == pytest.approx((-37, -26.1, 37, 26.1))
    for sign in (-1, 1):
        assert profile.contains(Point(0, sign * 6.01))
        assert not profile.covers(Point(0, sign * 5.99))
        assert profile.contains(Point(0, sign * 14.99))
        assert not profile.covers(Point(0, sign * 15.01))

    # Cross the top inner right leaf halfway between its rail and its shuttle.
    length = hypot(30, 2.1)
    nx, ny = -2.1 / length, 30 / length
    cross = LineString([(18 - nx, 8.05 - ny), (18 + nx, 8.05 + ny)])
    assert profile.intersection(cross).length == pytest.approx(GEOMETRY.blade_t_mm)


def test_profile_exports_one_closed_outline_and_seven_closed_windows_in_mm():
    profile = build_profile(GEOMETRY, Layout())
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(profile).decode("utf-8")))
    assert doc.units == ezdxf.units.MM
    paths = list(doc.modelspace())
    assert len(paths) == 8
    assert all(
        path.dxftype() == "LWPOLYLINE" and path.closed and path.dxf.layer == "CUT" for path in paths
    )


def test_motion_reports_the_end_of_stroke_contact_with_a_frame_rail():
    # The larger deflection (q=2.8) occurs at the positive travel endpoint
    # and advances the bottom shuttle toward its horizontal frame rail.
    curve = [[-1.0, 0, 1.3], [0, 0, 1.0], [1.0, 0, 1.8]]
    shapes = [
        [0, [[0, 0], [15, 1.05], [30, 2.1]]],
        [3, [[0, 0], [15, -0.45], [30, -0.9]]],
    ]
    layout = Layout()
    result = check_clearance(GEOMETRY, layout, curve, shapes)
    assert result["samples"] == 4
    assert result["passed"]
    assert result["at_y_mm"] == pytest.approx(1.0)
    assert result["min_gap_mm"] == pytest.approx(4.3)
    assert result["pair"] == "bottom frame rail and bottom shuttle"

    tight = replace(layout, margin_mm=1.5)
    assert build_profile(GEOMETRY, tight).is_valid
    result = check_clearance(GEOMETRY, tight, curve, shapes)
    assert not result["passed"]
    assert result["min_gap_mm"] == 0
    assert result["at_y_mm"] == pytest.approx(1.0)
    assert result["pair"] == "bottom frame rail and bottom shuttle"


def test_profile_rejects_unintended_contact_between_leaves():
    with pytest.raises(ValueError, match="unintended contact.*leaf"):
        build_profile(GEOMETRY, Layout(spacing_mm=0.5))


def test_clearance_checks_the_interpolated_leaf_between_its_seats():
    curve = [[-1.0, 0, 1.3], [0, 0, 1.0], [1.0, 0, 1.8]]
    shapes = [
        [0, [[0, 0], [15, 1.05], [30, 2.1]]],
        [3, [[0, 0], [15, -6.2], [30, -0.9]]],
    ]
    result = check_clearance(GEOMETRY, Layout(), curve, shapes)
    assert not result["passed"]
    assert result["min_gap_mm"] == 0
    assert result["at_y_mm"] == pytest.approx(1.0)
    assert "bottom frame rail" in result["pair"] and "bottom outer" in result["pair"]


def test_clearance_without_motion_evidence_fails_closed():
    result = check_clearance(GEOMETRY, Layout(), [], [])
    assert not result["passed"]
    assert result["samples"] == 0
    assert result["min_gap_mm"] is None
