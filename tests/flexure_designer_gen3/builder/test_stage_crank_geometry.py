"""Geometry of the guided seats and paired crank transmission."""

from collections import Counter
from dataclasses import replace
from itertools import batched, pairwise
from math import dist

import pytest
from shapely import LineString, Point, Polygon, box
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_beam import evaluate
from flexure_designer_gen3.builder.stage_crank import output_spacing
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build


@pytest.fixture
def crank():
    spec = StageSpec(
        family="inclined",
        pair_path="crank",
        pair_seats="guided",
        drive="piezo",
        height=60,
        stack_length=30,
        stroke=0.02,
    )
    pattern = Pattern(
        "crank",
        guide_length=30,
        guide_web=0.65,
        split=8,
        reach=4,
        hinge=0.25,
        link=0.25,
        coupler=0.22,
        seat_span=7,
        stack_angle=67,
        output_arm=16,
        output_web=0.24,
    )
    return spec, pattern


@pytest.mark.parametrize("rows", [1, 2])
@pytest.mark.parametrize("mismatch", [0.0, 0.01])
@pytest.mark.parametrize("outward", [False, True])
def test_crank_plate_and_beam_layout(crank, rows, mismatch, outward):
    spec, pattern = crank
    pattern = replace(pattern, rows=rows, outward=outward)
    layout = build(spec, pattern, mismatch=mismatch)
    assert set(layout.bodies) == {
        "base",
        "rail",
        "left seat",
        "right seat",
        "left crank",
        "right crank",
    }
    assert layout.polygon.is_valid
    assert layout.polygon.bounds == (0, 0, *spec.size)
    assert layout.web == pattern.coupler

    plate = layout.polygon.buffer(1e-6)
    bodies = {name: body.buffer(1e-6) for name, body in layout.bodies.items()}
    for element in layout.model.elements:
        line = LineString([layout.position(element.node_a), layout.position(element.node_b)])
        assert plate.covers(line), element.name
        if element.family == "body":
            assert any(body.covers(line) for body in bodies.values()), element.name

    connections = Counter()
    webs = (element for element in layout.model.elements if element.family == "web")
    for segments in batched(webs, 4):
        assert len(segments) == 4
        for before, after in pairwise(segments):
            assert before.node_b == after.node_a
        ends = (layout.position(segments[0].node_a), layout.position(segments[-1].node_b))
        owners = [
            next(name for name, body in bodies.items() if body.covers(Point(end))) for end in ends
        ]
        connections[tuple(owners)] += 1
    assert connections == {
        ("base", "left seat"): 2,
        ("base", "right seat"): 2,
        ("left seat", "left crank"): 1,
        ("right seat", "right crank"): 1,
        ("base", "left crank"): 1,
        ("base", "right crank"): 1,
        ("left crank", "rail"): 1,
        ("right crank", "rail"): 1,
        ("base", "rail"): 2 * rows,
    }

    left, right = layout.actuators
    assert right.axis == pytest.approx((-left.axis[0], left.axis[1]))
    for side, stack in zip(("left", "right"), layout.actuators, strict=True):
        reaction_lo, drive_lo, drive_hi, reaction_hi = stack.corners
        assert dist(reaction_lo, drive_lo) == pytest.approx(spec.stack_length)
        assert dist(drive_lo, drive_hi) == pytest.approx(spec.stack_width)
        assert Polygon(stack.corners).intersection(layout.polygon).area < 1e-5
        assert bodies["base"].covers(LineString([reaction_lo, reaction_hi]))
        assert bodies[f"{side} seat"].covers(LineString([drive_lo, drive_hi]))


@pytest.mark.parametrize("outward", [False, True])
def test_thickness_mismatch_only_changes_one_seat_guide(crank, outward):
    spec, pattern = crank
    pattern = replace(pattern, outward=outward)
    nominal = build(spec, pattern)
    mismatch = 0.01
    asymmetrical = build(spec, pattern, mismatch=mismatch)
    reflected = scale(nominal.polygon, xfact=-1, origin=(spec.size[0] / 2, 0))
    assert nominal.polygon.symmetric_difference(reflected).area < 1e-8
    assert asymmetrical.polygon.area - nominal.polygon.area == pytest.approx(
        mismatch * pattern.seat_span, abs=1e-5
    )
    assert asymmetrical.actuators == nominal.actuators
    assert asymmetrical.bodies == nominal.bodies
    thickened = [
        (before, after)
        for before, after in zip(nominal.model.elements, asymmetrical.model.elements, strict=True)
        if before != after
    ]
    assert len(thickened) == 4
    for before, after in thickened:
        assert before.family == after.family == "web"
        assert after.area_mm2 - before.area_mm2 == pytest.approx(spec.depth * mismatch)
        assert after.length_mm == pytest.approx(pattern.seat_span / 4)
        assert asymmetrical.position(after.node_a)[0] < spec.size[0] / 2


@pytest.mark.parametrize("inset", [-1.0, 0.0, 1.0])
def test_outward_crank_matches_reflected_plate_and_stacks(crank, inset):
    spec, pattern = crank
    pattern = replace(pattern, inset=inset)
    inward = build(spec, pattern)
    outward_pattern = replace(pattern, outward=True)
    outward = build(spec, outward_pattern)
    w, h = spec.size
    half = w / 2
    reflected = scale(
        inward.polygon.intersection(box(0, 0, half, h)), xfact=-1, origin=(half / 2, 0)
    )
    reflected = reflected.union(scale(reflected, xfact=-1, origin=(half, 0)))
    assert outward.polygon.symmetric_difference(reflected).area < 1e-5
    assert [outward.position(node) for node in outward.rail] == [
        inward.position(node) for node in inward.rail
    ]
    for i, (before, after) in enumerate(zip(inward.actuators, outward.actuators, strict=True)):
        assert after.axis == pytest.approx((-before.axis[0], before.axis[1]))
        for (x, y), reflected_point in zip(
            (*before.corners, inward.position(before.drive), inward.position(before.reaction)),
            (*after.corners, outward.position(after.drive), outward.position(after.reaction)),
            strict=True,
        ):
            assert reflected_point == pytest.approx(((2 * i + 1) * half - x, y))
    for p, layout in ((pattern, inward), (outward_pattern, outward)):
        links = sorted(
            layout.position(el.node_a)[0]
            for el in layout.model.elements
            if el.family == "web"
            and layout.position(el.node_a)[1] < h - 6
            and layout.position(el.node_b)[1] == pytest.approx(h - 6)
            and layout.position(el.node_a)[0] == layout.position(el.node_b)[0]
        )
        assert len(links) == 2
        assert links[1] - links[0] == pytest.approx(output_spacing(spec, p))


def test_outward_crank_beam_solve(crank):
    spec, pattern = crank
    responses = []
    for outward in (False, True):
        layout = build(spec, replace(pattern, outward=outward))
        result = evaluate(
            layout.model,
            rail=layout.rail,
            stroke=spec.stroke,
            stack_k=spec.stack_k,
            actuators=layout.actuators,
            nonlinear=True,
        )
        assert result["tilt"] == pytest.approx(0, abs=1e-5)
        assert result["ratio"] > 0
        responses.append(result)
    assert responses[1]["rotation"] > responses[0]["rotation"]


@pytest.mark.parametrize(
    ("spec_changes", "pattern_changes", "message"),
    [
        ({"drive": "external"}, {}, "guided piezos"),
        ({}, {"rows": 3}, "one or two guide rows"),
        ({}, {"stack_angle": 44}, "45° to 75°"),
        ({}, {"split": 4}, "space for both drive links and pivots"),
        ({"height": 47}, {}, "Increase plate height"),
        ({"width": 100}, {}, "more rail width"),
        ({}, {"seat_span": 18}, "Too little height below the stack"),
        ({}, {"output_web": 0.19}, "thinner than the requested minimum"),
        ({}, {"inset": -5}, "more rail width"),
        ({}, {"inset": 10, "outward": True}, "Each stack pocket must fit"),
    ],
)
def test_crank_rejects_invalid_fits(crank, spec_changes, pattern_changes, message):
    spec, pattern = crank
    with pytest.raises(ValueError, match=message):
        build(spec.model_copy(update=spec_changes), replace(pattern, **pattern_changes))


def test_mismatch_cannot_bypass_minimum_web(crank):
    spec, pattern = crank
    with pytest.raises(ValueError, match="thinner than the requested minimum"):
        build(spec, pattern, mismatch=-0.3)
