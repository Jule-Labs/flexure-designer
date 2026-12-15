"""Three-field robustness check for the density-mechanism v0 force inverter.

Reviewer experiment #4 (`docs/reviewer/2026-04-30-research-review.md`):

    "Three-field robustness: Evaluate eroded, intermediate, and dilated
    thresholded designs. A density result that only works at one threshold
    is not manufacturable."

This test runs the 80×40 force-inverter MSE polish to convergence (reusing
`_setup_inverter_problem` from the canonical mechanism benchmark), then
re-evaluates the resulting Helmholtz-filtered topology at three thresholds
that bracket the natural midpoint:

    - 0.4 (eroded — thinner ligaments, smaller cross-section)
    - 0.5 (intermediate — the conventional midpoint)
    - 0.6 (dilated — thicker ligaments, larger cross-section)

A robust topology must produce inverter direction (output_x < 0 given
+x input) at ALL THREE thresholds. Failure at any single threshold means
the topology is brittle to manufacturing tolerance.
"""

import numpy as np

from flexure_designer.density_fea import solve_static
from flexure_designer.density_grid import (
    heaviside_projection,
    helmholtz_filter,
)
from flexure_designer.density_polish import run_simp_loop

from tests.test_density_mechanism_benchmark import _setup_inverter_problem


def _evaluate_thresholded(
    rho: np.ndarray,
    threshold: float,
    grid,
    fixed_dofs: list[int],
    f_in: np.ndarray,
    output_dof_idx: int,
) -> float:
    """Threshold rho at the given level (cells with rho >= threshold become
    solid, others void), re-evaluate via solve_static under f_in, return the
    output displacement at output_dof_idx.

    Uses the same E_min floor on void cells as the rest of the density code
    (E_0=1.0, E_min=1e-9, nu=0.3, p=3.0) — the SIMP penalization on a 0/1
    field gives effective stiffness E_min on void cells, avoiding K
    singularity from disconnected solid regions.
    """
    rho_thresh = (rho >= threshold).astype(float)
    u, _ = solve_static(
        rho_thresh,
        grid,
        fixed_dofs,
        f_in,
        E_0=1.0,
        E_min=1e-9,
        nu=0.3,
        p=3.0,
    )
    return float(u[output_dof_idx])


def test_inverter_topology_robust_across_three_threshold_levels():
    """Eroded (0.4), intermediate (0.5), dilated (0.6) thresholds of the
    MSE-optimized inverter topology must ALL produce inverter direction
    (output_x < 0 given input +x) at the filtered density. If any one of the
    three fails, the topology is not manufacturable.

    Note: thresholds are chosen close to 0.5 (the natural midpoint after
    Helmholtz filtering) to represent realistic manufacturing tolerance,
    not extreme values that would obviously fail.
    """
    grid, fixed_dofs, f_in, f_d, _u_in_dof, u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    rho_final, _history = run_simp_loop(
        rho_init,
        grid,
        fixed_dofs,
        f_in=f_in,
        f_d=f_d,
        fixed_solid_mask=None,
        fixed_void_mask=None,
        E_0=1.0,
        E_min=1e-9,
        nu=0.3,
        p=3.0,
        volume_fraction=0.3,
        r_min=2.0,
        max_iter=80,
        objective="mse",
        output_spring_k=0.0,
    )
    rho_eval = helmholtz_filter(rho_final, grid, r_min=2.0)

    out_disps: dict[float, float] = {}
    for thresh in (0.4, 0.5, 0.6):
        out_disps[thresh] = _evaluate_thresholded(
            rho_eval, thresh, grid, fixed_dofs, f_in, u_out_dof,
        )

    # Every output displacement must be finite (no NaN / inf — would indicate
    # a singular K from a disconnected thresholded topology).
    for thresh, disp in out_disps.items():
        assert np.isfinite(disp), (
            f"Threshold {thresh}: non-finite output displacement {disp}. "
            f"Likely cause: thresholded grid has disconnected solid regions "
            f"and K is singular. Full results: {out_disps}"
        )

    # All three thresholds must invert (negative output under +x input).
    failed = {t: d for t, d in out_disps.items() if d >= 0.0}
    assert not failed, (
        f"Inverter direction lost at threshold(s): {failed}. "
        f"Full results: {out_disps}"
    )


def test_inverter_with_heaviside_projection_passes_three_field():
    """With Heaviside projection (β-continuation 1 → 64), the optimized
    topology must be binary by construction and pass the three-field test:
    eroded (0.4), intermediate (0.5), dilated (0.6) thresholds all preserve
    inverter direction.
    """
    grid, fixed_dofs, f_in, f_d, _, u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    rho_final, _ = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.3, r_min=2.0, max_iter=200,
        objective="mse", output_spring_k=0.0,
        use_heaviside=True, beta_init=1.0, beta_max=64.0,
        beta_continuation_factor=1.5, beta_continuation_every=20,
    )
    rho_eval = helmholtz_filter(rho_final, grid, r_min=2.0)
    rho_proj = heaviside_projection(rho_eval, beta=64.0, eta=0.5)
    out_disps: dict[float, float] = {}
    for thresh in (0.4, 0.5, 0.6):
        out_disps[thresh] = _evaluate_thresholded(
            rho_proj, thresh, grid, fixed_dofs, f_in, u_out_dof,
        )
    failed = {t: d for t, d in out_disps.items() if d >= 0.0}
    assert not failed, (
        f"Heaviside-projected inverter failed at threshold(s): {failed}. "
        f"All disps: {out_disps}"
    )
