"""Tests for the PRB-3R kinetostatic solver (v1.3) and multi-body solver (v1.4).

Tests:
  1. test_prb3r_undeflected_state  — energy=0, tip at (length0, 0) when thetas=0
  2. test_prb3r_fixed_guided_compliance — vs analytical L³/(12EI) within 10%
  3. test_prb3r_vs_fea              — vs FEA single-blade compliance within 15%
  4. test_kinetostatic_parallel_blade_matches_single_beam — multi-body solver on
     parallel-blade graph vs prbm_fixed_guided_compliance/2 within 15%
"""

import math
import numpy as np
import pytest

from flexure_designer.prbm import (
    PrbModel, PrbBeamState, prbm_fixed_guided_compliance,
    solve_mechanism_prbm, KinetostaticResult,
)


# ---------------------------------------------------------------------------
# Step 1.1 — data structure tests
# ---------------------------------------------------------------------------

def test_prb3r_undeflected_state():
    """Energy=0 and tip=(length0, 0) for undeflected PRB-3R state."""
    model = PrbModel.prb_3r()
    length0 = 60.0
    EI = 2000.0 * (5.0 * 1.0**3 / 12.0)  # PETG, t=5mm, w=1mm

    beam = PrbBeamState(
        thetas=np.zeros(len(model.segments)),
        lengths=model.segments[:, 0] * length0,
        theta0=0.0,
        length0=length0,
        EI=EI,
        model=model,
    )

    # Spring energy should be zero (no deformation)
    energy = beam.spring_energy()
    assert energy == pytest.approx(0.0, abs=1e-12), (
        f"Expected spring_energy=0 for undeflected state, got {energy}"
    )

    # Tip should be along +x since all segment angles are 0
    # The actual x-distance = sum(gamma_i) * length0 (segment fractions sum to 1.01 for PRB-3R)
    x_tip, y_tip = beam.tip_position()
    expected_x = float(np.sum(model.segments[:, 0])) * length0
    assert x_tip == pytest.approx(expected_x, rel=1e-10), (
        f"Expected tip x={expected_x}, got {x_tip}"
    )
    assert y_tip == pytest.approx(0.0, abs=1e-12), (
        f"Expected tip y=0, got {y_tip}"
    )

    # PRB-3R segment length fractions from the paper: 0.11+0.40+0.35+0.15 = 1.01
    # (Sum slightly > 1 is intentional from the published coefficients)
    seg_frac_sum = float(np.sum(model.segments[:, 0]))
    assert seg_frac_sum == pytest.approx(1.01, rel=1e-10)

    # Check PRB-3R has 4 segments
    assert len(model.segments) == 4


# ---------------------------------------------------------------------------
# Step 1.2 — compliance vs analytical
# ---------------------------------------------------------------------------

def test_prb3r_fixed_guided_compliance():
    """PRB-3R compliance on fixed-guided beam must match analytical C = L³/(12EI)
    within 10% for the same geometry used in the FEA keystone test.
    Blade: L=60mm, w=1mm, thickness=5mm, E=2000MPa (PETG).
    """
    L = 60.0       # mm
    w = 1.0        # in-plane width (mm)
    t = 5.0        # out-of-plane thickness (mm)
    E_mpa = 2000.0  # PETG, MPa
    I = t * w**3 / 12.0        # mm^4
    EI = E_mpa * I             # N·mm²

    C_analytical = L**3 / (12.0 * EI)  # mm/N (fixed-guided)

    # x-direction load
    C_prbm = prbm_fixed_guided_compliance(
        length_mm=L,
        EI_n_mm2=EI,
        load_direction=(1.0, 0.0),
        load_n=1.0,
    )

    print(f"\nPRB-3R vs analytical:")
    print(f"  C_prbm     = {C_prbm:.6e} mm/N")
    print(f"  C_analytic = {C_analytical:.6e} mm/N")
    error = abs(C_prbm - C_analytical) / C_analytical
    print(f"  rel error  = {error:.2%}")

    assert C_prbm > 0.0, f"Compliance must be positive, got {C_prbm}"
    assert error < 0.10, f"PRB-3R error {error:.1%} exceeds 10% tolerance"


# ---------------------------------------------------------------------------
# Step 1.3 — keystone: PRBM vs FEA
# ---------------------------------------------------------------------------

def test_prb3r_vs_fea():
    """PRBM and FEA must agree on a single fixed-guided blade."""
    L = 60.0
    w = 1.0
    t_thickness = 5.0
    E_mpa = 2000.0
    nu = 0.41

    # PRBM compliance
    I = t_thickness * w**3 / 12.0
    EI = E_mpa * I
    C_prbm = prbm_fixed_guided_compliance(
        length_mm=L, EI_n_mm2=EI,
        load_direction=(1.0, 0.0), load_n=1.0,
    )

    # FEA: build the parallel-double-blade geometry, but with a HUGE blade_spacing
    # so we're effectively measuring a single blade. The two blades together would
    # halve the compliance (parallel = stiffer), so we expect:
    #   C_fea_single_blade ≈ C_prbm
    # For two parallel blades: C_fea_pair = C_prbm / 2

    from flexure_designer.analysis import (
        parallel_double_blade_polygon,
        solve_plane_stress_compliance,
        PlaneStressMaterial,
    )
    polygon = parallel_double_blade_polygon(
        L=L, w=w, blade_spacing=30.0,
        anchor_height=8.0, platform_height=8.0,
    )
    mat = PlaneStressMaterial(
        young_modulus_gpa=E_mpa / 1000,
        poisson_ratio=nu,
        thickness=t_thickness,
    )
    C_fea_pair = solve_plane_stress_compliance(
        polygon=polygon, material=mat,
        anchor_y_max=8.0, load_y_min=L + 8.0,
        load_direction=(1.0, 0.0), load_total_n=1.0,
        target_mesh_size=0.3,  # ~3 elements across 1mm blade width; gives ~9% FEA error
    )
    # C_fea_pair is for TWO parallel blades; equivalent single blade is 2x that.
    C_fea_single = 2.0 * C_fea_pair

    print(f"\nPRB-3R vs FEA (single blade):")
    print(f"  C_prbm       = {C_prbm:.6e} mm/N")
    print(f"  C_fea_pair   = {C_fea_pair:.6e} mm/N")
    print(f"  C_fea_single = {C_fea_single:.6e} mm/N")
    rel_err = abs(C_prbm - C_fea_single) / C_fea_single
    print(f"  rel error    = {rel_err:.2%}")

    assert rel_err < 0.15, (
        f"PRBM ({C_prbm:.3e}) vs FEA-single ({C_fea_single:.3e}) "
        f"differs by {rel_err:.1%} (> 15%)"
    )


# ---------------------------------------------------------------------------
# Step 2.2 — multi-body kinetostatic solver (v1.4)
# ---------------------------------------------------------------------------

def test_kinetostatic_parallel_blade_matches_single_beam():
    """Multi-body kinetostatic solver on a parallel-blade MechanismGraph must
    return intended compliance within 15% of prbm_fixed_guided_compliance(L, EI) / 2.

    Two fixed-guided beams in parallel → half the compliance of one beam.
    """
    from flexure_designer.analysis import parallel_double_blade_polygon
    from flexure_designer.topology import parse_topology
    from flexure_designer.spec import load_spec

    L = 60.0
    w = 1.0
    t = 5.0
    E_mpa = 2000.0
    I = t * w**3 / 12.0
    EI = E_mpa * I

    # Reference: single-beam PRBM compliance / 2
    C_single = prbm_fixed_guided_compliance(L, EI, (1.0, 0.0), 1.0)
    C_reference = C_single / 2.0

    # Build the parallel-blade geometry
    poly = parallel_double_blade_polygon(
        L=L, w=w, blade_spacing=30.0,
        anchor_height=8.0, platform_height=8.0,
    )

    # Use toy-flexure spec (PETG, E=2GPa, t=5mm)
    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    graph = parse_topology(poly, spec)

    assert len(graph.bodies) == 2, f"Expected 2 bodies, got {len(graph.bodies)}"
    assert len(graph.necks) == 2, f"Expected 2 necks, got {len(graph.necks)}"

    result = solve_mechanism_prbm(graph, spec, load_n=1.0)

    print(f"\nKinetostatic solver vs single-beam PRBM / 2:")
    print(f"  C_reference  = {C_reference:.6e} mm/N  (single-beam / 2)")
    print(f"  C_kinetostatic = {result.intended_compliance:.6e} mm/N")
    print(f"  converged = {result.converged}")

    rel_err = abs(result.intended_compliance - C_reference) / C_reference
    print(f"  rel error = {rel_err:.2%}")

    assert result.converged, "Kinetostatic solver did not converge"
    assert result.intended_compliance > 0.0, (
        f"Compliance must be positive, got {result.intended_compliance}"
    )
    assert rel_err < 0.15, (
        f"Kinetostatic compliance ({result.intended_compliance:.3e}) vs "
        f"reference ({C_reference:.3e}) differs by {rel_err:.1%} (> 15%)"
    )
