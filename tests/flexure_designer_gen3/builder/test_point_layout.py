from dataclasses import FrozenInstanceError

import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.connectivity import resolve_all_port_worlds
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.point_layout import Points, resolve_points

_GUIDE = ((45, 65), (45, 35), (45, 50), (71, 50))
_STRAIGHT = ((40.1, 24), (70, 41), (18.7, 30), (82, 45))
_FOLDED = ((45, 24), (35, 44), (25, 30), (30, 40))


def _points(coords, axis="y", reversed_layout=False, mirrored=False):
    if mirrored:
        coords = [(100 - x, y) for x, y in coords]
    if reversed_layout:
        coords = [(100 - x, 100 - y) for x, y in coords]
    if axis == "x":
        coords = [(y, 100 - x) for x, y in coords]
    return Points.model_validate({
        name: {"x": x, "y": y}
        for name, (x, y) in zip(("a", "b", "input", "output"), coords, strict=True)
    })


def _resolve(points, axis="y", ratio=10):
    return resolve_points(points, axis=axis, ratio=ratio, width=100, height=100)


def _assert_exact_anchors(comp, points, axis):
    assert [(a.x_mm, a.y_mm) for a in comp.anchors] == [(p.x, p.y) for p in points.ordered()]
    assert [a.role for a in comp.anchors] == ["mount", "mount", "input", "output"]
    assert comp.anchors[2].force_axis == comp.anchors[3].motion_axis == axis
    assert comp.anchors[2].max_stroke_mm == 0.1


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("reversed_layout", [False, True])
@pytest.mark.parametrize("mirrored", [False, True])
@pytest.mark.parametrize("coords,folded,dimensions", [
    (_STRAIGHT, False, (21.4, 12, 29.9, 6, 4, 15)),
    (_FOLDED, True, (20, 5, -10, 6, 4, 10)),
])
def test_reducer_places_all_interfaces_and_couples_real_ports(
    axis, reversed_layout, mirrored, coords, folded, dimensions
):
    points = _points(coords, axis, reversed_layout, mirrored)
    layout = _resolve(points, axis)
    assert layout.kind == "reducer"
    assert layout.folded is folded
    assert layout.mirrored is mirrored
    assert (
        layout.length, layout.reach, layout.span, layout.hinge1, layout.hinge2, layout.coupler
    ) == pytest.approx(dimensions)
    for arm in (3.0, 5.7):
        comp = layout.build(thickness=0.5, depth=4, stroke=0.1, arm=arm)
        _assert_exact_anchors(comp, points, axis)
        stage1, coupler, stage2 = comp.modules
        assert stage1.mirror_x is stage2.mirror_x is mirrored
        assert stage2.rotation_deg - stage1.rotation_deg == (180 if folded else 0)
        expected_second_arm = arm - layout.span if folded else layout.span - arm
        assert stage2.parameters["input_arm_mm"] == pytest.approx(expected_second_arm)
        assert coupler.parameters["thickness_mm"] == 0.4
        assert all(m.parameters["material"] == "spring_steel" for m in comp.modules)
        assert all(m.parameters["out_of_plane_thickness_mm"] == 4 for m in comp.modules)

        ports = resolve_all_port_worlds(comp)
        for anchor, module_port in zip(
            comp.anchors, ("s.base", "in_s.base", "s.input", "in_s.output"), strict=True
        ):
            assert ports[anchor.id] == pytest.approx(ports[module_port], abs=1e-10)
        assert ports["s.output"] == pytest.approx(ports["coupler.fixed_end"], abs=1e-10)
        assert ports["in_s.input"] == pytest.approx(ports["coupler.guided_end"], abs=1e-10)
        lowered = lower_composition_to_model(comp)
        assert lowered.input_dof[1] == lowered.output_dof[1] == ("x", "y").index(axis)


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("reversed_layout", [False, True])
@pytest.mark.parametrize("shift", [0, -6, 6])
def test_guide_places_both_mounts_and_stage_on_exact_ports(axis, reversed_layout, shift):
    points = _points((*_GUIDE[:2], (45 + shift, 50), (71 + shift, 50)), axis, reversed_layout)
    layout = _resolve(points, axis, ratio=1)
    assert layout.kind == "guide"
    assert (layout.length, layout.reach, layout.span) == (14 + max(0, -shift), 26, 30)
    assert layout.inner_length - layout.length == shift
    comp = layout.build(thickness=0.35, depth=4, stroke=0.1, arm=None)
    _assert_exact_anchors(comp, points, axis)
    ports = resolve_all_port_worlds(comp)
    mount_ports = (ports["bA.fixed_end"], ports["bB.fixed_end"])
    for anchor in comp.anchors[:2]:
        assert any(ports[anchor.id] == pytest.approx(p, abs=1e-10) for p in mount_ports)
    assert ports[comp.anchors[2].id] == pytest.approx(ports["in_stage2.port_e"], abs=1e-10)
    assert ports[comp.anchors[3].id] == pytest.approx(ports["in_stage2.port_w"], abs=1e-10)
    lowered = lower_composition_to_model(comp)
    assert lowered.input_dof[1] == lowered.output_dof[1] == ("x", "y").index(axis)


def test_guide_uses_available_plate_room_with_swapped_mount_labels():
    points = _points(((20, 35), (20, 65), (20, 50), (46, 50)))
    layout = _resolve(points, ratio=1)
    assert layout.length == layout.inner_length == 7
    _assert_exact_anchors(layout.build(thickness=0.35, depth=3, stroke=0.1), points, "y")


@pytest.mark.parametrize("coords,ratio,match", [
    (((45, 65), (46, 35), *_GUIDE[2:]), 1, "line parallel"),
    ((*_GUIDE[:2], (45, 51), _GUIDE[3]), 1, "perpendicular bisector"),
    ((*_GUIDE[:3], _GUIDE[2]), 1, "platform width"),
    (((45, 53), (45, 47), *_GUIDE[2:]), 1, "more than 8 mm"),
    (((4, 65), (4, 35), (4, 50), _GUIDE[3]), 1, "make room"),
    ((*_GUIDE[:3], (101, 50)), 1, "Output.*plate envelope"),
    ((*_STRAIGHT[:2], (39, 30), _STRAIGHT[3]), 10, "at least 4 mm"),
    ((*_STRAIGHT[:2], (18.7, 26), _STRAIGHT[3]), 10, "more than 3.5 mm from mount A"),
    ((*_STRAIGHT[:3], (82, 27)), 10, "more than 5 mm beyond the input"),
    ((*_STRAIGHT[:3], (82, 40)), 10, "folded second lever"),
    ((*_STRAIGHT[:3], (72, 45)), 10, "at least 3 mm"),
    ((*_STRAIGHT[:3], (82, 43)), 10, "more than 3.5 mm from mount B"),
    (((40, 24), (30, 41), (18, 30), (82, 45)), 10, "straight reducer"),
])
def test_unrealizable_points_raise_actionable_errors(coords, ratio, match):
    with pytest.raises(ValueError, match=match):
        _resolve(_points(coords), ratio=ratio)


@pytest.mark.parametrize("value", ["3.4", True, float("inf"), float("nan"), None])
def test_point_coordinates_are_strict_and_finite(value):
    payload = _points(_GUIDE).model_dump()
    payload["a"]["x"] = value
    with pytest.raises(ValidationError, match="a.x"):
        Points.model_validate(payload)


def test_point_models_forbid_extras_and_are_frozen():
    points = _points(_GUIDE)
    payload = points.model_dump()
    with pytest.raises(ValidationError, match="extra"):
        Points.model_validate({**payload, "extra": 1})
    payload["a"]["extra"] = 1
    with pytest.raises(ValidationError, match="a.extra"):
        Points.model_validate(payload)
    with pytest.raises(ValidationError, match="frozen"):
        points.a.x = 2
    with pytest.raises(FrozenInstanceError):
        _resolve(points, ratio=1).length = 2


@pytest.mark.parametrize("coords,arm,message", [
    (_STRAIGHT, 31, "less than"),
    (_FOLDED, 0, "positive and finite"),
    (((35, 24), (45, 44), (25, 30), (40, 40)), 8, "greater than"),
])
def test_arm_must_leave_a_positive_second_input_arm(coords, arm, message):
    with pytest.raises(ValueError, match=message):
        _resolve(_points(coords)).build(thickness=0.5, depth=3, stroke=0.1, arm=arm)


def test_short_fold_keeps_ground_patch_off_the_moving_arm():
    # The 3 mm second hinge left just 1 mm to the 1.5 mm radius clamp.
    coords = ((103.745, 14), (71.2176, 37), (28.6, 19), (13, 34))
    with pytest.raises(ValueError, match="clamp clears"):
        resolve_points(_points(coords), axis="y", ratio=15, width=130, height=52)
