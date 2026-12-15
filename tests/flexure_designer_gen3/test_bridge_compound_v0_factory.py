"""Topology tests for the bridge_compound_v0 factory.

Task M5-2 step 2.5 (2026-05-15).  Uses build_composite_candidate (the
actual dispatch function in families.py) rather than the plan's
family_to_architecture alias — same semantics, correct API surface.
"""
from __future__ import annotations

from flexure_designer_gen3.bridge_compound_v0 import bridge_compound_v0_spec
from flexure_designer_gen3.families import build_composite_candidate


def test_bridge_compound_v0_factory_compiles():
    """build_composite_candidate('bridge_compound', spec=spec) returns a candidate."""
    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    assert cand.family_id == "bridge_compound"
    assert len(cand.bodies) >= 6  # mount + input + 4 carriers + output
    assert len(cand.flexures) >= 6  # at least 4 compliant + 2 rigid couplers


def test_bridge_compound_v0_factory_body_inventory():
    """All passive-body names from the spec appear in the candidate's bodies."""
    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    body_names = {b.name for b in cand.bodies}
    assert "mount" in body_names
    assert "input" in body_names
    assert "output" in body_names
    assert "arm_left_lower" in body_names
    assert "arm_right_lower" in body_names
    assert "arm_left_upper" in body_names
    assert "arm_right_upper" in body_names


def test_bridge_compound_v0_factory_edge_families_are_primitive():
    """Every edge is one of the primitive families (composites don't appear on edges)."""
    from flexure_designer_gen3.architecture import PRIMITIVE_FAMILIES

    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    for edge in cand.flexures:
        assert edge.family in PRIMITIVE_FAMILIES, (
            f"edge {edge.name}: family {edge.family!r} not in PRIMITIVE_FAMILIES"
        )


def test_bridge_compound_v0_factory_has_left_and_right_arm_edges():
    """Topology check: both left and right arms have compliant blade pairs."""
    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    edge_names = [e.name for e in cand.flexures]
    assert any("left_lower_blade_pair" in n for n in edge_names)
    assert any("right_lower_blade_pair" in n for n in edge_names)
    assert any("left_upper_blade_pair" in n for n in edge_names)
    assert any("right_upper_blade_pair" in n for n in edge_names)


def test_bridge_compound_v0_factory_mirror_policy():
    """Right-arm blades mirror left-arm blades for active-param sharing."""
    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    by_name = {e.name: e for e in cand.flexures}
    right_lower = by_name["bridge_compound__right_lower_blade_pair"]
    assert right_lower.mirror_of == "bridge_compound__left_lower_blade_pair", (
        f"right_lower_blade_pair must mirror left_lower_blade_pair; got "
        f"mirror_of={right_lower.mirror_of!r}"
    )


def test_bridge_compound_v0_factory_compiles_to_nonlinear_model():
    """End-to-end: compile to BeamNetwork + NonlinearModel at PARAMETRIC mode."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.nonlinear_compiler import (
        CompileMode,
        compile_nonlinear_model,
    )

    spec = bridge_compound_v0_spec()
    cand = build_composite_candidate("bridge_compound", spec=spec)
    compiled = compile_candidate(spec, cand)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    assert len(model.nodes) > 0
    assert len(model.elements) > 0
    # All blade endpoints must lie within the 60x60 domain (geometry
    # containment — hard stop condition per plan §0).
    for node in model.nodes:
        assert 0.0 <= node.x_mm <= 60.0, (
            f"node {node.name} x={node.x_mm} out of domain"
        )
        assert 0.0 <= node.y_mm <= 60.0, (
            f"node {node.name} y={node.y_mm} out of domain"
        )
