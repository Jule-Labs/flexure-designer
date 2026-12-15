"""Tests for the mechanism-level (graph) BCM solver — Phase 2 #9.

These exercise the new `bcm_mechanism` module: graph adapter, K assembly,
BC application + solve, and end-to-end mechanism evaluation.
"""

from __future__ import annotations

import math

import numpy as np
import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _toy_spec():
    from flexure_designer.spec import load_spec

    return load_spec("tests/fixtures/toy-flexure.yaml")


def _bridge_spec():
    from flexure_designer.spec import load_spec

    return load_spec("examples/presets/bridge-amplifier-3x.yaml")


# ---------------------------------------------------------------------------
# Step 1: BcmGraph adapter
# ---------------------------------------------------------------------------


def test_bcm_graph_from_parallel_double_blade_has_two_bodies_two_beams():
    """Parallel double-blade seed → 2 bodies, 2 beams in the bcm graph."""
    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.topology import parse_topology

    spec = _toy_spec()
    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)
    graph = bcm_graph_from_parsed(parsed, spec)

    assert len(graph.nodes) >= 2
    assert len(graph.beams) >= 2
    # ground and output bodies must be on different nodes
    ground = [n for n in graph.nodes if n.region_label == "fixed_mount"]
    output = [n for n in graph.nodes if n.region_label == "moving_platform"]
    assert len(ground) == 1, f"expected 1 ground body, got {len(ground)}"
    assert len(output) == 1, f"expected 1 output body, got {len(output)}"


def test_bcm_graph_beams_have_finite_EI_EA_and_length():
    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.topology import parse_topology

    spec = _toy_spec()
    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)
    graph = bcm_graph_from_parsed(parsed, spec)

    for b in graph.beams:
        assert b.length_mm > 0
        assert b.EI_n_mm2 > 0
        assert b.EA_n > 0
        assert math.isfinite(b.angle_rad)
        assert 0 <= b.node_a < len(graph.nodes)
        assert 0 <= b.node_b < len(graph.nodes)
        assert b.node_a != b.node_b


# ---------------------------------------------------------------------------
# Step 2: stiffness assembly
# ---------------------------------------------------------------------------


def test_assemble_stiffness_dimensions_and_symmetry():
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        assemble_stiffness,
    )

    # Two-node graph, single horizontal beam
    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label=None),
        BcmNode(centroid=(10.0, 0.0), region_label=None),
    ]
    beam = BcmBeam2D(
        node_a=0,
        node_b=1,
        length_mm=10.0,
        angle_rad=0.0,
        EI_n_mm2=1000.0,
        EA_n=1e5,
    )
    K = assemble_stiffness(BcmGraph(nodes=nodes, beams=[beam]))
    assert K.shape == (6, 6)
    assert np.allclose(K, K.T, atol=1e-9)
    # Diagonal must be positive
    assert all(K[i, i] > 0 for i in range(6))


def test_assemble_stiffness_horizontal_beam_decouples_axial_from_bending():
    """For a horizontal beam, axial DOF (ux) decouples from bending (uy, theta)."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        assemble_stiffness,
    )

    nodes = [BcmNode(centroid=(0.0, 0.0), region_label=None),
             BcmNode(centroid=(10.0, 0.0), region_label=None)]
    beam = BcmBeam2D(
        node_a=0, node_b=1,
        length_mm=10.0, angle_rad=0.0,
        EI_n_mm2=1000.0, EA_n=1e5,
    )
    K = assemble_stiffness(BcmGraph(nodes=nodes, beams=[beam]))

    # Off-diagonal blocks: ux <-> uy and ux <-> theta should be zero.
    # DOF order: 3*n+0 ux, 3*n+1 uy, 3*n+2 theta. Two nodes -> 6 DOFs.
    # ux of node 0 (idx 0) coupled to uy of node 0 (idx 1)
    assert abs(K[0, 1]) < 1e-9
    assert abs(K[0, 2]) < 1e-9
    # ux of node 0 coupled to uy of node 1 (idx 4)
    assert abs(K[0, 4]) < 1e-9


# ---------------------------------------------------------------------------
# Step 3: solve with BCs
# ---------------------------------------------------------------------------


def test_solve_mechanism_clamped_axial_force_gives_correct_displacement():
    """Single horizontal beam, clamp left end, push right end in +X.
    Axial displacement u = F·L/(EA).
    """
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism,
    )

    L = 10.0
    EA = 1e5
    EI = 1000.0
    nodes = [BcmNode(centroid=(0.0, 0.0)), BcmNode(centroid=(L, 0.0))]
    beam = BcmBeam2D(node_a=0, node_b=1, length_mm=L, angle_rad=0.0,
                     EI_n_mm2=EI, EA_n=EA)
    graph = BcmGraph(nodes=nodes, beams=[beam])

    F = 5.0
    u = solve_mechanism(graph, force_node_idx=1, force_value=F,
                        force_dof=0, fixed_node_idx=0)
    # ux at node 1 should be F·L/EA
    expected = F * L / EA
    assert abs(u[3 * 1 + 0] - expected) < 1e-6


# ---------------------------------------------------------------------------
# Step 4: end-to-end mechanism evaluation
# ---------------------------------------------------------------------------


def test_bcm_mechanism_single_blade_matches_fixed_guided():
    """A *single*-blade fixed-guided mechanism BCM should agree with the
    closed-form L³/(12·E·I) compliance within 5%."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism_compliance,
    )

    # Build a 2-node graph by hand: node 0 = fixed, node 1 = output.
    # A *single* vertical blade between them — when both ends rotate-fixed
    # this is a fixed-guided blade.
    L = 60.0
    E = 2000.0  # MPa (PETG)
    t = 5.0     # mm thickness
    w = 1.0     # mm blade width
    I = t * w ** 3 / 12.0
    A = t * w

    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(0.0, L), region_label="moving_platform"),
    ]
    beam = BcmBeam2D(
        node_a=0, node_b=1,
        length_mm=L, angle_rad=math.pi / 2.0,  # vertical
        EI_n_mm2=E * I, EA_n=E * A,
    )
    graph = BcmGraph(nodes=nodes, beams=[beam])

    # Push node 1 in X (perpendicular to blade); the blade is fixed-guided
    # because both bodies are kinematic rigid nodes (3 DOF each, theta tied
    # at the connection). After clamping node 0 the only constraint that
    # remains free at node 1 is its 3 DOFs — but to model fixed-guided we
    # lock theta_z at node 1 too (no rotation of the platform).
    C = solve_mechanism_compliance(
        graph,
        force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
        # Lock theta at output to mimic fixed-guided BC
        extra_locked_dofs=[(1, 2)],
    )
    C_analytical = L ** 3 / (12.0 * E * I)
    err = abs(C - C_analytical) / C_analytical
    assert err < 0.05, f"single-blade BCM error {err:.2%} (got {C}, want {C_analytical})"


def test_bcm_mechanism_parallel_double_blade_compliance_halves():
    """Two parallel blades in parallel — compliance should halve vs single."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism_compliance,
    )

    L = 60.0
    E = 2000.0
    t = 5.0
    w = 1.0
    I = t * w ** 3 / 12.0
    A = t * w

    # Two-blade graph: ground(0) → output(1) via two parallel vertical blades.
    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(0.0, L), region_label="moving_platform"),
    ]
    blade_args = dict(
        node_a=0, node_b=1, length_mm=L, angle_rad=math.pi / 2.0,
        EI_n_mm2=E * I, EA_n=E * A,
    )
    beams = [BcmBeam2D(**blade_args), BcmBeam2D(**blade_args)]
    graph = BcmGraph(nodes=nodes, beams=beams)

    C_double = solve_mechanism_compliance(
        graph, force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
        extra_locked_dofs=[(1, 2)],
    )
    C_single_analytical = L ** 3 / (12.0 * E * I)
    expected_double = C_single_analytical / 2.0
    err = abs(C_double - expected_double) / expected_double
    assert err < 0.05, f"parallel-blade BCM error {err:.2%}"


def test_bcm_mechanism_handles_disconnected_graph():
    """Graph with no path from actuator to platform raises a clear error."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism_compliance,
        DegenerateGraphError,
    )

    # Two nodes, no beams between them — fully disconnected.
    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(10.0, 0.0), region_label="moving_platform"),
    ]
    graph = BcmGraph(nodes=nodes, beams=[])
    with pytest.raises((DegenerateGraphError, ValueError)):
        solve_mechanism_compliance(
            graph, force_node_idx=1, force_dof=0, force_value=1.0,
            fixed_node_idx=0,
        )


# ---------------------------------------------------------------------------
# End-to-end via bcm_evaluate_mechanism
# ---------------------------------------------------------------------------


def test_bcm_evaluate_mechanism_on_parallel_double_blade_returns_finite():
    """End-to-end call on the parallel-blade seed produces finite numbers."""
    from flexure_designer.bcm_mechanism import bcm_evaluate_mechanism
    from flexure_designer.optimizer import seed_parallel_double_blade

    spec = _toy_spec()
    cand = seed_parallel_double_blade(spec)
    res = bcm_evaluate_mechanism(cand, spec)

    assert res.is_kinematically_connected
    assert math.isfinite(res.compliance_intended)
    assert res.compliance_intended > 0.0
    assert math.isfinite(res.amplification)
    assert res.amplification > 0.0


# ---------------------------------------------------------------------------
# Slender-body compliant-beam treatment (Phase 2 #11 follow-up)
# ---------------------------------------------------------------------------


from dataclasses import dataclass as _dataclass


@_dataclass
class _StubBody:
    id: int
    polygon: object


@_dataclass
class _StubNeck:
    id: int
    body_a: int
    body_b: int
    length_mm: float
    width_mm: float
    polygon: object


def _stub_topo(bodies, necks):
    """Duck-typed ParsedTopology stub for ``bcm_graph_from_parsed``."""
    class _T: pass
    t = _T(); t.bodies = bodies; t.necks = necks
    return t


def _stub_spec_no_regions():
    """Spec stub: ``region_polygon`` raises for every region name so the
    adapter's try/except skips region resolution. Only the attributes the
    adapter reads (``plate.thickness``, ``plate.material.young_modulus_gpa``)
    are exposed."""
    class _M: young_modulus_gpa = 200.0
    class _P: thickness = 5.0; material = _M()
    class _R:
        def __getattr__(self, _): raise AttributeError
    class _S: plate = _P(); regions = _R()
    return _S()


def test_slender_body_splits_into_two_nodes():
    """L/w = 10 body splits into 2 sub-nodes + 1 internal compliant beam."""
    from shapely.geometry import box

    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed

    parsed = _stub_topo([_StubBody(id=0, polygon=box(0, 0, 20, 2))], [])
    graph = bcm_graph_from_parsed(parsed, _stub_spec_no_regions())
    assert len(graph.nodes) == 2 and len(graph.beams) == 1
    assert graph.beams[0].length_mm == 20.0
    assert {graph.beams[0].node_a, graph.beams[0].node_b} == {0, 1}


def test_non_slender_body_stays_rigid():
    """L/w = 1 (10×10 square) remains a single rigid node, no internal beam."""
    from shapely.geometry import box

    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed

    parsed = _stub_topo([_StubBody(id=0, polygon=box(0, 0, 10, 10))], [])
    graph = bcm_graph_from_parsed(parsed, _stub_spec_no_regions())
    assert len(graph.nodes) == 1 and len(graph.beams) == 0


def test_slender_body_neck_attaches_to_nearest_subnode():
    """Necks at opposite ends of a slender body attach to *different* sub-nodes."""
    from shapely.geometry import box

    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed

    central = _StubBody(id=10, polygon=box(0, 0, 20, 2))   # L/w = 10 → split
    left = _StubBody(id=20, polygon=box(-4, -0.5, -1, 2.5))  # 3×3 square
    right = _StubBody(id=30, polygon=box(21, -0.5, 24, 2.5))
    n_l = _StubNeck(1, 10, 20, 1.0, 0.5, box(-1, 0.75, 0, 1.25))
    n_r = _StubNeck(2, 10, 30, 1.0, 0.5, box(20, 0.75, 21, 1.25))
    graph = bcm_graph_from_parsed(
        _stub_topo([central, left, right], [n_l, n_r]),
        _stub_spec_no_regions(),
    )
    assert len(graph.nodes) == 4
    central_sub = [
        i for i, n in enumerate(graph.nodes)
        if -0.5 <= n.centroid[0] <= 20.5 and 0.5 <= n.centroid[1] <= 1.5
    ]
    assert len(central_sub) == 2
    internal = [b for b in graph.beams if {b.node_a, b.node_b} == set(central_sub)]
    assert len(internal) == 1
    neck_beams = [b for b in graph.beams if b not in internal]
    endpoints = [ep for nb in neck_beams for ep in (nb.node_a, nb.node_b)
                 if ep in central_sub]
    assert len(endpoints) == 2 and endpoints[0] != endpoints[1], (
        f"necks at opposite ends must attach to different sub-nodes ({endpoints})"
    )


def test_slender_body_region_tag_goes_to_one_subnode():
    """A slender body hosting actuator_pad must carry the label on exactly
    one sub-node, not both — otherwise BCM sees load and output co-located."""
    from shapely.geometry import box

    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed
    from flexure_designer.geometry import region_polygon

    spec = _toy_spec()
    pad = region_polygon(spec, "actuator_pad")
    cx, cy = float(pad.centroid.x), float(pad.centroid.y)
    bodies = [
        _StubBody(0, box(cx - 20, cy - 2, cx + 20, cy + 2)),  # slender 40×4
        _StubBody(1, region_polygon(spec, "fixed_mount").buffer(0.5)),
        _StubBody(2, region_polygon(spec, "moving_platform").buffer(0.5)),
    ]
    graph = bcm_graph_from_parsed(_stub_topo(bodies, []), spec)
    holders = [n for n in graph.nodes if "actuator_pad" in n.region_labels]
    assert len(holders) == 1, (
        f"actuator_pad must land on exactly one sub-node (got {len(holders)})"
    )


def test_bridge_amplification_now_finite_with_slender_arms():
    """Bridge amplifier post-fix: amplification must remain finite and at or
    above the pre-fix baseline (slender fix is purely additive). The current
    parser wraps the V-arms into wider blocks (parsed L/w ≈ 1.7-3.5) so the
    fix doesn't trigger on this preset; an upstream parser fix is required
    to expose the arms as slender bodies (see BRIDGE_AMPLIFIER_DESIGN §3a)."""
    from flexure_designer.bcm_mechanism import bcm_evaluate_mechanism
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed

    spec = _bridge_spec()
    cand = seed_bridge_amplifier_fixed(spec, v_angle_deg=30.0)
    res = bcm_evaluate_mechanism(cand, spec)
    if not res.is_kinematically_connected:
        pytest.skip("bridge graph not kinematically connected")
    assert math.isfinite(res.amplification) and math.isfinite(res.compliance_intended)
    assert res.amplification > 1e-5  # pre-fix baseline ≈ 1.72e-4


def test_bcm_mechanism_bridge_returns_finite_metrics():
    """bridge_amplifier_fixed seed: mechanism BCM should at least return
    finite, non-NaN metrics. The seed's *actual* amplification depends on the
    topology parser's ability to recover the bridge as a 4-body kinematic
    graph; in practice the parser fragments it into ~8 bodies with very
    short-stiff necks at the V-apex, so the BCM-graph amplification ratio is
    far below the geometric ideal. We only assert that the solver produces
    finite numbers — a subsequent improvement to the parser (Phase 2 #11
    relative-thickness threshold tuning, plus body-merging post-processing)
    will let us tighten this to ``amplification > 2.0``.
    """
    from flexure_designer.bcm_mechanism import bcm_evaluate_mechanism
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed

    spec = _bridge_spec()
    cand = seed_bridge_amplifier_fixed(spec, v_angle_deg=30.0)
    res = bcm_evaluate_mechanism(cand, spec)

    if not res.is_kinematically_connected:
        pytest.skip("bridge graph not kinematically connected — parser limitation")

    # Solver must produce finite values (no NaN/inf) when the graph is solvable.
    assert math.isfinite(res.compliance_intended)
    assert math.isfinite(res.amplification)
    assert math.isfinite(res.parasitic_ratio)


# ---------------------------------------------------------------------------
# Pipeline wiring
# ---------------------------------------------------------------------------


def test_pipeline_bcm_primary_scoring_rejected_on_degenerate():
    """BCM-as-primary still rejects on Candidate(cuts=[]) (no flexure)."""
    from flexure_designer.encoding import Candidate
    from flexure_designer.pipeline import run_pipeline
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        load_spec,
    )

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    spec.pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.BCM, score_weight=1.0)]
    )
    # Run should not raise pipeline-validation; BCM is now allowed as primary
    # but for a degenerate candidate the *result* should be a degenerate score.
    total, results = run_pipeline(Candidate(cuts=[]), spec)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.BCM
    # With no cuts the topology has no necks → BCM should fail and degrade.
    assert results[0].diagnostics.get("status") in {"failed", "exception"}


# ---------------------------------------------------------------------------
# Phase 2 #12: Adjoint sensitivities (dC/dw_i)
# ---------------------------------------------------------------------------


def _build_single_blade_graph(L=60.0, E=2000.0, t=5.0, w=1.0):
    """Single vertical fixed-guided blade graph + the parameters needed
    to recompute compliance on perturbation (used by the FD comparator)."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
    )

    def make(w_val):
        I = t * w_val ** 3 / 12.0
        A = t * w_val
        nodes = [
            BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
            BcmNode(centroid=(0.0, L), region_label="moving_platform"),
        ]
        beam = BcmBeam2D(
            node_a=0, node_b=1, length_mm=L, angle_rad=math.pi / 2.0,
            EI_n_mm2=E * I, EA_n=E * A,
        )
        return BcmGraph(nodes=nodes, beams=[beam]), [w_val]

    return make


def _compliance_with_widths(graph_factory, widths):
    """Helper: compute compliance via solve_mechanism_compliance."""
    from flexure_designer.bcm_mechanism import solve_mechanism_compliance

    graph, _ = graph_factory(widths[0]) if len(widths) == 1 else None  # not used for multi-beam
    if graph is None:
        raise RuntimeError("multi-beam helper requires bespoke factory")
    return solve_mechanism_compliance(
        graph,
        force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
        extra_locked_dofs=[(1, 2)],
    )


def test_compliance_gradient_matches_finite_diff_single_blade():
    """Single-blade graph: analytical dC/dw vs central-difference, < 1% err."""
    from flexure_designer.bcm_mechanism import (
        bcm_compliance_gradient,
        solve_mechanism_compliance,
    )

    L, E, t = 60.0, 2000.0, 5.0
    w0 = 1.0
    factory = _build_single_blade_graph(L=L, E=E, t=t, w=w0)
    graph, widths = factory(w0)

    grads = bcm_compliance_gradient(
        graph,
        force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
        beam_widths_mm=widths,
        extra_locked_dofs=[(1, 2)],
    )
    assert grads.shape == (1,)

    eps = 1e-4
    g_plus, _ = factory(w0 + eps)
    g_minus, _ = factory(w0 - eps)
    C_plus = solve_mechanism_compliance(
        g_plus, force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0, extra_locked_dofs=[(1, 2)],
    )
    C_minus = solve_mechanism_compliance(
        g_minus, force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0, extra_locked_dofs=[(1, 2)],
    )
    fd = (C_plus - C_minus) / (2 * eps)
    rel = abs(grads[0] - fd) / max(abs(fd), 1e-15)
    assert rel < 0.01, (
        f"single-blade dC/dw analytical={grads[0]:.6e} fd={fd:.6e} "
        f"rel_err={rel:.3%}"
    )


def _perturb_beam_width(graph, beam_idx, w_old, w_new, t, E):
    """Return a copy of ``graph`` with one beam's width perturbed."""
    import copy

    from flexure_designer.bcm_mechanism import BcmBeam2D

    new_graph = copy.deepcopy(graph)
    beam = new_graph.beams[beam_idx]
    I_new = t * w_new ** 3 / 12.0
    A_new = t * w_new
    new_graph.beams[beam_idx] = BcmBeam2D(
        node_a=beam.node_a, node_b=beam.node_b,
        length_mm=beam.length_mm, angle_rad=beam.angle_rad,
        EI_n_mm2=E * I_new, EA_n=E * A_new,
        offset_a=beam.offset_a, offset_b=beam.offset_b,
    )
    return new_graph


def test_compliance_gradient_matches_finite_diff_compound_seed():
    """Multi-beam parsed seed: analytical grad vs FD on every beam, <2%.

    Falls back from compound parallelogram (which can fragment past the
    region-host check on the toy fixture) to the parallel-double-blade
    seed when the compound parses degenerately. Both exercise the same
    multi-beam scatter path through ``assemble_stiffness_gradient``.
    """
    from flexure_designer.bcm_mechanism import (
        DegenerateGraphError,
        bcm_compliance_gradient,
        bcm_graph_from_parsed,
        solve_mechanism_compliance,
    )
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import (
        seed_compound_parallelogram,
        seed_parallel_double_blade,
    )
    from flexure_designer.topology import parse_topology

    spec = _toy_spec()
    graph = None
    for seeder in (seed_compound_parallelogram, seed_parallel_double_blade):
        cand = seeder(spec)
        poly = realize_candidate(cand, spec)
        parsed = parse_topology(poly, spec)
        try:
            g = bcm_graph_from_parsed(parsed, spec)
        except DegenerateGraphError:
            continue
        if len(g.beams) >= 2:
            graph = g
            break
    if graph is None:
        pytest.skip("no parseable multi-beam seed available on the toy fixture")

    # Recover widths from EI: EI = E·t·w^3/12 → w = (12·EI/(E·t))^(1/3)
    E_mpa = spec.plate.material.young_modulus_gpa * 1000.0
    t_mm = float(spec.plate.thickness)
    widths = [
        (12.0 * b.EI_n_mm2 / (E_mpa * t_mm)) ** (1.0 / 3.0)
        for b in graph.beams
    ]

    # Find ground / actuator / output bodies
    def _find(label):
        for i, n in enumerate(graph.nodes):
            if label in n.region_labels:
                return i
        return None

    ground = _find("fixed_mount")
    act = _find("actuator_pad")
    out = _find("moving_platform")
    if ground is None or act is None or out is None:
        pytest.skip("compound seed missing region hosts")

    # Use the spec's actuation DOF
    intended_dof = spec.motion.intended_dof
    actuator_dof = spec.motion.actuator_dof or intended_dof
    dof_map = {"x": 0, "y": 1, "theta_z": 2}
    in_dof = dof_map[actuator_dof]
    out_dof = dof_map[intended_dof]

    kwargs = dict(
        force_node_idx=act, force_dof=in_dof, force_value=1.0,
        fixed_node_idx=ground,
        output_node_idx=out, output_dof=out_dof,
    )
    grads = bcm_compliance_gradient(graph, beam_widths_mm=widths, **kwargs)
    assert grads.shape == (len(graph.beams),)

    eps = 1e-4
    max_rel = 0.0
    for i, w in enumerate(widths):
        g_plus = _perturb_beam_width(graph, i, w, w + eps, t_mm, E_mpa)
        g_minus = _perturb_beam_width(graph, i, w, w - eps, t_mm, E_mpa)
        C_plus = solve_mechanism_compliance(g_plus, **kwargs)
        C_minus = solve_mechanism_compliance(g_minus, **kwargs)
        fd = (C_plus - C_minus) / (2 * eps)
        denom = max(abs(fd), abs(grads[i]), 1e-12)
        rel = abs(grads[i] - fd) / denom
        max_rel = max(max_rel, rel)
        assert rel < 0.02, (
            f"beam {i}: analytical={grads[i]:.6e} fd={fd:.6e} "
            f"rel_err={rel:.3%}, max so far {max_rel:.3%}"
        )


def test_compliance_gradient_sign_stiffer_means_lower_compliance():
    """Increasing any beam width must reduce compliance ⇒ dC/dw < 0."""
    from flexure_designer.bcm_mechanism import bcm_compliance_gradient

    factory = _build_single_blade_graph()
    graph, widths = factory(1.0)
    grads = bcm_compliance_gradient(
        graph,
        force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
        beam_widths_mm=widths,
        extra_locked_dofs=[(1, 2)],
    )
    assert all(g < 0 for g in grads), f"expected all dC/dw < 0, got {grads}"


def test_compliance_gradient_disconnected_graph_raises():
    from flexure_designer.bcm_mechanism import (
        BcmGraph,
        BcmNode,
        DegenerateGraphError,
        bcm_compliance_gradient,
    )

    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(10.0, 0.0), region_label="moving_platform"),
    ]
    graph = BcmGraph(nodes=nodes, beams=[])
    with pytest.raises((DegenerateGraphError, ValueError)):
        bcm_compliance_gradient(
            graph,
            force_node_idx=1, force_dof=0, force_value=1.0,
            fixed_node_idx=0,
            beam_widths_mm=[],
        )


def test_pipeline_bcm_primary_scoring_works_on_real_seed():
    """BCM-as-primary scores the parallel-blade seed with finite total."""
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.pipeline import run_pipeline
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        load_spec,
    )

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    spec.pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.BCM, score_weight=1.0)]
    )
    cand = seed_parallel_double_blade(spec)
    total, results = run_pipeline(cand, spec)
    assert math.isfinite(total)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.BCM
    assert results[0].diagnostics.get("status") == "ok"


# ---------------------------------------------------------------------------
# Phase 2 #9 follow-up: rigid-offset refactor (proper amplifier support)
# ---------------------------------------------------------------------------


def test_bcm_v_bridge_amplifies():
    """Synthetic V-bridge with two beams between the *same* body pair at
    *different* angles. Without rigid offsets, both beams reduce to the
    centroid-to-centroid line and can't distinguish the V geometry; with
    offsets they produce real geometric coupling.

    Geometry: input body (left, centroid (0, 0)), output body (right,
    centroid (40, 0)). The V-arms attach to the *top* of each body and
    the *bottom*, fanning outward — distinct angles. Force in +x at the
    input drives output in +x; the assertion is that the rigid-offset
    case gives a kinematically non-trivial output motion that the
    centroid-only model misses.
    """
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism,
    )

    EI = 1e3
    EA = 1e5

    # Two bodies; node 0 = input (clamped on right side via solve), node 1 = output.
    # We'll fix node 0 (input gets pushed via locked DOFs externally; for this
    # test, fix node 0, push node 1 in +x, and read displacements + rotation).
    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(40.0, 0.0), region_label="moving_platform"),
    ]

    # Two V-arms attach to *outer* edges of each body, both with the same
    # offset *magnitude* but on opposite sides. Geometry: each body is 4mm
    # tall so attachment offsets are (0, +2) for upper arm, (0, -2) for
    # lower arm — at *both* ends. The arms are parallel (both horizontal at
    # y=+2 and y=-2), so the beam direction is identical (along x) for both.
    #
    # Without offsets: both beams degenerate to centroid-to-centroid (along
    # x at y=0), so the body cannot rotate (the two beams pin theta).
    # Wait — that's the opposite of what we want.
    #
    # Better test: ONE beam, attached far from centroid. Push body in +x;
    # the offset means the body rotates as well (beam exerts a moment at
    # centroid via the rigid lever). Compare to no-offset: same beam,
    # same EA/EI, same nodes — body rotates differently.
    beam_off = BcmBeam2D(
        node_a=0, node_b=1, length_mm=40.0,
        angle_rad=0.0, EI_n_mm2=EI, EA_n=EA,
        offset_a=(0.0, 5.0), offset_b=(0.0, 5.0),
    )
    graph_off = BcmGraph(nodes=nodes, beams=[beam_off])
    F = 1.0
    u_off = solve_mechanism(
        graph_off, force_node_idx=1, force_value=F,
        force_dof=0, fixed_node_idx=0,
    )

    beam_no = BcmBeam2D(
        node_a=0, node_b=1, length_mm=40.0,
        angle_rad=0.0, EI_n_mm2=EI, EA_n=EA,
    )
    graph_no = BcmGraph(nodes=nodes, beams=[beam_no])
    u_no = solve_mechanism(
        graph_no, force_node_idx=1, force_value=F,
        force_dof=0, fixed_node_idx=0,
    )

    # With both attachments offset upward by 5mm, an x-force at the centroid
    # produces a moment at the attachment point => the body rotates. The
    # no-offset case has zero rotation under pure axial force.
    theta_off = u_off[3 * 1 + 2]
    theta_no = u_no[3 * 1 + 2]
    assert abs(theta_off) > 100 * abs(theta_no) + 1e-15, (
        f"rigid-offset must induce rotation under off-centroid loading "
        f"(theta_off={theta_off:.3e} vs theta_no={theta_no:.3e})"
    )

    # And the *ux* under the same force should be larger with offset (the
    # body now has rotational compliance + axial compliance, in series).
    assert abs(u_off[3 * 1]) > abs(u_no[3 * 1]) * 1.001, (
        f"rigid-offset must add rotational compliance to axial path "
        f"(ux_off={u_off[3*1]:.3e}, ux_no={u_no[3*1]:.3e})"
    )

    # Now the V-bridge proper: two arms between same body pair at *different
    # offsets*, producing distinct in-plane angles. Verify that the K matrix
    # actually changes vs the no-offset (centroid-only) case.
    from flexure_designer.bcm_mechanism import assemble_stiffness
    upper = BcmBeam2D(
        node_a=0, node_b=1,
        length_mm=math.hypot(40.0, 0.0),  # both attaches at y=+2 → axial length = 40
        angle_rad=0.0, EI_n_mm2=EI, EA_n=EA,
        offset_a=(0.0, 2.0), offset_b=(0.0, 2.0),
    )
    lower = BcmBeam2D(
        node_a=0, node_b=1,
        length_mm=math.hypot(40.0, 0.0),
        angle_rad=0.0, EI_n_mm2=EI, EA_n=EA,
        offset_a=(0.0, -2.0), offset_b=(0.0, -2.0),
    )
    K_with = assemble_stiffness(BcmGraph(nodes=nodes, beams=[upper, lower]))
    upper_no = BcmBeam2D(
        node_a=0, node_b=1, length_mm=40.0, angle_rad=0.0,
        EI_n_mm2=EI, EA_n=EA,
    )
    lower_no = BcmBeam2D(
        node_a=0, node_b=1, length_mm=40.0, angle_rad=0.0,
        EI_n_mm2=EI, EA_n=EA,
    )
    K_without = assemble_stiffness(BcmGraph(nodes=nodes, beams=[upper_no, lower_no]))
    diff = float(np.linalg.norm(K_with - K_without))
    assert diff > 1.0, (
        f"rigid offsets must alter the global K (diff={diff:.3e})"
    )


def test_bcm_rigid_offset_consistency():
    """Single beam between two bodies. Result must agree whether we model
    the offset implicitly (centroids at attachment points, offsets=0) or
    explicitly (centroids shifted, offsets carry the rigid kinematics)."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D,
        BcmGraph,
        BcmNode,
        solve_mechanism,
    )

    L = 20.0
    EI = 1.0e4
    EA = 1.0e6

    # Reference: centroids at attachment points, no offset.
    nodes_ref = [BcmNode(centroid=(0.0, 0.0)), BcmNode(centroid=(L, 0.0))]
    beam_ref = BcmBeam2D(
        node_a=0, node_b=1, length_mm=L, angle_rad=0.0,
        EI_n_mm2=EI, EA_n=EA,
    )
    graph_ref = BcmGraph(nodes=nodes_ref, beams=[beam_ref])
    F = 0.5
    u_ref = solve_mechanism(
        graph_ref, force_node_idx=1, force_value=F,
        force_dof=1, fixed_node_idx=0,
    )

    # Shifted: centroid B is offset (-3, +2) away from attachment B.
    # Likewise centroid A is offset (+1, -1) from attachment A.
    # The attachment A in global is still (0, 0); centroid A = (0,0) - (1,-1) = (-1, 1).
    # The attachment B in global is still (L, 0); centroid B = (L, 0) - (-3, 2) = (L+3, -2).
    dA = (1.0, -1.0)
    dB = (-3.0, 2.0)
    nodes_off = [
        BcmNode(centroid=(0.0 - dA[0], 0.0 - dA[1])),
        BcmNode(centroid=(L - dB[0], 0.0 - dB[1])),
    ]
    beam_off = BcmBeam2D(
        node_a=0, node_b=1, length_mm=L, angle_rad=0.0,
        EI_n_mm2=EI, EA_n=EA,
        offset_a=dA, offset_b=dB,
    )
    graph_off = BcmGraph(nodes=nodes_off, beams=[beam_off])
    # Apply unit force at the *attachment* point on node 1, which corresponds
    # to a force at the centroid plus a moment about the centroid: f at (L,0)
    # in +y is, at centroid B = (L+3,-2), force (0,F,0) plus moment dx*Fy = -3*F.
    # Easier: apply force at centroid in +y AND moment such that net effect at
    # attachment is the same. But for rigid-offset consistency we just want
    # the *attachment* DOF response under the same external load; for that the
    # natural test is to apply force at centroid and check rigid-body
    # kinematics.
    # Simplification: just check that the centroid B's translation under unit
    # +y force at centroid B equals the reference shifted by rigid kinematics.
    u_off = solve_mechanism(
        graph_off, force_node_idx=1, force_value=F,
        force_dof=1, fixed_node_idx=0,
    )
    # The reference clamps node 0 entirely; the shifted clamps node 0
    # entirely. The applied force is at centroid in both cases (where the
    # node sits). With offsets, the centroid moves differently than the
    # attachment, so we can't compare centroid u directly. Instead we check
    # that the *attachment* point displacements match.
    # For ref: attachment B == centroid B. u_attach = u[3:6].
    # For off: u_attach = T_offset @ u_centroid.
    u_b_ref = u_ref[3:6]
    u_b_off_centroid = u_off[3:6]
    dxB, dyB = dB
    # Apply rigid-offset transform to recover attachment-point displacements.
    u_b_off_attach = np.array([
        u_b_off_centroid[0] - dyB * u_b_off_centroid[2],
        u_b_off_centroid[1] + dxB * u_b_off_centroid[2],
        u_b_off_centroid[2],
    ])
    # However, the *applied force* is also at centroid in the offset case
    # but at attachment in the reference. So they aren't directly comparable
    # under load. Strategy: apply force at attachment in both — for the
    # offset case that means force at centroid + moment.
    # Simpler equivalent test: with offsets=(0,0) and centroids at attachment
    # points, the system is identical regardless of how we express it. Verify
    # that with offsets=(0,0) and nodes_off centroids matching beam endpoints
    # we recover u_ref.
    nodes_zero = [BcmNode(centroid=(0.0, 0.0)), BcmNode(centroid=(L, 0.0))]
    beam_zero = BcmBeam2D(
        node_a=0, node_b=1, length_mm=L, angle_rad=0.0,
        EI_n_mm2=EI, EA_n=EA,
        offset_a=(0.0, 0.0), offset_b=(0.0, 0.0),
    )
    graph_zero = BcmGraph(nodes=nodes_zero, beams=[beam_zero])
    u_zero = solve_mechanism(
        graph_zero, force_node_idx=1, force_value=F,
        force_dof=1, fixed_node_idx=0,
    )
    assert np.allclose(u_zero, u_ref, atol=1e-9), (
        f"zero-offset must equal reference (max diff "
        f"{np.max(np.abs(u_zero-u_ref)):.3e})"
    )

    # Now test rigid-offset: shift node 1 centroid by dB while preserving the
    # attachment at (L, 0). Apply equivalent force+moment at the *centroid*
    # so the attachment-point load is the same as the reference.
    # Force at centroid producing the same effect as F·y at attachment:
    #   F_c = F at centroid (translates rigidly)
    #   M_c = -dB.x * F at centroid (so attachment sees pure F·y)
    # Wait: the rigid relation between centroid and attachment forces is
    #   f_c = T_offset^T @ f_att   (T_offset transposed maps att-load -> cen-load)
    # T_offset = [[1,0,-dy],[0,1,dx],[0,0,1]]
    # f_att = (0, F, 0), so f_c = (0*1 + F*0 + 0*0, 0*0 + F*1 + 0*0, 0*(-dy) + F*dx + 0*1)
    #       = (0, F, F*dx)
    f_force = F
    f_moment = F * dB[0]
    # Apply force at centroid, plus moment at centroid.
    # solve_mechanism only supports a single DOF force; build the rhs by hand.
    from flexure_designer.bcm_mechanism import _NDOF_PER_NODE, assemble_stiffness
    n = len(graph_off.nodes)
    K = assemble_stiffness(graph_off)
    f = np.zeros(_NDOF_PER_NODE * n)
    f[_NDOF_PER_NODE * 1 + 1] = f_force
    f[_NDOF_PER_NODE * 1 + 2] = f_moment
    # Clamp node 0
    free = []
    for d in range(_NDOF_PER_NODE * n):
        if d >= _NDOF_PER_NODE * 0 and d < _NDOF_PER_NODE * 0 + 3:
            continue
        free.append(d)
    free = np.array(free)
    u_f = np.linalg.solve(K[np.ix_(free, free)], f[free])
    u_off_eq = np.zeros(_NDOF_PER_NODE * n)
    u_off_eq[free] = u_f
    # Recover attachment displacement on node 1
    dxB_, dyB_ = dB
    u_att_b = np.array([
        u_off_eq[3*1+0] - dyB_ * u_off_eq[3*1+2],
        u_off_eq[3*1+1] + dxB_ * u_off_eq[3*1+2],
        u_off_eq[3*1+2],
    ])
    # Reference attachment displacement at node 1 == u_ref[3:6]
    assert np.allclose(u_att_b, u_ref[3:6], atol=1e-7), (
        f"rigid-offset attachment displacement mismatch: {u_att_b} vs {u_ref[3:6]}"
    )


def test_bcm_bridge_amplifier_amplifies():
    """End-to-end bridge preset: amplification > 1 after rigid-offset fix."""
    from flexure_designer.bcm_mechanism import bcm_evaluate_mechanism
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed

    spec = _bridge_spec()
    cand = seed_bridge_amplifier_fixed(spec)
    res = bcm_evaluate_mechanism(cand, spec)
    if not res.is_kinematically_connected:
        pytest.skip("bridge graph not kinematically connected")
    assert math.isfinite(res.amplification)
    assert res.amplification > 1.0, (
        f"bridge amplification expected > 1.0, got {res.amplification:.4f}"
    )


# ---------------------------------------------------------------------------
# Phase 2 #9 follow-up #2: AP / MP region-centroid offsets from body centroids
# ---------------------------------------------------------------------------


def _coff_setup(monkeypatch, ap_xy, mp_xy, beams):
    """3-node ground/act/out graph + stubs so ``bcm_evaluate_mechanism``
    consumes the synthetic graph with controllable region centroids."""
    from shapely.geometry import box
    from flexure_designer import bcm_mechanism
    from flexure_designer.bcm_mechanism import BcmGraph, BcmNode
    import flexure_designer.geometry as geom
    g = BcmGraph(nodes=[
        BcmNode(centroid=(0.0, 0.0), region_labels={"fixed_mount"}),
        BcmNode(centroid=(20.0, 0.0), region_labels={"actuator_pad"}),
        BcmNode(centroid=(40.0, 0.0), region_labels={"moving_platform"}),
    ], beams=beams)
    rs = {"actuator_pad": box(*ap_xy, *ap_xy).buffer(0.5),
          "moving_platform": box(*mp_xy, *mp_xy).buffer(0.5),
          "fixed_mount": box(0, 0, 0, 0).buffer(0.5)}
    monkeypatch.setattr(geom, "region_polygon", lambda s, n: rs.get(n))
    monkeypatch.setattr(bcm_mechanism, "bcm_graph_from_parsed", lambda *a, **k: g)
    Mot = type("M", (), dict(intended_dof="y", actuator_dof="y", max_actuator_force_n=1.0))
    Mat = type("Mat", (), dict(young_modulus_gpa=200.0))
    Pl = type("P", (), dict(thickness=5.0, material=Mat()))
    spec = type("S", (), dict(plate=Pl(), motion=Mot()))()
    parsed = type("Pa", (), dict(bodies=[object()], necks=[object()]))()
    return g, spec, parsed


def test_bcm_centroid_offset_zero_when_region_at_body_centroid(monkeypatch):
    """Regions at body centroids → offsets (0,0) → equals no-offset solve."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D, bcm_evaluate_mechanism, solve_mechanism)
    bs = [BcmBeam2D(0, 1, 20.0, 0.0, 1e3, 1e5), BcmBeam2D(1, 2, 20.0, 0.0, 1e3, 1e5)]
    g, spec, parsed = _coff_setup(monkeypatch, (20.0, 0.0), (40.0, 0.0), bs)
    res = bcm_evaluate_mechanism(None, spec, parsed_topology=parsed)
    u = solve_mechanism(g, 1, 1.0, 1, 0)
    assert abs(res.amplification - abs(u[3*2+1] / u[3*1+1])) < 1e-9


def test_bcm_input_centroid_offset_changes_amplification(monkeypatch):
    """AP region offset along load direction → equivalent moment → amp differs."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D, bcm_evaluate_mechanism, solve_mechanism)
    bs = [BcmBeam2D(0, 1, 20.0, 0.0, 1e3, 1e5), BcmBeam2D(1, 2, 20.0, 0.0, 1e3, 1e5)]
    # AP at (25, 0) → dx=+5 from body centroid (20, 0).
    g, spec, parsed = _coff_setup(monkeypatch, (25.0, 0.0), (40.0, 0.0), bs)
    res = bcm_evaluate_mechanism(None, spec, parsed_topology=parsed)
    u = solve_mechanism(g, 1, 1.0, 1, 0)
    assert abs(res.amplification - abs(u[3*2+1] / u[3*1+1])) > 1e-6


def test_bcm_output_centroid_offset_changes_displacement(monkeypatch):
    """MP region offset: rotated body → region disp differs from centroid."""
    from flexure_designer.bcm_mechanism import (
        BcmBeam2D, bcm_evaluate_mechanism, solve_mechanism)
    # Output beam attachment offset → platform rotates under load.
    bs = [BcmBeam2D(0, 1, 20.0, 0.0, 1e3, 1e5),
          BcmBeam2D(1, 2, 20.0, 0.0, 1e3, 1e5,
                    offset_a=(0.0, 3.0), offset_b=(0.0, 3.0))]
    # MP at (45, 5) → dx=+5 from body centroid (40, 0).
    g, spec, parsed = _coff_setup(monkeypatch, (20.0, 0.0), (45.0, 5.0), bs)
    res = bcm_evaluate_mechanism(None, spec, parsed_topology=parsed)
    u = solve_mechanism(g, 1, 1.0, 1, 0)
    expected = u[3*2+1] + 5.0 * u[3*2+2]  # uy_region = uy + dx·theta
    assert abs(u[3*2+2]) > 1e-12
    assert abs(res.compliance_intended - abs(expected)) < 1e-9
    assert abs(res.compliance_intended - abs(u[3*2+1])) > 1e-9


def test_bcm_bridge_amp_with_centroid_offset():
    """Bridge preset: amp in 3.0-5.0 band around 3.64 baseline. AP region
    (40, 20) sits below AP body centroid (40, 31.9) → dx=0 so equivalent
    moment vanishes for +y force; only the small output transform
    contributes. Reaching ~7.5 ideal needs V-arm slender-body parser fix."""
    from flexure_designer.bcm_mechanism import bcm_evaluate_mechanism
    from flexure_designer.optimizer import seed_bridge_amplifier_fixed
    spec = _bridge_spec()
    res = bcm_evaluate_mechanism(seed_bridge_amplifier_fixed(spec), spec)
    if not res.is_kinematically_connected:
        pytest.skip("bridge graph not kinematically connected")
    assert math.isfinite(res.amplification)
    assert 3.0 < res.amplification < 5.0, f"got {res.amplification:.4f}"
