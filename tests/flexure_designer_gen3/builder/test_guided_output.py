"""Tests for add_guided_output — the Option-A stiff guided output stage operator."""
from __future__ import annotations

from flexure_designer_gen3.builder.recipes import build_lever
from flexure_designer_gen3.builder.guided_output import add_guided_output
from flexure_designer_gen3.builder.connectivity import build_connectivity_graph
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability


_LEVER = {"input_arm_mm": 10.0, "output_arm_mm": 30.0, "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}


def test_add_guided_output_anchor_contract():
    base = add_guided_output(build_lever(dict(_LEVER)))
    roles = [a.role for a in base.anchors]
    # exactly one input (the drive, unchanged) and one output (the new guide stage);
    # the family's own output anchor is consumed into the internal weld.
    assert roles.count("input") == 1
    assert roles.count("output") == 1
    assert roles.count("mount") >= 2  # family grounds + the new guide's grounds


def test_add_guided_output_declares_the_weld():
    # The weld must be a DECLARED connectivity edge (an extra_snap_point on the guide
    # stage coincident with the family output port), not a bare geometric overlap — else
    # the gate reads the overlap as a crossing and the beam preview leaves the guide free.
    base = add_guided_output(build_lever(dict(_LEVER)))
    stage = next(m for m in base.modules if m.instance_id == "og_stage")
    assert any(sp["id"] == "weld_output" for sp in stage.extra_snap_points)
    edges = {frozenset((a.split(".")[0], b.split(".")[0]))
             for a, b in build_connectivity_graph(base).edges}
    assert frozenset(("lever", "og_stage")) in edges


def test_add_guided_output_base_is_gate_clean():
    # The augmented base (family + welded guided output stage), standalone, manufactures
    # cleanly — the weld is licensed and the guide stage extends into free space.
    base = add_guided_output(build_lever(dict(_LEVER)))
    g = gate_manufacturability(base, "wire_edm", make_overlay=False)
    fails = [f.to_dict() for f in g.failures if f.to_dict().get("severity") in ("fail", "error")]
    assert g.passed, fails
