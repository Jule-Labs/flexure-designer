from dataclasses import replace
from math import isfinite

import pytest

from flexure_designer_gen3.builder.composition import ModuleInstance
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.freeform_seed import evaluate, overlap_guard
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_primitives import to_composition
from flexure_designer_gen3.builder.stage_stock import slotted


def test_imposed_stroke_matches_the_analytical_cantilever():
    comp = get_example("single_blade_cantilever")
    stroke = 0.1
    result = evaluate(comp, stroke)

    steel_modulus = 200_000
    length = 30
    thickness = 0.5
    depth = 3
    inertia = depth * thickness**3 / 12
    assert result == pytest.approx(
        {
            "ratio": 1.0,
            "travel_mm": stroke,
            "force": 3 * steel_modulus * inertia * stroke / length**3,
            "input_side_um": 0.0,
            "drift": 0.0,
            "tilt": 1e6 * 3 * stroke / (2 * length),
            "stress": 3 * steel_modulus * thickness * stroke / (2 * length**2),
            "output_sign": 1,
        }
    )


def test_precision_reducer_reads_the_output_anchor_and_axes():
    comp = get_example("precision_reducer")
    full = evaluate(comp, 0.1)
    half = evaluate(comp, 0.05)

    assert full["ratio"] == pytest.approx(100.06, rel=1e-3)
    assert full["output_sign"] == -1
    assert full["input_side_um"] == pytest.approx(1.91, abs=0.01)
    assert full["drift"] == pytest.approx(0.59, abs=0.01)
    assert half["ratio"] == pytest.approx(full["ratio"])
    assert half["drift"] == pytest.approx(full["drift"])
    for metric in ("travel_mm", "force", "input_side_um", "tilt", "stress"):
        assert half[metric] == pytest.approx(full[metric] / 2)


@pytest.mark.parametrize("stroke", [0.0, -0.1, float("nan"), float("inf")])
def test_positive_finite_input_stroke_is_required(stroke):
    with pytest.raises(ValueError, match="positive finite input stroke"):
        evaluate(get_example("single_blade_cantilever"), stroke)


def test_anchors_and_grounding_must_resolve_before_drive_is_imposed():
    comp = get_example("single_blade_cantilever")
    mount, drive, output = comp.anchors
    bad_cases = [
        ((mount, output), "exactly one input and one output"),
        ((mount, drive, output, replace(drive, id="other")), "exactly one input and one output"),
        ((drive, output), "at least one mount"),
        ((replace(mount, x_mm=4), drive, output), "Snap mount anchor"),
        ((replace(mount, pin_dofs=("x", "rz")), drive, output), "unrestrained rigid-body"),
        ((mount, replace(drive, x_mm=4), output), "Snap input anchor"),
        ((mount, drive, replace(output, x_mm=4)), "output anchor not coincident"),
        ((mount, replace(drive, x_mm=0), output), "input axis is fixed"),
        ((mount, drive, replace(output, x_mm=0)), "output axis is fixed"),
        ((mount, drive, replace(output, motion_axis="x")), "no measurable travel"),
    ]
    for anchors, message in bad_cases:
        with pytest.raises(ValueError, match=message):
            evaluate(replace(comp, anchors=anchors), 0.1)


def test_disconnected_module_is_rejected():
    comp = get_example("single_blade_cantilever")
    blade = comp.modules[0]
    floating = replace(blade, instance_id="floating", y_mm=30)
    with pytest.raises(ValueError, match="not connected"):
        evaluate(replace(comp, modules=(blade, floating)), 0.1)


@pytest.mark.parametrize("stock", [False, True])
def test_edited_stage_conversion_is_evaluated_as_native_modules(stock):
    spec = StageSpec(height=80, depth=12, ratio=20)
    pattern = Pattern("single", 31.27, 0.411, 2, 3.395, 24.52, 0.22, 0.0, 0.26)
    layout = build(spec, pattern)
    comp = to_composition(spec, pattern, slotted(spec, layout) if stock else layout)
    baseline = evaluate(comp, spec.stroke)
    blade = next(module for module in comp.modules if module.module_id == "fixed_guided_blade")
    thickness = blade.parameters["thickness_mm"] * 0.98
    edited = replace(blade, parameters={**blade.parameters, "thickness_mm": thickness})
    candidate = replace(
        comp, modules=tuple(edited if module == blade else module for module in comp.modules)
    )

    overlap_guard(comp)(candidate)
    result = evaluate(candidate, spec.stroke)
    assert all(isfinite(metric) for metric in result.values())
    assert 15 < result["ratio"] < 20
    assert result["force"] != pytest.approx(baseline["force"])
    assert result["output_sign"] == 1


def test_overlap_guard_allows_source_contacts_and_rejects_new_interference():
    comp = get_example("single_blade_cantilever")
    blade = comp.modules[0]
    obstacle = ModuleInstance(
        "nearby", "rigid_island", x_mm=15, y_mm=20.4, parameters={"height_mm": 0.6, "width_mm": 8}
    )
    source = replace(comp, modules=(blade, obstacle))
    guard = overlap_guard(source)
    guard(source)
    narrower = replace(blade, parameters={**blade.parameters, "thickness_mm": 0.45})
    guard(replace(source, modules=(narrower, obstacle)))
    thicker = replace(blade, parameters={**blade.parameters, "thickness_mm": 0.7})
    with pytest.raises(ValueError, match="new overlap between blade and nearby"):
        guard(replace(source, modules=(thicker, obstacle)))
