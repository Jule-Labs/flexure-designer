from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from flexure_designer.density_fea import (
    compliance_and_sensitivity,
    mutual_strain_energy_and_sensitivity,
    p_norm_stress,
    solve_static,
)
from flexure_designer.density_grid import (
    GridSpec,
    build_fixed_mask,
    extract_polygon,
    heaviside_derivative,
    heaviside_projection,
    helmholtz_filter,
    rasterize_polygon,
)

if TYPE_CHECKING:
    from shapely.geometry import Polygon

    from flexure_designer.encoding import Candidate
    from flexure_designer.spec import Spec


def oc_update(
    rho: np.ndarray,
    dc_drho: np.ndarray,
    volume_target: float,
    fixed_solid_mask: np.ndarray | None,
    fixed_void_mask: np.ndarray | None,
    move_limit: float = 0.2,
    eta: float = 0.5,
) -> np.ndarray:
    """OC update with bisection on Lagrange multiplier for volume constraint.

    Shifts mixed-sign sensitivities so all are negative before the bisection.
    Required for compliant-mechanism objectives (MSE) where positive-sensitivity
    cells otherwise hit the ratio floor unconditionally and shrink at
    move_limit per iteration, collapsing volume regardless of lambda. For
    pure-min-compliance the shift is a no-op (dc_drho already negative).
    """
    dc_max = float(np.max(dc_drho))
    if dc_max > -1e-12:
        dc_drho = dc_drho - dc_max - 1e-12
    l1, l2 = 1e-9, 1e9
    rho_lo = np.maximum(0.0, rho - move_limit)
    rho_hi = np.minimum(1.0, rho + move_limit)
    while (l2 - l1) / (l1 + l2) > 1e-3:
        lmid = 0.5 * (l1 + l2)
        ratio = np.maximum(-dc_drho / lmid, 1e-10)
        rho_new = np.clip(rho * np.power(ratio, eta), rho_lo, rho_hi)
        if fixed_solid_mask is not None:
            rho_new[fixed_solid_mask] = 1.0
        if fixed_void_mask is not None:
            rho_new[fixed_void_mask] = 0.0
        if rho_new.mean() > volume_target:
            l1 = lmid
        else:
            l2 = lmid
    return rho_new


def run_simp_loop(
    rho_init: np.ndarray,
    grid: GridSpec,
    fixed_dofs: list[int],
    f: np.ndarray | None = None,
    fixed_solid_mask: np.ndarray | None = None,
    fixed_void_mask: np.ndarray | None = None,
    E_0: float = 1.0,
    E_min: float = 1e-9,
    nu: float = 0.3,
    p: float = 3.0,
    volume_fraction: float = 0.5,
    r_min: float = 2.0,
    max_iter: int = 50,
    tol: float = 1e-3,
    density_tol: float | None = None,
    objective: str = "compliance",
    f_in: np.ndarray | None = None,
    f_d: np.ndarray | None = None,
    output_spring_k: float = 0.0,
    output_spring_adaptive: bool = False,
    output_spring_target_disp: float | None = None,
    output_spring_eta: float = 0.5,
    return_k_history: bool = False,
    use_heaviside: bool = False,
    beta_init: float = 1.0,
    beta_max: float = 64.0,
    beta_continuation_factor: float = 1.5,
    beta_continuation_every: int = 20,
    heaviside_eta: float = 0.5,
    compute_final_stress: bool = False,
    stress_p_norm: float = 8.0,
) -> tuple[np.ndarray, list[float]] | tuple[np.ndarray, list[float], list[float]] | tuple[np.ndarray, list[float], float] | tuple[np.ndarray, list[float], list[float], float]:
    """SIMP/OC loop with selectable objective.

    objective:
        - "compliance" (default): single load case ``f``; minimize ``c = u^T f``.
        - "mse": two load cases ``f_in`` (input force) and ``f_d`` (dummy load
          in the desired output direction); maximize ``MSE = f_d^T u_in``
          (Sigmund 1997 mutual strain energy for compliant mechanisms).

    History contains the *signed* objective value at each iteration (compliance
    for compliance mode; MSE for mse mode — i.e. the actual quantity being
    optimized, not the loop-internal minimization sign).

    ``output_spring_k`` is the Liu 2020 fixed output-spring stiffness; it is
    only meaningful for the ``"mse"`` objective and is silently ignored for
    ``"compliance"`` (single load case has no output port to augment).

    Adaptive output spring (Liu 2020 §3.2):
        When ``output_spring_adaptive=True`` and ``objective="mse"``, the
        spring stiffness updates each iteration as

            k_new = k_old * max(|u_out_actual| / |u_out_target|, 1e-6) ** eta

        where ``u_out_actual`` is the input-load output displacement at the
        DOF where ``f_d`` is non-zero (first such DOF if multiple). The
        update is clamped to ``[1e-9, 1e6]`` for stability.

        ``output_spring_target_disp`` is required when adaptive is enabled.
        ``output_spring_eta`` (default 0.5) controls adaptation rate; smaller
        values are slower but more stable.

    If ``return_k_history=True`` and the adaptive scheme is active, returns
    ``(rho, history, k_history)``; otherwise returns ``(rho, history)``.

    Heaviside projection (Wang/Lazarov/Sigmund 2011, opt-in via
    ``use_heaviside=True``):
        Inserts a smoothed-step projection ``rho_bar = H_beta(rho_tilde)``
        between the Helmholtz density filter and the FEA, with sensitivity
        chain rule ``dC/d(rho_tilde) = dC/d(rho_bar) * H'_beta(rho_tilde)``.
        ``beta`` is multiplied by ``beta_continuation_factor`` every
        ``beta_continuation_every`` iterations until it caps at
        ``beta_max``. The optimizer first sees a near-identity projection
        (smooth, easy to find a good gray solution) and progressively
        sharpens until the design is binary by construction. Default
        schedule (1 -> 64 by ×1.5 every 20 iters) follows the textbook
        recommendation. Sensitivity is filtered by the same Helmholtz
        filter as the no-projection path. ``heaviside_eta`` (default 0.5)
        is the projection center and is rarely changed.

    Convergence detection:
        Two early-stop checks combined with logical OR:

        1. **Relative-objective tolerance** (existing): stop when
           ``|prev_obj - obj| / max(|prev_obj|, eps) < tol``. Works well for
           min-compliance where ``obj`` settles monotonically.
        2. **Topology-change tolerance** (``density_tol``): stop when
           ``max(|rho - rho_prev|) < density_tol``. Directly measures whether
           the design has stopped evolving regardless of objective scale or
           sign behavior. Required for mixed-sign objectives like MSE where
           the relative-objective ratio persistently sits above ``tol`` due to
           OC bisection oscillations even after the topology has settled.

        For ``objective="mse"``, ``density_tol`` defaults to ``1e-2`` (enables
        the topology check) so MSE runs early-stop when the design stabilizes;
        for ``objective="compliance"`` it remains ``None`` (topology check
        disabled) to preserve the existing MBB benchmark's iteration count.
        Pass an explicit ``density_tol`` to override either default.
    """
    if objective == "compliance":
        if f is None:
            raise ValueError("compliance objective requires f")
        if output_spring_adaptive:
            raise ValueError(
                "output_spring_adaptive is only meaningful for objective='mse'"
            )

        def eval_objective(
            r: np.ndarray, k_out: float
        ) -> tuple[float, np.ndarray, np.ndarray | None]:
            c, dc = compliance_and_sensitivity(
                r, grid, fixed_dofs, f, E_0=E_0, E_min=E_min, nu=nu, p=p,
            )
            return c, dc, None
    elif objective == "mse":
        if f_in is None or f_d is None:
            raise ValueError("mse objective requires f_in and f_d")
        if output_spring_adaptive and output_spring_target_disp is None:
            raise ValueError(
                "output_spring_adaptive=True requires output_spring_target_disp"
            )

        # Identify the output DOF for adaptive purposes: first non-zero entry
        # in f_d (matches the convention used by the fixed-spring path).
        _out_dofs = np.where(f_d != 0.0)[0]
        out_dof_for_adapt: int | None = (
            int(_out_dofs[0]) if len(_out_dofs) > 0 else None
        )

        # Negate so the rest of the loop minimizes -MSE, allowing reuse of
        # the existing OC structure (which expects minimization semantics).
        def eval_objective(
            r: np.ndarray, k_out: float
        ) -> tuple[float, np.ndarray, np.ndarray | None]:
            from flexure_designer.density_fea import (
                _node_dofs as _nd,  # noqa: F401  (kept import grouped)
            )
            # Reproduce the FEA solve here so we can extract u_in[out_dof].
            # This duplicates a small amount of work with
            # mutual_strain_energy_and_sensitivity, but keeping the helper's
            # signature stable avoids ripple changes.
            mse, dmse, u_in_full = _mse_and_u_in(
                r, grid, fixed_dofs, f_in, f_d,
                E_0=E_0, E_min=E_min, nu=nu, p=p,
                output_spring_k=k_out,
            )
            return -mse, -dmse, u_in_full
    else:
        raise ValueError(f"Unknown objective {objective!r}")

    # Default the topology-change check on for MSE only (its rel-obj signal
    # persistently sits above any reasonable tol due to OC oscillations).
    # Compliance keeps the legacy rel-obj-only behavior so MBB iteration counts
    # are unchanged.
    if density_tol is None and objective == "mse":
        density_tol = 1e-2

    rho = rho_init.copy()
    if fixed_solid_mask is not None:
        rho[fixed_solid_mask] = 1.0
    if fixed_void_mask is not None:
        rho[fixed_void_mask] = 0.0
    history: list[float] = []
    k_history: list[float] = []
    prev_obj = float("inf")
    k_out = float(output_spring_k) if output_spring_k != 0.0 else (
        1e-3 if output_spring_adaptive else 0.0
    )
    K_OUT_LO = 1e-9
    K_OUT_HI = 1e6
    beta = float(beta_init)
    for it in range(max_iter):
        rho_filt = helmholtz_filter(rho, grid, r_min=r_min)
        # Three-field chain: rho -> Helmholtz filter -> rho_tilde ->
        # Heaviside projection -> rho_bar -> FEA. Sensitivity pulls in
        # H'(rho_tilde), then a second Helmholtz filter on the sensitivity.
        if use_heaviside:
            rho_proj = heaviside_projection(rho_filt, beta, eta=heaviside_eta)
            objval, dobj, u_in_full = eval_objective(rho_proj, k_out)
            dobj = dobj * heaviside_derivative(rho_filt, beta, eta=heaviside_eta)
        else:
            objval, dobj, u_in_full = eval_objective(rho_filt, k_out)
        # Log the actual signed objective (compliance is itself; for MSE,
        # eval_objective returns -mse so negate again to recover real MSE).
        history.append(-objval if objective == "mse" else objval)
        if output_spring_adaptive:
            k_history.append(k_out)
        dobj_filt = helmholtz_filter(dobj, grid, r_min=r_min)
        rho_prev = rho
        rho = oc_update(
            rho, dobj_filt, volume_target=volume_fraction,
            fixed_solid_mask=fixed_solid_mask, fixed_void_mask=fixed_void_mask,
        )
        if (
            output_spring_adaptive
            and objective == "mse"
            and u_in_full is not None
            and out_dof_for_adapt is not None
            and output_spring_target_disp is not None
        ):
            u_out_actual = float(u_in_full[out_dof_for_adapt])
            target = abs(float(output_spring_target_disp))
            ratio = max(abs(u_out_actual) / max(target, 1e-30), 1e-6)
            k_new = k_out * (ratio ** float(output_spring_eta))
            k_out = float(np.clip(k_new, K_OUT_LO, K_OUT_HI))
        rel_change = abs(prev_obj - objval) / max(abs(prev_obj), 1e-12)
        topo_change = float(np.max(np.abs(rho - rho_prev)))
        # When β-continuation is active and β has not yet reached β_max,
        # suppress the early-stop checks: the projected design is *expected*
        # to be quasi-stationary at any single β step, but each β bump
        # restarts the topology evolution. Only allow early-stop after β
        # has saturated.
        beta_climbing = use_heaviside and beta < beta_max
        if not beta_climbing:
            if rel_change < tol:
                break
            if density_tol is not None and topo_change < density_tol:
                break
        prev_obj = objval
        # β-continuation: increase projection sharpness on the prescribed
        # cadence. Only after at least one iteration so the first projected
        # state is solved at beta_init.
        if (
            use_heaviside
            and beta_continuation_every > 0
            and (it + 1) % beta_continuation_every == 0
        ):
            beta = float(min(beta * beta_continuation_factor, beta_max))
    final_stress: float | None = None
    if compute_final_stress:
        # Measurement-only stress computation (Zhao & Wang 2023). Solves
        # K u = f under the input load on the final design and aggregates
        # per-cell von Mises stress via p-norm. v0 reports this as a *signal*
        # only; the OC update and projection are not modified. Stress-adjoint
        # sensitivity for constrained optimization is v1.
        if objective == "compliance":
            stress_load = f
        else:
            stress_load = f_in
        # Use the final unprojected ρ (the same field run_simp_loop returns)
        # so the reported stress matches what the caller can re-derive.
        u_final, _ = solve_static(
            rho, grid, fixed_dofs, stress_load,
            E_0=E_0, E_min=E_min, nu=nu, p=p,
        )
        final_stress = p_norm_stress(
            rho, u_final, grid,
            E_0=E_0, E_min=E_min, nu=nu, p_simp=p, p_norm=stress_p_norm,
        )
    if return_k_history:
        if compute_final_stress:
            return rho, history, k_history, final_stress  # type: ignore[return-value]
        return rho, history, k_history
    if compute_final_stress:
        return rho, history, final_stress  # type: ignore[return-value]
    return rho, history


def _mse_and_u_in(
    rho: np.ndarray,
    grid: GridSpec,
    fixed_dofs: list[int],
    f_in: np.ndarray,
    f_d: np.ndarray,
    E_0: float,
    E_min: float,
    nu: float,
    p: float,
    output_spring_k: float,
) -> tuple[float, np.ndarray, np.ndarray]:
    """Inline duplicate of ``mutual_strain_energy_and_sensitivity`` that also
    returns ``u_in`` (the full nodal displacement vector under the input load),
    needed by the adaptive output-spring update.

    Kept here (rather than refactoring the FEA helper) to avoid changing the
    public signature of ``mutual_strain_energy_and_sensitivity``.
    """
    import scipy.sparse as sp
    import scipy.sparse.linalg

    from flexure_designer.density_fea import (
        assemble_K,
        dof_map,
        _element_dofs,
        quad4_element_K,
    )

    K = assemble_K(rho, grid, E_0=E_0, E_min=E_min, nu=nu, p=p)
    n_dof = K.shape[0]
    if output_spring_k != 0.0:
        out_dofs = np.where(f_d != 0.0)[0]
        if len(out_dofs) > 0:
            diag = np.zeros(n_dof)
            diag[out_dofs] = output_spring_k
            K = K + sp.diags(diag, format="csr")
    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_dofs] = False
    free = np.where(free_mask)[0]
    K_ff = K[free][:, free].tocsc()
    u_in = np.zeros(n_dof)
    u_d = np.zeros(n_dof)
    u_in[free] = sp.linalg.spsolve(K_ff, f_in[free])
    u_d[free] = sp.linalg.spsolve(K_ff, f_d[free])
    mse = float(f_d @ u_in)
    K_base = quad4_element_K(E=1.0, nu=nu, cell_size=grid.cell_size)
    n_nodes_x, _ = dof_map(grid)
    dmse = np.zeros_like(rho)
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            edofs = _element_dofs(ei, ej, n_nodes_x)
            ud_e = u_d[edofs]
            uin_e = u_in[edofs]
            ke = ud_e @ (K_base @ uin_e)
            dmse[ej, ei] = -p * (rho[ej, ei] ** (p - 1)) * (E_0 - E_min) * ke
    return mse, dmse, u_in


# ---------------------------------------------------------------------------
# Candidate-level entry point (Task 8)
# ---------------------------------------------------------------------------


# Map intended_dof literal to a unit force vector in the (x, y) plane.
# theta_z (rotational DOF) doesn't have a clean linear-force translation in
# this v0; we fall back to +y so the polish at least runs end-to-end. v1
# should add a moment formulation.
_DOF_TO_FORCE: dict[str, tuple[float, float]] = {
    "x": (1.0, 0.0),
    "y": (0.0, 1.0),
    "theta_z": (0.0, 1.0),
}


def _input_polygon(candidate: "Candidate", spec: "Spec") -> "Polygon":
    """Recover the candidate's solid polygon by applying its cuts to the plate.

    The plan referred to ``candidate.solid_polygon`` but ``Candidate`` in this
    codebase holds ``cuts`` only — the polygon is computed via
    :func:`flexure_designer.geometry.realize_candidate`.
    """
    from flexure_designer.geometry import realize_candidate

    return realize_candidate(candidate, spec)


def _build_output_force(spec: "Spec", grid: GridSpec) -> np.ndarray:
    """Distribute a unit force across nodes of moving-platform cells.

    The plan referred to ``spec.regions.output.force_direction`` — neither
    ``regions.output`` nor ``force_direction`` exist on the Spec model. The
    moving platform plays the same role (it's the body the actuator pushes),
    and the force direction is derived from ``spec.motion.intended_dof``.
    """
    return _build_region_force(
        spec, grid, region_name="moving_platform", dof=spec.motion.intended_dof
    )


def _build_region_force(
    spec: "Spec",
    grid: GridSpec,
    region_name: str,
    dof: str,
) -> np.ndarray:
    """Distribute a unit force across nodes of cells covered by ``region_name``.

    Generalised version of :func:`_build_output_force` for MSE wiring: the
    same per-cell node-distribution logic, but the region and DOF are
    parameterised so callers can build either an *input* force at
    ``actuator_pad`` (in the actuator's DOF) or a *dummy* unit load at
    ``moving_platform`` (in the intended-output DOF).
    """
    from flexure_designer.geometry import region_polygon

    n_nodes_x = grid.nx + 1
    n_nodes_y = grid.ny + 1
    f = np.zeros(2 * n_nodes_x * n_nodes_y)

    poly = region_polygon(spec, region_name)
    mask = build_fixed_mask(grid, [poly])
    cells = np.argwhere(mask)
    if len(cells) == 0:
        return f

    direction = _DOF_TO_FORCE.get(dof, (0.0, 1.0))
    fx, fy = direction
    norm = (fx * fx + fy * fy) ** 0.5
    if norm == 0.0:
        return f
    fx /= norm
    fy /= norm

    n_cells = len(cells)
    for ej, ei in cells:
        for di, dj in [(0, 0), (1, 0), (0, 1), (1, 1)]:
            ni, nj = int(ei) + di, int(ej) + dj
            node_idx = nj * n_nodes_x + ni
            f[2 * node_idx] += fx / (4 * n_cells)
            f[2 * node_idx + 1] += fy / (4 * n_cells)
    return f


def polish_density(
    candidate: "Candidate",
    spec: "Spec",
    max_iter: int = 50,
    cell_size: float | None = None,
    objective: str = "compliance",
) -> "Candidate":
    """SIMP polish on a uniform grid covering the candidate's bounding box.

    Workflow:

    1. Realize the candidate's polygon via :func:`realize_candidate`.
    2. Build a grid over the polygon's bounding box.
    3. Rasterize the polygon onto the grid as the initial density field.
    4. Pin the fixed-mount and moving-platform regions to ρ=1 (fixed-solid mask).
    5. Apply Dirichlet (fully-fixed) BCs to all DOFs of nodes touching a
       fixed-mount cell.
    6. For ``objective="compliance"`` (default): apply a single unit force at
       moving-platform nodes in the intended-DOF direction; minimise structural
       compliance ``c = uᵀ f``. For ``objective="mse"``: apply two load cases —
       ``f_in`` at the actuator-pad in ``motion.actuator_dof``, and ``f_d`` at
       the moving-platform in ``motion.intended_dof`` — and maximise the
       Sigmund-1997 mutual strain energy. The MSE branch is the canonical
       compliant-mechanism objective; compliance is retained for back-compat
       with the original v0 wiring (the synthetic 80×40 benchmark also runs
       the MSE branch directly via ``run_simp_loop``).
    7. Run the SIMP/OC loop preserving the rasterized volume fraction.
    8. Re-extract a polygon via marching squares and attach it to a new
       Candidate as ``_polished_polygon`` (a runtime attribute — Candidate's
       cut-set encoding doesn't admit arbitrary polygons).

    Convention for MSE port identification (see also ``polish_manufacturing.
    _bc_indices``): the actuator_pad region is the *input* port (``f_in``
    direction = ``motion.actuator_dof``, defaulting to ``intended_dof`` when
    not set — see ``Motion._default_actuator_dof``); the moving_platform
    region is the *output* port (``f_d`` direction = ``motion.intended_dof``).

    Returns the input ``candidate`` unmodified if extraction fails, so callers
    can treat the function as monotonic in "no worse than input".
    """
    poly = _input_polygon(candidate, spec)
    if poly.is_empty:
        return candidate

    bounds = poly.bounds  # (minx, miny, maxx, maxy)
    if cell_size is None:
        cell_size = max(spec.fab.min_web_thickness * 0.5, 0.5)
    grid = GridSpec(
        x_min=bounds[0],
        x_max=bounds[2],
        y_min=bounds[1],
        y_max=bounds[3],
        cell_size=cell_size,
    )
    if grid.nx < 2 or grid.ny < 2:
        return candidate

    rho_init = rasterize_polygon(poly, grid)
    if rho_init.sum() == 0:
        return candidate

    # Fixed-solid mask: anchor (fixed_mount) + output (moving_platform). Both
    # must remain solid for the FEA to have a sensible load path.
    from flexure_designer.geometry import region_polygon

    anchor_poly = region_polygon(spec, "fixed_mount")
    output_poly = region_polygon(spec, "moving_platform")
    fixed_solid_mask = build_fixed_mask(grid, [anchor_poly, output_poly])

    # Dirichlet DOFs: every node of every cell whose centroid is in the anchor.
    anchor_mask = build_fixed_mask(grid, [anchor_poly])
    n_nodes_x = grid.nx + 1
    fixed_dofs_set: set[int] = set()
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            if anchor_mask[ej, ei]:
                for di, dj in [(0, 0), (1, 0), (0, 1), (1, 1)]:
                    ni, nj = ei + di, ej + dj
                    node_idx = nj * n_nodes_x + ni
                    fixed_dofs_set.add(2 * node_idx)
                    fixed_dofs_set.add(2 * node_idx + 1)
    fixed_dofs = sorted(fixed_dofs_set)
    if not fixed_dofs:
        return candidate

    # Material: spec.plate.material (MPa = GPa * 1000) for compatibility with
    # mm-based grid geometry (matches analysis.py convention). E_min is set
    # 1e-6 of E_0 per Sigmund 99 line code convention.
    E_0 = float(spec.plate.material.young_modulus_gpa) * 1000.0
    nu = float(spec.plate.material.poisson_ratio)
    E_min = E_0 * 1e-6

    if objective == "compliance":
        # Force vector at the output region.
        f = _build_output_force(spec, grid)
        if not np.any(f):
            return candidate
        rho_final, _ = run_simp_loop(
            rho_init=rho_init,
            grid=grid,
            fixed_dofs=fixed_dofs,
            f=f,
            fixed_solid_mask=fixed_solid_mask,
            fixed_void_mask=None,
            E_0=E_0,
            E_min=E_min,
            nu=nu,
            p=3.0,
            volume_fraction=float(rho_init.mean()),
            r_min=max(2.0, cell_size * 4.0),
            max_iter=max_iter,
        )
    elif objective == "mse":
        # Two-load-case wiring per Sigmund 1997: input force at the actuator
        # pad in the actuator's DOF, dummy unit load at the moving platform in
        # the intended-output DOF. ``actuator_dof`` defaults to
        # ``intended_dof`` (see ``Motion._default_actuator_dof``), so for
        # non-amplifier specs both ports use the same direction.
        actuator_dof = (
            spec.motion.actuator_dof
            if spec.motion.actuator_dof is not None
            else spec.motion.intended_dof
        )
        f_in = _build_region_force(
            spec, grid, region_name="actuator_pad", dof=actuator_dof
        )
        f_d = _build_region_force(
            spec, grid, region_name="moving_platform", dof=spec.motion.intended_dof
        )
        if not np.any(f_in) or not np.any(f_d):
            # Either region didn't intersect any grid cell (e.g. cell_size
            # coarser than the region). Fall back to returning the candidate
            # unmodified rather than running a degenerate MSE solve.
            return candidate
        rho_final, _ = run_simp_loop(
            rho_init=rho_init,
            grid=grid,
            fixed_dofs=fixed_dofs,
            f_in=f_in,
            f_d=f_d,
            fixed_solid_mask=fixed_solid_mask,
            fixed_void_mask=None,
            E_0=E_0,
            E_min=E_min,
            nu=nu,
            p=3.0,
            volume_fraction=float(rho_init.mean()),
            r_min=max(2.0, cell_size * 4.0),
            max_iter=max_iter,
            objective="mse",
        )
    else:
        raise ValueError(
            f"polish_density: unknown objective {objective!r} "
            "(expected 'compliance' or 'mse')"
        )

    new_poly = extract_polygon(rho_final, grid, threshold=0.5)
    if new_poly is None:
        return candidate

    # Candidate is a non-frozen dataclass with no polygon field, and there is
    # no inverse mapping from arbitrary polygons back to a (Slot, Hole) cut-set
    # in v0. We attach the polished polygon as a runtime attribute on a copy
    # of the candidate so callers (tests, exporters) can pick it up without
    # us being forced to extend the Candidate schema.
    import copy as _copy

    polished = _copy.deepcopy(candidate)
    polished._polished_polygon = new_poly  # type: ignore[attr-defined]
    return polished
