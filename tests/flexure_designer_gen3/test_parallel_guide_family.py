"""Q49 (b) — parallel_guide architecture family contract tests.

Six named pins per the saturated design sketch
(``docs/superpowers/specs/2026-05-10-gen3-parallel-guide-family-design-sketch.md``):

1. test_factory_returns_valid_candidate
2. test_compiled_blade_perpendicular_to_motion_axis (Day 76 reviewer F1)
3. test_anti_axial_bar_pin (design sketch)
4. test_blade_endpoint_body_membership (Day 77 reviewer F1)
5. test_connectivity_reachability_and_no_rigid_bypass (Day 77 + 78 + 79)
6. test_blade_length_enters_bending_stiffness (sketch; populated probe)
"""
from __future__ import annotations

import math
import pytest

from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES, validate_candidate
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode, compile_nonlinear_model,
)
from flexure_designer_gen3.parallel_guide_v0 import (
    parallel_guide_v0_spec, parallel_guide_v0_x_spec,
)


# Day 89: blade names are axis-dependent (blade_top/bottom for y-stroke,
# blade_left/right for x-stroke). Discover them dynamically from the
# candidate by reading genome_active_params: compliant blades are the
# only edges with a non-empty active-params tuple.
def _compliant_blade_edge_names(candidate) -> tuple[str, ...]:
    return tuple(
        edge.name for edge in candidate.flexures
        if edge.genome_active_params is not None
        and len(edge.genome_active_params) > 0
    )


# Day 89: parametrize axis-generic tests over both y- and x-stroke specs
# to validate that the parallel_guide family is genuinely axis-general,
# not a y-stroke special case.
SPEC_FACTORIES = [
    pytest.param(parallel_guide_v0_spec, id="y_stroke"),
    pytest.param(parallel_guide_v0_x_spec, id="x_stroke"),
]


def _motion_axis_unit(spec):
    """Return motion_axis unit vector for the spec's first transform."""
    dof = spec.motion_transforms[0].input_dof
    return (1.0, 0.0) if dof == "x" else (0.0, 1.0)


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_factory_returns_valid_candidate(spec_factory):
    """Pin: factory builds a valid ArchitectureCandidate without raising
    for both y- and x-stroke specs (Day 89)."""
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    assert "parallel_guide" in COMPOSITE_FAMILIES
    validate_candidate(candidate)
    body_names = {b.name for b in candidate.bodies}
    assert "mount" in body_names
    assert "input" in body_names
    assert "output" in body_names
    # Frame and stage bodies present (axis-neutral substring check):
    assert any(name.startswith("frame_") for name in body_names)
    assert any(name.startswith("stage_") for name in body_names)
    edge_names = {e.name for e in candidate.flexures}
    # Two compliant blades (axis-dependent specific names checked below).
    compliant = _compliant_blade_edge_names(candidate)
    assert len(compliant) == 2, f"expected 2 compliant blades, got {compliant}"
    assert all(name in edge_names for name in compliant)
    assert "actuator_stem" in edge_names
    assert "mount_anchor" in edge_names

    # Axis-specific name presence (regression-only; protects backward compat
    # for the y-stroke canonical seed and pins the x-stroke convention).
    if spec.motion_transforms[0].input_dof == "y":
        assert "frame_left_bottom" in body_names
        assert "stage_right_top" in body_names
        assert "blade_top" in edge_names
        assert "blade_bottom" in edge_names
    else:
        assert "frame_bottom_left" in body_names
        assert "stage_top_right" in body_names
        assert "blade_left" in edge_names
        assert "blade_right" in edge_names


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_compiled_blade_perpendicular_to_motion_axis(spec_factory):
    """Pin (Day 76 reviewer F1): compliant blade beam-elements have direction
    perpendicular to motion_axis. Day 89: parametrized over both axes."""
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    motion_axis = _motion_axis_unit(spec)
    nodes_by_name = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    compliant_names = _compliant_blade_edge_names(candidate)

    # Match elements whose name starts with one of the compliant edge names
    # plus a delimiter (avoids accidental substring matches against rigid
    # couplers when both share a "blade_" prefix component).
    def _is_compliant_element(elem):
        return any(elem.name.startswith(n + "__") for n in compliant_names)

    blade_elements = [e for e in model.elements if _is_compliant_element(e)]
    assert len(blade_elements) > 0, "no compliant blade elements found"

    for elem in blade_elements:
        x_a, y_a = nodes_by_name[elem.node_a]
        x_b, y_b = nodes_by_name[elem.node_b]
        dx, dy = x_b - x_a, y_b - y_a
        length = math.hypot(dx, dy)
        assert length > 0, f"degenerate element {elem.name}"
        ux, uy = dx / length, dy / length
        dot = ux * motion_axis[0] + uy * motion_axis[1]
        assert abs(dot) < 1e-6, (
            f"compliant blade {elem.name} is not perpendicular to motion_axis "
            f"(dot={dot:.6f})"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_anti_axial_bar_pin(spec_factory):
    """Pin (design sketch): direct negation — no compliant blade is parallel
    to motion_axis. If this fires, implementation regressed to the
    compound_only-style axial layout that produced 5742 MPa axial in Day 71-73."""
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    motion_axis = _motion_axis_unit(spec)
    nodes_by_name = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    compliant_names = _compliant_blade_edge_names(candidate)
    blade_elements = [
        e for e in model.elements
        if any(e.name.startswith(n + "__") for n in compliant_names)
    ]

    for elem in blade_elements:
        x_a, y_a = nodes_by_name[elem.node_a]
        x_b, y_b = nodes_by_name[elem.node_b]
        dx, dy = x_b - x_a, y_b - y_a
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        dot_motion = abs(ux * motion_axis[0] + uy * motion_axis[1])
        assert dot_motion < 0.999, (
            f"compliant blade {elem.name} chord is parallel to motion_axis "
            f"(|dot|={dot_motion:.6f}); axial-bar layout regression"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_blade_endpoint_body_membership(spec_factory):
    """Pin (Day 77 reviewer F1): for each compliant blade, the source body
    is on the frame side and the target is on the stage side."""
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compliant_names = set(_compliant_blade_edge_names(candidate))

    blade_edges = [e for e in candidate.flexures if e.name in compliant_names]
    assert len(blade_edges) >= 2

    for edge in blade_edges:
        assert "frame" in edge.source, (
            f"blade {edge.name} source {edge.source} is not a frame body"
        )
        assert "stage" in edge.target, (
            f"blade {edge.name} target {edge.target} is not a stage body"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_connectivity_reachability_and_no_rigid_bypass(spec_factory):
    """Pin (Day 77 + Day 78 + Day 79 reviewer F1): output port reachable
    from mount BC in full graph; removing all compliant blades disconnects
    mount from output."""
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compliant_names = set(_compliant_blade_edge_names(candidate))

    full_adj = {}
    for edge in candidate.flexures:
        full_adj.setdefault(edge.source, set()).add(edge.target)
        full_adj.setdefault(edge.target, set()).add(edge.source)

    def reachable(adj, src, dst):
        if src == dst:
            return True
        seen = {src}
        stack = [src]
        while stack:
            node = stack.pop()
            for neighbor in adj.get(node, ()):
                if neighbor == dst:
                    return True
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        return False

    # Reachability: mount → output in full graph (rigid + compliant edges).
    assert reachable(full_adj, "mount", "output"), (
        "output is not reachable from mount in full edge graph"
    )

    # No rigid bypass: removing compliant blades MUST disconnect the
    # mount-to-output path. A textbook parallelogram has redundant left+right
    # paths (so we don't assert "exactly one"), but ALL paths must traverse
    # at least one compliant blade.
    rigid_only_adj = {}
    for edge in candidate.flexures:
        if edge.name in compliant_names:
            continue
        rigid_only_adj.setdefault(edge.source, set()).add(edge.target)
        rigid_only_adj.setdefault(edge.target, set()).add(edge.source)

    assert not reachable(rigid_only_adj, "mount", "output"), (
        "mount-to-output rigid bypass detected: removing compliant blades "
        "should disconnect mount from output"
    )


@pytest.mark.skip(
    reason="Day 81 v0 probe: stiff coupler dominance may mask blade L^3 "
    "sensitivity. Populate after factory lands in production search and "
    "actual sensitivity is characterized."
)
def test_blade_length_enters_bending_stiffness():
    """Pin (Day 73-style + design sketch): blade_length_mm is NOT a no-op
    for parallel_guide because the load path is bending, not axial.

    Skipped in v0 — populate in a follow-on once we measure the actual
    L^3 sensitivity on the full assembly (the stiff couplers may mask it).
    """
    pass  # populated in follow-on


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_genome_excludes_rigid_couplers_and_inactive_blade_params(spec_factory):
    """Pin (Day 83 reviewer F1 + F2): NSGA-II genome encoding excludes the
    5 rigid couplers entirely, and excludes blade_length_mm + blade_spacing_mm
    from the 2 compliant blades (those params are diagnostic-only for
    parallel_blade per Day 54). Only blade_thickness_mm + n_blade_pairs
    from the 2 compliant blades should be searchable. Day 89: parametrized
    over both axes.
    """
    from flexure_designer_gen3.search import encode_genome

    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compliant = set(_compliant_blade_edge_names(candidate))
    bundle = encode_genome(candidate)

    edges_in_genome = {edge_name for edge_name, _ in bundle.parameter_keys}
    rigid_couplers = {
        "mount_anchor", "frame_inner", "stage_inner",
        "stage_to_output", "actuator_stem",
    }
    assert edges_in_genome.isdisjoint(rigid_couplers), (
        f"rigid couplers found in genome: {edges_in_genome & rigid_couplers}; "
        f"NSGA-II would mutate their params"
    )

    # Only the 2 compliant blades contribute to genome.
    assert edges_in_genome == compliant, (
        f"unexpected edges in genome: {edges_in_genome}, expected {compliant}"
    )

    # Each compliant blade contributes exactly 2 params: thickness + n_pairs.
    params_per_edge: dict[str, set[str]] = {}
    for edge_name, param_name in bundle.parameter_keys:
        params_per_edge.setdefault(edge_name, set()).add(param_name)
    expected_active = {"blade_thickness_mm", "n_blade_pairs"}
    for blade in compliant:
        assert params_per_edge[blade] == expected_active, (
            f"{blade} genome params = {params_per_edge[blade]}; "
            f"expected {expected_active}"
        )

    # Frozen params: every locked edge's full param set + the inactive
    # blade params should be in bundle.frozen_params for round-trip decode.
    frozen = bundle.frozen_params or {}
    for coupler in rigid_couplers:
        assert coupler in frozen and len(frozen[coupler]) > 0, (
            f"rigid coupler {coupler} has no frozen params; decoder will "
            f"see empty params and the compiler will raise KeyError"
        )
    # Compliant blades have their inactive subset (blade_length_mm,
    # blade_spacing_mm) frozen.
    for blade in compliant:
        assert blade in frozen, f"compliant blade {blade} missing from frozen_params"
        assert "blade_length_mm" in frozen[blade], (
            f"{blade}.blade_length_mm should be frozen (diagnostic-only)"
        )
        assert "blade_spacing_mm" in frozen[blade], (
            f"{blade}.blade_spacing_mm should be frozen (diagnostic-only)"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_evaluated_path_persists_genome_active_params(spec_factory, tmp_path):
    """Pin (Day 85 reviewer F1, P1): _FamilyProblem._evaluate must copy
    genome_active_params_by_edge into each per-row GenomeBundle so that
    persisted architecture.json files carry a non-null policy on every edge.

    Without this, the direct encode/decode round-trip (covered by the next
    test) passes while the actual NSGA-II evaluation path silently drops
    the field, persisting null on every edge and re-opening the
    canonical-seed-reload bug.

    This test instantiates _FamilyProblem and calls _evaluate on a single
    row, then inspects the persisted architecture.json.
    """
    import json
    from flexure_designer_gen3.search import (
        _FamilyProblem, encode_genome,
    )

    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compliant = set(_compliant_blade_edge_names(candidate))
    base_bundle = encode_genome(candidate)

    problem = _FamilyProblem(
        spec=spec,
        family_id="parallel_guide",
        base_bundle=base_bundle,
        run_dir=tmp_path,
    )

    # Build a 1-row genome at the bounds midpoint (xl + xu) / 2 — guaranteed
    # to lie within the schema and not trigger geometry rejection.
    midpoint = 0.5 * (problem.xl + problem.xu)
    X = midpoint[None, :]  # shape (1, n_var)
    out: dict = {}
    problem._evaluate(X, out)

    # Find the persisted architecture.json the run wrote.
    arch_files = list(tmp_path.rglob("architecture.json"))
    assert len(arch_files) >= 1, (
        f"_evaluate produced no architecture.json under {tmp_path}; "
        f"either the candidate was rejected or persistence broke"
    )
    arch_path = arch_files[0]

    # Inspect the persisted JSON: every edge must carry the right
    # genome_active_params (non-null for parallel_guide).
    payload = json.loads(arch_path.read_text())
    for f in payload["flexures"]:
        gap = f.get("genome_active_params")
        assert gap is not None, (
            f"persisted architecture.json edge {f['name']!r} has "
            f"genome_active_params=null; eval-path round-trip is broken"
        )

    # Specifically: the 5 rigid couplers must have empty-tuple policy
    # (serialized as []), and the 2 compliant blades must have the
    # 2-element subset.
    edges_by_name = {f["name"]: f for f in payload["flexures"]}
    rigid_couplers = {
        "mount_anchor", "frame_inner", "stage_inner",
        "stage_to_output", "actuator_stem",
    }
    for coupler in rigid_couplers:
        gap = edges_by_name[coupler]["genome_active_params"]
        assert list(gap) == [], (
            f"persisted rigid coupler {coupler!r} has policy {gap}; "
            f"expected empty list (serialized empty tuple)"
        )
    for blade in compliant:
        gap = edges_by_name[blade]["genome_active_params"]
        assert sorted(gap) == ["blade_thickness_mm", "n_blade_pairs"], (
            f"persisted compliant blade {blade!r} has policy {gap}; "
            f"expected ['blade_thickness_mm', 'n_blade_pairs']"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_genome_active_params_survives_persistence_round_trip(spec_factory, tmp_path):
    """Pin (Day 84 reviewer F1 followup): a parallel_guide candidate must
    preserve its genome_active_params contract through:
      factory -> encode -> decode -> persist (asdict + json) -> load -> encode

    Without this, a canonical-pool seed loaded from a Day 83+ archive would
    silently re-enable mutation of the 5 frozen rigid couplers + 2 inactive
    blade params on the next search. Day 89: parametrized over both axes.
    """
    import json
    from dataclasses import asdict
    from flexure_designer_gen3.search import (
        decode_genome, encode_genome, _load_architecture_candidate,
    )

    spec = spec_factory()
    candidate0 = build_composite_candidate("parallel_guide", spec=spec)
    compliant = set(_compliant_blade_edge_names(candidate0))

    # Step 1: encode -> decode (in-memory NSGA-II round trip).
    bundle = encode_genome(candidate0)
    candidate1 = decode_genome(bundle)
    for orig, decoded in zip(candidate0.flexures, candidate1.flexures):
        assert orig.genome_active_params == decoded.genome_active_params, (
            f"in-memory round trip lost genome_active_params for "
            f"{orig.name}: orig={orig.genome_active_params}, "
            f"decoded={decoded.genome_active_params}"
        )

    # Step 2: persist (asdict -> json -> file).
    arch_payload = {
        "family_id": candidate1.family_id,
        "bodies": [asdict(b) for b in candidate1.bodies],
        "flexures": [asdict(f) for f in candidate1.flexures],
        "symmetry": candidate1.symmetry,
        "global_params": dict(candidate1.global_params),
    }
    arch_path = tmp_path / "architecture.json"
    arch_path.write_text(json.dumps(arch_payload, default=list))

    # Step 3: load.
    candidate2 = _load_architecture_candidate(arch_path)
    for orig, loaded in zip(candidate0.flexures, candidate2.flexures):
        assert orig.genome_active_params == loaded.genome_active_params, (
            f"persistence round trip lost genome_active_params for "
            f"{orig.name}: orig={orig.genome_active_params}, "
            f"loaded={loaded.genome_active_params}"
        )

    # Step 4: re-encode from loaded candidate; must NOT include rigid couplers
    # or the inactive blade params (the original promotion-blocking concern).
    bundle2 = encode_genome(candidate2)
    edges_in_genome = {edge_name for edge_name, _ in bundle2.parameter_keys}
    rigid_couplers = {
        "mount_anchor", "frame_inner", "stage_inner",
        "stage_to_output", "actuator_stem",
    }
    assert edges_in_genome.isdisjoint(rigid_couplers), (
        f"after persistence round trip, rigid couplers re-entered genome: "
        f"{edges_in_genome & rigid_couplers}"
    )
    assert edges_in_genome == compliant, (
        f"after persistence round trip, unexpected edges in genome: "
        f"{edges_in_genome}, expected {compliant}"
    )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_decode_genome_round_trip_preserves_full_params(spec_factory):
    """Pin (Day 83 reviewer F1 + F2): encode + decode must reproduce a
    valid candidate with full FlexureEdge.params on every edge. If frozen
    params aren't merged back at decode time, the compiler raises KeyError
    on missing primitive-schema params (e.g. 'n_blade_pairs')."""
    from flexure_designer_gen3.search import decode_genome, encode_genome

    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    bundle = encode_genome(candidate)
    decoded = decode_genome(bundle)

    # Every decoded edge must have at least the 4 parallel_blade schema
    # params (blade_length_mm, blade_thickness_mm, n_blade_pairs,
    # blade_spacing_mm).
    expected_keys = {
        "blade_length_mm", "blade_thickness_mm", "n_blade_pairs", "blade_spacing_mm",
    }
    for edge in decoded.flexures:
        actual_keys = set(edge.params.keys())
        assert expected_keys.issubset(actual_keys), (
            f"edge {edge.name} missing keys after round-trip: "
            f"{expected_keys - actual_keys}"
        )


@pytest.mark.parametrize("spec_factory", SPEC_FACTORIES)
def test_stage_contract_input_output_blade_ends_one_component(spec_factory):
    """Pin (Day 81 reviewer F3): in the rigid-only adjacency graph
    (excluding compliant blades), assert that input, output, and the
    stage-end nodes of every compliant blade are all in the same
    connected component. This protects the "moving rigid stage" contract
    that the actuator_stem + stage legs are supposed to form. The Day 77
    connectivity pin only checked mount-to-output through-the-blades; this
    pin protects the load-entry path.
    """
    spec = spec_factory()
    candidate = build_composite_candidate("parallel_guide", spec=spec)
    compliant_names = set(_compliant_blade_edge_names(candidate))

    # Rigid-only adjacency: include all edges EXCEPT the named compliant blades.
    rigid_only_adj: dict[str, set[str]] = {}
    for edge in candidate.flexures:
        if edge.name in compliant_names:
            continue
        rigid_only_adj.setdefault(edge.source, set()).add(edge.target)
        rigid_only_adj.setdefault(edge.target, set()).add(edge.source)

    # Find connected component containing "input".
    component: set[str] = {"input"}
    stack = ["input"]
    while stack:
        node = stack.pop()
        for neighbor in rigid_only_adj.get(node, ()):
            if neighbor not in component:
                component.add(neighbor)
                stack.append(neighbor)

    # Stage-side blade endpoints come from each compliant blade's target.
    blade_stage_ends = {
        edge.target
        for edge in candidate.flexures
        if edge.name in compliant_names
    }

    # Assert all of input, output, and every blade stage-end are in the
    # same rigid component as input.
    assert "output" in component, (
        f"output is NOT in the same rigid component as input "
        f"(component: {sorted(component)}); the actuator_stem or stage "
        f"side legs are not connecting them rigidly"
    )
    for stage_end in blade_stage_ends:
        assert stage_end in component, (
            f"compliant-blade stage-end {stage_end!r} is NOT in the same "
            f"rigid component as input + output (component: "
            f"{sorted(component)}); the stage is not a single rigid body"
        )
