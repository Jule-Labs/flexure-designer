import pytest

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.fixed_layout import make_layout
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.stiffness_map import stiffness_map

_DEFAULTS = {
    "guide": {
        "width": 100.0, "height": 100.0, "x": 45.0, "y": 50.0, "span": 30.0,
        "reach": 26.0, "length": 14.0, "thickness": 0.35,
    },
    "reducer": {
        "width": 250.0, "height": 70.0, "x": 60.0, "y": 24.0, "span": 98.0,
        "reach": 60.0, "length": 41.3, "thickness": 0.5,
    },
}
_LOCAL_ANCHORS = {
    "guide": ((0.0, 15.0), (0.0, -15.0), (0.0, 0.0), (26.0, 0.0)),
    "reducer": ((0.0, 0.0), (98.0, 17.0), (-41.3, 6.0), (158.0, 21.0)),
}


def _layout(kind: str, axis: str = "y", **updates):
    p = {**_DEFAULTS[kind], "depth": 3.0, "stroke": 1.0}
    if axis == "x":
        # Rotate both the mechanism and envelope, with the envelope rebased at the origin.
        p.update(width=p["height"], height=p["width"], x=p["y"], y=p["width"] - p["x"])
    return make_layout(kind=kind, axis=axis, **{**p, **updates})


@pytest.mark.parametrize("kind", _DEFAULTS)
@pytest.mark.parametrize("axis,dof", [("x", 0), ("y", 1)])
def test_default_layout_keeps_ports_on_geometry_and_passes_wire_edm(kind, axis, dof):
    comp = _layout(kind, axis)
    p = _DEFAULTS[kind]
    assert tuple(a.role for a in comp.anchors) == ("mount", "mount", "input", "output")
    for anchor, (dx, dy) in zip(comp.anchors, _LOCAL_ANCHORS[kind], strict=True):
        if axis == "y":
            expected = (p["x"] + dx, p["y"] + dy)
        else:
            expected = (p["y"] + dy, p["width"] - p["x"] - dx)
        assert (anchor.x_mm, anchor.y_mm) == pytest.approx(expected)
    drive, readout = comp.anchors[2:]
    assert drive.force_axis == readout.motion_axis == axis
    assert drive.max_stroke_mm == 1.0
    lowered = lower_composition_to_model(comp)
    assert lowered.input_dof[0] and lowered.input_dof[1] == dof
    assert lowered.output_dof[0] and lowered.output_dof[1] == dof
    gate = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    assert gate.passed, gate.failures
    ratio = audit_composition(comp).coupled_signed_ratio
    assert ratio is not None
    if kind == "guide":
        assert ratio == pytest.approx(1.0, rel=0.01)
    else:
        assert ratio > 1.0


@pytest.mark.parametrize("kind", _DEFAULTS)
def test_section_updates_preserve_anchors_and_change_stiffness(kind):
    original = _layout(kind)
    changed = _layout(kind, thickness=0.65, depth=5.0)
    assert changed.anchors == original.anchors
    flexures = [m for m in changed.modules if m.module_id in ("fixed_guided_blade", "lever")]
    assert flexures
    for module in flexures:
        p = module.parameters
        assert p["material"] == "spring_steel"
        assert p["out_of_plane_thickness_mm"] == 5.0
        if module.module_id == "lever":
            assert p["hinge_thickness_mm"] == 0.65
        else:
            assert p["thickness_mm"] == (0.4 if module.instance_id == "coupler" else 0.65)

    baseline_k = stiffness_map(original).k
    changed_k = stiffness_map(changed).k
    assert changed_k["y"] > baseline_k["y"] > 0.0
    assert changed_k["z"] > baseline_k["z"] > 0.0


@pytest.mark.parametrize("axis", ["x", "y"])
def test_guide_length_changes_only_internal_geometry(axis):
    original = _layout("guide", axis)
    changed = _layout("guide", axis, length=18.37)
    assert changed.anchors == original.anchors
    blades = [m for m in changed.modules if m.module_id == "fixed_guided_blade"]
    assert len(blades) == 4
    assert all(m.parameters["length_mm"] == 18.37 for m in blades)
    assert stiffness_map(changed).k[axis] < stiffness_map(original).k[axis]


def test_reducer_interface_dimensions_set_pivot_and_port_locations():
    comp = _layout("reducer", span=102.0, length=43.0, reach=59.0)
    expected = [(60.0, 24.0), (162.0, 41.0), (17.0, 30.0), (221.0, 45.0)]
    for anchor, xy in zip(comp.anchors, expected, strict=True):
        assert (anchor.x_mm, anchor.y_mm) == pytest.approx(xy)


@pytest.mark.parametrize("axis", ["x", "y"])
def test_reducer_arm_trades_length_between_levers_with_all_interfaces_fixed(axis):
    original = _layout("reducer", axis)
    changed = _layout("reducer", axis, arm=9.37)
    assert changed.anchors == original.anchors
    first, second = [m for m in changed.modules if m.module_id == "lever"]
    assert first.parameters["output_arm_mm"] == pytest.approx(9.37)
    assert second.parameters["input_arm_mm"] == pytest.approx(88.63)
    lowered = lower_composition_to_model(changed)
    assert lowered.input_dof[0] and lowered.output_dof[0]
