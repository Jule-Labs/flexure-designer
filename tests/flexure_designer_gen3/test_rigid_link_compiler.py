"""Pin B1/B8 representation — _compile_rigid_link emits rigid_stub elements."""
import math

import pytest


def _build_minimal_rigid_link_network(source_xy, target_xy, waypoints=()):
    """Construct a 2-body candidate with one rigid_link edge and compile.

    Returns the compiled NonlinearModel. Uses the live FlexureProblemSpec
    API (mounts as anonymous Region tuple, passive_bodies with
    PassiveBodySpec entries — no "mount" role at the spec level; the
    architecture candidate's RigidBodyNode role="mount" drives FEA fixing).
    """
    from flexure_designer_gen3.architecture import (
        ArchitectureCandidate, FlexureEdge, RigidBodyNode,
    )
    from flexure_designer_gen3.spec import (
        FabricationLimits, FlexureProblemSpec, LoadCaseSpec,
        PassiveBodySpec, Region,
    )
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.nonlinear_compiler import (
        CompileMode, compile_nonlinear_model,
    )

    sx, sy = source_xy
    tx, ty = target_xy
    bodies = (
        RigidBodyNode(
            name="m", role="mount",
            region_hint=Region(sx - 2.0, sy - 2.0, sx + 2.0, sy + 2.0),
        ),
        RigidBodyNode(
            name="j", role="grounded_reaction",
            region_hint=Region(tx - 2.0, ty - 2.0, tx + 2.0, ty + 2.0),
        ),
    )
    flex = FlexureEdge(
        name="rl", source="m", target="j", family="rigid_link",
        params={"cross_section_width_mm": 3.0, "cross_section_height_mm": 3.0},
        genome_active_params=(), waypoints=waypoints,
    )
    cand = ArchitectureCandidate(
        family_id="parallel_guide", bodies=bodies, flexures=(flex,),
        symmetry="none", global_params={},
    )
    spec = FlexureProblemSpec(
        name="rigid_link_smoke",
        domain_width_mm=60.0, domain_height_mm=60.0,
        plate_thickness_mm=3.0, material_name="Al6061T6",
        mounts=(Region(sx - 2.0, sy - 2.0, sx + 2.0, sy + 2.0),),
        passive_bodies=(
            PassiveBodySpec(
                name="j",
                region=Region(tx - 2.0, ty - 2.0, tx + 2.0, ty + 2.0),
                role="grounded_reaction",
            ),
        ),
        load_cases=(LoadCaseSpec(name="probe", forces=()),),
        motion_targets=(),
        motion_transforms=(),
        parasitic_limits=(),
        rigid_body_limits=(),
        fabrication=FabricationLimits(
            min_feature_mm=0.3, min_gap_mm=0.5, process="wire_edm",
        ),
        physical_blade_spacing=False,
    )
    compiled = compile_candidate(spec, cand)
    return compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)


def test_rigid_link_straight_emits_single_rigid_stub():
    net = _build_minimal_rigid_link_network((30.0, 3.0), (5.0, 9.0))
    rl_elements = [e for e in net.elements if e.name.startswith("rl__")]
    assert len(rl_elements) == 1
    e = rl_elements[0]
    assert e.family == "rigid_stub"
    # Length matches Euclidean distance source → target.
    dx = 30.0 - 5.0
    dy = 3.0 - 9.0
    expected_len = math.hypot(dx, dy)
    assert math.isclose(e.length_mm, expected_len, rel_tol=1e-6)


def test_rigid_link_uses_stub_stiffness_ratio():
    net = _build_minimal_rigid_link_network((30.0, 3.0), (5.0, 9.0))
    rl = next(e for e in net.elements if e.name.startswith("rl__"))
    # A = w * h * STUB_STIFFNESS_RATIO with STUB_STIFFNESS_RATIO = 1000.
    A_base = 3.0 * 3.0
    assert math.isclose(rl.area_mm2, A_base * 1000.0, rel_tol=1e-6)
    # I = w * h^3 / 12 * STUB_STIFFNESS_RATIO.
    I_base = 3.0 * (3.0 ** 3) / 12.0
    assert math.isclose(rl.inertia_mm4, I_base * 1000.0, rel_tol=1e-6)


def test_rigid_link_with_one_waypoint_emits_two_segments():
    net = _build_minimal_rigid_link_network(
        (30.0, 3.0), (5.0, 9.0), waypoints=((30.0, 9.0),),
    )
    rl_segments = [e for e in net.elements if e.name.startswith("rl__seg")]
    assert len(rl_segments) == 2
    # Segment 0: (30,3) → (30,9), length 6
    # Segment 1: (30,9) → (5,9), length 25
    assert math.isclose(rl_segments[0].length_mm, 6.0, rel_tol=1e-6)
    assert math.isclose(rl_segments[1].length_mm, 25.0, rel_tol=1e-6)


def test_rigid_link_waypoint_node_present_in_network():
    net = _build_minimal_rigid_link_network(
        (30.0, 3.0), (5.0, 9.0), waypoints=((30.0, 9.0),),
    )
    wp_nodes = [n for n in net.nodes if n.name == "rl__wp0"]
    assert len(wp_nodes) == 1
    assert math.isclose(wp_nodes[0].x_mm, 30.0, rel_tol=1e-9)
    assert math.isclose(wp_nodes[0].y_mm, 9.0, rel_tol=1e-9)


def test_rigid_link_elements_excluded_by_sample_element_stresses():
    """Pin B8 — sample_element_stresses must NOT return rows for
    BeamElements with family='rigid_stub'. Option B's _compile_rigid_link
    emits all its segments with that tag, so this filter integrity is the
    contract that keeps rigid_link mass out of stress-gate aggregations.

    Synthetic model approach (no compiler needed): build a 3-node /
    2-element NonlinearModel with one rigid_stub element + one
    parallel_blade element, run sample_element_stresses on the
    zero-displacement state, assert only the parallel_blade element
    appears in the output.
    """
    import numpy as np
    from flexure_designer_gen3.nonlinear import (
        CorotationalBeamElement,
        NonlinearModel,
        NonlinearNode,
    )
    from flexure_designer_gen3.nonlinear_corotational import CorotationalResult
    from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

    node_a = NonlinearNode(
        name="node_a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True
    )
    node_b = NonlinearNode(
        name="node_b", x_mm=5.0, y_mm=0.0, role="carrier", fixed=False
    )
    node_c = NonlinearNode(
        name="node_c", x_mm=10.0, y_mm=0.0, role="output", fixed=False
    )
    rigid_stub_elem = CorotationalBeamElement(
        name="rl__seg0",
        node_a="node_a",
        node_b="node_b",
        E_mpa=200_000.0,
        area_mm2=9_000.0,  # STUB_STIFFNESS_RATIO=1000 × (3×3)
        inertia_mm4=6_750.0,  # STUB_STIFFNESS_RATIO=1000 × (3×27/12)
        length_mm=5.0,
        family="rigid_stub",
        blade_count=1,
    )
    compliant_elem = CorotationalBeamElement(
        name="blade__seg0",
        node_a="node_b",
        node_b="node_c",
        E_mpa=200_000.0,
        area_mm2=1.0,
        inertia_mm4=1.0 / 12.0,
        length_mm=5.0,
        family="parallel_blade",
        blade_count=1,
    )
    model = NonlinearModel(
        nodes=(node_a, node_b, node_c),
        elements=(rigid_stub_elem, compliant_elem),
        input_port="node_c",
        output_port="node_c",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    dof_map = {"node_a": (0, 1, 2), "node_b": (3, 4, 5), "node_c": (6, 7, 8)}
    u = np.zeros(9)
    cr = CorotationalResult(
        displacements_mm=u,
        trajectory=[u, u],  # zero-displacement loaded state
        converged=True,
        iterations_per_step=[1],
        residual_norm_per_step=[0.0],
        converged_at_step=0,
        failure_reason="",
        dof_map=dof_map,
    )
    samples = sample_element_stresses(model, cr, step_index=1)

    # The rigid_stub element MUST be excluded.
    rigid_names = {s.element_id for s in samples if "rl__" in s.element_id}
    assert rigid_names == set(), (
        f"sample_element_stresses must filter family='rigid_stub' elements; "
        f"found rigid_link element ids in output: {rigid_names}"
    )
    # The compliant element MUST appear.
    compliant_names = {
        s.element_id for s in samples if "blade__" in s.element_id
    }
    assert compliant_names == {"blade__seg0"}, (
        f"sample_element_stresses must keep family='parallel_blade' elements; "
        f"found: {compliant_names}"
    )
