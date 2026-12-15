"""V2(a) driver mechanics shared across testbed runners.

Avoids per-driver duplication of material accounting, post-step recompute,
per-η diagnostic extraction, and final metrics-dict assembly. The foundation
driver was refactored to call into this module; bridge and lever drivers
follow the same pattern as thin wrappers.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from flexure_designer_next.density import build_active_mask
from flexure_designer_next.objectives_v2a import V2AObjectiveResult, compute_loss_robust


def compute_material_accounting(rho_phys: np.ndarray, problem, grid) -> dict[str, float]:
    """Active/passive/fixed material accounting for a physical-density field.

    Returns a flat dict suitable for merging into metrics.json. Cell counts
    sum to nelx*nely (every cell is in exactly one of active/passive/fixed).
    """
    active = build_active_mask(problem, grid)
    fixed_solid_mask = np.zeros((grid.nely, grid.nelx), dtype=bool)
    for region in problem.fixed_solid_regions:
        fixed_solid_mask |= grid.region_to_element_mask(region)
    passive_solid_mask = np.zeros((grid.nely, grid.nelx), dtype=bool)
    for region in problem.passive_solid_regions:
        passive_solid_mask |= grid.region_to_element_mask(region)
    active_phys = float(np.mean(rho_phys[active])) if active.any() else 0.0
    passive_phys = float(np.mean(rho_phys[passive_solid_mask])) if passive_solid_mask.any() else 0.0
    fixed_phys = float(np.mean(rho_phys[fixed_solid_mask])) if fixed_solid_mask.any() else 0.0
    total_phys = float(np.mean(rho_phys))
    return {
        "active_physical_volume_fraction": active_phys,
        "passive_physical_fraction": passive_phys,
        "fixed_physical_fraction": fixed_phys,
        "total_physical_volume_fraction": total_phys,
        "active_cell_count": int(active.sum()),
        "passive_cell_count": int(passive_solid_mask.sum()),
        "fixed_cell_count": int(fixed_solid_mask.sum()),
    }


def final_step_recompute(
    rho_current: np.ndarray,
    problem,
    grid,
    *,
    filter_radius_mm: float,
    projection_beta: float,
) -> V2AObjectiveResult:
    """Recompute compute_loss_robust on rho_current with no sensitivity, at the
    final stage's β. Used by drivers to ensure metrics.json describes the same
    design as the saved density.npy (post-step) rather than the last pre-step
    residual."""
    return compute_loss_robust(
        rho_current,
        problem,
        grid,
        compute_sensitivity=False,
        filter_radius_mm=filter_radius_mm,
        projection_beta=projection_beta,
    )


def extract_per_eta_diagnostics(result: V2AObjectiveResult) -> dict[str, Any]:
    """Pull flat per-η keys (eroded_*, nominal_*, dilated_*) plus worst_field from
    result.components. Returned dict is suitable for json.dump as per_eta_metrics.json."""
    out: dict[str, Any] = {
        k: float(v)
        for k, v in result.components.items()
        if isinstance(v, (int, float)) and k.startswith(("eroded_", "nominal_", "dilated_"))
    }
    out["worst_field"] = result.components.get("worst_field", "unknown")
    return out


def build_final_metrics(
    result: V2AObjectiveResult,
    material_accounting: dict[str, float],
) -> dict[str, float]:
    """Merge result.metrics (compute_loss outputs) with material_accounting (driver-side
    derived) into a single flat dict for metrics.json. The merged dict is what gates
    read from in evaluators."""
    out = {k: float(v) for k, v in result.metrics.items()}
    out.update(material_accounting)
    return out
