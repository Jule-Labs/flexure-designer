"""Verify that stock profiles change both geometry and nominal web dimensions."""

from dataclasses import replace

import pytest
from pydantic import ValidationError
from shapely import LineString, Polygon
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_drawing import drawing_info
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_primitives import to_composition
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted

CRANKS = [
    (
        2,
        Pattern(
            "crank",
            30,
            0.65,
            2,
            split=8,
            reach=4,
            hinge=0.25,
            link=0.25,
            coupler=0.22,
            stack_angle=67,
            seat_span=7,
            output_web=0.306,
            output_arm=16.417,
            inset=-0.5,
            outward=True,
        ),
    ),
    (
        3,
        Pattern(
            "crank",
            45,
            0.967,
            2,
            split=6.481,
            reach=3,
            hinge=0.35,
            link=0.2,
            coupler=0.2,
            stack_angle=60,
            seat_span=7,
            output_web=0.2,
            output_arm=20.61,
            outward=True,
        ),
    ),
]


def _crank(gain, pattern):
    s = StageSpec(
        family="inclined",
        drive="piezo",
        height=60,
        stack_length=30,
        stroke=0.02,
        ratio=1 / gain,
        pair_path="crank",
        pair_seats="guided",
        stack_angle=pattern.stack_angle,
    )
    return s, build(s, pattern)


@pytest.mark.parametrize(
    "values",
    [
        {"radius": 0.12},
        {"gap": "0.65"},
        {"neck_fraction": float("nan")},
        {"waist_floor": 0.61},
        {"center_width": float("inf")},
        {"extra": 1},
    ],
)
def test_profile_validates_dimensions(values):
    with pytest.raises(ValidationError):
        StockProfile(**values)


def test_profile_is_frozen():
    profile = StockProfile()
    with pytest.raises(ValidationError):
        profile.gap = 1.0


@pytest.mark.parametrize("gain, pattern", CRANKS)
def test_default_profile_reproduces_legacy_conversion(gain, pattern):
    s, seed = _crank(gain, pattern)
    implicit = slotted(s, seed)
    explicit = slotted(s, seed, StockProfile())
    assert implicit.polygon.wkb == explicit.polygon.wkb
    assert implicit.web == explicit.web == seed.web
    assert implicit.web_profiles == explicit.web_profiles


@pytest.mark.parametrize("gain, pattern", CRANKS)
@pytest.mark.parametrize("floor", [0.32, 0.4])
def test_profile_widens_webs_and_retains_pockets(gain, pattern, floor):
    s, seed = _crank(gain, pattern)
    profile = StockProfile(
        radius=0.17, gap=0.78, neck_fraction=0.16, waist_floor=floor, center_width=2.8
    )
    layout = slotted(s, seed, profile)
    solid = layout.polygon
    assert solid.is_valid
    assert layout.web == floor
    assert len(solid.interiors) == len(seed.polygon.interiors)
    assert solid.symmetric_difference(scale(solid, xfact=-1, origin=(s.size[0] / 2, 0))).area < 1e-6
    assert drawing_info(solid, 0.25)["eligible"]
    for seat in layout.actuators:
        assert solid.intersection(Polygon(seat.corners)).area < 1e-4
    for original, widened in zip(seed.web_paths(s.depth), layout.web_profiles, strict=True):
        a, b, waist, center, neck = widened
        assert (a, b) == original[:2]
        assert waist == max(original[2], floor)
        assert center >= waist
        if neck:
            assert center <= profile.center_width
            assert neck == pytest.approx(
                max(0.8, LineString([a, b]).length * profile.neck_fraction)
            )
        web = LineString([a, b]).buffer(waist / 2, cap_style="flat")
        assert web.difference(solid).area < 1e-5
    assert any("center" in m.instance_id for m in to_composition(s, pattern, layout).modules)


def test_widened_web_requires_clearance_from_pocket():
    s, seed = _crank(*CRANKS[0])
    a, b, *_ = next(path for path in seed.web_paths(s.depth) if path[0][1] == path[1][1])
    x, y = (a[0] + b[0]) / 2, a[1]
    with pytest.raises(ValueError, match="widened web would leave insufficient clearance"):
        slotted(
            s,
            replace(seed, stack=(x - 0.1, y + 0.15, x + 0.1, y + 0.3)),
            StockProfile(waist_floor=0.4),
        )
