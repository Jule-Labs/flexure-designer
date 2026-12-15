"""Callable wrapper around the Day 10 v4 smoke pipeline.

Refactored from `scripts/gen2_v1_smoke_run_continuation_v4.py` so HTTP endpoints
and frontier sweeps share the same orchestration logic.

Returns a `RunResult` dataclass containing everything a UI needs to render the
design + deformation: density fields, displacement, node positions, metrics,
per-stage history.
"""
from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from flexure_designer_next.density import (
    build_active_mask,
    density_pipeline,
)
from flexure_designer_next.experiments import (
    wli_z_stage_testbed,
    wli_z_stage_testbed_asymmetric,
)
from flexure_designer_next.fem import (
    apply_dirichlet,
    assemble_global_stiffness,
    solve_multi_rhs,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.metrics import compute_metrics
from flexure_designer_next.objectives import (
    ObjectiveWeights,
    stroke_band_objective,
)
from flexure_designer_next.optimizers import OCOptimizer
from flexure_designer_next.problem import PrecisionStageProblem


DEFAULT_STAGE_SCHEDULE: list[tuple[float, int]] = [
    (1.0, 40),
    (2.0, 40),
    (4.0, 60),
    (8.0, 80),
]


@dataclass
class RunResult:
    elapsed_s: float
    metrics: dict[str, float]
    stages: list[dict[str, Any]]
    config: dict[str, Any]
    density_raw: np.ndarray              # (nely, nelx) design variable
    density_physical: np.ndarray         # (nely, nelx) post filter+projection+mask
    displacement: np.ndarray             # (n_nodes, 2) — ux, uy under the production
                                          #   input load (single-axis, port DOF)
    disp_per_force_x: np.ndarray         # (n_nodes, 2) — response to +1 N total
                                          #   load distributed across input port nodes
                                          #   in +x direction (for biaxial deform UI)
    disp_per_force_y: np.ndarray         # (n_nodes, 2) — same for +y direction
    node_positions: np.ndarray           # (n_nodes, 2) — x, y in mm at each node
    applied_force_n: float               # Default applied force (matches the run).
                                          #   UI uses this as initial Fy when input
                                          #   port DOF is y, initial Fx when x.
    domain_width_mm: float
    domain_height_mm: float
    input_port_region: dict[str, float]
    input_port_dof: str
    mount_region: dict[str, float]


def run_v1_smoke(
    *,
    force_n: float = 50.0,
    volume_target: float = 0.40,
    target_stroke_mm: float = 0.010,
    cross_coupling_max: float = 0.01,
    stroke_band_pct: float = 10.0,
    stage_schedule: Optional[list[tuple[float, int]]] = None,
    grid_cell_size_mm: float = 2.0,
    filter_radius_mm: float = 1.0,
    projection_eta: float = 0.5,
    robust: bool = False,
    robust_eta_low: float = 0.4,
    robust_eta_high: float = 0.6,
    weight_stroke: float = 1e6,
    weight_cross_coupling: float = 1.0,
    weight_volume: float = 0.5,
    weight_tilt: float = 0.0,
    seed: int = 42,
    testbed: Literal["symmetric", "asymmetric"] = "symmetric",
) -> RunResult:
    """Run the Day 10 v4 pipeline and return everything a UI needs.

    Defaults match the production run; scripts and tests can override per call.

    `testbed` selects which problem definition to use:
    - "symmetric" (default): existing WLI Z-stage. Input == output port (top
      platform). Symmetric topologies are trivially CC-free.
    - "asymmetric": diagnostic variant with off-center LEFT input port and
      centered output port. The CC adjoint must actively engage.
    """
    if stage_schedule is None:
        stage_schedule = DEFAULT_STAGE_SCHEDULE
    np.random.seed(seed)

    # Q28(c): Helmholtz filter regularization guard.
    # The Helmholtz PDE filter coefficient is r²/h²; below r/h ≈ 1.5 the
    # off-diagonal terms no longer dominate and the filter provides negligible
    # length-scale regularization (Lazarov & Sigmund 2016 recommend r/h ≥ 2).
    _rh = filter_radius_mm / grid_cell_size_mm
    if _rh < 1.5:
        warnings.warn(
            f"filter_radius_mm={filter_radius_mm} / grid_cell_size_mm={grid_cell_size_mm} "
            f"gives r/h={_rh:.3f} < 1.5. "
            "The Helmholtz filter is effectively inactive at this ratio — "
            "minimum member-thickness regularization will not be enforced. "
            "Lazarov & Sigmund 2016 recommend r/h >= 2. "
            "Increase filter_radius_mm or decrease grid_cell_size_mm.",
            UserWarning,
            stacklevel=2,
        )

    if testbed == "symmetric":
        problem = wli_z_stage_testbed(
            target_stroke_mm=target_stroke_mm,
            max_input_force_n=force_n,
            cross_coupling_max=cross_coupling_max,
            stroke_band_pct=stroke_band_pct,
        )
    elif testbed == "asymmetric":
        problem = wli_z_stage_testbed_asymmetric(
            target_stroke_mm=target_stroke_mm,
            max_input_force_n=force_n,
            cross_coupling_max=cross_coupling_max,
            stroke_band_pct=stroke_band_pct,
        )
    else:
        raise ValueError(
            f"unknown testbed {testbed!r}; expected 'symmetric' or 'asymmetric'"
        )
    grid = Grid2D(
        domain_width_mm=problem.domain_width_mm,
        domain_height_mm=problem.domain_height_mm,
        cell_size_mm=grid_cell_size_mm,
    )
    active_mask = build_active_mask(
        None, grid,
        fixed_solid_regions=problem.fixed_solid_regions,
        fixed_void_regions=problem.fixed_void_regions,
    )

    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[~active_mask] = 0.0
    for region in problem.fixed_solid_regions:
        rho[grid.region_to_element_mask(region)] = 1.0

    weights = ObjectiveWeights(
        stroke=weight_stroke,
        cross_coupling=weight_cross_coupling,
        volume=weight_volume,
        tilt=weight_tilt,
        # lateral_drift defaults to 0.0 — intentionally not surfaced (see Q22).
    )

    last_metric_holder: dict[str, Any] = {}
    current_beta_for_obj: list[float] = [stage_schedule[0][0]]

    if robust:
        from flexure_designer_next.objectives import stroke_band_objective_robust

        def objective_fn(rho_in):
            result = stroke_band_objective_robust(
                rho_in, problem, grid, weights,
                filter_radius_mm=filter_radius_mm,
                projection_beta=current_beta_for_obj[0],
                projection_eta=projection_eta,
                robust_eta_low=robust_eta_low,
                robust_eta_high=robust_eta_high,
            )
            m = dict(result.metrics)
            m["loss"] = result.loss
            for k, v in result.components.items():
                m[f"robust_{k}"] = v
            last_metric_holder.update(m)
            sens = result.sensitivity.copy()
            sens[~active_mask] = 0.0
            return result.loss, sens
    else:
        def objective_fn(rho_in):
            result = stroke_band_objective(
                rho_in, problem, grid, weights,
                filter_radius_mm=filter_radius_mm,
                projection_beta=current_beta_for_obj[0],
                projection_eta=projection_eta,
            )
            m = dict(result.metrics)
            m["loss"] = result.loss
            last_metric_holder.update(m)
            sens = result.sensitivity.copy()
            sens[~active_mask] = 0.0
            return result.loss, sens

    def physical_fn_factory(beta):
        def physical_fn(rho_design):
            return density_pipeline(
                rho_design, grid,
                problem.fixed_solid_regions, problem.fixed_void_regions,
                filter_radius_mm=filter_radius_mm,
                projection_beta=beta,
                projection_eta=projection_eta,
            )["physical"]
        return physical_fn

    stages_summary: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    for stage_idx, (beta, iters) in enumerate(stage_schedule):
        current_beta_for_obj[0] = beta
        physical_fn = physical_fn_factory(beta)
        opt = OCOptimizer(
            move_limit=0.2,
            damping=0.5,
            bisection_tol=1e-4,
            convergence_tol=1e-3,
            max_iters=iters,
        )
        opt_result = opt.run(
            rho, objective_fn, volume_target=volume_target,
            active_mask=active_mask,
            physical_density_fn=physical_fn,
        )
        rho = opt_result.rho_final
        stages_summary.append({
            "stage": stage_idx + 1,
            "beta": beta,
            "n_iters": opt_result.n_iters,
            "converged": opt_result.converged,
            "stroke_mm": float(last_metric_holder.get("intended_stroke_mm", float("nan"))),
            "grayness": float(last_metric_holder.get("grayness", float("nan"))),
        })
    elapsed = time.perf_counter() - t0

    # Final density fields and metrics at the highest β
    final_beta = stage_schedule[-1][0]
    fields = density_pipeline(
        rho, grid, problem.fixed_solid_regions, problem.fixed_void_regions,
        filter_radius_mm=filter_radius_mm,
        projection_beta=final_beta,
        projection_eta=projection_eta,
    )
    rho_phys = fields["physical"]

    # Re-solve FEA at the final design to get displacement field for the deform viewer.
    K = assemble_global_stiffness(
        grid, rho_phys,
        problem.material.youngs_modulus_mpa,
        problem.material.poissons_ratio,
        problem.plate_thickness_mm,
    )
    fixed_dofs: list[int] = []
    for region in problem.fixed_solid_regions:
        nmask = grid.region_to_node_mask(region)
        for n in np.where(nmask.ravel(order="C"))[0]:
            fixed_dofs.extend([int(2 * n), int(2 * n + 1)])
    in_nmask = grid.region_to_node_mask(problem.input_port.region)
    in_nodes = np.where(in_nmask.ravel(order="C"))[0]
    n_in = max(in_nodes.size, 1)

    # Production load: total force `max_input_force_n` distributed across input port,
    # in the port's DOF direction. Used by `compute_metrics`.
    f = np.zeros(grid.n_dofs)
    off = 0 if problem.input_port.dof == "x" else 1
    per_node = problem.max_input_force_n / n_in
    for n in in_nodes:
        f[2 * n + off] = per_node
    u = solve_multi_rhs(K, f, fixed_dofs)

    # Unit-force solves in BOTH x and y, for the biaxial deform UI.
    # Linear elasticity: u(Fx, Fy) = Fx · disp_per_force_x + Fy · disp_per_force_y.
    f_unit_x = np.zeros(grid.n_dofs)
    f_unit_y = np.zeros(grid.n_dofs)
    for n in in_nodes:
        f_unit_x[2 * n + 0] = 1.0 / n_in
        f_unit_y[2 * n + 1] = 1.0 / n_in
    u_unit_x = solve_multi_rhs(K, f_unit_x, fixed_dofs)
    u_unit_y = solve_multi_rhs(K, f_unit_y, fixed_dofs)

    # Reshape displacements to (n_nodes, 2)
    displacement = np.column_stack([u[0::2], u[1::2]])
    disp_per_force_x = np.column_stack([u_unit_x[0::2], u_unit_x[1::2]])
    disp_per_force_y = np.column_stack([u_unit_y[0::2], u_unit_y[1::2]])

    # Build node positions in mm: row-major (j outer, i inner)
    node_x = np.tile(np.arange(grid.nelx + 1) * grid.cell_size_mm, grid.nely + 1)
    node_y = np.repeat(np.arange(grid.nely + 1) * grid.cell_size_mm, grid.nelx + 1)
    node_positions = np.column_stack([node_x, node_y])

    # Final metrics on the physical field
    raw_metrics = compute_metrics(rho_phys, u, problem, grid)

    # Normalise key names: add 'stroke_mm' alias for 'intended_stroke_mm'
    final_metrics: dict[str, float] = dict(raw_metrics)
    if "intended_stroke_mm" in final_metrics and "stroke_mm" not in final_metrics:
        final_metrics["stroke_mm"] = final_metrics["intended_stroke_mm"]

    # Day 15 diagnostic observables: tilt peak-to-peak across output port (µm)
    # and lateral compliance (mean u_y at output port under unit Fx, µm/N).
    out_nmask = grid.region_to_node_mask(problem.output_port.region)
    out_nodes = np.where(out_nmask.ravel(order="C"))[0]
    out_dof_off = 0 if problem.output_port.dof == "x" else 1
    out_port_vals_mm = np.array([u[2 * n + out_dof_off] for n in out_nodes])
    tilt_pp_mm = float(out_port_vals_mm.max() - out_port_vals_mm.min())
    final_metrics["tilt_pp_um"] = tilt_pp_mm * 1000.0

    # Day 17: Dimensionless tilt-to-stroke ratio (the user-facing knob).
    # Target < 0.05 (5% of platform motion is rotation, not rigid translation).
    stroke_um = abs(final_metrics["stroke_mm"]) * 1000.0
    final_metrics["tilt_to_stroke_ratio"] = (tilt_pp_mm * 1000.0) / max(stroke_um, 1e-9)

    from flexure_designer_next.objectives import _build_lateral_load_at_output
    f_lat = _build_lateral_load_at_output(problem, grid)
    u_lat = solve_multi_rhs(K, f_lat, fixed_dofs)

    e_y_out = np.zeros(grid.n_dofs)
    for n in out_nodes:
        e_y_out[2 * n + out_dof_off] = 1.0 / out_nodes.size
    D_lat_mm_per_n = float(e_y_out @ u_lat)  # mm/N
    final_metrics["lateral_compliance_um_per_n"] = abs(D_lat_mm_per_n) * 1000.0

    config = {
        "force_n": force_n,
        "volume_target": volume_target,
        "target_stroke_mm": target_stroke_mm,
        "cross_coupling_max": cross_coupling_max,
        "stroke_band_pct": stroke_band_pct,
        "stage_schedule": [list(s) for s in stage_schedule],
        "grid_cell_size_mm": grid_cell_size_mm,
        "filter_radius_mm": filter_radius_mm,
        "projection_eta": projection_eta,
        "robust": robust,
        "robust_eta_low": robust_eta_low,
        "robust_eta_high": robust_eta_high,
        "weight_stroke": weight_stroke,
        "weight_cross_coupling": weight_cross_coupling,
        "weight_volume": weight_volume,
        "weight_tilt": weight_tilt,
        "domain_width_mm": problem.domain_width_mm,
        "domain_height_mm": problem.domain_height_mm,
        "plate_thickness_mm": problem.plate_thickness_mm,
        "material": problem.material.name,
        "seed": seed,
        "testbed": testbed,
    }
    mount = problem.fixed_solid_regions[0]
    return RunResult(
        elapsed_s=elapsed,
        metrics=final_metrics,
        stages=stages_summary,
        config=config,
        density_raw=rho.copy(),
        density_physical=rho_phys.copy(),
        displacement=displacement,
        disp_per_force_x=disp_per_force_x,
        disp_per_force_y=disp_per_force_y,
        node_positions=node_positions,
        applied_force_n=float(problem.max_input_force_n),
        domain_width_mm=problem.domain_width_mm,
        domain_height_mm=problem.domain_height_mm,
        input_port_region={
            "x_min_mm": problem.input_port.region.x_min_mm,
            "y_min_mm": problem.input_port.region.y_min_mm,
            "x_max_mm": problem.input_port.region.x_max_mm,
            "y_max_mm": problem.input_port.region.y_max_mm,
        },
        input_port_dof=problem.input_port.dof,
        mount_region={
            "x_min_mm": mount.x_min_mm,
            "y_min_mm": mount.y_min_mm,
            "x_max_mm": mount.x_max_mm,
            "y_max_mm": mount.y_max_mm,
        },
    )
