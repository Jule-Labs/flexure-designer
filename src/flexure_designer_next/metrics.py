# src/flexure_designer_next/metrics.py
"""Observable metrics for run records.

`compute_metrics` aggregates everything we want recorded per OC iteration,
regardless of what's being optimized. Keeps run records self-describing.
"""
from __future__ import annotations

import numpy as np

from flexure_designer_next.constraints import (
    cross_coupling_ratio,
    stress_pnorm,
    volume_fraction,
)
from flexure_designer_next.fem import element_b_matrix
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import (
    Material2D,
    PrecisionStageProblem,
    Port,
)


def grayness(density: np.ndarray) -> float:
    """4 * mean(ρ * (1 - ρ)). 0 for binary fields, 1 for uniform 0.5."""
    return float(4.0 * np.mean(density * (1.0 - density)))


def max_element_von_mises(
    density: np.ndarray,
    u: np.ndarray,
    grid: Grid2D,
    material: Material2D,
) -> float:
    """Max element-center von Mises stress in MPa, no relaxation, masking
    very-low-density elements (rho < 0.1) to avoid spurious peaks."""
    E = material.youngs_modulus_mpa
    nu = material.poissons_ratio
    D = (E / (1.0 - nu * nu)) * np.array(
        [
            [1.0, nu, 0.0],
            [nu, 1.0, 0.0],
            [0.0, 0.0, (1.0 - nu) / 2.0],
        ]
    )
    B = element_b_matrix(grid.cell_size_mm)
    max_vm = 0.0
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            if density[ej, ei] < 0.1:
                continue
            dofs = grid.element_dofs(ei, ej)
            ue = u[list(dofs)]
            sigma = D @ B @ ue
            vm = np.sqrt(
                sigma[0] ** 2
                - sigma[0] * sigma[1]
                + sigma[1] ** 2
                + 3.0 * sigma[2] ** 2
            )
            if vm > max_vm:
                max_vm = vm
    return float(max_vm)


def _port_signed_displacement(u: np.ndarray, port: Port, grid: Grid2D) -> float:
    nmask = grid.region_to_node_mask(port.region)
    node_indices = np.where(nmask.ravel(order="C"))[0]
    off = 0 if port.dof == "x" else 1
    return float(np.mean(u[2 * node_indices + off]))


def compute_metrics(
    density: np.ndarray,
    u: np.ndarray,
    problem: PrecisionStageProblem,
    grid: Grid2D,
) -> dict[str, float]:
    """All observable metrics for a single (rho, u) state."""
    return {
        "intended_stroke_mm": _port_signed_displacement(u, problem.output_port, grid),
        "cross_coupling_ratio": cross_coupling_ratio(u, problem.output_port, grid),
        "stress_pnorm_mpa": stress_pnorm(density, u, grid, problem.material),
        "max_stress_mpa": max_element_von_mises(density, u, grid, problem.material),
        "volume_fraction": volume_fraction(density),
        "grayness": grayness(density),
    }
