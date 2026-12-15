"""Connectivity transmission edge: a stage chained off a compliant module's
output (a second lever, or a precision reducer's guided stage) must be reachable
from the input anchor — not flagged an orphan. Re-added when the precision
reducer became a real consumer of chaining."""
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph, check_port_connectivity,
)
import flexure_designer_gen3.builder  # registration


def _two_lever_chain():
    P = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_length_mm": 4.0,
         "hinge_thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    # lev1.output (64,14) coincides with lev2.input (64,14).
    return Composition(
        envelope=EnvelopeRect(width_mm=160.0, height_mm=120.0),
        anchors=(
            Anchor(id="m1", role="mount", x_mm=40.0, y_mm=10.0),
            Anchor(id="m2", role="mount", x_mm=72.0, y_mm=10.0),
            Anchor(id="drive", role="input", x_mm=32.0, y_mm=14.0, force_n=1.0, max_stroke_mm=0.02, force_axis="y"),
            Anchor(id="readout", role="output", x_mm=96.0, y_mm=14.0, motion_axis="y"),
        ),
        modules=(
            ModuleInstance(instance_id="lev1", module_id="lever", x_mm=40.0, y_mm=10.0, rotation_deg=0.0, parameters=dict(P)),
            ModuleInstance(instance_id="lev2", module_id="lever", x_mm=72.0, y_mm=10.0, rotation_deg=0.0, parameters=dict(P)),
        ),
    )


def test_chained_stage_is_reachable_not_orphan():
    comp = _two_lever_chain()
    graph = build_connectivity_graph(comp)
    issues, _ = check_port_connectivity(comp, graph)
    # The transmission edge lets the BFS traverse lev1.input -> lev1.output, so the
    # downstream lev2 (coincident with lev1.output) is reachable -> no orphan.
    assert not any("orphan" in s.lower() for s in issues), issues
    # lev2's ports are in the input-reachable set.
    assert any(ref.startswith("lev2.") for ref in graph.input_set), sorted(graph.input_set)
