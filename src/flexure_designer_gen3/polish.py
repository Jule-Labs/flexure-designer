"""Local polish hook into Gen 2 SIMP optimization.

For v0, polish is one-shot per compiled candidate: a short OC loop
inside bounded polish_regions, with passive bodies pinned and mounts
fixed. Result feeds back into the archive but NOT into the search
population (closed-loop polish-search is v1 territory).
"""
from __future__ import annotations

import numpy as np

from flexure_designer_gen3.compiler import CompiledCandidate


def polish_candidate(
    compiled: CompiledCandidate,
    n_iters_per_stage: int = 30,
    max_stage: int = 4,
    seed: int = 42,
) -> dict:
    """Polish a compiled candidate via bounded SIMP optimization.

    Args:
        compiled: CompiledCandidate from compiler
        n_iters_per_stage: OC iterations per β value
        max_stage: max β stages (capped at 4)
        seed: RNG seed for reproducibility

    Returns:
        dict with keys:
            - rho: physical density field (np.ndarray)
            - metrics: final metrics dict
            - stage_history: list of per-stage dicts with beta, loss
    """
    from flexure_designer_next.density import (
        apply_solid_void_masks,
        build_active_mask,
        helmholtz_filter,
        heaviside_projection,
    )
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss_robust
    from flexure_designer_next.optimizers import OCOptimizer
    from flexure_designer_next.v2a_runner import (
        build_final_metrics,
        compute_material_accounting,
    )

    spec = compiled.spec
    problem = compiled.multi_port_problem

    # Build grid matching the domain
    grid = Grid2D(
        domain_width_mm=spec.domain_width_mm,
        domain_height_mm=spec.domain_height_mm,
        cell_size_mm=1.0,
    )

    # Build active mask (design-variable domain)
    active = build_active_mask(problem, grid)

    # Initialize density at volume target
    VOLUME_TARGET = 0.40
    FILTER_RADIUS_MM = 2.0
    rho_design = np.full((grid.nely, grid.nelx), VOLUME_TARGET)

    # Standard β-continuation schedule capped at 8
    schedule = [
        (1.0, n_iters_per_stage),
        (2.0, n_iters_per_stage),
        (4.0, int(n_iters_per_stage * 1.5)),
        (8.0, int(n_iters_per_stage * 2.0)),
    ]
    schedule = schedule[:max_stage]

    np.random.seed(seed)
    optimizer = OCOptimizer()
    stage_history: list[dict] = []
    rho_current = rho_design.copy()

    # Track current β for physical_density_fn closure
    _current_beta: list[float] = [schedule[0][0]]

    def physical_density_fn(rho_design_arr: np.ndarray) -> np.ndarray:
        """Apply filter and projection to get physical density."""
        beta = _current_beta[0]
        rho_filt = helmholtz_filter(rho_design_arr, grid, FILTER_RADIUS_MM)
        if beta > 0:
            rho_proj = heaviside_projection(rho_filt, beta, 0.5)
        else:
            rho_proj = rho_filt
        return apply_solid_void_masks(
            rho_proj, grid, problem.fixed_solid_regions, problem.fixed_void_regions,
            passive_solid_regions=problem.passive_solid_regions,
        )

    # Run β-continuation schedule
    res = None
    for stage_idx, (beta, n_iters) in enumerate(schedule):
        _current_beta[0] = beta
        print(
            f"  Polish stage {stage_idx + 1}/{len(schedule)} "
            f"β={beta} iters={n_iters}",
            flush=True,
        )
        for _it in range(n_iters):
            # Compute loss and sensitivity at current design point
            res = compute_loss_robust(
                rho_current, problem, grid,
                filter_radius_mm=FILTER_RADIUS_MM,
                projection_beta=beta,
            )

            # Single OC step
            step_result = optimizer.step(
                rho_current, res.sensitivity,
                volume_target=VOLUME_TARGET,
                active_mask=active,
                physical_density_fn=physical_density_fn,
            )
            rho_current = step_result.rho_new

        # Post-step recompute to log
        post_step_res = compute_loss_robust(
            rho_current, problem, grid,
            compute_sensitivity=False,
            filter_radius_mm=FILTER_RADIUS_MM,
            projection_beta=beta,
        )
        stage_history.append({
            "stage": stage_idx + 1,
            "beta": beta,
            "n_iters": n_iters,
            "pre_step_loss": res.loss if res else None,
            "post_step_loss": post_step_res.loss,
        })

    # Convert rho_current (design) to physical density at final β
    _current_beta[0] = schedule[-1][0]
    rho_phys_final = physical_density_fn(rho_current)

    # Compute final metrics and material accounting
    final_res = compute_loss_robust(
        rho_current, problem, grid,
        compute_sensitivity=False,
        filter_radius_mm=FILTER_RADIUS_MM,
        projection_beta=schedule[-1][0],
    )
    accounting = compute_material_accounting(rho_phys_final, problem, grid)
    final_metrics_dict = build_final_metrics(final_res, accounting)

    return {
        "rho": rho_phys_final,
        "metrics": final_metrics_dict,
        "stage_history": stage_history,
    }
