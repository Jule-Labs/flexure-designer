"""Tests for the manufacturing-aware additive polish — Phase 3 #18.

Graph-level mass-minimisation polish on a feasible BCM mechanism graph:

  minimise   M(w) = rho * t * sum(w_i * L_i)
  subject to C(w) >= C_target          (compliance not too stiff)
             w_i  >= w_min             (printable / cuttable web)

The polish takes a Candidate + Spec; for now it does NOT modify candidate
geometry (the inverse mapping from graph widths back to slot widths is
queued as a follow-up). Tests therefore poke the polish function and
inspect the returned ``PolishReport``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def toy_spec():
    from flexure_designer.spec import load_spec

    return load_spec("tests/fixtures/toy-flexure.yaml")


@pytest.fixture()
def toy_candidate(toy_spec):
    from flexure_designer.optimizer import seed_parallel_double_blade

    return seed_parallel_double_blade(toy_spec)


def _build_single_blade_graph(L=60.0, E=2000.0, t=5.0, w=1.0):
    from flexure_designer.bcm_mechanism import BcmBeam2D, BcmGraph, BcmNode

    I = t * w ** 3 / 12.0
    A = t * w
    nodes = [
        BcmNode(centroid=(0.0, 0.0), region_label="fixed_mount"),
        BcmNode(centroid=(0.0, L), region_label="moving_platform"),
    ]
    beam = BcmBeam2D(
        node_a=0, node_b=1, length_mm=L, angle_rad=math.pi / 2.0,
        EI_n_mm2=E * I, EA_n=E * A,
    )
    return BcmGraph(nodes=nodes, beams=[beam]), [w]


# ---------------------------------------------------------------------------
# 1. Mass gradient — analytical vs finite difference
# ---------------------------------------------------------------------------


def test_mass_gradient_analytical():
    """dM/dw_i = rho * t * L_i (linear). Compare to finite diff."""
    from flexure_designer.polish_manufacturing import (
        _mass_gradient,
        _total_mass,
    )

    graph, widths = _build_single_blade_graph(L=60.0, w=1.5)
    rho = 1200.0  # kg/m^3 (PETG-ish)
    t_mm = 5.0
    widths_arr = np.array(widths, dtype=float)

    grad = _mass_gradient(graph, rho_kg_m3=rho, plate_thickness_mm=t_mm)
    assert grad.shape == widths_arr.shape

    # Finite diff
    eps = 1e-4
    M0 = _total_mass(graph, widths_arr, rho_kg_m3=rho, plate_thickness_mm=t_mm)
    M1 = _total_mass(
        graph, widths_arr + eps, rho_kg_m3=rho, plate_thickness_mm=t_mm
    )
    fd = (M1 - M0) / eps
    assert math.isclose(grad[0], fd, rel_tol=1e-6)


# ---------------------------------------------------------------------------
# 2. Compliance constraint respected
# ---------------------------------------------------------------------------


def test_compliance_constraint_respected(toy_spec, toy_candidate):
    """Polish a feasible parallel-blade with tight allowance — final
    compliance must be within 5% of original."""
    from flexure_designer.polish_manufacturing import polish_for_manufacturing

    # Make sure the spec has a material density
    toy_spec.plate.material.density_kg_m3 = 1240.0  # PETG
    toy_spec.fab.polish_strategy = "additive_mass_min"

    report = polish_for_manufacturing(
        toy_candidate,
        toy_spec,
        max_iterations=80,
        compliance_softening_allowance=0.05,
    )

    assert not report.skipped
    assert report.compliance_before > 0
    assert report.compliance_after > 0
    # Compliance must not drop more than 5% below original (slight
    # numerical overshoot tolerated up to ~6%).
    assert report.compliance_after >= 0.94 * report.compliance_before


# ---------------------------------------------------------------------------
# 3. Min-width floor respected
# ---------------------------------------------------------------------------


def test_min_width_floor_respected(toy_spec, toy_candidate):
    from flexure_designer.polish_manufacturing import polish_for_manufacturing

    toy_spec.plate.material.density_kg_m3 = 1240.0
    toy_spec.fab.polish_strategy = "additive_mass_min"

    report = polish_for_manufacturing(
        toy_candidate,
        toy_spec,
        max_iterations=120,
        compliance_softening_allowance=0.50,  # very generous to push widths down
    )

    w_min = toy_spec.fab.min_web_thickness
    # All optimised widths must be at or above min_web_thickness (allow
    # a tiny numerical slack from the soft penalty).
    assert min(report.optimized_widths_mm) >= w_min - 1e-3


# ---------------------------------------------------------------------------
# 4. Mass reduces when the seed is over-engineered
# ---------------------------------------------------------------------------


def test_mass_reduces_when_overengineered(toy_spec):
    """Start with widths 2x larger than the seeded value; polish should
    reduce mass meaningfully while keeping compliance feasible."""
    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.polish_manufacturing import polish_graph_widths
    from flexure_designer.topology import parse_topology

    spec = toy_spec.model_copy(deep=True)
    spec.plate.material.density_kg_m3 = 1240.0
    spec.fab.polish_strategy = "additive_mass_min"

    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)
    graph = bcm_graph_from_parsed(parsed, spec)

    # Inflate widths 2x to simulate over-engineered seed.
    E_mpa = spec.plate.material.young_modulus_gpa * 1000.0
    t_plate = spec.plate.thickness
    inflated = []
    for b in graph.beams:
        w_old = b.EA_n / (E_mpa * t_plate)
        inflated.append(w_old * 2.0)

    # Use a generous compliance band so the mass-min direction has room to
    # work — over-engineered starts are precisely the case where the
    # designer is OK with the mechanism becoming much softer (~within
    # whatever band we allow).
    result = polish_graph_widths(
        graph,
        spec,
        initial_widths_mm=inflated,
        max_iterations=200,
        compliance_softening_allowance=2.0,
    )

    M_before = sum(
        inflated[i] * graph.beams[i].length_mm
        for i in range(len(graph.beams))
    )
    M_after = sum(
        result.optimized_widths_mm[i] * graph.beams[i].length_mm
        for i in range(len(graph.beams))
    )
    pct = (M_before - M_after) / M_before
    assert pct > 0.20, f"expected >20% mass reduction, got {pct:.1%}"


# ---------------------------------------------------------------------------
# 5. Skipped (no-op) when material density is missing
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 6. Per-beam internal-moment helper (Phase 5 fatigue wiring)
# ---------------------------------------------------------------------------


def test_compute_beam_moments_single_blade():
    """Cantilever blade with a transverse end load: clamped-end moment
    must equal F·L (Euler-Bernoulli closed form) within 1%.
    """
    from flexure_designer.bcm_mechanism import (
        compute_beam_moments,
        solve_mechanism,
    )

    # Vertical blade: clamped at node 0 (y=0), free at node 1 (y=L).
    L = 60.0
    F = 1.0  # transverse load in -x at the free tip
    graph, _w = _build_single_blade_graph(L=L, w=1.0, t=5.0, E=2000.0)

    u = solve_mechanism(
        graph,
        force_node_idx=1, force_dof=0, force_value=F,  # global x at tip
        fixed_node_idx=0,
    )
    moments = compute_beam_moments(graph, u)
    assert moments.shape == (1,)
    M_expected = F * L
    assert math.isclose(moments[0], M_expected, rel_tol=1e-2), (
        f"expected M={M_expected} N·mm at clamped end, got {moments[0]}"
    )


def test_fatigue_floor_increases_with_load():
    """Per-beam fatigue floor scales as sqrt(M); double the force →
    floor multiplies by sqrt(2)."""
    from flexure_designer.bcm_mechanism import solve_mechanism
    from flexure_designer.polish_manufacturing import _fatigue_floor_widths

    L = 60.0
    graph, _w = _build_single_blade_graph(L=L, w=1.0, t=5.0, E=2000.0)
    t_mm = 5.0
    sigma_fat = 100.0  # MPa

    u_F = solve_mechanism(
        graph, force_node_idx=1, force_dof=0, force_value=1.0,
        fixed_node_idx=0,
    )
    u_2F = solve_mechanism(
        graph, force_node_idx=1, force_dof=0, force_value=2.0,
        fixed_node_idx=0,
    )
    floor_F = _fatigue_floor_widths(graph, u_F, t_mm, sigma_fat)
    floor_2F = _fatigue_floor_widths(graph, u_2F, t_mm, sigma_fat)

    assert floor_F[0] > 0
    assert math.isclose(
        floor_2F[0] / floor_F[0], math.sqrt(2.0), rel_tol=1e-3
    ), f"sqrt-scaling broken: {floor_2F[0]} vs {floor_F[0]}"

    # Also verify the absolute closed-form: M = F·L, w = sqrt(6·M/(t·sigma)).
    M = 1.0 * L
    w_expected = math.sqrt(6.0 * M / (t_mm * sigma_fat))
    assert math.isclose(floor_F[0], w_expected, rel_tol=1e-2)


# ---------------------------------------------------------------------------
# 7. Fatigue floor respected during polish iteration
# ---------------------------------------------------------------------------


def test_fatigue_floor_respected_in_polish(toy_spec):
    """When the spec material carries a fatigue endurance limit, polish
    must not drive any beam below the per-beam fatigue lower bound."""
    from flexure_designer.bcm_mechanism import (
        bcm_graph_from_parsed,
        compute_beam_moments,
        solve_mechanism,
    )
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.polish_manufacturing import (
        _bc_indices,
        polish_graph_widths,
    )
    from flexure_designer.topology import parse_topology

    spec = toy_spec.model_copy(deep=True)
    spec.plate.material.density_kg_m3 = 1240.0
    # Set a deliberately low endurance limit so the fatigue floor bites
    # for at least one beam in the toy seed.
    spec.plate.material.fatigue_endurance_mpa = 5.0
    spec.fab.polish_strategy = "additive_mass_min"

    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)
    graph = bcm_graph_from_parsed(parsed, spec)

    # Predicted floor at seed widths.
    bc = _bc_indices(graph, spec)
    act_idx, ground_idx, _, in_dof_idx, _ = bc
    u_seed = solve_mechanism(
        graph, force_node_idx=act_idx, force_dof=in_dof_idx,
        force_value=1.0, fixed_node_idx=ground_idx,
    )
    M_seed = compute_beam_moments(graph, u_seed)
    t_mm = spec.plate.thickness
    floor_expected = np.sqrt(6.0 * M_seed / (t_mm * 5.0))
    expected_floor_per_beam = np.maximum(
        spec.fab.min_web_thickness, floor_expected
    )

    # At least one beam should have the fatigue floor exceed min_web,
    # otherwise the test is not exercising the new code path.
    assert np.any(floor_expected > spec.fab.min_web_thickness), (
        "fatigue floor never bites — choose a tighter sigma_fat"
    )

    # Polish with very generous compliance band so mass-min has every
    # incentive to drop widths to the floor.
    report = polish_graph_widths(
        graph,
        spec,
        max_iterations=200,
        compliance_softening_allowance=2.0,
    )
    optimized = np.array(report.optimized_widths_mm)
    # All beams must respect the per-beam fatigue+min_web floor (small
    # numerical slack for the soft penalty).
    assert np.all(optimized + 1e-3 >= expected_floor_per_beam), (
        f"polish drove widths below fatigue floor: "
        f"opt={optimized}, floor={expected_floor_per_beam}"
    )


def test_polish_no_fatigue_field_falls_back_to_min_web(toy_spec):
    """When fatigue_endurance_mpa is None (legacy/back-compat), the
    polish behaviour matches the pre-fatigue version: only
    min_web_thickness acts as the lower bound."""
    from flexure_designer.bcm_mechanism import bcm_graph_from_parsed
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.polish_manufacturing import polish_graph_widths
    from flexure_designer.topology import parse_topology

    spec = toy_spec.model_copy(deep=True)
    spec.plate.material.density_kg_m3 = 1240.0
    spec.plate.material.fatigue_endurance_mpa = None
    spec.fab.polish_strategy = "additive_mass_min"

    cand = seed_parallel_double_blade(spec)
    poly = realize_candidate(cand, spec)
    parsed = parse_topology(poly, spec)
    graph = bcm_graph_from_parsed(parsed, spec)

    report = polish_graph_widths(
        graph,
        spec,
        max_iterations=120,
        compliance_softening_allowance=0.5,
    )
    # No fatigue floor → standard min_web_thickness floor applies.
    assert min(report.optimized_widths_mm) >= spec.fab.min_web_thickness - 1e-3


def test_polish_skipped_without_material_density(toy_spec, toy_candidate):
    from flexure_designer.polish_manufacturing import polish_for_manufacturing

    spec = toy_spec.model_copy(deep=True)
    spec.fab.polish_strategy = "additive_mass_min"
    # density_kg_m3 default is 1000 in pydantic model, so explicitly mark
    # missing by setting to None on a dynamic attribute.
    spec.plate.material.density_kg_m3 = None  # type: ignore[assignment]

    report = polish_for_manufacturing(toy_candidate, spec)

    assert report.skipped
    assert "density" in (report.reason or "").lower()
