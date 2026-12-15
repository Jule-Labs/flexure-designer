# src/flexure_designer_next/constraints.py
"""Constraint and metric primitives.

`cross_coupling_ratio`: orthogonal-to-intended port displacement ratio.
`stress_pnorm`: relaxed p-norm aggregation of element von Mises stress.
`volume_fraction`: mean of density field.

All functions are pure — no caching or shared state. They're called both
from objectives (with sensitivities, Day 3) and from `metrics.py` (for
recording).
"""
from __future__ import annotations

import numpy as np

from flexure_designer_next.fem import element_b_matrix
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import Material2D, Port


def cross_coupling_ratio(u: np.ndarray, port: Port, grid: Grid2D) -> float:
    """Ratio of mean orthogonal-DOF displacement to mean intended-DOF
    displacement at port nodes.
    """
    nmask = grid.region_to_node_mask(port.region)
    node_indices = np.where(nmask.ravel(order="C"))[0]
    if node_indices.size == 0:
        raise ValueError(f"port region {port.region} contains no nodes on grid")
    intended_off = 0 if port.dof == "x" else 1
    orthog_off = 1 - intended_off
    intended = float(np.mean(u[2 * node_indices + intended_off]))
    orthog = float(np.mean(u[2 * node_indices + orthog_off]))
    return abs(orthog) / max(abs(intended), 1e-12)


def volume_fraction(density: np.ndarray) -> float:
    return float(density.mean())


def stress_pnorm(
    density: np.ndarray,
    u: np.ndarray,
    grid: Grid2D,
    material: Material2D,
    *,
    p: float = 8.0,
    q: float = 0.5,
) -> float:
    """Relaxed p-norm of element-center von Mises stress.

    Per element: σ = D B u_e (plane stress, evaluated at element center).
    Relaxed: σ_relaxed_e = ρ_e^q * |σ_e|_vm. Aggregated: (Σ σ_relaxed^p)^(1/p).
    """
    if density.shape != (grid.nely, grid.nelx):
        raise ValueError(
            f"density shape {density.shape} != ({grid.nely}, {grid.nelx})"
        )
    E = material.youngs_modulus_mpa
    nu = material.poissons_ratio
    D = (E / (1.0 - nu * nu)) * np.array(
        [
            [1.0, nu, 0.0],
            [nu, 1.0, 0.0],
            [0.0, 0.0, (1.0 - nu) / 2.0],
        ]
    )
    B = element_b_matrix(grid.cell_size_mm)  # element-center, shape (3, 8)
    relaxed_p = 0.0
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            dofs = grid.element_dofs(ei, ej)
            ue = u[list(dofs)]
            sigma = D @ B @ ue  # (sigma_xx, sigma_yy, sigma_xy)
            vm = np.sqrt(
                sigma[0] ** 2
                - sigma[0] * sigma[1]
                + sigma[1] ** 2
                + 3.0 * sigma[2] ** 2
            )
            relaxed = (density[ej, ei] ** q) * vm
            relaxed_p += relaxed ** p
    return float(np.power(relaxed_p, 1.0 / p))
