"""The coupled audit drives one input anchor. It must use that anchor's stroke and say so (#50)."""

from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.lowering import lower_composition_to_model

A = Anchor(id="A", role="input", x_mm=60, y_mm=20, force_axis="y", max_stroke_mm=0.1)
B = Anchor(id="B", role="input", x_mm=60, y_mm=80, force_axis="y", max_stroke_mm=1.0)


def _two_stages(*inputs):
    """Two guides for y motion, one above the other, joined by a vertical blade."""
    blade = {"length_mm": 35.0, "thickness_mm": 0.8, "out_of_plane_thickness_mm": 3.0,
             "n_seg": 8, "material": "Al6061T6"}
    modules = [ModuleInstance("link", "fixed_guided_blade", 60, 35, 90,
                              {**blade, "length_mm": 30.0})]
    mounts = []
    for name, y in (("lower", 27.5), ("upper", 72.5)):
        modules.append(ModuleInstance(f"{name}_stage", "rigid_island", 60, y, 0,
                                      {"width_mm": 20.0, "height_mm": 15.0}))
        for side, x, angle in (("left", 15, 0), ("right", 105, 180)):
            modules.append(ModuleInstance(f"{name}_{side}", "fixed_guided_blade", x, y, angle,
                                          dict(blade)))
            mounts.append(Anchor(id=f"{name}_{side}_mount", role="mount", x_mm=x, y_mm=y))
    out = Anchor(id="out", role="output", x_mm=60, y_mm=80, motion_axis="y")
    return Composition(envelope=EnvelopeRect(120, 100), modules=tuple(modules),
                       anchors=(*mounts, *inputs, out))


def _input_warnings(result):
    return [w for w in result.composition_warnings if "drives one input only" in w]


@pytest.mark.parametrize("inputs, driven, ignored", [((A, B), B, A), ((B, A), A, B)])
def test_stroke_comes_from_the_driven_input(inputs, driven, ignored):
    comp = _two_stages(*inputs)
    assert lower_composition_to_model(comp).input_anchor_id == driven.id
    result = audit_composition(comp)
    assert result.coupled_converged, result.coupled_failure_reason
    assert result.declared_input_stroke_mm == driven.max_stroke_mm
    assert result.coupled_actual_input_stroke_mm == pytest.approx(driven.max_stroke_mm, rel=0.011)
    # The same load case as a design that declares only the driven input.
    alone = audit_composition(_two_stages(driven))
    assert result.badge == alone.badge
    assert result.coupled_actuation_force_n == pytest.approx(alone.coupled_actuation_force_n)
    assert result.max_sum_stress_mpa == pytest.approx(alone.max_sum_stress_mpa)
    (warning,) = _input_warnings(result)
    assert f"{driven.id!r}, at its {driven.max_stroke_mm:g} mm" in warning
    assert f"left free: {ignored.id!r}" in warning
    assert not _input_warnings(alone)


def test_input_off_every_port_does_not_set_the_stroke():
    stray = replace(B, x_mm=5, y_mm=95, max_stroke_mm=5.0)
    result = audit_composition(_two_stages(stray, A))
    assert result.declared_input_stroke_mm == A.max_stroke_mm
    assert len(_input_warnings(result)) == 1


def test_single_input_audit_is_unchanged():
    result = audit_composition(get_example("parallel_guide"))
    assert result.badge == "audit-valid" and result.declared_input_stroke_mm == 0.1
    assert not _input_warnings(result)
