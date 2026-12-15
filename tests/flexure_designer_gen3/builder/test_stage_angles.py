"""Integration checks for angle exploration on the same connected plate."""

from dataclasses import replace
from math import cos, dist, radians

import pytest
from shapely import LineString, Polygon

from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_evolution import topology
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import (
    _evaluate,
    families,
    identifier,
    search,
)


def pair(**settings):
    return StageSpec(
        family="inclined",
        drive="piezo",
        height=60,
        stroke=0.02,
        ratio=0.5,
        max_force=100,
        stack_length=30,
        **settings,
    )


@pytest.mark.parametrize("angle", [0, 15, 45, 60, 70, 75])
def test_pair_seats_and_beams_inside_physical_outline(angle):
    spec = pair()
    layout = build(spec, Pattern("inclined", 36, 0.45, stack_angle=angle))
    assert len(layout.actuators) == 2
    assert layout.polygon.is_valid
    left, right = layout.actuators
    assert left.axis[0] == -right.axis[0]
    assert left.axis[1] == pytest.approx(cos(radians(angle)))
    for stack in layout.actuators:
        a, b, c, d = stack.corners
        assert dist(a, b) == pytest.approx(spec.stack_length)
        assert dist(b, c) == pytest.approx(spec.stack_width)
        assert layout.polygon.intersection(Polygon(stack.corners)).area < 1e-5
        for line, body in (([a, d], "base"), ([b, c], "rail")):
            assert layout.bodies[body].buffer(1e-6).covers(LineString(line))
    material = layout.polygon.buffer(1e-6)
    for e in layout.model.elements:
        start, end = layout.position(e.node_a), layout.position(e.node_b)
        assert material.covers(LineString([start, end]))
        if e.family == "web":
            assert start[1] in (46, 52)


def test_orientation_constraints():
    standard = pair().model_copy(update={"family": "auto"})
    assert "inclined" not in families(standard)
    assert "inclined" in families(standard.model_copy(update={"orientation": "explore"}))
    assert "inclined" not in families(StageSpec(orientation="explore"))
    with pytest.raises(ValueError, match="internal piezos"):
        families(StageSpec(family="inclined"))
    with pytest.raises(ValueError, match="height"):
        build(
            pair().model_copy(update={"stack_length": 50.0}),
            Pattern("inclined", 20, 0.4, stack_angle=0),
        )


def test_same_graph_rotated_arms_different_response():
    spec = StageSpec(max_spread=25)
    p = Pattern("mirror", 25.44, 0.5, 2, 4.325, 24.52, 0.22, 0.22, 0.26, 0.36)
    angled = replace(p, input_angle=4)
    assert identifier(spec, p) != identifier(spec, angled)
    assert topology(p) == topology(angled)
    horizontal = _evaluate(spec, build(spec, p), nonlinear=True)
    inclined = _evaluate(spec, build(spec, angled), nonlinear=True)
    assert inclined["force"] < 0.8 * horizontal["force"]
    assert inclined["ratio"] == pytest.approx(horizontal["ratio"], rel=0.02)
    with pytest.raises(ValueError):
        build(spec, replace(p, input_angle=12))


@pytest.mark.slow
def test_search_plate_and_reverse_contact_for_unequal_piezos():
    spec = pair(
        orientation="standard", stack_angle=60, mismatch_pct=20, max_stack_side=10, preload=0.01
    )
    result, patterns = search(spec)
    assert all(c["angles"]["Stack angle"] == 60 for c in result["candidates"])
    top = result["candidates"][0]
    assert "stack_side" in top["failed"]
    assert "stack contact on extension" in top["failed"]
    assert "stack contact on contraction" in top["failed"]
    checked = isolated_check(spec, patterns[top["id"]])
    assert "stack_side" in checked["failed"]
    assert "stack contact on extension (linear plate)" in checked["failed"]
    assert "stack contact on contraction (linear plate)" in checked["failed"]
    for result in (checked["plate"], checked["plate"]["convergence"]["coarse"]):
        a, b = result["stacks"]
        assert result["input_mm"] == pytest.approx((a["input_mm"] + b["input_mm"]) / 2)
        assert result["travel_mm"] == pytest.approx(0.036, rel=0.05)
