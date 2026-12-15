"""Editable stage conversion preserves the native load paths across save and load."""

from itertools import batched
from math import dist

import pytest
from shapely import Polygon, union_all

from flexure_designer_gen3.builder.composition import composition_from_json, composition_to_json
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    resolve_all_port_worlds,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_primitives import to_composition
from flexure_designer_gen3.builder.stage_stock import slotted

# Winning patterns from the autoRail and autoRail3 presets.
AUTOMATIC = (
    Pattern(
        "crank",
        30,
        0.65,
        split=8,
        reach=4,
        hinge=0.25,
        link=0.25,
        coupler=0.22,
        stack_angle=69,
        seat_span=7,
        output_web=0.24,
        output_arm=16.421,
        outward=True,
        inset=-0.5,
    ),
    Pattern(
        "crank",
        45,
        0.967,
        split=6.474,
        reach=3,
        hinge=0.35,
        link=0.2,
        coupler=0.2,
        stack_angle=60,
        seat_span=7,
        output_web=0.2,
        output_arm=20.607,
        outward=True,
    ),
)


def _outline(composition):
    polygons = []
    for module in composition.modules:
        render = resolve_model(MODULE_REGISTRY[module.module_id].geometry_model)
        polygons.extend(
            Polygon(ring)
            for ring in render(
                module.parameters,
                module.x_mm,
                module.y_mm,
                module.rotation_deg,
            )["outline"]
        )
    return union_all(polygons, grid_size=1e-6)


def _check_connections(composition):
    graph = build_connectivity_graph(composition)
    assert graph.groundable_set == set(graph.nodes)
    lowered = lower_composition_to_model(composition)
    assert len(lowered.fixed_dofs) == 6
    assert lowered.output_dof[0]
    assert all(element.node_a != element.node_b for element in lowered.model.elements)
    return lowered


@pytest.mark.parametrize("pattern", AUTOMATIC)
@pytest.mark.parametrize("profiled", [False, True])
def test_automatic_crank_editable_round_trip(pattern, profiled):
    spec = StageSpec(height=60, drive="piezo", stack_length=30, stroke=0.02)
    stage = build(spec, pattern)
    layout = slotted(spec, stage) if profiled else stage
    composition = to_composition(spec, pattern, layout)
    restored = composition_from_json(composition_to_json(composition))
    assert restored == composition
    lowered = _check_connections(restored)
    assert not lowered.input_dof[0]
    assert [anchor.role for anchor in restored.anchors] == ["mount", "mount", "output"]

    parts = {module.instance_id: module for module in restored.modules}
    ports = resolve_all_port_worlds(restored)
    for i, stack in enumerate(stage.actuators, 1):
        for role in ("drive", "reaction"):
            pos = stage.position(getattr(stack, role))
            assert any(
                point == pytest.approx(pos)
                for key, point in ports.items()
                if key.endswith(f".{role}_seat_{i}")
            )

    elements = [element for element in stage.model.elements if element.family == "web"]
    for i, (first, _, _, last) in enumerate(batched(elements, 4), 1):
        start, end = stage.position(first.node_a), stage.position(last.node_b)
        waist = first.area_mm2 / spec.depth
        key = f"stage_web_{i}"
        neck = layout.web_profiles[i - 1][4] if profiled else 0
        if neck > 0:
            first_blade, last_blade = key + "_a", key + "_b"
            link = parts[key + "_center"]
            assert link.module_id == "rigid_link_straight"
            assert link.parameters["link_width_mm"] == layout.web_profiles[i - 1][3]
            assert link.parameters["length_mm"] == pytest.approx(dist(start, end) - 2 * neck)
            assert ports[f"{first_blade}.guided_end"] == pytest.approx(ports[f"{key}_center.in"])
            assert ports[f"{last_blade}.fixed_end"] == pytest.approx(ports[f"{key}_center.out"])
        else:
            first_blade = last_blade = key
        assert ports[f"{first_blade}.fixed_end"] == pytest.approx(start)
        assert ports[f"{last_blade}.guided_end"] == pytest.approx(end)
        for blade in {first_blade, last_blade}:
            assert parts[blade].parameters["thickness_mm"] == pytest.approx(waist)
            assert parts[blade].parameters["out_of_plane_thickness_mm"] == spec.depth
            assert parts[blade].parameters["length_mm"] == pytest.approx(neck or dist(start, end))

    outline = _outline(restored)
    assert isinstance(outline, Polygon)
    assert outline.intersection(stage.polygon).area / stage.polygon.area > 0.95
    assert all(
        outline.intersection(Polygon(stack.corners)).area < 0.001 for stack in stage.actuators
    )


@pytest.mark.parametrize("fixed", ["bottom", "top", "left", "right"])
def test_nested_stage_fixed_faces(fixed):
    spec = StageSpec(width=100, height=85, fixed=fixed)
    pattern = Pattern("guide", 25, 0.45, nested=True)
    stage = build(spec, pattern)
    composition = to_composition(spec, pattern, stage)
    lowered = _check_connections(composition)
    out = next(anchor for anchor in composition.anchors if anchor.role == "output")
    assert (out.x_mm, out.y_mm) == pytest.approx(spec.world(*stage.position(stage.rail[4])))
    assert (lowered.input_dof[1], lowered.output_dof[1]) == (
        (0, 0) if fixed in ("left", "right") else (1, 1)
    )
    assert _outline(composition).area == pytest.approx(stage.polygon.area)
