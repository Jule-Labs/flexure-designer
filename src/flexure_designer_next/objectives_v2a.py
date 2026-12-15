"""V2(a) generic multi-port multi-objective forward + adjoint.

Design:
- Forward: per LoadCase, solve K^-1 f, evaluate Measurements, then per-ObjectiveTerm
  compose loss components.
- Adjoint (Tasks 4-7): per Measurement that contributes to gradient, build adjoint
  RHS, solve K^-1 rhs (cached), then per-element accumulate using the V1 pattern.

This module imports from flexure_designer_next.objectives for the FEA assembly,
filter, projection, and mask helpers. New term-specific gradient logic lives here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import scipy.sparse.linalg as spla

from flexure_designer_next.constraints import stress_pnorm
from flexure_designer_next.fem import (
    apply_dirichlet,
    assemble_global_stiffness,
    element_b_matrix,
    element_stiffness_q4,
)
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.metrics import compute_metrics
from flexure_designer_next.multi_port_problem import (
    AppliedForce,
    LoadCase,
    Measurement,
    MultiPortProblem,
    ObjectiveTerm,
)
from flexure_designer_next.objectives import (
    _measurement_vector,
    _tilt_residual_vector,
)


@dataclass(frozen=True)
class V2AObjectiveResult:
    """Mirrors V1's ObjectiveResult shape."""
    loss: float
    sensitivity: Optional[np.ndarray]
    components: dict[str, float] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)


def _build_load_vector(load_case: LoadCase, problem: MultiPortProblem, grid: Grid2D) -> np.ndarray:
    """Construct the global force vector for a LoadCase. Distributes each
    AppliedForce evenly across the named port's nodes."""
    f = np.zeros(grid.n_dofs)
    port_lookup = {p.name: p for p in problem.ports}
    for af in load_case.applied_forces:
        if af.port not in port_lookup:
            raise ValueError(f"AppliedForce references unknown port {af.port!r}")
        port = port_lookup[af.port]
        nmask = grid.region_to_node_mask(port.region)
        nodes = np.where(nmask.ravel(order="C"))[0]
        if nodes.size == 0:
            raise ValueError(f"port {af.port!r} region has no nodes")
        per_node = af.force_n / nodes.size
        off = 0 if af.dof == "x" else 1
        for n in nodes:
            f[2 * n + off] += per_node
    return f


def _fixed_dofs_from_problem(problem: MultiPortProblem, grid: Grid2D) -> list[int]:
    fixed: list[int] = []
    for region in problem.fixed_solid_regions:
        nmask = grid.region_to_node_mask(region)
        for n in np.where(nmask.ravel(order="C"))[0]:
            fixed.extend([int(2 * n), int(2 * n + 1)])
    return fixed


def _evaluate_measurement(measurement: Measurement, u: np.ndarray, problem: MultiPortProblem, grid: Grid2D) -> float:
    """Read a scalar from the displacement field for one Measurement."""
    port_lookup = {p.name: p for p in problem.ports}
    if measurement.port not in port_lookup:
        raise ValueError(f"Measurement {measurement.name!r} references unknown port {measurement.port!r}")
    port = port_lookup[measurement.port]
    if measurement.kind == "mean":
        e = _measurement_vector(port, grid, orthogonal=(measurement.dof != port.dof))
        return float(e @ u)
    elif measurement.kind == "tilt_T":
        # For tilt_T, the measurement port-DOF must equal the port's intended DOF
        # (we measure spread of intended-direction displacement)
        g = _tilt_residual_vector(u, port, grid)
        return float(g @ g)
    else:
        raise ValueError(f"Unknown measurement kind {measurement.kind!r}")


def compute_loss(
    density: np.ndarray,
    problem: MultiPortProblem,
    grid: Grid2D,
    *,
    compute_sensitivity: bool = True,
    simp_penalty: float = 3.0,
    e_min_ratio: float = 1e-9,
    filter_radius_mm: float = 0.0,
    projection_beta: float = 0.0,
    projection_eta: float = 0.5,
) -> V2AObjectiveResult:
    """V2(a) generic multi-port multi-objective loss + adjoint sensitivity.

    Forward path (this task): solve each LoadCase, evaluate Measurements, compose
    per-term losses. Adjoint path is implemented term-by-term in Tasks 4-7;
    when compute_sensitivity=True before all terms are wired, the function
    falls back to compute_sensitivity=False.
    """
    if density.shape != (grid.nely, grid.nelx):
        raise ValueError(f"density shape {density.shape} != ({grid.nely}, {grid.nelx})")
    mat = problem.material

    # Forward chain (same as V1)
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
        rho_proj, grid, problem.fixed_solid_regions, problem.fixed_void_regions,
        passive_solid_regions=problem.passive_solid_regions,
    )

    K = assemble_global_stiffness(
        grid, rho_phys, mat.youngs_modulus_mpa, mat.poissons_ratio,
        problem.plate_thickness_mm, simp_penalty=simp_penalty, e_min_ratio=e_min_ratio,
    )
    fixed_dofs = _fixed_dofs_from_problem(problem, grid)
    K_bc = apply_dirichlet(K, fixed_dofs)
    solve = spla.factorized(K_bc)

    # Per load case: solve forward, store u
    u_by_case: dict[str, np.ndarray] = {}
    for lc in problem.load_cases:
        f = _build_load_vector(lc, problem, grid)
        f_bc = f.copy()
        f_bc[fixed_dofs] = 0.0
        u_by_case[lc.name] = solve(f_bc)

    # Evaluate all measurements
    m_by_name: dict[str, float] = {}
    for m in problem.measurements:
        if m.load_case not in u_by_case:
            raise ValueError(f"Measurement {m.name!r} references unknown load_case {m.load_case!r}")
        m_by_name[m.name] = _evaluate_measurement(m, u_by_case[m.load_case], problem, grid)

    # Compose per-term loss
    components: dict[str, float] = {}
    loss_total = 0.0
    metrics: dict[str, float] = {}

    for term in problem.objective_terms:
        L_term = _eval_term_loss(term, m_by_name, rho_phys, u_by_case=u_by_case, problem=problem, grid=grid)
        components[term.name] = L_term
        loss_total += L_term

    # Standard observables: pull V1's compute_metrics off the FIRST load case's u
    # for the v1-equivalent path. Multi-load-case extensions are part 2.
    # Keys that depend on the single-load-case heuristic port are renamed with
    # "v1_shim_" prefix so callers can distinguish them from V2(a)-native metrics.
    # Exception: "grayness" and "volume_fraction" depend only on the density field,
    # not on any load case or port heuristic, so they stay unprefixed.
    _FIELD_ONLY_METRICS = {"grayness", "volume_fraction"}
    first_u = next(iter(u_by_case.values())) if u_by_case else None
    if first_u is not None:
        raw_metrics = compute_metrics(rho_phys, first_u, _shim_v1_problem(problem), grid)
        for k, v in raw_metrics.items():
            if k in _FIELD_ONLY_METRICS:
                metrics[k] = v
            else:
                metrics[f"v1_shim_{k}"] = v
    metrics.update(m_by_name)  # per-measurement raw values (V2(a)-native, unprefixed)

    # RMS-relative tilt metrics (Change C): for each tilt_T measurement, compute
    # sqrt(T / n_port_nodes) / abs(mean_stroke) and also keep the raw T/stroke² version.
    port_lookup_metrics = {p.name: p for p in problem.ports}
    _mean_by_port_dof: dict[tuple[str, str], float] = {}
    for m in problem.measurements:
        if m.kind == "mean":
            _mean_by_port_dof[(m.port, m.dof)] = m_by_name[m.name]
    for m in problem.measurements:
        if m.kind == "tilt_T":
            T_val = m_by_name[m.name]
            port = port_lookup_metrics[m.port]
            # node count for the port region
            nmask = grid.region_to_node_mask(port.region)
            n_port_nodes = int(nmask.sum())
            if n_port_nodes == 0:
                n_port_nodes = 1
            # find the corresponding mean measurement (same port, same dof)
            mean_stroke = _mean_by_port_dof.get((m.port, m.dof), 0.0)
            abs_stroke = abs(mean_stroke) if abs(mean_stroke) >= 1e-12 else 1e-12
            rms_tilt = float(np.sqrt(max(T_val, 0.0) / n_port_nodes))
            rms_ratio = rms_tilt / abs_stroke
            raw_ratio = T_val / (abs_stroke ** 2)
            port_name = m.port
            metrics[f"{port_name}_tilt_to_stroke_ratio_rms"] = rms_ratio
            metrics[f"{port_name}_tilt_to_stroke_ratio_raw"] = raw_ratio

    # Sensitivity is None for now; Tasks 4-7 add per-term gradient contributions.
    sensitivity = None
    if compute_sensitivity:
        sensitivity = _compute_sensitivity_v2a(
            density=rho_phys,
            density_design=density,
            rho_filt=rho_filt,
            problem=problem,
            grid=grid,
            simp_penalty=simp_penalty,
            e_min_ratio=e_min_ratio,
            u_by_case=u_by_case,
            m_by_name=m_by_name,
            solve=solve,
            fixed_dofs=fixed_dofs,
            filter_radius_mm=filter_radius_mm,
            projection_beta=projection_beta,
            projection_eta=projection_eta,
        )

    return V2AObjectiveResult(
        loss=loss_total,
        sensitivity=sensitivity,
        components=components,
        metrics=metrics,
    )


def _eval_term_loss(
    term: ObjectiveTerm,
    m_by_name: dict[str, float],
    rho_phys: np.ndarray,
    *,
    u_by_case: dict[str, np.ndarray] | None = None,
    problem=None,
    grid=None,
) -> float:
    """Compute the scalar loss contribution of one ObjectiveTerm (no gradient)."""
    if term.kind == "stroke_band":
        s = m_by_name[term.measurements[0]]
        band = (term.band_pct or 0.0) / 100.0
        target = term.target or 0.0
        lo, hi = target * (1.0 - band), target * (1.0 + band)
        under = max(0.0, lo - s)
        over = max(0.0, s - hi)
        S = under + over
        return term.weight * (S ** 2)
    elif term.kind == "tilt_normalized":
        T = m_by_name[term.measurements[0]]
        c = term.normalization_scale or 1.0
        c_safe = c if abs(c) >= 1e-12 else 1e-12
        return term.weight * T / (c_safe * c_safe)
    elif term.kind == "cross_coupling":
        num = m_by_name[term.measurements[0]]
        denom = m_by_name[term.measurements[1]]
        ratio = abs(num) / max(abs(denom), 1e-12)
        violation = max(0.0, ratio / (term.cap or 1.0) - 1.0)
        return term.weight * (violation ** 2)
    elif term.kind == "volume":
        return term.weight * float(rho_phys.mean())
    elif term.kind == "linear_relation_band":
        coeffs = term.coefficients
        if coeffs is None or len(coeffs) != len(term.measurements):
            raise ValueError(
                f"linear_relation_band term '{term.name}' needs coefficients "
                f"matching measurements (got coefficients={coeffs!r}, "
                f"measurements={term.measurements!r})"
            )
        r = sum(c * m_by_name[m_name] for c, m_name in zip(coeffs, term.measurements)) \
            - (term.target or 0.0)
        norm = term.normalization_scale or 1.0
        norm_safe = norm if abs(norm) >= 1e-12 else 1e-12
        return term.weight * (r * r) / (norm_safe * norm_safe)
    elif term.kind == "transform_ratio_band":
        eps = 1e-9
        out_v = m_by_name[term.measurements[0]]
        in_v = m_by_name[term.measurements[1]]
        Rt = term.target or 1.0
        tol = (term.band_pct or 0.0) / 100.0
        expected_sign = getattr(term, "expected_sign", 0)
        if expected_sign != 0:
            # Signed path: effective_R = expected_sign * (in_v / out_v).
            # When sign matches, effective_R is a positive magnitude; when wrong, it's negative.
            out_safe = out_v if abs(out_v) >= eps else (eps if out_v >= 0 else -eps)
            effective_R = expected_sign * (in_v / out_safe)
            relative_dev = effective_R / Rt - 1.0
            violation = max(0.0, abs(relative_dev) - tol)
        else:
            out_safe = max(abs(out_v), eps)
            R = abs(in_v) / out_safe
            relative_dev = R / Rt - 1.0
            violation = max(0.0, abs(relative_dev) - tol)
        return term.weight * (violation ** 2)
    elif term.kind == "stress_pnorm":
        if u_by_case is None or problem is None or grid is None:
            raise ValueError("stress_pnorm term requires u_by_case, problem, and grid")
        if len(u_by_case) > 1:
            raise NotImplementedError("stress_pnorm term only supports single load case")
        u = next(iter(u_by_case.values()))
        S = stress_pnorm(rho_phys, u, grid, problem.material, p=8.0, q=0.5)
        cap = term.target if term.target is not None else 1.0
        violation = max(0.0, S / cap - 1.0)
        return term.weight * violation * violation
    else:
        raise ValueError(f"Unknown ObjectiveTerm.kind {term.kind!r}")


def _compute_sensitivity_v2a(
    *,
    density,            # rho_phys
    density_design,
    rho_filt,
    problem,
    grid,
    simp_penalty,
    e_min_ratio,
    u_by_case,
    m_by_name,
    solve,
    fixed_dofs,
    filter_radius_mm,
    projection_beta,
    projection_eta,
) -> np.ndarray:
    """Adjoint sensitivity dispatcher for V2(a) objective terms.

    Implements gradient contributions for stroke_band terms (Task 4).
    Tasks 5-7 will add cross_coupling, tilt_normalized branches.
    """
    sens_phys = np.zeros((grid.nely, grid.nelx))

    mat = problem.material
    Ke_unit = element_stiffness_q4(
        grid.cell_size_mm, 1.0, mat.poissons_ratio, problem.plate_thickness_mm
    )
    e_min = e_min_ratio * mat.youngs_modulus_mpa
    E_minus_Emin = mat.youngs_modulus_mpa - e_min
    p = simp_penalty

    # 1) Volume term: uniform per-element gradient
    for term in problem.objective_terms:
        if term.kind == "volume" and term.weight != 0.0:
            sens_phys += term.weight / (grid.nelx * grid.nely)

    # 2) Cache for adjoint solves (keyed by (load_case_name, rhs_id))
    measurement_lookup = {m.name: m for m in problem.measurements}
    port_lookup = {pt.name: pt for pt in problem.ports}

    lam_cache: dict[tuple[str, str], np.ndarray] = {}

    def _solve_adjoint(load_case_name: str, rhs: np.ndarray, rhs_id: str) -> np.ndarray:
        key = (load_case_name, rhs_id)
        if key not in lam_cache:
            rhs_bc = rhs.copy()
            rhs_bc[fixed_dofs] = 0.0
            lam_cache[key] = solve(rhs_bc)
        return lam_cache[key]

    # 3) Per-term gradient accumulation
    for term in problem.objective_terms:
        if term.kind == "stroke_band" and term.weight != 0.0:
            m = measurement_lookup[term.measurements[0]]
            lc_name = m.load_case
            u = u_by_case[lc_name]
            port = port_lookup[m.port]
            e_int = _measurement_vector(port, grid, orthogonal=(m.dof != port.dof))
            stroke_val = m_by_name[m.name]
            band = (term.band_pct or 0.0) / 100.0
            target = term.target or 0.0
            lo = target * (1.0 - band)
            hi = target * (1.0 + band)
            under = max(0.0, lo - stroke_val)
            over = max(0.0, stroke_val - hi)
            S = under + over
            if S <= 0.0:
                continue
            stroke_pen = 2.0 * S * (-1.0 if under > 0 else +1.0)
            lam = _solve_adjoint(lc_name, e_int, f"e_meas_{m.name}")

            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    lam_e = lam[dofs]
                    dKe = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                    d_meas = -dKe * float(lam_e @ Ke_unit @ u_e)
                    sens_phys[ej, ei] += term.weight * stroke_pen * d_meas

        elif term.kind == "cross_coupling" and term.weight != 0.0:
            m_num = measurement_lookup[term.measurements[0]]
            m_denom = measurement_lookup[term.measurements[1]]
            assert m_num.load_case == m_denom.load_case, "CC measurements must share load case"
            lc_name = m_num.load_case
            u = u_by_case[lc_name]
            num_val = m_by_name[m_num.name]
            denom_val = m_by_name[m_denom.name]
            cap = term.cap or 1.0
            ratio = abs(num_val) / max(abs(denom_val), 1e-12)
            violation = max(0.0, ratio / cap - 1.0)
            if violation <= 0.0:
                continue
            outer = 2.0 * violation * (1.0 / cap)
            sign_num = 1.0 if num_val >= 0 else -1.0
            sign_denom = 1.0 if denom_val >= 0 else -1.0
            denom_safe = max(abs(denom_val), 1e-12)

            port_num = port_lookup[m_num.port]
            port_denom = port_lookup[m_denom.port]
            e_num = _measurement_vector(port_num, grid, orthogonal=(m_num.dof != port_num.dof))
            e_denom = _measurement_vector(port_denom, grid, orthogonal=(m_denom.dof != port_denom.dof))
            lam_num = _solve_adjoint(lc_name, e_num, f"e_meas_{m_num.name}")
            lam_denom = _solve_adjoint(lc_name, e_denom, f"e_meas_{m_denom.name}")

            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    lam_num_e = lam_num[dofs]
                    lam_denom_e = lam_denom[dofs]
                    dKe = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                    d_num = -dKe * float(lam_num_e @ Ke_unit @ u_e)
                    d_denom = -dKe * float(lam_denom_e @ Ke_unit @ u_e)
                    d_ratio = (sign_num / denom_safe) * d_num \
                              - (ratio * sign_denom / denom_safe) * d_denom
                    sens_phys[ej, ei] += term.weight * outer * d_ratio

        elif term.kind == "tilt_normalized" and term.weight != 0.0:
            m = measurement_lookup[term.measurements[0]]
            assert m.kind == "tilt_T", "tilt_normalized expects measurement.kind='tilt_T'"
            lc_name = m.load_case
            u = u_by_case[lc_name]
            port = port_lookup[m.port]
            T_val = m_by_name[m.name]
            if T_val <= 0.0:
                continue
            c = term.normalization_scale or 1.0
            c_safe = c if abs(c) >= 1e-12 else 1e-12
            c_sq = c_safe * c_safe
            g = _tilt_residual_vector(u, port, grid)
            lam_tilt = _solve_adjoint(lc_name, g, f"g_tilt_{m.name}")
            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    lam_e = lam_tilt[dofs]
                    dKe = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                    d_T = -2.0 * dKe * float(lam_e @ Ke_unit @ u_e)
                    sens_phys[ej, ei] += term.weight * d_T / c_sq

        elif term.kind == "linear_relation_band" and term.weight != 0.0:
            coeffs = term.coefficients
            if coeffs is None:
                continue
            r = sum(c * m_by_name[m_name] for c, m_name in zip(coeffs, term.measurements)) \
                - (term.target or 0.0)
            norm = term.normalization_scale or 1.0
            norm_safe = norm if abs(norm) >= 1e-12 else 1e-12
            outer = term.weight * (2.0 * r) / (norm_safe * norm_safe)

            # Resolve adjoint for each referenced measurement (mean-kind only)
            lams = []
            for m_name in term.measurements:
                m_obj = measurement_lookup[m_name]
                if m_obj.kind != "mean":
                    raise NotImplementedError(
                        f"linear_relation_band on measurement '{m_name}' kind='{m_obj.kind}' "
                        "not supported (only kind='mean' for now)"
                    )
                port = port_lookup[m_obj.port]
                e_vec = _measurement_vector(port, grid, orthogonal=(m_obj.dof != port.dof))
                lams.append((m_obj, _solve_adjoint(m_obj.load_case, e_vec, f"e_meas_{m_obj.name}")))

            # All measurements must share a load case
            lc_names = {m_obj.load_case for m_obj, _ in lams}
            if len(lc_names) != 1:
                raise NotImplementedError(
                    f"linear_relation_band term '{term.name}' references multiple load cases; "
                    "this is not yet supported"
                )
            lc_name = next(iter(lc_names))
            u = u_by_case[lc_name]

            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    dKe = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                    d_combined = 0.0
                    for c, (m_obj, lam) in zip(coeffs, lams):
                        lam_e = lam[dofs]
                        d_m = -dKe * float(lam_e @ Ke_unit @ u_e)
                        d_combined += c * d_m
                    sens_phys[ej, ei] += outer * d_combined

        elif term.kind == "transform_ratio_band" and term.weight != 0.0:
            m_out = measurement_lookup[term.measurements[0]]
            m_in = measurement_lookup[term.measurements[1]]
            if m_out.kind != "mean" or m_in.kind != "mean":
                raise NotImplementedError(
                    f"transform_ratio_band term '{term.name}' requires kind='mean' measurements"
                )
            if m_out.load_case != m_in.load_case:
                raise NotImplementedError(
                    f"transform_ratio_band term '{term.name}' references multiple load cases; "
                    "not supported"
                )
            lc_name = m_out.load_case
            u = u_by_case[lc_name]
            eps = 1e-9
            out_v = m_by_name[m_out.name]
            in_v = m_by_name[m_in.name]
            Rt = term.target or 1.0
            tol = (term.band_pct or 0.0) / 100.0
            expected_sign = getattr(term, "expected_sign", 0)

            if expected_sign != 0:
                # Signed adjoint path: effective_R = expected_sign * (in_v / out_v)
                out_safe = out_v if abs(out_v) >= eps else (eps if out_v >= 0 else -eps)
                effective_R = expected_sign * (in_v / out_safe)
                relative_dev = effective_R / Rt - 1.0
                violation = max(0.0, abs(relative_dev) - tol)
                if violation == 0.0:
                    continue
                sign_rel = 1.0 if relative_dev >= 0.0 else -1.0
                outer = 2.0 * term.weight * violation * sign_rel / Rt
                # d effective_R / d in_v = expected_sign / out_safe
                # d effective_R / d out_v = -expected_sign * in_v / out_safe^2
                coef_input = outer * (expected_sign / out_safe)
                coef_output = outer * (-expected_sign * in_v / (out_safe ** 2))
            else:
                # Magnitude-only path (original formulation)
                out_safe = max(abs(out_v), eps)
                R = abs(in_v) / out_safe
                relative_dev = R / Rt - 1.0
                violation = max(0.0, abs(relative_dev) - tol)
                if violation == 0.0:
                    continue
                # Degenerate case: both in_v and out_v effectively zero
                if out_safe == eps and in_v == 0.0:
                    import logging as _logging
                    _logging.getLogger(__name__).debug(
                        "transform_ratio_band '%s': degenerate (in_v=0, out_v=0), skipping gradient",
                        term.name,
                    )
                    continue
                sign_rel = 1.0 if relative_dev >= 0.0 else -1.0
                outer = 2.0 * term.weight * violation * sign_rel / Rt
                sign_in = float(np.sign(in_v))
                sign_out = float(np.sign(out_v))
                coef_input = outer * sign_in / out_safe
                coef_output = outer * (-abs(in_v) * sign_out / (out_safe ** 2))

            port_out = port_lookup[m_out.port]
            port_in = port_lookup[m_in.port]
            e_vec_out = _measurement_vector(port_out, grid, orthogonal=(m_out.dof != port_out.dof))
            e_vec_in = _measurement_vector(port_in, grid, orthogonal=(m_in.dof != port_in.dof))
            lam_out = _solve_adjoint(lc_name, e_vec_out, f"e_meas_{m_out.name}")
            lam_in = _solve_adjoint(lc_name, e_vec_in, f"e_meas_{m_in.name}")

            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    lam_out_e = lam_out[dofs]
                    lam_in_e = lam_in[dofs]
                    dKe = p * (density[ej, ei] ** (p - 1)) * E_minus_Emin
                    d_out = -dKe * float(lam_out_e @ Ke_unit @ u_e)
                    d_in = -dKe * float(lam_in_e @ Ke_unit @ u_e)
                    sens_phys[ej, ei] += coef_output * d_out + coef_input * d_in

        elif term.kind == "stress_pnorm" and term.weight != 0.0:
            # Adjoint for p-norm stress objective.
            # S = (Σ_e (ρ_e^q * σ_vm_e)^p)^(1/p); loss = weight * max(0, S/cap - 1)^2.
            if len(u_by_case) > 1:
                raise NotImplementedError("stress_pnorm adjoint only supports single load case")
            lc_name = next(iter(u_by_case))
            u = u_by_case[lc_name]

            cap = term.target if term.target is not None else 1.0
            p_pnorm = 8.0
            q = 0.5

            # Recompute S and check violation
            S = stress_pnorm(density, u, grid, mat, p=p_pnorm, q=q)
            violation = max(0.0, S / cap - 1.0)
            if violation <= 0.0:
                continue

            # Pre-compute D and B matrices
            E = mat.youngs_modulus_mpa
            nu = mat.poissons_ratio
            D_mat = (E / (1.0 - nu * nu)) * np.array([
                [1.0, nu, 0.0],
                [nu, 1.0, 0.0],
                [0.0, 0.0, (1.0 - nu) / 2.0],
            ])
            B_mat = element_b_matrix(grid.cell_size_mm)  # (3, 8) at element center
            DB = D_mat @ B_mat  # (3, 8)

            # Per-element pre-pass: compute σ_vm_e, σ_relaxed_e
            sigma_vm = np.zeros((grid.nely, grid.nelx))
            sigma_relaxed = np.zeros((grid.nely, grid.nelx))
            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    s = D_mat @ B_mat @ u_e  # (sigma_xx, sigma_yy, sigma_xy)
                    vm = float(np.sqrt(max(s[0]**2 - s[0]*s[1] + s[1]**2 + 3.0*s[2]**2, 0.0)))
                    sigma_vm[ej, ei] = vm
                    sigma_relaxed[ej, ei] = (density[ej, ei] ** q) * vm

            # S^(1-p) factor (guard near zero)
            eps_floor = 1e-12
            S_safe = S if S > eps_floor else eps_floor
            S_1mp = S_safe ** (1.0 - p_pnorm)

            # Outer scalar combining all loss-chain factors (excluding per-element pieces)
            # dL/dρ = 2*weight*V*(1/cap) * dS/dρ
            # dS/dρ = S^(1-p) * Σ_e σ_relaxed^(p-1) * dσ_relaxed/dρ
            # Per-element b-vector scale for u-path: coeff_e * (DB)^T * g_e
            #   coeff_e = 2*weight*V*(1/cap) * S^(1-p) * σ_relaxed_e^(p-1) * ρ_e^q
            outer_loss = 2.0 * term.weight * violation * (1.0 / cap) * S_1mp

            # Build global adjoint RHS vector b
            b_rhs = np.zeros(grid.n_dofs)
            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    vm_e = sigma_vm[ej, ei]
                    if vm_e < eps_floor:
                        continue
                    sr_e = sigma_relaxed[ej, ei]
                    sr_pm1 = sr_e ** (p_pnorm - 1.0)
                    rho_e = density[ej, ei]

                    # dσ_vm / d(s_x, s_y, s_xy) gradient vector
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    s = D_mat @ B_mat @ u_e
                    g_e = np.array([
                        (2.0 * s[0] - s[1]) / (2.0 * vm_e),
                        (2.0 * s[1] - s[0]) / (2.0 * vm_e),
                        3.0 * s[2] / vm_e,
                    ])

                    # element b contribution: coeff_e * DB^T * g_e  (length 8)
                    coeff_e = outer_loss * sr_pm1 * (rho_e ** q)
                    e_b = coeff_e * (DB.T @ g_e)  # (8,)
                    for k, d in enumerate(dofs):
                        b_rhs[d] += e_b[k]

            # Adjoint solve
            lam = _solve_adjoint(lc_name, b_rhs, "stress_pnorm")

            # Per-element sensitivity accumulation
            for ej in range(grid.nely):
                for ei in range(grid.nelx):
                    vm_e = sigma_vm[ej, ei]
                    sr_e = sigma_relaxed[ej, ei]
                    rho_e = density[ej, ei]
                    dofs = list(grid.element_dofs(ei, ej))
                    u_e = u[dofs]
                    lam_e = lam[dofs]

                    # u-flow contribution: -p_simp * ρ^(p_simp-1) * (E-Emin) * (λ_e^T Ke u_e)
                    dKe_factor = p * (rho_e ** (p - 1)) * E_minus_Emin
                    sens_u = -dKe_factor * float(lam_e @ Ke_unit @ u_e)
                    sens_phys[ej, ei] += sens_u

                    # Direct ρ contribution: outer_loss * σ_relaxed^(p-1) * q * ρ^(q-1) * σ_vm
                    if vm_e < eps_floor or rho_e < eps_floor:
                        continue
                    sr_pm1 = sr_e ** (p_pnorm - 1.0)
                    sens_direct = outer_loss * sr_pm1 * q * (rho_e ** (q - 1.0)) * vm_e
                    sens_phys[ej, ei] += sens_direct

        # Tasks 7+ add further branches here.

    # Backward chain: ρ_phys → ρ_proj → ρ_filt → ρ_design (same as V1)
    sens_proj = sens_phys.copy()
    for region in problem.fixed_solid_regions:
        sens_proj[grid.region_to_element_mask(region)] = 0.0
    for region in problem.fixed_void_regions:
        sens_proj[grid.region_to_element_mask(region)] = 0.0
    for region in problem.passive_solid_regions:
        sens_proj[grid.region_to_element_mask(region)] = 0.0

    if projection_beta > 0:
        from flexure_designer_next.density import heaviside_derivative
        dH = heaviside_derivative(rho_filt, projection_beta, projection_eta)
        sens_filt = sens_proj * dH
    else:
        sens_filt = sens_proj

    if filter_radius_mm > 0:
        from flexure_designer_next.density import helmholtz_filter
        sens_design = helmholtz_filter(sens_filt, grid, filter_radius_mm)
    else:
        sens_design = sens_filt

    return sens_design


def compute_loss_robust(
    density: np.ndarray,
    problem: MultiPortProblem,
    grid: Grid2D,
    *,
    compute_sensitivity: bool = True,
    simp_penalty: float = 3.0,
    e_min_ratio: float = 1e-9,
    filter_radius_mm: float = 0.0,
    projection_beta: float = 0.0,
    projection_eta: float = 0.5,
    robust_eta_low: float = 0.4,
    robust_eta_high: float = 0.6,
) -> V2AObjectiveResult:
    """Three-field robust wrapper. Calls compute_loss thrice (eta_high, eta_nominal, eta_low),
    returns the worst-loss field's result."""
    eroded = compute_loss(
        density, problem, grid, compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty, e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm, projection_beta=projection_beta,
        projection_eta=robust_eta_high,
    )
    nominal = compute_loss(
        density, problem, grid, compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty, e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm, projection_beta=projection_beta,
        projection_eta=projection_eta,
    )
    dilated = compute_loss(
        density, problem, grid, compute_sensitivity=compute_sensitivity,
        simp_penalty=simp_penalty, e_min_ratio=e_min_ratio,
        filter_radius_mm=filter_radius_mm, projection_beta=projection_beta,
        projection_eta=robust_eta_low,
    )
    losses = [eroded.loss, nominal.loss, dilated.loss]
    worst = (eroded, nominal, dilated)[int(np.argmax(losses))]
    worst_name = ("eroded", "nominal", "dilated")[int(np.argmax(losses))]
    components: dict[str, float] = {
        "eroded_loss": eroded.loss,
        "nominal_loss": nominal.loss,
        "dilated_loss": dilated.loss,
        "worst_field": worst_name,
    }
    # Per-η key metrics — flat, named, no nesting
    _ROBUST_WHITELIST = (
        "output_y_mean", "intermediate_y_mean",
        "v1_shim_max_stress_mpa",
        "output_tilt_to_stroke_ratio_rms",
        "output_tilt_to_stroke_ratio_raw",
        "intermediate_tilt_to_stroke_ratio_rms",
        "intermediate_tilt_to_stroke_ratio_raw",
    )
    for tag, run_result in (("eroded", eroded), ("nominal", nominal), ("dilated", dilated)):
        for k in _ROBUST_WHITELIST:
            if k in run_result.metrics:
                components[f"{tag}_{k}"] = float(run_result.metrics[k])
    return V2AObjectiveResult(
        loss=worst.loss,
        sensitivity=worst.sensitivity,
        components=components,
        metrics=dict(nominal.metrics),
    )


def _shim_v1_problem(problem: MultiPortProblem):
    """Adapt MultiPortProblem to V1's compute_metrics signature.

    compute_metrics(rho_phys, u, problem, grid) reads input_port, output_port,
    cross_coupling_max from problem. We synthesize a thin shim that exposes the
    minimum V1-style fields so we don't duplicate compute_metrics for V2(a).
    """
    @dataclass(frozen=True)
    class _Shim:
        input_port: object
        output_port: object
        cross_coupling_max: float
        plate_thickness_mm: float
        material: object
        target_stroke_mm: float
        stroke_band_pct: float
        max_input_force_n: float
        domain_width_mm: float
        domain_height_mm: float
    # Use the first load_case's first applied force as the V1-equivalent input
    first_lc = problem.load_cases[0]
    first_af = first_lc.applied_forces[0]
    port_lookup = {p.name: p for p in problem.ports}
    input_port = port_lookup[first_af.port]
    # Output port: heuristic — use the first port whose name contains "output"
    # or fall back to the input_port (V1-style colocation).
    output_candidates = [p for p in problem.ports if "output" in p.name.lower()]
    output_port = output_candidates[0] if output_candidates else input_port
    return _Shim(
        input_port=input_port,
        output_port=output_port,
        cross_coupling_max=0.01,  # default; not used for metric-only path
        plate_thickness_mm=problem.plate_thickness_mm,
        material=problem.material,
        target_stroke_mm=problem.target_stroke_mm,
        stroke_band_pct=10.0,
        max_input_force_n=first_af.force_n,
        domain_width_mm=problem.domain_width_mm,
        domain_height_mm=problem.domain_height_mm,
    )
