from __future__ import annotations

import logging

import pytest

from flexure_designer_gen3.compiler import (
    CompilationError,
    CompiledCandidate,
    compile_candidate,
)
from flexure_designer_gen3.families import (
    build_composite_candidate,
    build_primitive_candidate,
)
from flexure_designer_gen3.schemas import sample_default_params
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_compile_compound_only_produces_compiled():
    spec = wli_v0_spec()
    candidate = build_primitive_candidate(
        "compound_parallelogram",
        sample_default_params("compound_parallelogram"),
    )
    compiled = compile_candidate(spec, candidate)
    assert isinstance(compiled, CompiledCandidate)
    assert compiled.multi_port_problem is not None
    assert compiled.beam_network is not None
    # passive output platform exists
    assert len(compiled.multi_port_problem.passive_solid_regions) > 0


def test_compile_lever_then_compound_has_intermediate_witnesses():
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    # at least 2 bounded polish regions, one per flexure stage
    assert len(compiled.polish_regions) >= 2
    # carrier body present
    carrier_present = any(
        body.role == "carrier" for body in compiled.candidate.bodies
    )
    assert carrier_present
    # intermediate motion-transform witness emitted
    assert any(
        mt.input_port == "input" and mt.output_port == "carrier"
        for mt in compiled.witness_motion_transforms
    )
    assert any(
        mt.input_port == "carrier" and mt.output_port == "output"
        for mt in compiled.witness_motion_transforms
    )


def test_compile_rejects_overlapping_passive_bodies():
    spec = wli_v0_spec()
    # construct a candidate whose carrier hint overlaps the mount band
    candidate = build_composite_candidate("lever_then_compound")
    overlapping = candidate.bodies[2]  # carrier
    from flexure_designer_gen3.spec import Region
    from flexure_designer_gen3.architecture import RigidBodyNode

    bad = RigidBodyNode(
        overlapping.name,
        overlapping.role,
        region_hint=Region(0.0, 0.0, 80.0, 8.0),  # = mount band
    )
    bodies = list(candidate.bodies)
    bodies[2] = bad
    bad_candidate = candidate._replace_bodies(tuple(bodies))
    with pytest.raises(CompilationError, match="overlap"):
        compile_candidate(spec, bad_candidate)


def test_compile_lever_then_compound_to_real_multiport():
    """The compiled MultiPortProblem must run a Gen 2 forward solve cleanly."""
    import numpy as np

    from flexure_designer_next.density import build_active_mask
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    grid = Grid2D(
        domain_width_mm=spec.domain_width_mm,
        domain_height_mm=spec.domain_height_mm,
        cell_size_mm=2.0,
    )
    mask = build_active_mask(compiled.multi_port_problem, grid)
    rho = np.where(mask, 0.4, 0.0)
    result = compute_loss(
        rho,
        compiled.multi_port_problem,
        grid,
        compute_sensitivity=False,
    )
    assert np.isfinite(result.loss)
    assert "output_y_mean" in result.metrics


def test_compile_rejects_body_outside_domain():
    spec = wli_v0_spec()
    from flexure_designer_gen3.architecture import RigidBodyNode
    from flexure_designer_gen3.spec import Region

    candidate = build_composite_candidate("lever_then_compound")
    bodies = list(candidate.bodies)
    bodies[2] = RigidBodyNode(
        bodies[2].name, bodies[2].role,
        region_hint=Region(100.0, 50.0, 120.0, 60.0),  # outside 80x80
    )
    bad = candidate._replace_bodies(tuple(bodies))
    with pytest.raises(CompilationError, match="outside domain"):
        compile_candidate(spec, bad)


def test_compile_rejects_minimum_feature_violation():
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    # mutate the lever's pivot_thickness to below fabrication floor
    new_flexures = list(candidate.flexures)
    lever_edge = new_flexures[0]
    bad_params = dict(lever_edge.params)
    bad_params["pivot_thickness_mm"] = 0.1  # below 0.3 mm floor
    new_edge = type(lever_edge)(
        name=lever_edge.name, source=lever_edge.source, target=lever_edge.target,
        family=lever_edge.family, params=bad_params,
    )
    new_flexures[0] = new_edge
    bad = type(candidate)(
        family_id=candidate.family_id, bodies=candidate.bodies,
        flexures=tuple(new_flexures), symmetry=candidate.symmetry,
        global_params=candidate.global_params,
    )
    with pytest.raises(CompilationError, match="below min_feature_mm"):
        compile_candidate(spec, bad)


def test_compound_parallelogram_edge_emits_voids():
    """For an edge with family=compound_parallelogram, the compiler must emit
    void keepouts whose count and total area depend on edge parameters."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")  # has 1 stage_b CP edge
    compiled = compile_candidate(spec, candidate)
    mpp = compiled.multi_port_problem
    # The lever_then_compound stage_b edge has family=compound_parallelogram, so
    # at least 3 voids should be emitted (2 stages x at least one void slot each).
    assert len(mpp.fixed_void_regions) >= 3, f"expected >=3 voids, got {len(mpp.fixed_void_regions)}"
    # Passive solids: 3 bodies (input/carrier/output) + 1 per-CP-edge carrier + 1 lever mount stub
    expected_carrier_count = 3 + 1 + 1
    assert len(mpp.passive_solid_regions) == expected_carrier_count


def test_perturbing_blade_thickness_changes_voids_and_metric():
    """Perturbing blade_thickness_mm must change BOTH the compiled voids AND a FEA metric.

    Uses carrier_height_mm=5.0 (schema minimum) so each blade stage has 7.5 mm of
    height — enough for the 1 mm FEA grid to resolve the void geometry difference.
    The default carrier_height=17.5 mm leaves only 1.25 mm per stage on the 20 mm
    carrier->output span, which the grid cannot distinguish.
    """
    import numpy as np
    from flexure_designer_gen3.evaluate import evaluate_linear_fea
    from flexure_designer_gen3.architecture import FlexureEdge, ArchitectureCandidate

    spec = wli_v0_spec()
    base = build_composite_candidate("lever_then_compound")

    # Find the compound_parallelogram edge (stage B)
    cp_edge_idx = next(i for i, e in enumerate(base.flexures) if e.family == "compound_parallelogram")
    cp_edge = base.flexures[cp_edge_idx]

    # Fix carrier_height to 5 mm (schema min) so blade stages span 7.5 mm each —
    # well above the 1 mm grid cell size.
    def _with_cp_params(candidate, cp_idx, new_params):
        new_edges = list(candidate.flexures)
        e = new_edges[cp_idx]
        new_edges[cp_idx] = FlexureEdge(
            name=e.name, source=e.source, target=e.target,
            family=e.family, params=new_params,
        )
        return ArchitectureCandidate(
            family_id=candidate.family_id, bodies=candidate.bodies,
            flexures=tuple(new_edges), symmetry=candidate.symmetry,
            global_params=candidate.global_params,
        )

    # Base: blade_thickness=0.4 (schema min), carrier_height=5.0 (schema min)
    base_params = dict(cp_edge.params)
    base_params["blade_thickness_mm"] = 0.4
    base_params["carrier_height_mm"] = 5.0
    base = _with_cp_params(base, cp_edge_idx, base_params)

    # Variant: bump thickness by 0.5 mm (within schema range)
    var_params = dict(base_params)
    var_params["blade_thickness_mm"] = 0.9  # 0.4 + 0.5
    variant = _with_cp_params(base, cp_edge_idx, var_params)

    base_compiled = compile_candidate(spec, base)
    variant_compiled = compile_candidate(spec, variant)

    # 1. Void counts/widths must differ
    base_voids = base_compiled.multi_port_problem.fixed_void_regions
    var_voids = variant_compiled.multi_port_problem.fixed_void_regions
    base_widths = sorted([(v.x_max_mm - v.x_min_mm) for v in base_voids])
    var_widths = sorted([(v.x_max_mm - v.x_min_mm) for v in var_voids])
    assert base_widths != var_widths, f"void widths identical: {base_widths}"

    # 2. FEA metric must differ
    base_eval = evaluate_linear_fea(base_compiled, density_fill=0.4)
    var_eval = evaluate_linear_fea(variant_compiled, density_fill=0.4)
    base_y = base_eval.metrics["output_y_mean"]
    var_y = var_eval.metrics["output_y_mean"]
    assert abs(base_y - var_y) > 1e-12, f"output_y identical: {base_y} vs {var_y}"


def test_lever_edge_emits_voids_and_mount_stub():
    """For an edge with family=lever, the compiler must emit void keepouts AND a mount stub."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")  # has 1 stage_a lever edge
    compiled = compile_candidate(spec, candidate)
    mpp = compiled.multi_port_problem
    # Lever edge emits at least 4 voids: upper void, two lower voids (split by stub), two pivot notch voids.
    # Combined with CP edge's voids: total fixed_void_regions should be >= 7.
    assert len(mpp.fixed_void_regions) >= 7, f"expected >=7 voids (lever + CP combined), got {len(mpp.fixed_void_regions)}"
    # Passive solids: 3 base bodies + 1 CP carrier + 1 lever mount stub = 5
    assert len(mpp.passive_solid_regions) == 5, f"expected 5 passive solids (3 bodies + CP carrier + lever stub), got {len(mpp.passive_solid_regions)}"


def test_perturbing_lever_arm_changes_voids_and_metric():
    """Perturbing input_arm_mm must change BOTH the lever voids AND a FEA metric."""
    import copy
    import numpy as np
    from flexure_designer_gen3.evaluate import evaluate_linear_fea
    from flexure_designer_gen3.architecture import FlexureEdge, ArchitectureCandidate
    spec = wli_v0_spec()
    base = build_composite_candidate("lever_then_compound")
    # Find the lever edge (stage A)
    lever_idx = next(i for i, e in enumerate(base.flexures) if e.family == "lever")
    lever_edge = base.flexures[lever_idx]
    base_input_arm = lever_edge.params["input_arm_mm"]
    new_params = dict(lever_edge.params)
    new_params["input_arm_mm"] = min(base_input_arm + 10.0, 50.0)
    new_edges = list(base.flexures)
    new_edges[lever_idx] = FlexureEdge(
        name=lever_edge.name, source=lever_edge.source, target=lever_edge.target,
        family=lever_edge.family, params=new_params,
    )
    variant = ArchitectureCandidate(
        family_id=base.family_id, bodies=base.bodies, flexures=tuple(new_edges),
        symmetry=base.symmetry, global_params=base.global_params,
    )
    base_compiled = compile_candidate(spec, base)
    variant_compiled = compile_candidate(spec, variant)
    # Void positions must differ
    base_voids = base_compiled.multi_port_problem.fixed_void_regions
    var_voids = variant_compiled.multi_port_problem.fixed_void_regions
    base_xs = sorted([(v.x_min_mm, v.x_max_mm) for v in base_voids])
    var_xs = sorted([(v.x_min_mm, v.x_max_mm) for v in var_voids])
    assert base_xs != var_xs, f"void x-extents identical: {base_xs[:3]} vs {var_xs[:3]}"
    # FEA metric must differ
    base_eval = evaluate_linear_fea(base_compiled, density_fill=0.4)
    var_eval = evaluate_linear_fea(variant_compiled, density_fill=0.4)
    base_y = base_eval.metrics["output_y_mean"]
    var_y = var_eval.metrics["output_y_mean"]
    assert abs(base_y - var_y) > 1e-12, f"output_y identical: {base_y} vs {var_y}"


def test_compiler_emits_transform_ratio_band_per_transform():
    """A compiled lever_then_compound candidate should include one transform_ratio_band
    term per top-level MotionTransform in the spec."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)

    ratio_terms = [
        t for t in compiled.multi_port_problem.objective_terms
        if t.kind == "transform_ratio_band"
    ]
    # WLI v0 has exactly one top-level MotionTransform (input -> output, 100:1, sign="same")
    assert len(ratio_terms) == 1, (
        f"expected 1 transform_ratio_band term, got {len(ratio_terms)}: "
        f"{[t.name for t in ratio_terms]}"
    )
    term = ratio_terms[0]
    assert term.kind == "transform_ratio_band"
    # output measurement first, input measurement second (by convention)
    assert term.measurements == ("output_y_mean", "input_y_mean"), (
        f"unexpected measurements: {term.measurements}"
    )
    assert term.target == pytest.approx(100.0)
    assert term.band_pct == pytest.approx(20.0)
    assert term.weight == pytest.approx(1e4)


def test_compiler_skips_transform_ratio_band_when_endpoint_body_absent(caplog):
    """Day 91 hardening: when a motion_transform references a port whose body
    is NOT present in the candidate, the compiler skips the term gracefully
    (with a debug log) rather than raising.  This covers the valid
    spec/candidate-mismatch case (e.g. compound_only has no input body).

    A hard error (RuntimeError) is raised ONLY when the endpoint body IS
    present in the candidate but the measurement was not registered — that
    would indicate a compiler logic bug.
    """
    from flexure_designer_gen3.spec import MotionTransform

    # Build a spec where the motion_transform references a port ("phantom") that
    # has no passive body and will not be registered by the compiler.
    spec = wli_v0_spec()
    phantom_transform = MotionTransform(
        input_port="phantom",  # no body with this name in any candidate
        input_dof="y",
        output_port="output",
        output_dof="y",
        ratio_input_to_output=100.0,
        sign="same",
        tolerance_pct=20.0,
    )
    from dataclasses import replace as dc_replace
    spec_with_phantom = dc_replace(spec, motion_transforms=(phantom_transform,))

    candidate = build_composite_candidate("lever_then_compound")
    with caplog.at_level(logging.DEBUG, logger="flexure_designer_gen3.compiler"):
        compiled = compile_candidate(spec_with_phantom, candidate)

    ratio_terms = [
        t for t in compiled.multi_port_problem.objective_terms
        if t.kind == "transform_ratio_band"
    ]
    assert len(ratio_terms) == 0, (
        f"expected 0 transform_ratio_band terms when endpoint body absent, "
        f"got {len(ratio_terms)}"
    )
    debug_msgs = [r.message for r in caplog.records if r.levelno == logging.DEBUG]
    assert any("skipping transform_ratio_band" in m for m in debug_msgs), (
        f"expected 'skipping transform_ratio_band' in debug log, got: {debug_msgs}"
    )
