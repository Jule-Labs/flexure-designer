"""Q4 plane-stress FEA kernel.

Conventions: mm, N, MPa. SIMP modulation `E_eff(rho) = E_min + rho^p * (E - E_min)`.
2x2 Gauss quadrature on the bilinear quadrilateral. Sparse COO assembly.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from flexure_designer_next.grid import Grid2D


_GAUSS_POINTS = np.array([-1, 1]) / np.sqrt(3.0)
_GAUSS_WEIGHTS = np.array([1.0, 1.0])


def _shape_function_derivatives(xi: float, eta: float) -> np.ndarray:
    """Derivatives of bilinear Q4 shape functions w.r.t. (xi, eta).

    Returns 2x4 matrix: rows = (d/dxi, d/deta), cols = (N0, N1, N2, N3).
    Node order: 0=(-1,-1), 1=(+1,-1), 2=(+1,+1), 3=(-1,+1).
    """
    return np.array(
        [
            [-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)],
            [-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)],
        ]
    ) / 4.0


def element_b_matrix(side_mm: float, xi: float = 0.0, eta: float = 0.0) -> np.ndarray:
    """Q4 strain-displacement matrix at natural-coord (xi, eta).

    Default (xi=0, eta=0) is the element center. Returns a 3×8 matrix mapping
    nodal DOFs [ux0, uy0, ux1, uy1, ux2, uy2, ux3, uy3] to engineering strain
    [eps_xx, eps_yy, gamma_xy].
    """
    half = side_mm / 2.0
    dN_dxi = _shape_function_derivatives(xi, eta)
    dN_dxy = dN_dxi / half
    B = np.zeros((3, 8))
    for a in range(4):
        B[0, 2 * a] = dN_dxy[0, a]
        B[1, 2 * a + 1] = dN_dxy[1, a]
        B[2, 2 * a] = dN_dxy[1, a]
        B[2, 2 * a + 1] = dN_dxy[0, a]
    return B


def element_stiffness_q4(
    side_mm: float, youngs_mpa: float, nu: float, thickness_mm: float
) -> np.ndarray:
    E = youngs_mpa
    D = (E / (1.0 - nu * nu)) * np.array(
        [
            [1.0, nu, 0.0],
            [nu, 1.0, 0.0],
            [0.0, 0.0, (1.0 - nu) / 2.0],
        ]
    )
    Ke = np.zeros((8, 8))
    half = side_mm / 2.0
    detJ = half * half
    for xi, w_xi in zip(_GAUSS_POINTS, _GAUSS_WEIGHTS):
        for eta, w_eta in zip(_GAUSS_POINTS, _GAUSS_WEIGHTS):
            B = element_b_matrix(side_mm, xi, eta)
            Ke += w_xi * w_eta * detJ * thickness_mm * B.T @ D @ B
    return Ke


def assemble_global_stiffness(
    grid: Grid2D,
    density: np.ndarray,
    youngs_mpa: float,
    nu: float,
    thickness_mm: float,
    *,
    simp_penalty: float = 3.0,
    e_min_ratio: float = 1e-9,
) -> sp.csc_matrix:
    """Assemble K = sum_e (E_min + rho_e^p * (E - E_min)) * Ke_unit.

    `density` is shape (nely, nelx), values in [0, 1]. SIMP modulation gives
    each element an effective stiffness scale.
    """
    if density.shape != (grid.nely, grid.nelx):
        raise ValueError(
            f"density shape {density.shape} != expected ({grid.nely}, {grid.nelx})"
        )
    Ke_unit = element_stiffness_q4(grid.cell_size_mm, 1.0, nu, thickness_mm)
    e_min = e_min_ratio * youngs_mpa
    e_eff = e_min + (density ** simp_penalty) * (youngs_mpa - e_min)

    n_elem = grid.n_elements
    n_per_elem = 64  # 8x8
    rows = np.empty(n_elem * n_per_elem, dtype=np.int64)
    cols = np.empty(n_elem * n_per_elem, dtype=np.int64)
    vals = np.empty(n_elem * n_per_elem, dtype=np.float64)
    idx = 0
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            dofs = grid.element_dofs(ei, ej)
            scale = e_eff[ej, ei]
            ke_scaled = scale * Ke_unit
            for a in range(8):
                for b in range(8):
                    rows[idx] = dofs[a]
                    cols[idx] = dofs[b]
                    vals[idx] = ke_scaled[a, b]
                    idx += 1
    K = sp.coo_matrix((vals, (rows, cols)), shape=(grid.n_dofs, grid.n_dofs)).tocsc()
    return K


def apply_dirichlet(K: sp.csc_matrix, fixed_dofs: Sequence[int]) -> sp.csc_matrix:
    """Zero rows/cols of fixed DOFs and put 1 on the diagonal.

    Returns a new sparse matrix; does not mutate K.
    """
    fixed = np.asarray(sorted(set(fixed_dofs)), dtype=np.int64)
    n = K.shape[0]
    keep = np.ones(n, dtype=bool)
    keep[fixed] = False
    K_lil = K.tolil()
    for d in fixed:
        K_lil.rows[d] = [int(d)]
        K_lil.data[d] = [1.0]
    # Zero columns by working with CSC
    K_csc = K_lil.tocsc()
    for d in fixed:
        col = K_csc.getcol(d).toarray().ravel()
        col_mask = col != 0
        for r in np.where(col_mask)[0]:
            if r != d:
                K_csc[r, d] = 0.0
    K_csc.eliminate_zeros()
    return K_csc


def solve_multi_rhs(
    K: sp.csc_matrix, rhs: np.ndarray, fixed_dofs: Sequence[int]
) -> np.ndarray:
    """Solve K u = f for one or more RHS columns. Zeroes out fixed DOFs in result.

    `rhs` shape: (n_dofs,) for single RHS, or (n_dofs, n_loads) for multi-RHS.
    Returns same shape.
    """
    K_bc = apply_dirichlet(K, fixed_dofs)
    rhs_bc = rhs.copy()
    fixed = np.asarray(sorted(set(fixed_dofs)), dtype=np.int64)
    if rhs_bc.ndim == 1:
        rhs_bc[fixed] = 0.0
    else:
        rhs_bc[fixed, :] = 0.0
    solve = spla.factorized(K_bc)
    if rhs_bc.ndim == 1:
        return solve(rhs_bc)
    out = np.empty_like(rhs_bc)
    for k in range(rhs_bc.shape[1]):
        out[:, k] = solve(rhs_bc[:, k])
    return out
