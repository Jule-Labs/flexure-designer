from dataclasses import replace
from decimal import Inexact, localcontext

import numpy as np
import pytest

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.grounded_joints import joint_response, rail_travel

EI = 200_000 * 3 * 0.5**3 / 12


def beam(vertical=False, center=False, segments=5):
    params = {
        "length_mm": 30,
        "n_seg": segments,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3,
        "material": "spring_steel",
    }
    direction = "x" if vertical else "y"
    tip = (0, 30) if vertical else (30, 0)
    modules = (ModuleInstance("first", "fixed_guided_blade", 0, 0, 90 if vertical else 0, params),)
    if center:
        modules += (
            ModuleInstance("second", "fixed_guided_blade", *tip, 90 if vertical else 0, params),
        )
    return Composition(
        envelope=EnvelopeRect(width_mm=100, height_mm=100),
        modules=modules,
        anchors=(
            Anchor("base", "mount", 0, 0),
            Anchor("end", "mount", tip[0] * (2 if center else 1), tip[1] * (2 if center else 1)),
            Anchor("drive", "input", *tip, force_axis=direction),
            Anchor("read", "output", *tip, motion_axis=direction),
        ),
    )


@pytest.mark.parametrize("force", [-0.1, 0.1])
@pytest.mark.parametrize("end", ["pin", "pin_slot_x"])
def test_simply_supported_midspan(force, end):
    comp = beam(center=True)
    r = joint_response(comp, supports={"base": "pin", "end": end}, force_n=force)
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


@pytest.mark.parametrize(
    "vertical,slot,axis", [(False, "pin_slot_y", "y"), (True, "pin_slot_x", "x")]
)
@pytest.mark.parametrize("force", [-0.1, 0.1])
def test_pin_slot_tip_is_transverse_cantilever(vertical, slot, axis, force):
    # With a transverse load and slot, the normal reaction is zero.
    r = joint_response(beam(vertical), supports={"base": "clamp", "end": slot}, force_n=force)
    tip, base = r["supports"]["end"], r["supports"]["base"]
    signed_rotation = (-1 if vertical else 1) * force * 30**2 / (2 * EI)
    assert r["input_mm"] == pytest.approx(force * 30**3 / (3 * EI))
    assert tip[axis + "_mm"] == pytest.approx(r["input_mm"])
    assert tip["rotation_rad"] == pytest.approx(signed_rotation)
    assert tip["f" + axis + "_n"] == pytest.approx(0)
    assert tip["moment_n_mm"] == pytest.approx(0)
    assert base["f" + axis + "_n"] == pytest.approx(-force)
    assert base["moment_n_mm"] == pytest.approx(force * 30 if vertical else -force * 30)


@pytest.mark.parametrize(
    "vertical,slot,slider", [(False, "pin_slot_y", "slider_y"), (True, "pin_slot_x", "slider_x")]
)
def test_pin_slot_matches_slider_forces_but_releases_rotation(vertical, slot, slider):
    comp = beam(vertical)
    slotted = joint_response(comp, supports={"base": "clamp", "end": slot}, force_n=0.1)
    guided = joint_response(comp, supports={"base": "clamp", "end": slider}, force_n=0.1)
    for key in ("base", "end"):
        for field in ("fx_n", "fy_n"):
            assert slotted["supports"][key][field] == pytest.approx(guided["supports"][key][field])
    assert slotted["input_mm"] == pytest.approx(4 * guided["input_mm"])
    assert guided["supports"]["end"]["rotation_rad"] == 0
    assert slotted["supports"]["end"]["rotation_rad"] != pytest.approx(0)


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


def test_parallel_slots_leave_rigid_translation_unconstrained():
    with pytest.raises(ValueError, match="rigid-body"):
        joint_response(
            beam(center=True), supports={"base": "pin_slot_y", "end": "pin_slot_y"}, force_n=0.1
        )


def test_perpendicular_slots_still_leave_rigid_rotation_unconstrained():
    with pytest.raises(ValueError, match="rigid-body"):
        joint_response(
            beam(center=True), supports={"base": "pin_slot_x", "end": "pin_slot_y"}, force_n=0.1
        )


def test_angled_pin_slot_has_rotated_axial_and_bending_compliance():
    length = 30
    angle = 45
    c = 2**-0.5
    params = {
        "length_mm": length,
        "n_seg": 5,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3,
        "material": "spring_steel",
    }
    comp = Composition(
        envelope=EnvelopeRect(width_mm=100, height_mm=100),
        modules=(ModuleInstance("angled", "fixed_guided_blade", 0, 0, angle, params),),
        anchors=(
            Anchor("base", "mount", 0, 0),
            Anchor("end", "mount", length * c, length * c),
            Anchor("drive", "input", length * c, length * c, force_axis="y"),
            Anchor("read", "output", length * c, length * c, motion_axis="y"),
        ),
    )

    result = joint_response(comp, supports={"base": "clamp", "end": "pin_slot_y"}, force_n=0.1)

    ea = 200_000 * 3 * 0.5
    axial = length / ea
    bending = length**3 / (3 * EI)
    # The tip's global X motion is constrained, so the support supplies the balancing
    # normal force. The Y compliance includes axial and bending contributions.
    expected_fx = 0.1 * (bending - axial) / (bending + axial)
    assert result["supports"]["end"]["fx_n"] == pytest.approx(expected_fx)
    assert result["output_mm"] == pytest.approx(0.1 * 2 * axial * bending / (axial + bending))


@pytest.mark.parametrize("force", [True, float("nan"), float("inf")])
def test_bad_force(force):
    with pytest.raises(ValueError, match="finite"):
        joint_response(beam(), supports={"base": "clamp", "end": "slider_y"}, force_n=force)


def test_lone_pin_cannot_ground_a_cantilever():
    comp = beam()
    comp = replace(comp, anchors=tuple(a for a in comp.anchors if a.id != "end"))
    with pytest.raises(ValueError, match="rigid-body"):
        joint_response(comp, supports={"base": "pin"}, force_n=0.1)


@pytest.mark.parametrize(
    "vertical,rail",
    [(False, "pin_slot_y"), (True, "slider_x")],
)
@pytest.mark.parametrize("force", [-0.1, 0.1])
def test_rail_travel_stops_at_signed_first_contact(vertical, rail, force):
    comp = beam(vertical)
    supports = {"base": "clamp", "end": rail}
    free = joint_response(comp, supports=supports, force_n=force)["input_mm"]
    negative, positive = (abs(free) * 2, abs(free) / 2)
    if force < 0:
        negative, positive = positive, negative

    result = rail_travel(
        comp,
        supports=supports,
        force_n=force,
        limits_mm={"end": (negative, positive)},
    )

    assert result["requested_force_n"] == force
    assert result["contacts"] == ["end"]
    assert result["response"]["input_mm"] == pytest.approx(free / 2)


def test_rail_travel_without_contact_keeps_requested_response():
    comp = beam()
    supports = {"base": "clamp", "end": "pin_slot_y"}
    full = joint_response(comp, supports=supports, force_n=0.1)
    result = rail_travel(
        comp,
        supports=supports,
        force_n=0.1,
        limits_mm={"end": (abs(full["input_mm"]) * 2, abs(full["input_mm"]) * 2)},
    )

    assert result["contacts"] == []
    assert result["response"] == full


def test_numpy_float32_allowance_at_boundary_does_not_create_false_contact():
    comp = beam()
    supports = {"base": "clamp", "end": "pin_slot_y"}
    force = 0.1 / 1.44
    full = joint_response(comp, supports=supports, force_n=force)
    result = rail_travel(
        comp,
        supports=supports,
        force_n=force,
        limits_mm={"end": (np.float32(0.1), np.float32(0.1))},
    )

    assert full["supports"]["end"]["y_mm"] == pytest.approx(0.1)
    assert result["contacts"] == []
    assert result["response"] == full


def test_slotted_cantilever_residual_does_not_inherit_decimal_inexact_trap():
    comp = beam()
    supports = {"base": "clamp", "end": "pin_slot_y"}
    with localcontext() as decimal_context:
        decimal_context.traps[Inexact] = True
        result = rail_travel(
            comp,
            supports=supports,
            force_n=0.1 / 1.44,
            limits_mm={"end": (0.1001, 0.1001)},
        )
        assert decimal_context.traps[Inexact]

    assert result["contacts"] == []
    assert result["response"]["supports"]["end"]["y_mm"] == pytest.approx(0.1)


def test_rail_travel_zero_allowance_contacts_at_zero_force():
    supports = {"base": "clamp", "end": "pin_slot_y"}
    result = rail_travel(beam(), supports=supports, force_n=0.1, limits_mm={"end": (10.0, 0.0)})

    assert result["contacts"] == ["end"]
    assert result["response"]["input_mm"] == pytest.approx(0.0)
    assert result["response"]["supports"]["end"]["fy_n"] == pytest.approx(0.0)


@pytest.mark.parametrize(
    "limits",
    [
        {"end": (-0.1, 1.0)},
        {"end": (1.0, float("nan"))},
        {"end": (1.0, float("inf"))},
        {"end": (True, 1.0)},
        {"unknown": (1.0, 1.0)},
        {"end": (1.0,)},
    ],
)
def test_rail_travel_rejects_bad_limits(limits):
    with pytest.raises(ValueError):
        rail_travel(
            beam(), supports={"base": "clamp", "end": "pin_slot_y"}, force_n=0.1, limits_mm=limits
        )


def test_rail_travel_rejects_nonrail_support():
    with pytest.raises(ValueError):
        rail_travel(
            beam(),
            supports={"base": "clamp", "end": "pin"},
            force_n=0.1,
            limits_mm={"end": (1.0, 1.0)},
        )


@pytest.mark.parametrize(
    "fraction, contacts", [(0.8, ["mid"]), (0.50000000001, ["mid"]), (0.5, ["end", "mid"])]
)
def test_first_of_two_rails_and_simultaneous_contact(fraction, contacts):
    comp = beam(center=True)
    comp = replace(comp, anchors=(*comp.anchors, Anchor("mid", "mount", 30, 0)))
    supports = {"base": "clamp", "mid": "pin_slot_y", "end": "pin_slot_y"}
    full = joint_response(comp, supports=supports, force_n=0.1)["supports"]
    limits = {"end": (0, full["end"]["y_mm"] * fraction), "mid": (0, full["mid"]["y_mm"] / 2)}
    result = rail_travel(comp, supports=supports, force_n=0.1, limits_mm=limits)
    assert result["contacts"] == contacts
    assert result["response"]["force_n"] == pytest.approx(0.05)
    assert result["response"]["supports"]["base"]["fy_n"] == pytest.approx(-0.05)


@pytest.mark.parametrize("segments", [5, 15])
def test_rail_contact_at_analytical_tip_displacement(segments):
    limit = 0.1 * 30**3 / (3 * EI)
    result = rail_travel(
        beam(segments=segments),
        supports={"base": "clamp", "end": "pin_slot_y"},
        force_n=0.1,
        limits_mm={"end": (0, limit)},
    )
    assert result["contacts"] == ["end"]
    assert result["response"]["force_n"] == pytest.approx(0.1)


@pytest.mark.parametrize("vertical", [False, True])
def test_stationary_end_does_not_mask_midspan_contact(vertical):
    comp = beam(vertical, center=True)
    mid = (0, 30) if vertical else (30, 0)
    comp = replace(comp, anchors=(*comp.anchors, Anchor("mid", "mount", *mid)))
    result = rail_travel(
        comp,
        supports={
            "base": "pin",
            "mid": "pin_slot_x" if vertical else "pin_slot_y",
            "end": "pin_slot_y" if vertical else "pin_slot_x",
        },
        force_n=0.1,
        limits_mm={"end": (0, 0), "mid": (0, 0.036)},
    )
    assert result["contacts"] == ["mid"]
    assert result["response"]["force_n"] == pytest.approx(0.05)
    assert result["response"]["output_mm"] == pytest.approx(0.036)


def test_tiny_load_still_reaches_zero_allowance():
    result = rail_travel(
        beam(),
        supports={"base": "clamp", "end": "pin_slot_y"},
        force_n=1e-16,
        limits_mm={"end": (1, 0)},
    )
    assert result["contacts"] == ["end"]
    assert result["response"]["force_n"] == 0


def symmetric_frame(width, segments):
    params = {**beam().modules[0].parameters, "thickness_mm": width, "n_seg": segments}
    blades = [(50, 50, 0), (80, 50, 0), (50, 80, 0), (80, 80, 0), (50, 50, 90), (110, 50, 90)]
    comp = Composition(
        envelope=EnvelopeRect(width_mm=200, height_mm=200),
        modules=tuple(
            ModuleInstance(f"b{i}", "fixed_guided_blade", x, y, angle, params)
            for i, (x, y, angle) in enumerate(blades)
        ),
        anchors=(
            Anchor("mid", "mount", 80, 50),
            Anchor("top", "mount", 80, 80),
            Anchor("drive", "input", 80, 50, force_axis="y"),
            Anchor("read", "output", 80, 50, motion_axis="y"),
        ),
    )
    return comp


@pytest.mark.parametrize("width,segments", [(0.5, 5), (0.1, 20), (0.05, 10), (0.05, 250)])
def test_symmetric_frame_ignores_cancellation_at_stationary_slot(width, segments):
    comp = symmetric_frame(width, segments)
    # Scale the applied load with EI to retain the same nominal bending travel.
    force = 0.1 * (width / 0.5) ** 3
    result = rail_travel(
        comp,
        force_n=force,
        supports={"mid": "slider_y", "top": "pin_slot_x"},
        limits_mm={"mid": (0.036, 0.036), "top": (0, 0)},
    )
    assert result["contacts"] == ["mid"]
    assert result["response"]["input_mm"] == pytest.approx(0.036)
    assert result["response"]["force_n"] == pytest.approx(force / 2, rel=0.001)


@pytest.mark.parametrize("reverse", [False, True])
def test_rigid_sides_preserve_mirror_symmetry(reverse):
    comp = symmetric_frame(0.05, 5)
    modules = comp.modules[:4] + tuple(
        replace(
            m, module_id="rigid_link_straight", parameters={"length_mm": 30, "link_width_mm": 6}
        )
        for m in comp.modules[4:]
    )
    result = rail_travel(
        replace(comp, modules=modules[::-1] if reverse else modules),
        force_n=0.0001,
        supports={"mid": "slider_y", "top": "pin_slot_x"},
        limits_mm={"mid": (0.01, 0.01), "top": (0, 0)},
    )
    assert result["contacts"] == ["mid"]
    assert result["response"]["force_n"] == pytest.approx(0.00005419, rel=0.001)


@pytest.mark.parametrize("force", [0.1, 0.11])
def test_endpoint_tolerance_does_not_create_a_tie(force):
    comp = beam(center=True)
    comp = replace(comp, anchors=(*comp.anchors, Anchor("mid", "mount", 30, 0)))
    supports = {"base": "clamp", "mid": "pin_slot_y", "end": "pin_slot_y"}
    full = joint_response(comp, supports=supports, force_n=0.1)["supports"]
    limits = {
        "end": (0, full["end"]["y_mm"] * (1 - 8e-13)),
        "mid": (0, full["mid"]["y_mm"] * (1 + 8e-13)),
    }
    result = rail_travel(comp, supports=supports, force_n=force, limits_mm=limits)
    assert result["contacts"] == ["end"]


def test_strain_factor_recovers_standard_frame_stiffness():
    import numpy as np

    from flexure_designer_gen3.builder.freeform_seed import validated_frame
    from flexure_designer_gen3.builder.grounded_joints import _strain_matrix
    from flexure_designer_gen3.nonlinear_linear_solve import _assemble

    comp = symmetric_frame(0.5, 5)
    anchors = (replace(comp.anchors[0], pin_dofs=("x", "rz")), *comp.anchors[1:])
    model = validated_frame(replace(comp, anchors=anchors)).model
    stiffness, dofs, _ = _assemble(model, None)
    strain = _strain_matrix(model, dofs)
    np.testing.assert_allclose(strain.T @ strain, stiffness, rtol=1e-12, atol=1e-10)


def _rigid_sides_with_rail_mounts(reverse=False):
    comp = symmetric_frame(0.05, 5)
    modules = comp.modules[:4] + tuple(
        replace(
            module,
            module_id="rigid_link_straight",
            parameters={"length_mm": 30, "link_width_mm": 6},
        )
        for module in comp.modules[4:]
    )
    anchors = tuple(anchor for anchor in comp.anchors if anchor.id != "mid") + (
        Anchor("left", "mount", 50, 50),
        Anchor("right", "mount", 110, 50),
    )
    if reverse:
        modules = modules[::-1]
    return replace(comp, modules=modules, anchors=anchors)


@pytest.mark.parametrize("reverse", [False, True])
def test_symmetric_rail_contacts_survive_cancellation_and_module_order(reverse):
    result = rail_travel(
        _rigid_sides_with_rail_mounts(reverse),
        force_n=0.0001,
        supports={"top": "clamp", "left": "pin_slot_y", "right": "pin_slot_y"},
        limits_mm={"left": (0.005, 0.005), "right": (0.005, 0.005)},
    )

    assert result["contacts"] == ["left", "right"]


def test_distinct_symmetric_rail_limits_keep_first_contact_separate():
    result = rail_travel(
        _rigid_sides_with_rail_mounts(),
        force_n=0.0001,
        supports={"top": "clamp", "left": "pin_slot_y", "right": "pin_slot_y"},
        limits_mm={"left": (0.005, 0.005), "right": (0.02, 0.02)},
    )

    assert result["contacts"] == ["left"]


@pytest.mark.parametrize("thickness", [0.15, 0.5, 0.1])
@pytest.mark.parametrize("reverse", [False, True])
def test_symmetric_x_slot_contacts_group_solver_roundoff(thickness, reverse):
    comp = _rigid_sides_with_rail_mounts(reverse)
    modules = tuple(
        replace(module, parameters={**module.parameters, "thickness_mm": thickness})
        if module.module_id == "fixed_guided_blade"
        else module
        for module in comp.modules
    )
    comp = replace(comp, modules=modules)
    result = rail_travel(
        comp,
        force_n=5.0,
        supports={"top": "clamp", "left": "pin_slot_x", "right": "pin_slot_x"},
        limits_mm={"left": (0.00002, 0.00002), "right": (0.00002, 0.00002)},
    )

    assert result["contacts"] == ["left", "right"]


@pytest.mark.parametrize("reverse", [False, True])
def test_reversed_cardinal_blade_keeps_symmetric_x_slot_contacts(reverse):
    comp = _rigid_sides_with_rail_mounts(reverse)
    modules = tuple(
        replace(
            module,
            x_mm=80 if module.instance_id == "b0" else module.x_mm,
            rotation_deg=180 if module.instance_id == "b0" else module.rotation_deg,
            parameters={**module.parameters, "thickness_mm": 0.1}
            if module.module_id == "fixed_guided_blade"
            else module.parameters,
        )
        for module in comp.modules
    )
    result = rail_travel(
        replace(comp, modules=modules),
        force_n=5.0,
        supports={"top": "clamp", "left": "pin_slot_x", "right": "pin_slot_x"},
        limits_mm={"left": (0.00002, 0.00002), "right": (0.00002, 0.00002)},
    )

    assert result["contacts"] == ["left", "right"]


@pytest.mark.parametrize("reverse", [False, True])
def test_symmetric_angled_rigid_sides_keep_x_slot_contacts(reverse):
    comp = _rigid_sides_with_rail_mounts(reverse)
    side_length = 30 * 2**0.5
    modules = []
    for module in comp.modules:
        if module.module_id == "fixed_guided_blade":
            params = {**module.parameters, "thickness_mm": 0.3}
            if module.instance_id == "b2":
                module = replace(module, x_mm=20, parameters={**params, "length_mm": 60})
            elif module.instance_id == "b3":
                module = replace(module, x_mm=80, parameters={**params, "length_mm": 60})
            else:
                module = replace(module, parameters=params)
        elif module.instance_id == "b4":
            module = replace(
                module, rotation_deg=135, parameters={"length_mm": side_length, "link_width_mm": 6}
            )
        elif module.instance_id == "b5":
            module = replace(
                module, rotation_deg=45, parameters={"length_mm": side_length, "link_width_mm": 6}
            )
        modules.append(module)
    result = rail_travel(
        replace(comp, modules=tuple(modules)),
        force_n=0.1,
        supports={"top": "clamp", "left": "pin_slot_x", "right": "pin_slot_x"},
        limits_mm={"left": (0.000002, 0.000002), "right": (0.000002, 0.000002)},
    )

    assert result["contacts"] == ["left", "right"]
