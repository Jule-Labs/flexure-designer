from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.grounded_joints import joint_response

EI = 200_000 * 3 * 0.5**3 / 12


def beam(vertical=False, center=False):
    params = {
        "length_mm": 30,
        "n_seg": 5,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3,
        "material": "spring_steel",
    }
    direction = "x" if vertical else "y"
    tip = (0, 30) if vertical else (30, 0)
    modules = (ModuleInstance("first", "fixed_guided_blade", 0, 0, 90 if vertical else 0, params),)
    if center:
        modules += (ModuleInstance("second", "fixed_guided_blade", 30, 0, 0, params),)
    return Composition(
        envelope=EnvelopeRect(width_mm=100, height_mm=100),
        modules=modules,
        anchors=(
            Anchor("base", "mount", 0, 0),
            Anchor("end", "mount", *((60, 0) if center else tip)),
            Anchor("drive", "input", *tip, force_axis=direction),
            Anchor("read", "output", *tip, motion_axis=direction),
        ),
    )


@pytest.mark.parametrize("force", [-0.1, 0.1])
def test_simply_supported_midspan(force):
    comp = beam(center=True)
    r = joint_response(comp, supports={"base": "pin", "end": "pin"}, force_n=force)
    assert r["input_mm"] == pytest.approx(force * 60**3 / (48 * EI))
    assert r["output_mm"] == r["input_mm"]
    for key, sign in (("base", 1), ("end", -1)):
        support = r["supports"][key]
        assert support["fy_n"] == pytest.approx(-force / 2)
        assert support["moment_n_mm"] == 0
        assert support["rotation_rad"] == pytest.approx(sign * force * 60**2 / (16 * EI))
    assert comp.anchors[0].pin_dofs == ("x", "y", "rz")


@pytest.mark.parametrize("vertical", [True, False])
def test_guided_end(vertical):
    axis = "x" if vertical else "y"
    r = joint_response(
        beam(vertical), supports={"base": "clamp", "end": "slider_" + axis}, force_n=0.1
    )
    tip, base = r["supports"]["end"], r["supports"]["base"]
    assert tip[axis + "_mm"] == pytest.approx(0.1 * 30**3 / (12 * EI))
    assert tip["rotation_rad"] == tip["f" + axis + "_n"] == 0
    assert base["f" + axis + "_n"] == pytest.approx(-0.1)
    expected = (1 if vertical else -1) * 0.1 * 30 / 2
    assert tip["moment_n_mm"] == pytest.approx(expected)
    assert base["moment_n_mm"] == pytest.approx(expected)


def test_support_errors():
    for supports in (
        {"base": "pin"},
        {"base": "pin", "end": "wheel"},
        {"base": "pin", "end": "pin"},
        {"base": "slider_y", "end": "slider_y"},
    ):
        with pytest.raises(ValueError):
            joint_response(beam(), supports=supports, force_n=1)
    comp = beam(center=True)
    duplicate = replace(comp, anchors=comp.anchors + (Anchor("extra", "mount", 0, 0),))
    with pytest.raises(ValueError, match="distinct"):
        joint_response(duplicate, supports={"base": "pin", "end": "pin", "extra": "pin"}, force_n=1)


@pytest.mark.parametrize("force", [True, float("nan"), float("inf")])
def test_bad_force(force):
    with pytest.raises(ValueError, match="finite"):
        joint_response(beam(), supports={"base": "clamp", "end": "slider_y"}, force_n=force)


def test_lone_pin_cannot_ground_a_cantilever():
    comp = beam()
    comp = replace(comp, anchors=tuple(a for a in comp.anchors if a.id != "end"))
    with pytest.raises(ValueError, match="rigid-body"):
        joint_response(comp, supports={"base": "pin"}, force_n=0.1)
