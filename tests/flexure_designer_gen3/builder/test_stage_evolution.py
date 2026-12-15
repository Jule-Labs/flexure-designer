"""Mechanism edits, amplification targets and differential piezo gap readout."""

from dataclasses import replace

import numpy as np
import pytest
from shapely import Point

from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_evolution import edits, topology
from flexure_designer_gen3.builder.stage_fea import _seat_skew
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import (
    _evaluate,
    failures,
    families,
    identifier,
    search,
)


def test_branch_and_guide_edits_change_real_load_paths():
    spec = StageSpec(max_spread=25)
    parent = Pattern("mirror", 25.44, 0.45, 2, 7.78, 15.99, 0.22, 0.2, 0.26)
    variants = [child for child, _ in edits(spec, parent, families(spec))]
    assert len({topology(p) for p in variants + [parent]}) == 5
    for p in variants:
        layout = build(spec, p)
        assert layout.polygon.is_valid
        assert layout.polygon.geom_type == "Polygon"
        assert ("left input arm" in layout.bodies) == (p.family == "mirror")
        assert ("left floating return" in layout.bodies) == p.nested
        assert all(n.fixed == (n.y_mm == 0) for n in layout.model.nodes)
    # First-generation project files remain selectable when the result survives.
    assert identifier(spec, replace(parent, end_web=0.32)) == "327ac63a500e5c1c8a2d"


def test_nested_direct_guide_has_intermediate_motion_and_no_invented_clamps():
    spec = StageSpec(height=60, ratio=1, stroke=0.5, max_force=30, guidance="nested")
    p = Pattern("guide", 25, 0.45, nested=True)
    layout = build(spec, p)
    beam = _evaluate(spec, layout, nonlinear=True)
    assert not failures(spec, beam)
    assert beam["travel_mm"] == pytest.approx(0.5, rel=0.005)
    for side in ("left", "right"):
        link = layout.bodies[side + " floating return"]
        assert link.disjoint(layout.bodies["rail"])
        assert link.disjoint(layout.bodies["base"])
        names = [n.name for n in layout.model.nodes if link.contains(Point(n.x_mm, n.y_mm))]
        assert names
        assert all(0.20 < beam["displacement"][name][1] < 0.30 for name in names)
    assert not list(edits(spec, p, families(spec)))


def test_gain_tolerance_uses_displayed_gain_and_direction():
    spec = StageSpec(ratio=1 / 3, tolerance=10)
    r = {"force": 1, "cross": 6, "drift": 0, "tilt": 0, "bow": 0}
    assert failures(spec, dict(r, ratio=1 / 2.71)) == []
    assert failures(spec, dict(r, ratio=1 / 3.32)) == ["ratio"]
    assert failures(spec, dict(r, ratio=-1 / 3)) == ["ratio"]


def test_reject_incompatible_stack_and_nested_settings():
    with pytest.raises(ValueError, match="internal piezo"):
        families(StageSpec(family="transverse"))
    with pytest.raises(ValueError, match="Nested"):
        families(StageSpec(family="double", guidance="nested"))
    with pytest.raises(ValueError, match="height"):
        search(StageSpec(family="double", height=52))


@pytest.mark.parametrize("axis", [0, 1])
def test_gap_readout_interpolates_quadratic_seat_edges_and_ignores_common_tilt(axis):
    # Two opposing right triangles with 6 mm long edges. The pocket corners
    # are a millimetre in from either end of each boundary edge.
    xy = np.array(
        [
            [0, 0],
            [6, 0],
            [0, -1],
            [3, 0],
            [3, -0.5],
            [0, -0.5],
            [0, 5],
            [6, 5],
            [0, 6],
            [3, 5],
            [3, 5.5],
            [0, 5.5],
        ],
        dtype=float,
    )
    points = xy if axis == 1 else xy[:, ::-1]
    bounds = (1, 0, 5, 5) if axis == 1 else (0, 1, 5, 5)
    u = np.zeros_like(points)
    u[:, axis] = xy[:, 0] * 0.002
    mesh = np.arange(12).reshape(2, 6)
    assert _seat_skew(points, mesh, bounds, axis, u) == pytest.approx(0)
    u[6:, axis] += xy[6:, 0] ** 2 * 1e-4
    assert _seat_skew(points, mesh, bounds, axis, u) == pytest.approx(2.4)


@pytest.mark.slow
def test_search_guides_both_stack_seats_and_plate_confirms_skew():
    spec = StageSpec(
        width=60,
        height=130,
        fixed="left",
        ratio=0.5,
        drive="piezo",
        stroke=0.02,
        stack_length=30,
        max_force=100,
        max_spread=40,
        max_seat_skew=1,
        family="transverse",
    )
    result, patterns = search(spec)
    assert result["evolution"]["structural_trials"] > 0
    best = result["candidates"][0]
    assert best["architecture"]["guided_seats"] and not best["failed"]
    assert best["architecture"]["axis"] == "x"
    x, y, X, Y = best["stack"]
    assert (X - x, Y - y) == pytest.approx((6, 30))
    pattern = patterns[best["id"]]
    unguided = build(spec, replace(pattern, coupler=0.0))
    before = _evaluate(spec, unguided, nonlinear=True)
    assert "seat_skew" in failures(spec, before)
    assert before["seat_skew"] > 10 * best["beam"]["seat_skew"]
    checked = isolated_check(spec, pattern)
    assert checked["converged"] and not checked["failed"]
    assert checked["plate"]["seat_skew"] < spec.max_seat_skew
    assert 0.035 < checked["plate"]["travel_mm"] < 0.045
