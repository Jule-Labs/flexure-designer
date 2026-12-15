"""Folded guidance for the mirrored crank pair."""

from collections import Counter
from dataclasses import replace

import pytest
from shapely import Point, Polygon
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_drawing import drawing_info
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_stock import slotted

SPEC = StageSpec(
    family="inclined",
    pair_path="crank",
    pair_seats="guided",
    crank_direction="auto",
    drive="piezo",
    height=60,
    stack_angle=67,
    stack_length=30,
    stroke=0.02,
    ratio=0.5,
    max_force=100,
    max_spread=25,
    max_stack_side=2,
    max_seat_skew=1,
    min_rotation=1500,
)
FOLDED = Pattern(
    "crank",
    guide_length=40,
    guide_web=0.9,
    nested=True,
    outward=True,
    split=8,
    reach=4,
    hinge=0.25,
    link=0.25,
    coupler=0.22,
    seat_span=7,
    stack_angle=67,
    output_arm=16.417,
    output_web=0.306,
    inset=-0.5,
)


@pytest.mark.parametrize("outward", [False, True])
@pytest.mark.parametrize("rows", [1, 2])
def test_folded_guide_connects_rail_through_floating_returns(outward, rows):
    layout = build(SPEC, replace(FOLDED, outward=outward, rows=rows))
    assert isinstance(layout.polygon, Polygon) and layout.polygon.is_valid
    w, h = SPEC.size
    assert layout.polygon.bounds == (0, 0, w, h)
    reflected = scale(layout.polygon, xfact=-1, origin=(w / 2, 0))
    assert layout.polygon.symmetric_difference(reflected).area < 1e-6
    bodies = {name: body.buffer(1e-6) for name, body in layout.bodies.items()}
    connections = Counter(
        frozenset(
            next(name for name, body in bodies.items() if body.covers(Point(p))) for p in (a, b)
        )
        for a, b, _, _, _ in layout.web_paths(SPEC.depth)
    )
    for side in ("left", "right"):
        link = f"{side} floating return"
        assert connections[frozenset((link, "base"))] == rows
        assert connections[frozenset((link, "rail"))] == rows
    assert connections[frozenset(("base", "rail"))] == 0


def test_folded_crank_converts_and_passes_plate_screen():
    seed = build(SPEC, FOLDED)
    stock = slotted(SPEC, seed)
    drawing = drawing_info(stock.polygon, 0.25)
    assert drawing["eligible"] and not drawing["warnings"]
    assert drawing["hole_count"] == 11
    assert len(stock.web_profiles) == 18
    for actuator in stock.actuators:
        assert stock.polygon.intersection(Polygon(actuator.corners)).area < 1e-4

    result = isolated_check(SPEC, FOLDED, stock=True, screen_only=True)
    assert not result["failed"]
    assert result["plate"]["travel_mm"] == pytest.approx(0.04034, rel=0.02)
