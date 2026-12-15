"""Tier-1 merge correctness: fusing two fragments that share a coincident
port equals a hand-built monolithic chain — deduped node count, no duplicate
names, connected, converged solve. Family-independent backbone test.

Fixture API notes (composition.py actuals, verified 2026-05-28):
- Envelope class is EnvelopeRect (not Envelope).
- Composition fields: envelope=EnvelopeRect, anchors=tuple, modules=tuple,
  connections=tuple.  Tuples (not lists) required for frozen dataclass.
- Anchor has no dof_axis field; input anchors use force_axis ("x"/"y"),
  output anchors use motion_axis ("x"/"y").
"""
import pytest

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke


def _two_blade_chain_composition():
    """Two collinear fixed_guided_blades end-to-end at (30,0).

    b1: fixed_end at (0,0), guided_end at (30,0)
    b2: fixed_end at (30,0), guided_end at (60,0)

    The two blades share ONE node at x=30 after merging (6+6-1 = 11 nodes).
    Mount anchor at (0,0) clamps b1's fixed end.
    Input + output anchors at (60,0) drive b2's guided end.
    """
    env = EnvelopeRect(width_mm=100.0, height_mm=100.0)
    b1 = ModuleInstance(
        instance_id="b1",
        module_id="fixed_guided_blade",
        parameters={"length_mm": 30.0, "n_seg": 5},
        x_mm=0.0,
        y_mm=0.0,
        rotation_deg=0.0,
    )
    b2 = ModuleInstance(
        instance_id="b2",
        module_id="fixed_guided_blade",
        parameters={"length_mm": 30.0, "n_seg": 5},
        x_mm=30.0,
        y_mm=0.0,
        rotation_deg=0.0,
    )
    anchors = (
        Anchor(id="mount", role="mount",
               x_mm=0.0, y_mm=0.0,
               max_stroke_mm=0.0),
        Anchor(id="drive", role="input",
               x_mm=60.0, y_mm=0.0,
               force_axis="y", max_stroke_mm=0.05),
        Anchor(id="out", role="output",
               x_mm=60.0, y_mm=0.0,
               motion_axis="y"),
    )
    return Composition(
        envelope=env,
        modules=(b1, b2),
        anchors=anchors,
        connections=(),
    )


def test_merge_fuses_coincident_ports_into_one_node():
    comp = _two_blade_chain_composition()
    lowered = lower_composition_to_model(comp)
    names = [n.name for n in lowered.model.nodes]
    assert len(names) == len(set(names)), "duplicate node names"
    assert len(names) == 11, (
        f"expected 11 nodes (6+6-1 fused), got {len(names)}: {names}"
    )
    fs = verify_finite_stroke(
        lowered.model,
        input_dof=lowered.input_dof,
        output_dof=lowered.output_dof,
        target_output_stroke_mm=0.05,
        base_loads=lowered.base_loads,
        fixed_dofs=lowered.fixed_dofs,
        n_steps=20,
    )
    assert fs.converged, fs.failure_reason


def test_merge_does_not_fuse_noncoincident_island_ports():
    """A single rigid_island has hub + 4 ports (5 nodes). The N/S ports
    are at different world-y coords, E/W at different world-x coords.
    None of them are coincident, so no merging occurs.

    The mount anchor at the N port's world position does NOT add a node;
    it labels the existing port_n node as fixed.

    rigid_island default: width=30, height=20, placed at (50,50).
    port_n at (50, 60), port_s at (50, 40) — clearly non-coincident.

    Expected node count: 5 (hub + port_n + port_e + port_s + port_w).
    """
    env = EnvelopeRect(width_mm=100.0, height_mm=100.0)
    isl = ModuleInstance(
        instance_id="i1",
        module_id="rigid_island",
        parameters={"width_mm": 30.0, "height_mm": 20.0},
        x_mm=50.0,
        y_mm=50.0,
        rotation_deg=0.0,
    )
    # port_n is at world (50, 60) for height_mm=20, centre at y=50
    comp = Composition(
        envelope=env,
        modules=(isl,),
        anchors=(
            Anchor(id="mount", role="mount",
                   x_mm=50.0, y_mm=60.0,
                   max_stroke_mm=0.0),
        ),
        connections=(),
    )
    lowered = lower_composition_to_model(comp)
    assert len(lowered.model.nodes) == 5, (
        f"expected 5 nodes (hub + 4 ports), got {len(lowered.model.nodes)}: "
        f"{[n.name for n in lowered.model.nodes]}"
    )


def test_disconnected_composition_raises():
    """Two blades far apart with no shared node: lowering must raise ValueError."""
    env = EnvelopeRect(width_mm=200.0, height_mm=200.0)
    b1 = ModuleInstance(
        instance_id="b1",
        module_id="fixed_guided_blade",
        parameters={"length_mm": 30.0, "n_seg": 5},
        x_mm=0.0,
        y_mm=0.0,
        rotation_deg=0.0,
    )
    b2 = ModuleInstance(
        instance_id="b2",
        module_id="fixed_guided_blade",
        parameters={"length_mm": 30.0, "n_seg": 5},
        x_mm=100.0,
        y_mm=100.0,
        rotation_deg=0.0,
    )
    comp = Composition(
        envelope=env,
        modules=(b1, b2),
        anchors=(
            Anchor(id="mount", role="mount",
                   x_mm=0.0, y_mm=0.0,
                   max_stroke_mm=0.0),
            Anchor(id="drive", role="input",
                   x_mm=30.0, y_mm=0.0,
                   force_axis="y", max_stroke_mm=0.05),
        ),
        connections=(),
    )
    with pytest.raises(ValueError):
        lower_composition_to_model(comp)
