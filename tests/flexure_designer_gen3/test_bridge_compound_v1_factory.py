"""Topology tests for the bridge_compound_v1 factory.

M5-v1-2 (2026-05-15). Uses build_composite_candidate (the actual dispatch
function in families.py) — same convention as the v0 factory test.

7 tests:
1. test_bridge_compound_v1_factory_compiles        — candidate; 7 bodies + 8 flexures.
2. test_bridge_compound_v1_factory_body_inventory  — all 7 named bodies with correct roles.
3. test_bridge_compound_v1_factory_edge_families_are_primitive — every edge in PRIMITIVE_FAMILIES.
4. test_bridge_compound_v1_factory_has_toggle_and_bridge_edges — toggle + bridge edges, correct source/target.
5. test_bridge_compound_v1_factory_y_guide_anchors_horizontal_chord — F3: anchor y == guided body y.
6. test_bridge_compound_v1_factory_mirror_policy   — mirror_of wiring for toggle, bridge arm, output guide.
7. test_bridge_compound_v1_factory_compiles_to_nonlinear_model — end-to-end at PARAMETRIC; all nodes in 60×60 domain.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.bridge_compound_v1 import bridge_compound_v1_spec
from flexure_designer_gen3.families import build_composite_candidate


def test_bridge_compound_v1_factory_compiles():
    """build_composite_candidate('bridge_compound_v1', spec=spec) returns a candidate
    with exactly 7 bodies (mount + 6 passive) and 8 flexures.
    """
    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    assert cand.family_id == "bridge_compound_v1"
    assert len(cand.bodies) == 7, (
        f"expected 7 bodies (mount + 6 passive); got {len(cand.bodies)}: "
        f"{[b.name for b in cand.bodies]}"
    )
    assert len(cand.flexures) == 8, (
        f"expected 8 flexures; got {len(cand.flexures)}: "
        f"{[e.name for e in cand.flexures]}"
    )


def test_bridge_compound_v1_factory_body_inventory():
    """All 7 named bodies are present with the correct roles."""
    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    by_name = {b.name: b for b in cand.bodies}

    assert set(by_name.keys()) == {
        "mount",
        "input",
        "output",
        "arm_left_base",
        "arm_right_base",
        "anchor_input",
        "anchor_output",
    }, f"unexpected body names: {set(by_name.keys())}"

    assert by_name["mount"].role == "mount"
    assert by_name["input"].role == "input"
    assert by_name["output"].role == "output"
    assert by_name["arm_left_base"].role == "carrier"
    assert by_name["arm_right_base"].role == "carrier"
    assert by_name["anchor_input"].role == "grounded_reaction"
    assert by_name["anchor_output"].role == "grounded_reaction"


def test_bridge_compound_v1_factory_edge_families_are_primitive():
    """Every edge family is a member of PRIMITIVE_FAMILIES (only rigid_link or parallel_blade)."""
    from flexure_designer_gen3.architecture import PRIMITIVE_FAMILIES

    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    for edge in cand.flexures:
        assert edge.family in PRIMITIVE_FAMILIES, (
            f"edge {edge.name!r}: family {edge.family!r} not in PRIMITIVE_FAMILIES"
        )
    # Specific check: only rigid_link or parallel_blade used
    for edge in cand.flexures:
        assert edge.family in {"rigid_link", "parallel_blade"}, (
            f"edge {edge.name!r}: unexpected family {edge.family!r} "
            f"(expected rigid_link or parallel_blade only)"
        )


def test_bridge_compound_v1_factory_has_toggle_and_bridge_edges():
    """Both toggle (left+right) and bridge arm (left+right) edges exist with correct source/target."""
    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    by_name = {e.name: e for e in cand.flexures}

    # Toggle stage: input → arm bases
    assert "bridge_compound_v1__toggle_left" in by_name, "missing toggle_left edge"
    assert "bridge_compound_v1__toggle_right" in by_name, "missing toggle_right edge"
    toggle_left = by_name["bridge_compound_v1__toggle_left"]
    toggle_right = by_name["bridge_compound_v1__toggle_right"]
    assert toggle_left.source == "input", (
        f"toggle_left source: expected 'input', got {toggle_left.source!r}"
    )
    assert toggle_left.target == "arm_left_base", (
        f"toggle_left target: expected 'arm_left_base', got {toggle_left.target!r}"
    )
    assert toggle_right.source == "input", (
        f"toggle_right source: expected 'input', got {toggle_right.source!r}"
    )
    assert toggle_right.target == "arm_right_base", (
        f"toggle_right target: expected 'arm_right_base', got {toggle_right.target!r}"
    )

    # Bridge stage: arm bases → output
    assert "bridge_compound_v1__bridge_arm_left" in by_name, "missing bridge_arm_left edge"
    assert "bridge_compound_v1__bridge_arm_right" in by_name, "missing bridge_arm_right edge"
    bridge_left = by_name["bridge_compound_v1__bridge_arm_left"]
    bridge_right = by_name["bridge_compound_v1__bridge_arm_right"]
    assert bridge_left.source == "arm_left_base", (
        f"bridge_arm_left source: expected 'arm_left_base', got {bridge_left.source!r}"
    )
    assert bridge_left.target == "output", (
        f"bridge_arm_left target: expected 'output', got {bridge_left.target!r}"
    )
    assert bridge_right.source == "arm_right_base", (
        f"bridge_arm_right source: expected 'arm_right_base', got {bridge_right.source!r}"
    )
    assert bridge_right.target == "output", (
        f"bridge_arm_right target: expected 'output', got {bridge_right.target!r}"
    )


def test_bridge_compound_v1_factory_y_guide_anchors_horizontal_chord():
    """F3 enforcement: source and target bodies of input_y_guide and output_y_guide
    share the same y-centroid (within 1 mm), confirming horizontal-chord orientation.
    """
    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    by_name_edge = {e.name: e for e in cand.flexures}
    by_name_body = {b.name: b for b in cand.bodies}

    def centroid_y(body_name: str) -> float:
        body = by_name_body[body_name]
        r = body.region_hint
        return (r.y0 + r.y1) / 2.0

    # input_y_guide: anchor_input → input
    input_guide = by_name_edge["bridge_compound_v1__input_y_guide"]
    src_y = centroid_y(input_guide.source)
    tgt_y = centroid_y(input_guide.target)
    assert abs(src_y - tgt_y) < 1.0, (
        f"input_y_guide chord not horizontal: "
        f"source ({input_guide.source}) y={src_y:.2f}, "
        f"target ({input_guide.target}) y={tgt_y:.2f}, "
        f"delta={abs(src_y - tgt_y):.2f} mm"
    )

    # output_y_guide: anchor_output → output
    output_guide = by_name_edge["bridge_compound_v1__output_y_guide"]
    src_y = centroid_y(output_guide.source)
    tgt_y = centroid_y(output_guide.target)
    assert abs(src_y - tgt_y) < 1.0, (
        f"output_y_guide chord not horizontal: "
        f"source ({output_guide.source}) y={src_y:.2f}, "
        f"target ({output_guide.target}) y={tgt_y:.2f}, "
        f"delta={abs(src_y - tgt_y):.2f} mm"
    )


def test_bridge_compound_v1_factory_mirror_policy():
    """Mirror_of wiring: toggle_right→toggle_left, bridge_arm_right→bridge_arm_left,
    output_y_guide→input_y_guide.
    """
    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    by_name = {e.name: e for e in cand.flexures}

    toggle_right = by_name["bridge_compound_v1__toggle_right"]
    assert toggle_right.mirror_of == "bridge_compound_v1__toggle_left", (
        f"toggle_right.mirror_of expected 'bridge_compound_v1__toggle_left', "
        f"got {toggle_right.mirror_of!r}"
    )

    bridge_arm_right = by_name["bridge_compound_v1__bridge_arm_right"]
    assert bridge_arm_right.mirror_of == "bridge_compound_v1__bridge_arm_left", (
        f"bridge_arm_right.mirror_of expected 'bridge_compound_v1__bridge_arm_left', "
        f"got {bridge_arm_right.mirror_of!r}"
    )

    output_y_guide = by_name["bridge_compound_v1__output_y_guide"]
    assert output_y_guide.mirror_of == "bridge_compound_v1__input_y_guide", (
        f"output_y_guide.mirror_of expected 'bridge_compound_v1__input_y_guide', "
        f"got {output_y_guide.mirror_of!r}"
    )

    # Confirm the primaries have no mirror_of set
    toggle_left = by_name["bridge_compound_v1__toggle_left"]
    assert toggle_left.mirror_of is None, (
        f"toggle_left should have mirror_of=None, got {toggle_left.mirror_of!r}"
    )
    bridge_arm_left = by_name["bridge_compound_v1__bridge_arm_left"]
    assert bridge_arm_left.mirror_of is None, (
        f"bridge_arm_left should have mirror_of=None, got {bridge_arm_left.mirror_of!r}"
    )
    input_y_guide = by_name["bridge_compound_v1__input_y_guide"]
    assert input_y_guide.mirror_of is None, (
        f"input_y_guide should have mirror_of=None, got {input_y_guide.mirror_of!r}"
    )


def test_bridge_compound_v1_factory_compiles_to_nonlinear_model():
    """End-to-end: compile to BeamNetwork + NonlinearModel at PARAMETRIC mode.
    All nodes must lie within the 60×60 domain.

    STOP CONDITION per brief: if any node falls outside (0≤x≤60, 0≤y≤60),
    this test reports BLOCKED with node coordinates.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.nonlinear_compiler import (
        CompileMode,
        compile_nonlinear_model,
    )

    spec = bridge_compound_v1_spec()
    cand = build_composite_candidate("bridge_compound_v1", spec=spec)
    compiled = compile_candidate(spec, cand)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    assert len(model.nodes) > 0, "nonlinear model has no nodes"
    assert len(model.elements) > 0, "nonlinear model has no elements"

    out_of_domain = []
    for node in model.nodes:
        if not (0.0 <= node.x_mm <= 60.0) or not (0.0 <= node.y_mm <= 60.0):
            out_of_domain.append(
                f"  node {node.name!r}: x={node.x_mm:.3f}, y={node.y_mm:.3f}"
            )

    assert not out_of_domain, (
        "BLOCKED — geometry containment failed; nodes outside 60×60 domain:\n"
        + "\n".join(out_of_domain)
    )
