# src/flexure_designer_next/objectives.py
"""V1 stroke-band objective with adjoint sensitivities.

Math reference: docs/superpowers/plans/2026-05-03-gen2-day3.md "The math".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from flexure_designer_next.constraints import (
    cross_coupling_ratio,
    volume_fraction,
)
from flexure_designer_next.fem import (
    apply_dirichlet,
    assemble_global_stiffness,
    element_stiffness_q4,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.metrics import compute_metrics
from flexure_designer_next.problem import (
    PrecisionStageProblem,
    Port,
)


@dataclass(frozen=True)
class ObjectiveWeights:
    stroke: float = 1.0
    cross_coupling: float = 1.0
    volume: float = 0.0
    tilt: float = 0.0
    lateral_drift: float = 0.0
    # stress weight intentionally omitted from Day 3 — Day 4 will add it


@dataclass(frozen=True)
class ObjectiveResult:
    loss: float
    sensitivity: Optional[np.ndarray]  # (nely, nelx) or None if compute_sensitivity=False
    components: dict[str, float] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)


def stroke_band_objective(
    density: np.ndarray,
    problem: PrecisionStageProblem,
    grid: Grid2D,
    weights: ObjectiveWeights = ObjectiveWeights(),
    *,
    compute_sensitivity: bool = True,
    simp_penalty: float = 3.0,
    e_min_ratio: float = 1e-9,
    filter_radius_mm: float = 0.0,
    projection_beta: float = 0.0,
    projection_eta: float = 0.5,
) -> ObjectiveResult:
    """V1 stroke-band loss with optional analytical sensitivity (gradient w.r.t. ρ).

    Returns an ObjectiveResult with `loss` (scalar), `sensitivity` ((nely, nelx) or None),
    `components` (per-term loss breakdown), `metrics` (full observable dict).

    The sensitivity is w.r.t. the *design* variable (density before filter/projection).
    When filter_radius_mm=0 and projection_beta=0, the chain collapses to identity
    and backward compatibility with Day 3 tests is preserved.
    """
    if density.shape != (grid.nely, grid.nelx):
        raise ValueError(
            f"density shape {density.shape} != ({grid.nely}, {grid.nelx})"
        )
    mat = problem.material

    # --- Forward chain: design → filt → proj → phys ---
    if filter_radius_mm > 0:
        from flexure_designer_next.density import helmholtz_filter
        rho_filt = helmholtz_filter(density, grid, filter_radius_mm)
    else:
        rho_filt = density

    if projection_beta > 0:
        from flexure_designer_next.density import heaviside_projection
        rho_proj = heaviside_projection(rho_filt, projection_beta, projection_eta)
    else:
        rho_proj = rho_filt

    from flexure_designer_next.density import apply_solid_void_masks
    rho_phys = apply_solid_void_masks(
        rho_proj, grid, problem.fixed_solid_regions, problem.fixed_void_regions
    )

    # --- Build K from the *physical* density (not the design variable) ---
    K = assemble_global_stiffness(
        grid, rho_phys, mat.youngs_modulus_mpa, mat.poissons_ratio,
        problem.plate_thickness_mm, simp_penalty=simp_penalty, e_min_ratio=e_min_ratio,
    )
    fixed_dofs = _fixed_dofs_from_solid_regions(problem, grid)
    K_bc = apply_dirichlet(K, fixed_dofs)
    solve = spla.factorized(K_bc)

    f_in = _build_input_load(problem, grid)
    f_in_bc = f_in.copy()
    f_in_bc[fixed_dofs] = 0.0
    u = solve(f_in_bc)

    # Lateral-drift forward solve: unit Fx at output port, measure mean(u_y) at output port.
    f_lat = _build_lateral_load_at_output(problem, grid)
    f_lat_bc = f_lat.copy()
    f_lat_bc[fixed_dofs] = 0.0
    u_lat = solve(f_lat_bc)

    e_int = _measurement_vector(problem.output_port, grid, orthogonal=False)
    e_orth = _measurement_vector(problem.output_port, grid, orthogonal=True)
    stroke = float(e_int @ u)
    cc_disp = float(e_orth @ u)
    cc_ratio = abs(cc_disp) / max(abs(stroke), 1e-12)
    vol = volume_fraction(rho_phys)

    # Tilt: sum of squared deviations of y-DOF across output-port nodes.
    g_tilt = _tilt_residual_vector(u, problem.output_port, grid)
    T_tilt = float(g_tilt @ g_tilt)  # equals u^T A u for A = P C P^T (since A^2 = A in y-DOFs)

    # Lateral drift: mean y-DOF at output under unit Fx (units mm/N)
    D_lat = float(e_int @ u_lat)

    band = problem.stroke_band_pct / 100.0
    target = problem.target_stroke_mm
    stroke_lo = target * (1.0 - band)
    stroke_hi = target * (1.0 + band)
    under = max(0.0, stroke_lo - stroke)
    over = max(0.0, stroke - stroke_hi)
    S = under + over
    cc_violation = max(0.0, cc_ratio / problem.cross_coupling_max - 1.0)

    # Q23 fix: normalize tilt by SQUARED TARGET stroke (constant) rather than the
    # runtime stroke. The runtime form (Day 17) introduced a -2T/s³·∂s/∂ρ term
    # that pulled stroke out of band to dilute the penalty. The fixed form has
    # no gradient feedback through stroke — adjoint simplifies to (1/c²)·∂T/∂ρ.
    # Guard against zero target_stroke (e.g., degenerate test problems with target=0);
    # in that case T_tilt_normalized is ill-defined and the tilt term should be inert.
    target_stroke_mm = problem.target_stroke_mm
    _TARGET_FLOOR = 1e-12  # mm — below any physically meaningful target stroke
    _target_safe = target_stroke_mm if abs(target_stroke_mm) >= _TARGET_FLOOR else _TARGET_FLOOR
    T_tilt_normalized = T_tilt / (_target_safe * _target_safe)

    L_stroke = weights.stroke * (S ** 2)
    L_cc = weights.cross_coupling * (cc_violation ** 2)
    L_vol = weights.volume * vol
    L_tilt = weights.tilt * T_tilt_normalized
    L_lat = weights.lateral_drift * (D_lat ** 2)
    loss = L_stroke + L_cc + L_vol + L_tilt + L_lat

    components = {
        "stroke": L_stroke,
        "cross_coupling": L_cc,
        "volume": L_vol,
        "tilt": L_tilt,
        "lateral_drift": L_lat,
        "stroke_signed": stroke,
        "cc_disp_signed": cc_disp,
        "cc_ratio": cc_ratio,
        "tilt_T": T_tilt,
        "tilt_T_normalized": T_tilt_normalized,
        "lateral_drift_D": D_lat,
    }
    metrics = compute_metrics(rho_phys, u, problem, grid)

    sensitivity = None
    if compute_sensitivity:
        sensitivity = _compute_sensitivity(
            density=rho_phys,
            density_design=density,
            rho_filt=rho_filt,
            problem=problem,
            grid=grid,
            weights=weights,
            simp_penalty=simp_penalty,
            e_min_ratio=e_min_ratio,
            u=u,
            solve=solve,
            fixed_dofs=fixed_dofs,
            e_int=e_int,
            e_orth=e_orth,
            stroke=stroke,
            cc_disp=cc_disp,
            cc_ratio=cc_ratio,
            S=S,
            under=under,
            over=over,
            cc_violation=cc_violation,
            g_tilt=g_tilt,
            T_tilt=T_tilt,
            u_lat=u_lat,
            D_lat=D_lat,
            filter_radius_mm=filter_radius_mm,
            projection_beta=projection_beta,
            projection_eta=projection_eta,
        )

    return ObjectiveResult(
        loss=loss,
        sensitivity=sensitivity,
        components=components,
        metrics=metrics,
    )


@dataclass(frozen=True)
class RobustObjectiveResult:
    loss: float
    sensitivity: Optional[np.ndarray]
    components: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)


def stroke_band_objective_robust(
    density: np.ndarray,
    problem: PrecisionStageProblem,
    grid: Grid2D,
    weights: ObjectiveWeights = ObjectiveWeights(),
    *,
    compute_sensitivity: bool = True,
    simp_penalty: float = 3.0,
    e_min_ratio: float = 1e-9,
    filter_radius_mm: float = 0.0,
    projection_beta: float = 0.0,
    projection_eta: float = 0.5,        # nominal η
    robust_eta_low: float = 0.4,        # dilated (more material)
    robust_eta_high: float = 0.6,       # eroded (less material)
) -> RobustObjectiveResult:
    """Three-field robust V1 stroke-band objective (Wang/Lazarov/Sigmund 2011).

    Returns the worst-of-three loss across {eroded, nominal, dilated} projections,
    with the sensitivity of whichever field is currently worst. Each field is a
    full call to `stroke_band_objective` with a different `projection_eta`. Cost
    is ~3× a single-field call.

    For β=0, all three projections collapse to identity and the robust loss
    equals the nominal loss exactly.
    """
    eroded = stroke_band_objective(
        density, problem, grid, weights,
        compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty,
        e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm,
        projection_beta=projection_beta,
        projection_eta=robust_eta_high,  # higher η → less material passes → eroded
    )
    nominal = stroke_band_objective(
        density, problem, grid, weights,
        compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty,
        e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm,
        projection_beta=projection_beta,
        projection_eta=projection_eta,
    )
    dilated = stroke_band_objective(
        density, problem, grid, weights,
        compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty,
        e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm,
        projection_beta=projection_beta,
        projection_eta=robust_eta_low,   # lower η → more material passes → dilated
    )

    losses = [eroded.loss, nominal.loss, dilated.loss]
    worst_idx = int(np.argmax(losses))
    worst_names = ("eroded", "nominal", "dilated")
    worst = (eroded, nominal, dilated)[worst_idx]

    return RobustObjectiveResult(
        loss=losses[worst_idx],
        sensitivity=worst.sensitivity,
        components={
            "eroded_loss": eroded.loss,
            "nominal_loss": nominal.loss,
            "dilated_loss": dilated.loss,
            "worst_field": worst_names[worst_idx],
        },
        # Report nominal field's metrics for the run-record / UI; eroded/dilated
        # are diagnostic only.
        metrics=dict(nominal.metrics),
    )


def _build_input_load(problem: PrecisionStageProblem, grid: Grid2D) -> np.ndarray:
    """Distributed force on input_port nodes summing to max_input_force_n in the
    port's DOF direction."""
    f = np.zeros(grid.n_dofs)
    nmask = grid.region_to_node_mask(problem.input_port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    if nodes.size == 0:
        raise ValueError("input port region contains no nodes")
    off = 0 if problem.input_port.dof == "x" else 1
    per_node = problem.max_input_force_n / nodes.size
    for n in nodes:
        f[2 * n + off] = per_node
    return f


def _build_lateral_load_at_output(
    problem: PrecisionStageProblem, grid: Grid2D
) -> np.ndarray:
    """Distributed unit Fx load on output port nodes (total 1 N in +x).

    Used by the lateral-drift forward solve to measure how much y-displacement the
    platform exhibits when pushed sideways by 1 N. The DOF is hard-coded to "x"
    here regardless of the output port's intended DOF, because we explicitly want
    the orthogonal-to-stroke direction.
    """
    f = np.zeros(grid.n_dofs)
    nmask = grid.region_to_node_mask(problem.output_port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    if nodes.size == 0:
        raise ValueError("output port region contains no nodes")
    per_node = 1.0 / nodes.size  # total = 1.0 N
    for n in nodes:
        f[2 * n + 0] = per_node  # x-DOF
    return f


def _fixed_dofs_from_solid_regions(
    problem: PrecisionStageProblem, grid: Grid2D
) -> list[int]:
    """All node DOFs inside any fixed_solid_region get Dirichlet u=0 BC."""
    fixed: list[int] = []
    for region in problem.fixed_solid_regions:
        nmask = grid.region_to_node_mask(region)
        for n in np.where(nmask.ravel(order="C"))[0]:
            fixed.extend([int(2 * n), int(2 * n + 1)])
    return fixed


def _measurement_vector(port: Port, grid: Grid2D, *, orthogonal: bool) -> np.ndarray:
    """Unit measurement vector e such that eᵀ u = mean port-DOF displacement.

    Returns a (n_dofs,) array with 1/N_port at each port node's DOF (intended or
    orthogonal), zero elsewhere.
    """
    nmask = grid.region_to_node_mask(port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    if nodes.size == 0:
        raise ValueError(f"port region {port.region} has no nodes")
    intended_off = 0 if port.dof == "x" else 1
    off = (1 - intended_off) if orthogonal else intended_off
    e = np.zeros(grid.n_dofs)
    for n in nodes:
        e[2 * n + off] = 1.0 / nodes.size
    return e


def _tilt_residual_vector(u: np.ndarray, port: Port, grid: Grid2D) -> np.ndarray:
    """Build the n_dofs vector g where g[2*n + off] = u[2*n + off] - mean(u_port_dof) for
    each port node n, and zero elsewhere.

    This is exactly `A u` for `A = P C P^T` with P the port-selection matrix and C the
    centering matrix. It serves as the RHS of the tilt-adjoint solve λ_tilt = K^-1 g.
    """
    nmask = grid.region_to_node_mask(port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    if nodes.size == 0:
        raise ValueError(f"port region {port.region} has no nodes")
    intended_off = 0 if port.dof == "x" else 1
    port_vals = np.array([u[2 * n + intended_off] for n in nodes])
    mean_val = float(port_vals.mean())
    g = np.zeros(grid.n_dofs)
    for k, n in enumerate(nodes):
        g[2 * n + intended_off] = port_vals[k] - mean_val
    return g


def _compute_sensitivity(  # noqa: PLR0913 — many shared intermediates from forward
    *,
    density: np.ndarray,           # physical density (post-filter, post-projection, post-mask)
    density_design: np.ndarray,    # design variable (pre-filter)
    rho_filt: np.ndarray,          # filtered density (pre-projection)
    problem: PrecisionStageProblem,
    grid: Grid2D,
    weights: ObjectiveWeights,
    simp_penalty: float,
    e_min_ratio: float,
    u: np.ndarray,
    solve,
    fixed_dofs: list[int],
    e_int: np.ndarray,
    e_orth: np.ndarray,
    stroke: float,
    cc_disp: float,
    cc_ratio: float,
    S: float,
    under: float,
    over: float,
    cc_violation: float,
    g_tilt: np.ndarray,
    T_tilt: float,
    u_lat: np.ndarray,
    D_lat: float,
    filter_radius_mm: float,
    projection_beta: float,
    projection_eta: float,
) -> np.ndarray:
    sens_phys = np.zeros((grid.nely, grid.nelx))

    # Volume term: ∂(mean ρ_phys)/∂ρ_phys_e = 1/N
    if weights.volume != 0.0:
        sens_phys += weights.volume / (grid.nelx * grid.nely)

    need_lam_int = weights.stroke != 0.0 and S > 0.0
    need_cc = weights.cross_coupling != 0.0 and cc_violation > 0.0
    need_tilt = weights.tilt != 0.0 and T_tilt > 0.0
    need_lat = weights.lateral_drift != 0.0 and abs(D_lat) > 0.0

    if need_lam_int or need_cc or need_tilt or need_lat:
        e_int_bc = e_int.copy()
        e_int_bc[fixed_dofs] = 0.0
        lam_int = solve(e_int_bc)

        lam_orth = None
        if need_cc:
            e_orth_bc = e_orth.copy()
            e_orth_bc[fixed_dofs] = 0.0
            lam_orth = solve(e_orth_bc)

        lam_tilt = None
        if need_tilt:
            g_tilt_bc = g_tilt.copy()
            g_tilt_bc[fixed_dofs] = 0.0
            lam_tilt = solve(g_tilt_bc)

        mat = problem.material
        Ke_unit = element_stiffness_q4(
            grid.cell_size_mm, 1.0, mat.poissons_ratio, problem.plate_thickness_mm
        )
        e_min = e_min_ratio * mat.youngs_modulus_mpa
        E_minus_Emin = mat.youngs_modulus_mpa - e_min
        p = simp_penalty

        if need_lam_int:
            if under > 0:
                stroke_pen_factor = 2.0 * S * (-1.0)
            elif over > 0:
                stroke_pen_factor = 2.0 * S * (+1.0)
            else:
                stroke_pen_factor = 0.0
        else:
            stroke_pen_factor = 0.0

        if need_cc:
            sign_int = 1.0 if stroke >= 0 else -1.0
            sign_cc = 1.0 if cc_disp >= 0 else -1.0
            denom = max(abs(stroke), 1e-12)
            cc_pen_outer = 2.0 * cc_violation * (1.0 / problem.cross_coupling_max)
        else:
            sign_int = sign_cc = 0.0
            denom = 1.0
            cc_pen_outer = 0.0

        for ej in range(grid.nely):
            for ei in range(grid.nelx):
                dofs = list(grid.element_dofs(ei, ej))
                u_e = u[dofs]
                lam_int_e = lam_int[dofs]
                # SIMP derivative uses physical density
                dKe_drho_factor = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                d_intended_drho = -dKe_drho_factor * float(lam_int_e @ Ke_unit @ u_e)
                if stroke_pen_factor != 0.0:
                    sens_phys[ej, ei] += weights.stroke * stroke_pen_factor * d_intended_drho
                if need_cc:
                    lam_orth_e = lam_orth[dofs]
                    d_cc_drho = -dKe_drho_factor * float(lam_orth_e @ Ke_unit @ u_e)
                    d_ratio_drho = (
                        (sign_cc / denom) * d_cc_drho
                        - (cc_ratio * sign_int / denom) * d_intended_drho
                    )
                    sens_phys[ej, ei] += weights.cross_coupling * cc_pen_outer * d_ratio_drho
                if need_tilt:
                    lam_tilt_e = lam_tilt[dofs]
                    # Q23 fix: ∂(T/c²)/∂ρ = (1/c²) · ∂T/∂ρ where c = target_stroke (constant).
                    # No quotient rule, no gradient feedback through actual stroke.
                    d_T_drho = -2.0 * dKe_drho_factor * float(lam_tilt_e @ Ke_unit @ u_e)
                    _c = problem.target_stroke_mm if abs(problem.target_stroke_mm) >= 1e-12 else 1e-12
                    c_sq = _c * _c
                    sens_phys[ej, ei] += weights.tilt * d_T_drho / c_sq
                if need_lat:
                    u_lat_e = u_lat[dofs]
                    # ∂D/∂ρ_e = −lam_int^T (∂K/∂ρ_e) u_lat   (lam_int = K^{-1} e_int = adjoint for D)
                    # ∂L_lat/∂ρ_e = w_lat · 2D · ∂D/∂ρ_e
                    d_D_drho = -dKe_drho_factor * float(lam_int_e @ Ke_unit @ u_lat_e)
                    sens_phys[ej, ei] += weights.lateral_drift * 2.0 * D_lat * d_D_drho

    # --- Backward chain: ρ_phys → ρ_proj → ρ_filt → ρ_design ---
    # 1. Mask Jacobian: zero out elements pinned by fixed_solid / fixed_void
    sens_proj = sens_phys.copy()
    for region in problem.fixed_solid_regions:
        sens_proj[grid.region_to_element_mask(region)] = 0.0
    for region in problem.fixed_void_regions:
        sens_proj[grid.region_to_element_mask(region)] = 0.0

    # 2. Heaviside Jacobian: elementwise dH/dρ_filt
    if projection_beta > 0:
        from flexure_designer_next.density import heaviside_derivative
        dH = heaviside_derivative(rho_filt, projection_beta, projection_eta)
        sens_filt = sens_proj * dH
    else:
        sens_filt = sens_proj

    # 3. Filter Jacobian: helmholtz_filter is self-adjoint, so apply forward filter
    if filter_radius_mm > 0:
        from flexure_designer_next.density import helmholtz_filter
        sens_design = helmholtz_filter(sens_filt, grid, filter_radius_mm)
    else:
        sens_design = sens_filt

    return sens_design
