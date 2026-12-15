# tests/flexure_designer_next/test_constraints.py
import numpy as np
import pytest

from flexure_designer_next.constraints import (
    cross_coupling_ratio,
    stress_pnorm,
    volume_fraction,
)
from flexure_designer_next.fem import (
    assemble_global_stiffness,
    solve_multi_rhs,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import Material2D, Port, Region


def _al_material() -> Material2D:
    return Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)


def test_cross_coupling_ratio_zero_when_orthogonal_zero():
    grid = Grid2D(4.0, 4.0, 1.0)
    n_dofs = grid.n_dofs
    u = np.zeros(n_dofs)
    # Set all uy at top row to 1, ux to 0
    for i in range(grid.nelx + 1):
        n = grid.node_index(i, grid.nely)
        u[2 * n + 1] = 1.0  # uy = 1
        # ux stays 0
    port = Port(name="out", region=Region(0.0, 4.0, 4.0, 4.0), dof="y")
    ratio = cross_coupling_ratio(u, port, grid)
    assert ratio == 0.0


def test_cross_coupling_ratio_known_value():
    grid = Grid2D(4.0, 4.0, 1.0)
    u = np.zeros(grid.n_dofs)
    for i in range(grid.nelx + 1):
        n = grid.node_index(i, grid.nely)
        u[2 * n] = 0.05      # ux = 0.05 (orthogonal)
        u[2 * n + 1] = 1.0   # uy = 1.0 (intended)
    port = Port(name="out", region=Region(0.0, 4.0, 4.0, 4.0), dof="y")
    ratio = cross_coupling_ratio(u, port, grid)
    assert abs(ratio - 0.05) < 1e-9


def test_volume_fraction_matches_mean():
    rho = np.array([[0.0, 1.0], [0.5, 0.5]])
    assert volume_fraction(rho) == 0.5


def test_stress_pnorm_zero_for_zero_displacement():
    grid = Grid2D(8.0, 8.0, 1.0)
    rho = np.ones((grid.nely, grid.nelx))
    u = np.zeros(grid.n_dofs)
    pnorm = stress_pnorm(rho, u, grid, _al_material(), p=8.0)
    assert pnorm < 1e-9


def test_stress_pnorm_increases_with_load():
    """Cantilever: higher tip load → higher p-norm stress."""
    grid = Grid2D(domain_width_mm=20.0, domain_height_mm=4.0, cell_size_mm=0.5)
    rho = np.ones((grid.nely, grid.nelx))
    mat = _al_material()
    K = assemble_global_stiffness(grid, rho, mat.youngs_modulus_mpa, mat.poissons_ratio, 5.0)

    fixed_dofs = []
    for j in range(grid.nely + 1):
        n = grid.node_index(0, j)
        fixed_dofs.extend([2 * n, 2 * n + 1])

    def solve_for_force(F_total: float) -> float:
        f = np.zeros(grid.n_dofs)
        tip_nodes = [grid.node_index(grid.nelx, j) for j in range(grid.nely + 1)]
        per = -F_total / len(tip_nodes)
        for n in tip_nodes:
            f[2 * n + 1] = per
        u = solve_multi_rhs(K, f, fixed_dofs)
        return stress_pnorm(rho, u, grid, mat, p=8.0)

    s_low = solve_for_force(1.0)
    s_high = solve_for_force(10.0)
    # Linear FEA: stress scales with load. p-norm scales linearly too.
    assert s_high > s_low
    assert abs(s_high / s_low - 10.0) < 0.05  # within 5%


def test_stress_pnorm_relaxes_low_density():
    """Same displacement field at low density gives lower p-norm."""
    grid = Grid2D(4.0, 4.0, 1.0)
    u = np.zeros(grid.n_dofs)
    # Apply a uniform x-stretch displacement: u_x = 0.001 * x
    for j in range(grid.nely + 1):
        for i in range(grid.nelx + 1):
            n = grid.node_index(i, j)
            u[2 * n] = 0.001 * (i * grid.cell_size_mm)
            # uy = 0
    rho_full = np.ones((grid.nely, grid.nelx))
    rho_half = np.full((grid.nely, grid.nelx), 0.5)
    s_full = stress_pnorm(rho_full, u, grid, _al_material(), p=8.0, q=0.5)
    s_half = stress_pnorm(rho_half, u, grid, _al_material(), p=8.0, q=0.5)
    # rho^0.5 relaxation: 0.5^0.5 ≈ 0.707
    expected_ratio = 0.5 ** 0.5
    assert abs(s_half / s_full - expected_ratio) < 0.01
