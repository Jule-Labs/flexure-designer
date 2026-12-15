# tests/flexure_designer_next/test_metrics.py
import numpy as np
import pytest

from flexure_designer_next.fem import (
    assemble_global_stiffness,
    solve_multi_rhs,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.metrics import (
    compute_metrics,
    grayness,
    max_element_von_mises,
)
from flexure_designer_next.problem import (
    Material2D,
    Port,
    PrecisionStageProblem,
    Region,
)


def _al_material() -> Material2D:
    return Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)


def test_grayness_binary_fields_are_zero():
    rho_solid = np.ones((5, 5))
    rho_void = np.zeros((5, 5))
    assert grayness(rho_solid) < 1e-12
    assert grayness(rho_void) < 1e-12


def test_grayness_uniform_half_is_one():
    rho = np.full((5, 5), 0.5)
    assert abs(grayness(rho) - 1.0) < 1e-12


def test_max_element_von_mises_zero_for_zero_displacement():
    grid = Grid2D(4.0, 4.0, 1.0)
    rho = np.ones((grid.nely, grid.nelx))
    u = np.zeros(grid.n_dofs)
    assert max_element_von_mises(rho, u, grid, _al_material()) < 1e-9


def test_compute_metrics_returns_expected_keys():
    grid = Grid2D(20.0, 4.0, 0.5)
    rho = np.ones((grid.nely, grid.nelx))
    mat = _al_material()
    K = assemble_global_stiffness(
        grid, rho, mat.youngs_modulus_mpa, mat.poissons_ratio, 5.0
    )
    fixed_dofs = []
    for j in range(grid.nely + 1):
        n = grid.node_index(0, j)
        fixed_dofs.extend([2 * n, 2 * n + 1])
    f = np.zeros(grid.n_dofs)
    tip_nodes = [grid.node_index(grid.nelx, j) for j in range(grid.nely + 1)]
    per = -1.0 / len(tip_nodes)
    for n in tip_nodes:
        f[2 * n + 1] = per
    u = solve_multi_rhs(K, f, fixed_dofs)

    problem = PrecisionStageProblem(
        domain_width_mm=20.0,
        domain_height_mm=4.0,
        plate_thickness_mm=5.0,
        material=mat,
        fixed_solid_regions=(Region(0.0, 0.0, 0.0, 4.0),),
        fixed_void_regions=(),
        input_port=Port(name="in", region=Region(20.0, 0.0, 20.0, 4.0), dof="y"),
        output_port=Port(name="out", region=Region(20.0, 0.0, 20.0, 4.0), dof="y"),
        target_stroke_mm=0.05,
        max_input_force_n=1.0,
    )
    m = compute_metrics(rho, u, problem, grid)
    expected_keys = {
        "intended_stroke_mm",
        "cross_coupling_ratio",
        "stress_pnorm_mpa",
        "max_stress_mpa",
        "volume_fraction",
        "grayness",
    }
    assert set(m.keys()) == expected_keys
    assert m["volume_fraction"] == 1.0
    assert m["grayness"] < 1e-12
    # cantilever tip uy is negative: stroke is negative (we report signed)
    assert m["intended_stroke_mm"] < 0
    assert m["max_stress_mpa"] > 0
    assert m["stress_pnorm_mpa"] > 0
