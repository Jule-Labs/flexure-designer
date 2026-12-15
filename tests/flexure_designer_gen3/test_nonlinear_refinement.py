"""Tests for nonlinear_refinement.refine_nonlinear_model (Phase 0.1, Track B).

Six focused tests covering the refine_nonlinear_model spec from
docs/superpowers/specs/2026-05-09-gen3-track-b-lower-stress-class-design.md §8.0.1.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3 import nonlinear
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
    PivotGroundedDof,
    PivotMomentSpring,
    validate_connectivity,
)
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model


# ---------------------------------------------------------------------------
# Helper: build a small synthetic 3-node / 2-element model
# ---------------------------------------------------------------------------

def _make_model(
    *,
    with_pivots: bool = False,
    with_transforms: bool = False,
) -> NonlinearModel:
    """Return a 3-node, 2-element chain model suitable for refinement tests.

    Topology: root(fixed) --elem_ab-- mid --elem_bc-- tip(output)
    Nodes are collinear along X.
    """
    root = NonlinearNode(name="root", x_mm=0.0, y_mm=0.0, role="mount", fixed=True)
    mid = NonlinearNode(name="mid", x_mm=20.0, y_mm=0.0, role="carrier", fixed=False)
    tip = NonlinearNode(name="tip", x_mm=40.0, y_mm=0.0, role="output", fixed=False)

    elem_ab = CorotationalBeamElement(
        name="elem_ab",
        node_a="root",
        node_b="mid",
        E_mpa=70000.0,
        area_mm2=1.0,
        inertia_mm4=0.02,
        length_mm=20.0,
        family="parallel_blade",
        blade_count=2,
    )
    elem_bc = CorotationalBeamElement(
        name="elem_bc",
        node_a="mid",
        node_b="tip",
        E_mpa=70000.0,
        area_mm2=1.0,
        inertia_mm4=0.02,
        length_mm=20.0,
        family="parallel_blade",
        blade_count=2,
    )

    pivot_springs: tuple[PivotMomentSpring, ...] = ()
    grounded_dofs: tuple[PivotGroundedDof, ...] = ()

    if with_pivots:
        pivot_springs = (
            PivotMomentSpring(
                node_id="mid",
                K_theta=500.0,
                pivot_length_mm=5.0,
                pivot_thickness_mm=0.5,
                pivot_length_source="test",
            ),
        )
        grounded_dofs = (
            PivotGroundedDof(node_id="mid", dof_index=0, reason="test ux pin"),
            PivotGroundedDof(node_id="mid", dof_index=1, reason="test uy pin"),
        )

    motion_transforms: tuple[dict, ...] = ()
    witness_transforms: tuple[dict, ...] = ()

    if with_transforms:
        motion_transforms = ({"axis": "x", "scale": 1.0},)
        witness_transforms = ({"axis": "y", "scale": -1.0},)

    return NonlinearModel(
        nodes=(root, mid, tip),
        elements=(elem_ab, elem_bc),
        input_port="root",
        output_port="tip",
        motion_transforms=motion_transforms,
        witness_motion_transforms=witness_transforms,
        mode="parametric",
        model_warnings=("baseline",),
        pivot_moment_springs=pivot_springs,
        pivot_grounded_dofs=grounded_dofs,
    )


# ---------------------------------------------------------------------------
# Test 1: n_seg=1 returns the input model unchanged
# ---------------------------------------------------------------------------

def test_n_seg_1_returns_input_unchanged():
    """refine_nonlinear_model with n_seg=1 must return the original model object."""
    model = _make_model()
    refined = refine_nonlinear_model(model, n_seg=1)
    # Must be the exact same object (not just equal), or at minimum field-by-field equal.
    assert refined == model


# ---------------------------------------------------------------------------
# Test 2: n_seg=2 doubles elements, adds one interior node per original element,
#          and the refined model passes validate_connectivity
# ---------------------------------------------------------------------------

def test_n_seg_2_element_and_node_counts():
    """n_seg=2: element count doubles, one interior node added per original element."""
    model = _make_model()
    n_orig_elems = len(model.elements)  # 2
    n_orig_nodes = len(model.nodes)     # 3

    refined = refine_nonlinear_model(model, n_seg=2)

    assert len(refined.elements) == 2 * n_orig_elems, (
        f"Expected {2 * n_orig_elems} elements, got {len(refined.elements)}"
    )
    assert len(refined.nodes) == n_orig_nodes + n_orig_elems, (
        f"Expected {n_orig_nodes + n_orig_elems} nodes, got {len(refined.nodes)}"
    )

    ok, diag = validate_connectivity(refined)
    assert ok, f"validate_connectivity failed after n_seg=2 refinement: {diag}"


# ---------------------------------------------------------------------------
# Test 3: Segment fields match original; length_mm is divided by n_seg
# ---------------------------------------------------------------------------

def test_segment_fields_and_length():
    """Each refined segment inherits original section properties; length_mm = original / n_seg."""
    model = _make_model()
    n_seg = 3
    refined = refine_nonlinear_model(model, n_seg=n_seg)

    for orig_elem in model.elements:
        expected_seg_length = orig_elem.length_mm / n_seg
        seg_names = [
            f"{orig_elem.name}__seg_{i}_of_{n_seg}" for i in range(1, n_seg + 1)
        ]
        for seg_name in seg_names:
            matching = [e for e in refined.elements if e.name == seg_name]
            assert len(matching) == 1, f"Expected exactly one element named {seg_name!r}"
            seg = matching[0]
            assert seg.E_mpa == orig_elem.E_mpa, f"{seg_name}: E_mpa mismatch"
            assert seg.area_mm2 == orig_elem.area_mm2, f"{seg_name}: area_mm2 mismatch"
            assert seg.inertia_mm4 == orig_elem.inertia_mm4, f"{seg_name}: inertia_mm4 mismatch"
            assert seg.family == orig_elem.family, f"{seg_name}: family mismatch"
            assert seg.blade_count == orig_elem.blade_count, f"{seg_name}: blade_count mismatch"
            assert abs(seg.length_mm - expected_seg_length) < 1e-12, (
                f"{seg_name}: length_mm expected {expected_seg_length}, got {seg.length_mm}"
            )


# ---------------------------------------------------------------------------
# Test 4: Pivot springs and grounded DOFs are preserved
# ---------------------------------------------------------------------------

def test_pivot_springs_and_grounded_dofs_preserved():
    """pivot_moment_springs and pivot_grounded_dofs counts and node_id references are preserved."""
    model = _make_model(with_pivots=True)
    refined = refine_nonlinear_model(model, n_seg=2)

    # Counts must be identical
    assert len(refined.pivot_moment_springs) == len(model.pivot_moment_springs)
    assert len(refined.pivot_grounded_dofs) == len(model.pivot_grounded_dofs)

    # Original spring and dof records must be field-for-field identical
    for orig_spring, ref_spring in zip(model.pivot_moment_springs, refined.pivot_moment_springs):
        assert orig_spring == ref_spring

    for orig_dof, ref_dof in zip(model.pivot_grounded_dofs, refined.pivot_grounded_dofs):
        assert orig_dof == ref_dof

    # Their node_id references must resolve in the refined model's node names
    refined_node_names = {n.name for n in refined.nodes}
    for spring in refined.pivot_moment_springs:
        assert spring.node_id in refined_node_names, (
            f"Spring node_id {spring.node_id!r} not found in refined model nodes"
        )
    for dof in refined.pivot_grounded_dofs:
        assert dof.node_id in refined_node_names, (
            f"Grounded DOF node_id {dof.node_id!r} not found in refined model nodes"
        )


# ---------------------------------------------------------------------------
# Test 5: motion_transforms / witness_motion_transforms / ports / mode preserved
# ---------------------------------------------------------------------------

def test_scalar_and_transform_fields_preserved():
    """All pass-through fields are field-by-field identical between original and refined."""
    model = _make_model(with_transforms=True)
    refined = refine_nonlinear_model(model, n_seg=2)

    assert refined.input_port == model.input_port
    assert refined.output_port == model.output_port
    assert refined.mode == model.mode
    assert refined.motion_transforms == model.motion_transforms
    assert refined.witness_motion_transforms == model.witness_motion_transforms


# ---------------------------------------------------------------------------
# Test 6: Interior node positions are evenly spaced along the chord (n_seg=4)
# ---------------------------------------------------------------------------

def test_interior_node_positions_evenly_spaced():
    """Interior nodes inserted by n_seg=4 refinement lie evenly along element chord."""
    model = _make_model()
    n_seg = 4
    refined = refine_nonlinear_model(model, n_seg=n_seg)

    # Build a lookup of node positions from the refined model
    node_pos = {n.name: (n.x_mm, n.y_mm) for n in refined.nodes}

    # Build a lookup of original node positions
    orig_pos = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}

    for orig_elem in model.elements:
        ax, ay = orig_pos[orig_elem.node_a]
        bx, by = orig_pos[orig_elem.node_b]

        for i in range(1, n_seg):  # interior nodes: seg_1 .. seg_(n_seg-1)
            interior_name = f"{orig_elem.name}__seg_{i}"
            assert interior_name in node_pos, (
                f"Expected interior node {interior_name!r} in refined model"
            )
            ix, iy = node_pos[interior_name]
            frac = i / n_seg
            expected_x = ax + frac * (bx - ax)
            expected_y = ay + frac * (by - ay)
            assert abs(ix - expected_x) < 1e-12, (
                f"{interior_name}: x_mm expected {expected_x}, got {ix}"
            )
            assert abs(iy - expected_y) < 1e-12, (
                f"{interior_name}: y_mm expected {expected_y}, got {iy}"
            )
