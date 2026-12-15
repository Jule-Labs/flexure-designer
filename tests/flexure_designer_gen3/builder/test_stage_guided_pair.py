"""Guided paired inputs retain their stack projections and isolate transverse motion."""

from dataclasses import replace
from math import dist

import pytest
from shapely import LineString, Polygon
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_evolution import topology
from flexure_designer_gen3.builder.stage_inclined import seeds
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import _evaluate, failures, search


def pair(**changes):
    settings = {
        "family": "inclined",
        "orientation": "explore",
        "pair_seats": "auto",
        "drive": "piezo",
        "height": 60,
        "stack_length": 30,
        "stroke": 0.02,
        "ratio": 0.5,
        "max_force": 100,
        "max_spread": 25,
        "max_stack_side": 2,
        "max_seat_skew": 1,
    }
    return StageSpec(**(settings | changes))


def test_guided_plate_geometry():
    spec = pair()
    p = Pattern("inclined", 42.672, 0.837, stack_angle=62.1, reach=6, link=0.25, coupler=0.2)
    g = build(spec, p)
    assert topology(p) != topology(replace(p, reach=0, link=0, coupler=0))
    assert set(g.bodies) == {"base", "rail", "left seat", "right seat"}
    reflected = scale(g.polygon, xfact=-1, origin=(65, 0))
    assert g.polygon.symmetric_difference(reflected).area < 1e-8
    extra = build(spec, p, mismatch=0.01)
    assert extra.polygon.area - g.polygon.area == pytest.approx(0.08, abs=1e-5)
    assert g.web == spec.min_web
    inside = g.polygon.buffer(1e-6)
    for e in g.model.elements:
        line = LineString([g.position(e.node_a), g.position(e.node_b)])
        assert inside.covers(line)
    for name, stack in zip(("left seat", "right seat"), g.actuators, strict=True):
        seat = g.bodies[name]
        assert seat.distance(g.bodies["rail"]) > 0.49
        assert seat.distance(g.bodies["base"]) > 0.49
        a, b, c, d = stack.corners
        assert Polygon(stack.corners).intersection(g.polygon).area < 1e-5
        assert dist(a, b) == pytest.approx(spec.stack_length)
        assert seat.buffer(1e-6).covers(LineString([b, c]))
        assert g.bodies["base"].buffer(1e-6).covers(LineString([a, d]))


def test_seat_options_and_fixed_angle():
    for setting, guided in (("guided", True), ("direct", False)):
        spec = pair(pair_seats=setting, orientation="standard", stack_angle=61)
        starts = list(seeds(spec))
        assert starts and all(bool(p.coupler) == guided and p.stack_angle == 61 for p in starts)
    with pytest.raises(ValueError, match="25°"):
        search(pair(pair_seats="guided", orientation="standard", stack_angle=10))


def test_face_motion_controls_the_limit():
    spec = pair()
    beam = _evaluate(
        spec,
        build(
            spec, Pattern("inclined", 44, 0.65, stack_angle=61, reach=9, link=0.25, coupler=0.25)
        ),
        nonlinear=False,
    )
    assert not failures(spec, beam)
    beam["stacks"][1].update(side_um=0, face_side_um=-2.1)
    assert failures(spec, beam) == ["stack_side"]


@pytest.mark.slow
def test_matched_seat_control_and_mismatch_on_same_plate():
    spec = pair()
    data, patterns = search(spec)
    top = data["candidates"][0]
    assert not top["failed"] and top["architecture"]["guided_seats"]
    direct = next(c for c in data["candidates"] if c["id"] == top["compare_id"])
    assert direct["compare_id"] == top["id"]
    design = patterns[top["id"]]
    assert replace(design, coupler=0.0, link=0.0, reach=0.0) == patterns[direct["id"]]
    assert "stack_side" in direct["failed"]
    assert max(abs(t["face_side_um"]) for t in direct["beam"]["stacks"]) > 30
    result = isolated_check(spec, design)
    assert result["converged"] and not result["failed"]
    assert result["plate"]["travel_mm"] == pytest.approx(0.04, rel=0.1)
    assert max(abs(t["face_side_um"]) for t in result["plate"]["stacks"]) < 1
    alternative = result["stroke_comparison"]
    assert alternative["mismatch_pct"] == 5
    assert abs(alternative["tilt"]) > 10
    assert alternative["stacks"][0]["force"] > alternative["stacks"][1]["force"]
    assert "displacement" not in alternative
    assert result["sensitivity"]["stacks"]
