"""Geometry and signed transfer checks for the transverse piezo stage."""

from dataclasses import replace
from random import Random

import pytest
from shapely import LineString, box

from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import _evaluate
from flexure_designer_gen3.builder.stage_transverse import seeds

SPEC = StageSpec(
    width=130,
    height=60,
    family="transverse",
    drive="piezo",
    ratio=1 / 3,
    stroke=0.02,
    stack_length=30,
    max_spread=35,
)
CRANKS = Pattern("transverse", 29.058, 0.43, 2, 4.65, 41.618, 0.461, 0.343)


def test_transverse_connected_plate_and_moving_stack_faces():
    layout = build(SPEC, CRANKS)
    assert layout.polygon.is_valid and layout.polygon.geom_type == "Polygon"
    assert layout.polygon.bounds == (0, 0, *SPEC.size)
    assert layout.bodies["base"].covers(LineString([(0, 0), (130, 0)]))
    assert layout.bodies["rail"].covers(LineString([(0, 60), (130, 60)]))
    assert layout.stack == pytest.approx((50, 8.65, 80, 14.65))
    pocket = box(*layout.stack)
    assert layout.polygon.intersection(pocket).area == pytest.approx(0)
    assert pocket.intersection(layout.bodies["left crank"]).length == SPEC.stack_width
    assert pocket.intersection(layout.bodies["right crank"]).length == SPEC.stack_width
    assert layout.drive_axis == "x"
    assert layout.position(layout.reaction) == pytest.approx((49, 11.65))
    assert layout.position(layout.drive) == pytest.approx((81, 11.65))

    raised = build(SPEC.model_copy(update={"stack_width": 9}), replace(CRANKS, split=8))
    assert raised.stack == pytest.approx((50, 10.5, 80, 19.5))
    assert raised.polygon.intersection(box(*raised.stack)).area == pytest.approx(0)


def test_transverse_amplifies_relative_horizontal_stack_motion():
    layout = build(SPEC, CRANKS)
    forward = _evaluate(SPEC, layout, nonlinear=True)
    reverse = _evaluate(SPEC, layout, nonlinear=True, reverse=True)
    for sign, result in ((1, forward), (-1, reverse)):
        assert result["input_mm"] + result["force"] / SPEC.stack_k == pytest.approx(
            sign * SPEC.stroke
        )
        assert result["ratio"] == pytest.approx(SPEC.ratio, rel=0.10)
        assert 0.054 < sign * result["travel_mm"] < 0.067
        assert sign * result["displacement"][layout.drive][0] > 0
        assert sign * result["displacement"][layout.reaction][0] < 0
        assert result["spread"] < SPEC.max_spread
    assert abs(forward["tilt"]) < 0.1


def test_transverse_guided_seats_reduce_skew_and_keep_amplification():
    spec = SPEC.model_copy(update={"max_force": 100, "max_spread": 40})
    layout = build(spec, replace(CRANKS, coupler=0.3))
    pocket = box(*layout.stack)
    assert layout.polygon.is_valid and layout.polygon.geom_type == "Polygon"
    assert pocket.intersection(layout.polygon).area == pytest.approx(0)
    for side in ("left", "right"):
        seat = layout.bodies[f"{side} seat"]
        crank = layout.bodies[f"{side} crank"]
        assert seat.bounds[2] - seat.bounds[0] == pytest.approx(10)
        assert pocket.intersection(seat).length == spec.stack_width
        assert pocket.disjoint(crank)
        assert seat.distance(crank) > 0.49

    guided = _evaluate(spec, layout, nonlinear=True)
    direct = _evaluate(spec, build(spec, CRANKS), nonlinear=True)
    assert guided["travel_mm"] > 2 * spec.stroke
    assert 0 < guided["force"] < spec.preload
    assert guided["spread"] < spec.max_spread
    assert guided["seat_skew"] < direct["seat_skew"] / 10


def test_transverse_seeds_cover_two_guide_counts_and_multiple_seat_heights():
    population = list(seeds(SPEC, Random(0)))
    assert {pattern.rows for pattern in population} == {1, 2}
    layouts = [build(SPEC, pattern) for pattern in population]
    heights = {layout.position(layout.drive)[1] for layout in layouts}
    assert len(heights) > 2
    with pytest.raises(ValueError, match="requires a piezo"):
        build(SPEC.model_copy(update={"drive": "external"}), CRANKS)
    with pytest.raises(ValueError, match="stack is too long"):
        build(SPEC.model_copy(update={"stack_length": 110}), CRANKS)
