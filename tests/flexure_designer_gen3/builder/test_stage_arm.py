from dataclasses import replace
from math import cos, radians, tan

import pytest
from shapely import LineString, box
from shapely.affinity import scale

from flexure_designer_gen3.builder.stage_arm import add_arm
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, _Assembly, build

STATIONS = ((10.0, 15.0), (22.0, 15.0), (27.0, 15.0))
CASCADE_SPEC = StageSpec(family="cascade", ratio=30, height=82, depth=6, stroke=0.25)
CASCADE = Pattern("cascade", 24.6539, 0.5118, 2, 3.0187, 41.1372, 0.2851, 0.2546, 0.385, banks=2)


@pytest.mark.parametrize("direction", [-1, 1])
def test_flat_arm_matches_rectangle_and_beams(direction):
    a = _Assembly(4)
    original = _Assembly(4)
    stations = tuple((direction * x, y) for x, y in STATIONS)
    original.block("arm", direction * 9.3, 13, direction * 27.7, 17)
    original.bar(stations[0], stations[1], 4)
    original.bar(stations[1], stations[2], 4)

    assert add_arm(a, "arm", stations, 0) == (15, 15, 15)
    assert a.blocks == original.blocks
    assert a.nodes == original.nodes
    assert a.elements == original.elements


@pytest.mark.parametrize("angle", [-6, -4, -2, 2, 4, 6])
def test_sloping_arms_reflect_and_keep_web_landings(angle):
    right, right_y = _connected_arm(1, angle)
    left, left_y = _connected_arm(-1, angle)
    expected_y = tuple(15 + (x - 22) * tan(radians(angle)) for x, _ in STATIONS)

    assert right_y == pytest.approx(expected_y)
    assert left_y == right_y
    assert scale(right, xfact=-1, origin=(0, 0)).equals(left)


def _connected_arm(direction, angle):
    a = _Assembly(4)
    stations = tuple((direction * x, y) for x, y in STATIONS)
    centers_y = add_arm(a, "arm", stations, angle)
    assert len(a.elements) == 2
    for (x, _), y in zip(stations, centers_y, strict=True):
        assert (round(x, 8), round(y, 8)) in a.nodes

    for i, ((x, _), y) in enumerate(zip(stations, centers_y, strict=True)):
        half_landing = 1 if i == 1 else 0.7
        for side in (-1, 1):
            anchor = f"anchor {i} {side}"
            arm_y = y + side * 2
            landing = LineString([(x - half_landing, arm_y), (x + half_landing, arm_y)])
            assert a.blocks["arm"][0].boundary.covers(landing)
            a.block(anchor, x - half_landing, arm_y + side * 2, x + half_landing, arm_y + side * 3)
            a.bar((x, arm_y), (x, arm_y + side * 2), 0.6, web=("arm", anchor))
            web, _ = a.webs[-1]
            contact = web.intersection(a.blocks["arm"][0])
            assert contact.area == 0
            assert contact.length == pytest.approx(0.6)

    plate, bodies = a.shape(drives=())
    arm = bodies["arm"]
    for x in (direction * 16, direction * 24.5):
        cut = arm.intersection(LineString([(x, 0), (x, 30)]))
        assert cut.length * cos(radians(angle)) == pytest.approx(4, abs=1e-7)
    assert plate.is_valid
    return plate, centers_y


@pytest.mark.parametrize(("input_angle", "return_angle"), [(2, -2), (-2, 2)])
def test_cascade_uses_inclined_arms_in_both_banks(input_angle, return_angle):
    flat = build(CASCADE_SPEC, CASCADE)
    pattern = replace(CASCADE, input_angle=input_angle, return_angle=return_angle)
    sloped = build(CASCADE_SPEC, pattern)
    positions = {node.name: (node.x_mm, node.y_mm) for node in sloped.model.nodes}
    fixed_center = CASCADE_SPEC.width / 2
    tip, outer = 4.0, fixed_center - 8.2
    arm_data = (
        ("input", outer - pattern.split, input_angle),
        ("output", tip + pattern.reach, return_angle),
    )
    assert sloped.polygon.is_valid
    assert sloped.polygon.bounds == flat.polygon.bounds
    assert sloped.position(sloped.drive) == flat.position(flat.drive)
    for direction, side in ((-1, "left"), (1, "right")):
        for label, pivot, angle in arm_data:
            for bank in (1, 2):
                name = f"{side} {label} arm {bank}"
                _, low, _, high = flat.bodies[name].bounds
                y_pivot = (low + high) / 2
                for station in (tip, pivot, outer):
                    x = fixed_center + direction * station
                    y = y_pivot + (station - pivot) * tan(radians(angle))
                    assert (round(x, 8), round(y, 8)) in positions.values()
                    cut = sloped.bodies[name].intersection(LineString([(x, 0), (x, 82)]))
                    assert cut.bounds[1::2] == pytest.approx((y - 2, y + 2), abs=1e-7)

    material = sloped.polygon.buffer(1e-6)
    for element in sloped.model.elements:
        if element.family == "web":
            x1, y1 = positions[element.node_a]
            x2, y2 = positions[element.node_b]
            half = element.area_mm2 / (2 * CASCADE_SPEC.depth)
            if x1 == x2:
                web = box(x1 - half, y1, x1 + half, y2)
            else:
                web = box(x1, y1 - half, x2, y1 + half)
            assert material.covers(web)


@pytest.mark.parametrize(
    ("input_angle", "return_angle", "message"),
    [(12, 0, "web endpoints are inverted"), (-12, 12, "Insufficient gap")],
)
def test_cascade_rejects_unbuildable_inclinations(input_angle, return_angle, message):
    pattern = replace(CASCADE, input_angle=input_angle, return_angle=return_angle)
    with pytest.raises(ValueError, match=message):
        build(CASCADE_SPEC, pattern)
