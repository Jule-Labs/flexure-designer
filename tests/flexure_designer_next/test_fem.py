import numpy as np
import pytest

from flexure_designer_next.fem import (
    element_stiffness_q4,
    assemble_global_stiffness,
    apply_dirichlet,
    solve_multi_rhs,
)
from flexure_designer_next.fem import element_b_matrix  # NEW import
from flexure_designer_next.grid import Grid2D


def test_q4_element_stiffness_is_8x8_symmetric():
    Ke = element_stiffness_q4(side_mm=1.0, youngs_mpa=68900.0, nu=0.33, thickness_mm=5.0)
    assert Ke.shape == (8, 8)
    assert np.allclose(Ke, Ke.T, atol=1e-9)


def test_q4_element_stiffness_singular_for_rigid_body_modes():
    """A free element has 3 zero eigenvalues (2 translations + 1 rotation in 2D)."""
    Ke = element_stiffness_q4(side_mm=1.0, youngs_mpa=68900.0, nu=0.33, thickness_mm=5.0)
    eigs = np.sort(np.linalg.eigvalsh(Ke))
    assert eigs[2] < 1e-3  # third smallest still ~zero
    assert eigs[3] > 1e2   # fourth jumps up


def test_q4_element_stiffness_scales_with_E_and_thickness():
    Ke1 = element_stiffness_q4(1.0, 68900.0, 0.33, 5.0)
    Ke2 = element_stiffness_q4(1.0, 137800.0, 0.33, 5.0)  # 2x E
    Ke3 = element_stiffness_q4(1.0, 68900.0, 0.33, 10.0)  # 2x thickness
    assert np.allclose(Ke2, 2 * Ke1)
    assert np.allclose(Ke3, 2 * Ke1)


def test_cantilever_tip_displacement_within_5pct_of_euler_bernoulli():
    """100mm × 5mm Al cantilever, 5mm out-of-plane thickness, 1 N tip load.

    Analytical: δ = F * L³ / (3 * E * I), I = t_oop * h³ / 12.
    Mesh: 0.5 mm cells → 200 × 10 = 2000 elements, 10 elements through thickness.
    """
    L_mm = 100.0
    h_mm = 5.0
    cell_mm = 0.5
    E_mpa = 68900.0
    nu = 0.33
    t_oop = 5.0
    F_N = 1.0

    grid = Grid2D(domain_width_mm=L_mm, domain_height_mm=h_mm, cell_size_mm=cell_mm)
    rho = np.ones((grid.nely, grid.nelx))
    K = assemble_global_stiffness(grid, rho, E_mpa, nu, t_oop)

    # Fix all DOFs at x=0 (left edge): nodes (0, j) for j in 0..nely
    fixed_dofs: list[int] = []
    for j in range(grid.nely + 1):
        n = grid.node_index(0, j)
        fixed_dofs.extend([2 * n, 2 * n + 1])

    # Apply -y force at the right edge tip nodes, distributed
    f = np.zeros(grid.n_dofs)
    tip_nodes = [grid.node_index(grid.nelx, j) for j in range(grid.nely + 1)]
    per_node = -F_N / len(tip_nodes)
    for n in tip_nodes:
        f[2 * n + 1] = per_node

    u = solve_multi_rhs(K, f, fixed_dofs)

    # Tip displacement: average uy over tip nodes
    tip_uy = np.mean([u[2 * n + 1] for n in tip_nodes])
    I_mm4 = t_oop * (h_mm ** 3) / 12.0
    analytical_mm = F_N * L_mm ** 3 / (3.0 * E_mpa * I_mm4)
    # tip_uy is negative (force is -y)
    assert tip_uy < 0
    rel_err = abs(abs(tip_uy) - analytical_mm) / analytical_mm
    assert rel_err < 0.05, f"tip_uy={tip_uy:.4g}, analytical={analytical_mm:.4g}, rel_err={rel_err:.3f}"


def test_parallel_blade_compliance_within_10pct_of_prbm():
    """Two parallel blades, fixed at bottom, rigid platform on top with x-load.

    Geometry: 2 vertical blades each 30mm long × 1mm thick, separated by 20mm,
    connected at bottom by a fixed mount and at top by a rigid platform.
    Load: 10 N in +x at platform top nodes.

    Analytical for one blade in lateral bending: k_x = 12 * E * I / L³, where
    I = thickness_oop * w_blade³ / 12. Two blades in parallel: k_total = 2 * k_x.

    cell_size_mm=0.5 gives 2 elements through the 1mm blade width, which is needed
    to avoid shear locking at the 30:1 aspect ratio. At 1mm cells the 1-element-wide
    blade shear-locks to ~28% error; at 0.5mm cells error drops to ~3.4%.
    """
    L_blade_mm = 30.0
    w_blade_mm = 1.0
    sep_mm = 20.0
    domain_w_mm = sep_mm + 2 * w_blade_mm + 2  # 24 mm
    domain_h_mm = L_blade_mm  # 30 mm
    cell_mm = 0.5
    E_mpa = 68900.0
    nu = 0.33
    t_oop = 5.0
    F_x_N = 10.0

    grid = Grid2D(domain_width_mm=domain_w_mm, domain_height_mm=domain_h_mm, cell_size_mm=cell_mm)

    # Density: solid only where the two blades are; 0 elsewhere
    # At 0.5mm cells: left blade occupies columns 2,3 (x: 1..2mm); right blade cols 44,45 (x: 22..23mm)
    rho = np.zeros((grid.nely, grid.nelx))
    rho[:, 2] = 1.0       # left blade (x: 1.0..1.5)
    rho[:, 3] = 1.0       # left blade (x: 1.5..2.0)
    rho[:, 44] = 1.0      # right blade (x: 22.0..22.5)
    rho[:, 45] = 1.0      # right blade (x: 22.5..23.0)
    rho[-1, 2:46] = 1.0   # top platform rows (2 rows = 1mm)
    rho[-2, 2:46] = 1.0
    rho[0, 2:46] = 1.0    # bottom mount rows (2 rows = 1mm)
    rho[1, 2:46] = 1.0

    K = assemble_global_stiffness(grid, rho, E_mpa, nu, t_oop)

    # Fix all DOFs along bottom row (y = 0)
    fixed_dofs: list[int] = []
    for i in range(grid.nelx + 1):
        n = grid.node_index(i, 0)
        fixed_dofs.extend([2 * n, 2 * n + 1])

    # +x force on top platform nodes (i in 2..46, j = nely)
    f = np.zeros(grid.n_dofs)
    top_platform_nodes = [grid.node_index(i, grid.nely) for i in range(2, 47)]
    per_node = F_x_N / len(top_platform_nodes)
    for n in top_platform_nodes:
        f[2 * n] = per_node

    u = solve_multi_rhs(K, f, fixed_dofs)
    platform_ux = np.mean([u[2 * n] for n in top_platform_nodes])
    k_measured = F_x_N / platform_ux

    # Analytical: two parallel blades, each k = 12 * E * I / L³
    I_blade_mm4 = t_oop * (w_blade_mm ** 3) / 12.0
    k_one = 12.0 * E_mpa * I_blade_mm4 / (L_blade_mm ** 3)
    k_analytical = 2 * k_one

    rel_err = abs(k_measured - k_analytical) / k_analytical
    assert rel_err < 0.10, (
        f"k_measured={k_measured:.4g} N/mm, analytical={k_analytical:.4g} N/mm, "
        f"rel_err={rel_err:.3f}"
    )


def test_element_b_matrix_shape_and_zero_strain_for_rigid_translation():
    B = element_b_matrix(side_mm=2.0)
    assert B.shape == (3, 8)
    # Pure x-translation: u_a = 1, v_a = 0 for all 4 nodes -> strain should be zero
    u_translate_x = np.array([1, 0, 1, 0, 1, 0, 1, 0], dtype=float)
    strain = B @ u_translate_x
    assert np.allclose(strain, 0.0, atol=1e-12)
    # Pure y-translation: same
    u_translate_y = np.array([0, 1, 0, 1, 0, 1, 0, 1], dtype=float)
    strain = B @ u_translate_y
    assert np.allclose(strain, 0.0, atol=1e-12)


def test_element_b_matrix_uniform_xx_strain_for_xx_stretch():
    """If we apply nodal displacements consistent with eps_xx = 1, eps_yy = 0,
    eps_xy = 0 (uniform x-stretch), B @ u should return (1, 0, 0)."""
    side = 2.0
    B = element_b_matrix(side_mm=side)
    # Nodes are at (-1, -1), (+1, -1), (+1, +1), (-1, +1) in physical coords (centered).
    # eps_xx = 1 means u(x, y) = x (so node 0 has u = -1, etc.). Centering: at center the
    # field is u(±1, ±1) = ±1, with eps_xx = du/dx = 1.
    u = np.array([-1, 0, +1, 0, +1, 0, -1, 0], dtype=float)  # ux, uy per node
    strain = B @ u
    assert np.allclose(strain, [1.0, 0.0, 0.0], atol=1e-12)
