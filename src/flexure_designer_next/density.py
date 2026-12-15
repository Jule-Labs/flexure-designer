# src/flexure_designer_next/density.py
"""Density-field operations for SIMP topology optimization.

Helmholtz PDE filter: solve `(I - r² ∇²) ρ̃ = ρ` with Neumann BCs.
Heaviside projection: smooth approximation to step function with β
continuation toward binary designs.
Three-field robustness: evaluate eroded / nominal / dilated variants
sharing the filtered field, taking worst-case for robust optimization.
"""
from __future__ import annotations

from typing import Iterable

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import Region


def helmholtz_filter(
    rho: np.ndarray, grid: Grid2D, radius_mm: float
) -> np.ndarray:
    """Solve `(I - r² ∇²) ρ̃ = ρ` with Neumann boundaries on the regular grid.

    Returns a filtered field of the same shape as `rho`. `radius_mm = 0` is the
    identity (no filter). The filter has feature size ≈ 2 × radius_mm.
    """
    if rho.shape != (grid.nely, grid.nelx):
        raise ValueError(
            f"rho shape {rho.shape} != ({grid.nely}, {grid.nelx})"
        )
    if radius_mm <= 0:
        return rho.copy()
    A = _helmholtz_matrix(grid, radius_mm)
    rho_filt = spla.spsolve(A, rho.ravel(order="C"))
    return rho_filt.reshape(grid.nely, grid.nelx, order="C")


def _helmholtz_matrix(grid: Grid2D, radius_mm: float) -> sp.csc_matrix:
    nelx, nely = grid.nelx, grid.nely
    coeff = (radius_mm ** 2) / (grid.cell_size_mm ** 2)
    n = nelx * nely
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    for ej in range(nely):
        for ei in range(nelx):
            k = ej * nelx + ei
            n_neighbors = 0
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ni, nj = ei + di, ej + dj
                if 0 <= ni < nelx and 0 <= nj < nely:
                    nk = nj * nelx + ni
                    rows.append(k)
                    cols.append(nk)
                    vals.append(-coeff)
                    n_neighbors += 1
            # Neumann BC: missing neighbors contribute 0; reduces ∇² stencil
            rows.append(k)
            cols.append(k)
            vals.append(1.0 + coeff * n_neighbors)
    return sp.csc_matrix((vals, (rows, cols)), shape=(n, n))


def heaviside_projection(
    rho: np.ndarray, beta: float, eta: float = 0.5
) -> np.ndarray:
    """Smooth Heaviside H(ρ; β, η) = (tanh(β η) + tanh(β (ρ - η))) / (tanh(β η) + tanh(β (1 - η))).

    β=0 is identity; β→∞ approaches step. η is the threshold.
    """
    if beta <= 0:
        return rho.copy()
    num = np.tanh(beta * eta) + np.tanh(beta * (rho - eta))
    denom = np.tanh(beta * eta) + np.tanh(beta * (1.0 - eta))
    return num / denom


def heaviside_derivative(rho: np.ndarray, beta: float, eta: float = 0.5) -> np.ndarray:
    """Elementwise dH/dρ for the smooth Heaviside projection.

    H(ρ; β, η) = (tanh(βη) + tanh(β(ρ − η))) / (tanh(βη) + tanh(β(1 − η)))
    dH/dρ = β · sech²(β(ρ − η)) / (tanh(βη) + tanh(β(1 − η)))

    β = 0 returns ones (identity projection has unit derivative).
    """
    if beta <= 0:
        return np.ones_like(rho)
    denom = np.tanh(beta * eta) + np.tanh(beta * (1.0 - eta))
    sech2 = 1.0 - np.tanh(beta * (rho - eta)) ** 2
    return beta * sech2 / denom


def apply_solid_void_masks(
    rho: np.ndarray,
    grid: Grid2D,
    fixed_solid_regions: Iterable[Region],
    fixed_void_regions: Iterable[Region],
    passive_solid_regions: Iterable[Region] = (),  # NEW: density pinned to 1.0, mechanically free
) -> np.ndarray:
    """Pin density to 1 in solid regions and 0 in void regions.

    Returns a copy; does not mutate `rho`. Solid masks override void masks
    where they overlap (caller should not overlap them, but the precedence
    is documented).

    passive_solid_regions: density is pinned to 1.0 like fixed_solid_regions,
    but these cells are NOT added to the Dirichlet fixed DOF set — they are
    mechanically free to deform.
    """
    out = rho.copy()
    for region in fixed_void_regions:
        out[grid.region_to_element_mask(region)] = 0.0
    for region in fixed_solid_regions:
        out[grid.region_to_element_mask(region)] = 1.0
    for region in passive_solid_regions:
        out[grid.region_to_element_mask(region)] = 1.0
    return out


def density_pipeline(
    rho_design: np.ndarray,
    grid: Grid2D,
    fixed_solid_regions: Iterable[Region],
    fixed_void_regions: Iterable[Region],
    *,
    filter_radius_mm: float = 0.0,
    projection_beta: float = 0.0,
    projection_eta: float = 0.5,
) -> dict[str, np.ndarray]:
    """Run the design → physical density pipeline and return every intermediate field.

    Returns dict with keys "raw", "filtered", "projected", "physical".
    `raw` = input design variable.
    `filtered` = Helmholtz filter applied (or raw, if radius=0).
    `projected` = Heaviside projection applied (or filtered, if beta=0).
    `physical` = `projected` with fixed-solid pinned to 1, fixed-void to 0.
    """
    raw = rho_design.copy()
    filtered = (
        helmholtz_filter(raw, grid, filter_radius_mm)
        if filter_radius_mm > 0
        else raw.copy()
    )
    projected = (
        heaviside_projection(filtered, projection_beta, projection_eta)
        if projection_beta > 0
        else filtered.copy()
    )
    physical = apply_solid_void_masks(
        projected, grid, fixed_solid_regions, fixed_void_regions
    )
    return {
        "raw": raw,
        "filtered": filtered,
        "projected": projected,
        "physical": physical,
    }


def build_active_mask(
    problem,
    grid: Grid2D,
    *,
    fixed_solid_regions: Iterable[Region] | None = None,
    fixed_void_regions: Iterable[Region] | None = None,
    passive_solid_regions: Iterable[Region] | None = None,
) -> np.ndarray:
    """Boolean (nely, nelx) array — True where the OC optimizer is free to vary density.
    Excludes fixed_solid, fixed_void, and passive_solid regions.

    If a `problem` is passed (with the appropriate attributes), it overrides the explicit
    region kwargs. Otherwise the kwargs are used directly.
    """
    if problem is not None:
        fs = getattr(problem, "fixed_solid_regions", ())
        fv = getattr(problem, "fixed_void_regions", ())
        ps = getattr(problem, "passive_solid_regions", ())
    else:
        fs = fixed_solid_regions or ()
        fv = fixed_void_regions or ()
        ps = passive_solid_regions or ()
    mask = np.ones((grid.nely, grid.nelx), dtype=bool)
    for region in fs:
        mask &= ~grid.region_to_element_mask(region)
    for region in fv:
        mask &= ~grid.region_to_element_mask(region)
    for region in ps:
        mask &= ~grid.region_to_element_mask(region)
    return mask


def three_field_evaluate(
    rho_filt: np.ndarray,
    beta: float,
    eta_low: float = 0.4,
    eta_nominal: float = 0.5,
    eta_high: float = 0.6,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Three-field robust evaluation.

    Returns (eroded, nominal, dilated). eroded uses the highest η (less
    material passes the threshold); dilated uses the lowest η (more material).
    Worst-case objective across the three is the standard robust formulation.
    """
    eroded = heaviside_projection(rho_filt, beta, eta=eta_high)
    nominal = heaviside_projection(rho_filt, beta, eta=eta_nominal)
    dilated = heaviside_projection(rho_filt, beta, eta=eta_low)
    return eroded, nominal, dilated
