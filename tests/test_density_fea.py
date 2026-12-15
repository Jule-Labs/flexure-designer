import numpy as np
import pytest
import scipy.sparse as sp
from flexure_designer.density_fea import (
    quad4_element_K,
    simp_E,
    assemble_K,
    dof_map,
    _node_dofs,
    solve_static,
    compliance_and_sensitivity,
    mutual_strain_energy_and_sensitivity,
    stress_field,
    p_norm_stress,
)
from flexure_designer.density_grid import GridSpec


def test_quad4_K_shape_and_symmetry():
    K = quad4_element_K(E=1.0, nu=0.3, cell_size=1.0, thickness=1.0)
    assert K.shape == (8, 8)
    assert np.allclose(K, K.T)


def test_simp_penalization():
    assert simp_E(rho=1.0, E_0=210e9, E_min=1e6, p=3) == pytest.approx(210e9)
    assert simp_E(rho=0.0, E_0=210e9, E_min=1e6, p=3) == pytest.approx(1e6)
    half = simp_E(rho=0.5, E_0=210e9, E_min=1e6, p=3)
    assert half == pytest.approx(1e6 + (210e9 - 1e6) * 0.125)


def test_assemble_K_2x2_grid():
    grid = GridSpec(x_min=0, x_max=2, y_min=0, y_max=2, cell_size=1.0)
    rho = np.ones((grid.ny, grid.nx))
    K = assemble_K(rho, grid, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0)
    # 3x3 nodes -> 18 DOF
    assert K.shape == (18, 18)
    assert sp.isspmatrix_csr(K) or sp.isspmatrix_csc(K)
    # Symmetric
    diff = (K - K.T)
    assert abs(diff).max() < 1e-12


def test_uniaxial_tension():
    """Pull a 4x1 unit-density block at x=4 with anchor at x=0; check sigma=F/A."""
    grid = GridSpec(x_min=0, x_max=4, y_min=0, y_max=1, cell_size=1.0)
    rho = np.ones((grid.ny, grid.nx))
    n_nodes_x, n_nodes_y = dof_map(grid)
    # Fix all DOFs on left edge (x=0): nodes (0, j) for j in 0..ny
    fixed_dofs = []
    for j in range(n_nodes_y):
        u, v = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.extend([u, v])
    # Apply F=1 N at right edge x=4 in +x, distributed across nodes
    f = np.zeros(2 * n_nodes_x * n_nodes_y)
    F_total = 1.0
    right_nodes = [(n_nodes_x - 1, j) for j in range(n_nodes_y)]
    for ni, nj in right_nodes:
        u, _ = _node_dofs(ni, nj, n_nodes_x)
        f[u] = F_total / len(right_nodes)
    u, K = solve_static(rho, grid, fixed_dofs, f, E_0=210e9, E_min=1.0, nu=0.3)
    # Tip displacement ~ F * L / (E * A) = 1 * 4 / (210e9 * 1) ~ 1.9e-11
    tip_node = n_nodes_x - 1
    u_tip, _ = _node_dofs(tip_node, n_nodes_y // 2, n_nodes_x)
    assert u[u_tip] == pytest.approx(1.0 * 4.0 / 210e9, rel=0.05)


def test_sensitivity_matches_finite_difference():
    grid = GridSpec(x_min=0, x_max=4, y_min=0, y_max=2, cell_size=1.0)
    rho = np.full((grid.ny, grid.nx), 0.5)
    n_nodes_x, _ = dof_map(grid)
    fixed_dofs = []
    for j in range(grid.ny + 1):
        u, v = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.extend([u, v])
    f = np.zeros(2 * (grid.nx + 1) * (grid.ny + 1))
    u_dof, _ = _node_dofs(grid.nx, grid.ny // 2, n_nodes_x)
    f[u_dof] = 1.0

    c0, dc_drho = compliance_and_sensitivity(
        rho, grid, fixed_dofs, f, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0
    )
    eps = 1e-4
    for ej, ei in [(0, 0), (1, 2), (1, 3)]:
        rho_p = rho.copy()
        rho_p[ej, ei] += eps
        c_p, _ = compliance_and_sensitivity(rho_p, grid, fixed_dofs, f, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0)
        rho_m = rho.copy()
        rho_m[ej, ei] -= eps
        c_m, _ = compliance_and_sensitivity(rho_m, grid, fixed_dofs, f, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0)
        fd = (c_p - c_m) / (2 * eps)
        assert dc_drho[ej, ei] == pytest.approx(fd, rel=1e-3, abs=1e-9)


def _uniaxial_tension_setup():
    """Reusable 4x1 unit-density block fixture, same as test_uniaxial_tension."""
    grid = GridSpec(x_min=0, x_max=4, y_min=0, y_max=1, cell_size=1.0)
    rho = np.ones((grid.ny, grid.nx))
    n_nodes_x, n_nodes_y = dof_map(grid)
    fixed_dofs: list[int] = []
    for j in range(n_nodes_y):
        u_dof, v_dof = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.extend([u_dof, v_dof])
    f = np.zeros(2 * n_nodes_x * n_nodes_y)
    F_total = 1.0
    right_nodes = [(n_nodes_x - 1, j) for j in range(n_nodes_y)]
    for ni, nj in right_nodes:
        u_dof, _ = _node_dofs(ni, nj, n_nodes_x)
        f[u_dof] = F_total / len(right_nodes)
    return grid, rho, fixed_dofs, f


def test_stress_field_uniaxial_tension():
    """4x1 unit-density block with F=1 in +x at right edge, fixed left edge.
    Cross-sectional area A = h_y * thickness = 1, so the analytical stress is
    sigma_x = F/A = 1, sigma_y ≈ 0, tau ≈ 0, von Mises ≈ 1 in interior cells.
    Boundary cells (column 0 next to clamp; column nx-1 at load) deviate
    moderately due to boundary effects. Tolerance 10% in interior cells."""
    grid, rho, fixed_dofs, f = _uniaxial_tension_setup()
    u, _ = solve_static(rho, grid, fixed_dofs, f, E_0=1.0, E_min=1e-9, nu=0.3)
    sigma = stress_field(rho, u, grid, E_0=1.0, E_min=1e-9, nu=0.3)
    assert sigma.shape == (grid.ny, grid.nx)
    assert np.all(np.isfinite(sigma))
    # Interior cells (away from x=0 clamp and x=L load): take the middle two.
    interior = sigma[:, 1:3]
    assert np.allclose(interior, 1.0, rtol=0.10), (
        f"interior von Mises stress should be ~F/A=1 (10% tol), got {interior}"
    )


def test_p_norm_stress_uniaxial_tension():
    """Same uniaxial setup; the analytical max von Mises stress is ~1.
    p_norm=8 over a 4-cell domain should approximate this within 20%."""
    grid, rho, fixed_dofs, f = _uniaxial_tension_setup()
    u, _ = solve_static(rho, grid, fixed_dofs, f, E_0=1.0, E_min=1e-9, nu=0.3)
    pn = p_norm_stress(
        rho, u, grid, E_0=1.0, E_min=1e-9, nu=0.3, p_simp=3.0, p_norm=8.0,
    )
    assert np.isfinite(pn)
    assert pn > 0.0
    # p-norm aggregates 4 cells each with sigma~1, so (4*1^8)^(1/8) ≈ 1.19.
    # Max should be ~1; tolerance 20% accommodates boundary effects.
    assert 0.8 < pn < 1.5, f"p_norm stress out of expected range: {pn}"


def test_mse_sensitivity_matches_finite_difference_with_output_spring():
    """FD-validate that sensitivity remains correct when output_spring_k is
    nonzero. The spring is part of the system but has no rho-derivative, so
    the local-element formula should still match FD."""
    grid = GridSpec(x_min=0, x_max=4, y_min=0, y_max=2, cell_size=1.0)
    rho = np.full((grid.ny, grid.nx), 0.5)
    n_nodes_x, n_nodes_y = dof_map(grid)
    fixed_dofs = []
    for j in range(n_nodes_y):
        u, _ = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.append(u)
    u00, v00 = _node_dofs(0, 0, n_nodes_x)
    if v00 not in fixed_dofs:
        fixed_dofs.append(v00)

    n_dof = 2 * n_nodes_x * n_nodes_y
    f_in = np.zeros(n_dof)
    f_d = np.zeros(n_dof)
    u_in_dof, _ = _node_dofs(grid.nx, grid.ny // 2, n_nodes_x)
    f_in[u_in_dof] = 1.0
    f_d[u_in_dof] = -1.0

    k_out = 0.05
    mse, dmse = mutual_strain_energy_and_sensitivity(
        rho, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        output_spring_k=k_out,
    )
    eps = 1e-4
    for ej, ei in [(0, 0), (0, 2), (1, 3)]:
        rho_p = rho.copy(); rho_p[ej, ei] += eps
        mse_p, _ = mutual_strain_energy_and_sensitivity(
            rho_p, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
            output_spring_k=k_out,
        )
        rho_m = rho.copy(); rho_m[ej, ei] -= eps
        mse_m, _ = mutual_strain_energy_and_sensitivity(
            rho_m, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
            output_spring_k=k_out,
        )
        fd = (mse_p - mse_m) / (2 * eps)
        assert dmse[ej, ei] == pytest.approx(fd, rel=1e-3, abs=1e-9), \
            f"cell ({ej},{ei}): analytic {dmse[ej,ei]:.6g} vs FD {fd:.6g}"


def test_mse_sensitivity_matches_finite_difference():
    """MSE objective with two load cases on a 4x2 grid; FD-check sensitivity at three cells."""
    grid = GridSpec(x_min=0, x_max=4, y_min=0, y_max=2, cell_size=1.0)
    rho = np.full((grid.ny, grid.nx), 0.5)
    n_nodes_x, n_nodes_y = dof_map(grid)
    # Fix left edge x=0 in u_x and a single bottom-left node fully (prevent rigid body)
    fixed_dofs = []
    for j in range(n_nodes_y):
        u, _ = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.append(u)  # only u_x; allow vertical motion
    # Pin one corner fully to remove remaining rigid-body modes
    u00, v00 = _node_dofs(0, 0, n_nodes_x)
    if v00 not in fixed_dofs:
        fixed_dofs.append(v00)

    n_dof = 2 * n_nodes_x * n_nodes_y
    f_in = np.zeros(n_dof)
    f_d = np.zeros(n_dof)
    # input: push right at right-middle
    u_in_dof, _ = _node_dofs(grid.nx, grid.ny // 2, n_nodes_x)
    f_in[u_in_dof] = 1.0
    # dummy: output direction at right-edge, OPPOSITE of input (force inverter)
    f_d[u_in_dof] = -1.0

    mse, dmse = mutual_strain_energy_and_sensitivity(
        rho, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
    )
    eps = 1e-4
    for ej, ei in [(0, 0), (0, 2), (1, 3)]:
        rho_p = rho.copy()
        rho_p[ej, ei] += eps
        mse_p, _ = mutual_strain_energy_and_sensitivity(
            rho_p, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        )
        rho_m = rho.copy()
        rho_m[ej, ei] -= eps
        mse_m, _ = mutual_strain_energy_and_sensitivity(
            rho_m, grid, fixed_dofs, f_in, f_d, E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        )
        fd = (mse_p - mse_m) / (2 * eps)
        assert dmse[ej, ei] == pytest.approx(fd, rel=1e-3, abs=1e-9), \
            f"cell ({ej},{ei}): analytic {dmse[ej,ei]:.6g} vs FD {fd:.6g}"
