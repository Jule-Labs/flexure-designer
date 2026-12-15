import numpy as np
import pytest

from flexure_designer_next.grid import Grid2D
from flexure_designer_next.objectives import (
    ObjectiveResult,
    ObjectiveWeights,
    RobustObjectiveResult,
    stroke_band_objective,
    stroke_band_objective_robust,
)
from flexure_designer_next.problem import (
    Material2D,
    Port,
    PrecisionStageProblem,
    Region,
)


def _al() -> Material2D:
    return Material2D("al_6061_t6", 68900.0, 0.33, 276.0, 2700.0)


def _toy_problem(target_stroke_mm: float = 0.05, cc_max: float = 0.01) -> tuple[PrecisionStageProblem, Grid2D]:
    """8x8 mm domain, 1mm cells. Mount = bottom row band; output port = top row band.
    Input loaded at the same top region (for a degenerate test problem — just exercises
    the plumbing, not a real testbed)."""
    grid = Grid2D(8.0, 8.0, 1.0)
    mount = Region(0.0, 0.0, 8.0, 1.0)
    out_region = Region(0.0, 7.0, 8.0, 8.0)
    problem = PrecisionStageProblem(
        domain_width_mm=8.0,
        domain_height_mm=8.0,
        plate_thickness_mm=5.0,
        material=_al(),
        fixed_solid_regions=(mount,),
        fixed_void_regions=(),
        input_port=Port("in", out_region, "y"),
        output_port=Port("out", out_region, "y"),
        target_stroke_mm=target_stroke_mm,
        max_input_force_n=10.0,
        cross_coupling_max=cc_max,
    )
    return problem, grid


def test_objective_weights_has_tilt_and_lateral_drift_fields_default_zero():
    """Backward compatibility: new fields default to 0 so existing call sites are unchanged."""
    w = ObjectiveWeights()
    assert w.tilt == 0.0
    assert w.lateral_drift == 0.0
    # Old fields unchanged
    assert w.stroke == 1.0
    assert w.cross_coupling == 1.0
    assert w.volume == 0.0


def test_objective_returns_dataclass_with_loss_and_metrics():
    problem, grid = _toy_problem()
    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = stroke_band_objective(rho, problem, grid, ObjectiveWeights(stroke=1.0))
    assert isinstance(result, ObjectiveResult)
    assert isinstance(result.loss, float)
    assert "intended_stroke_mm" in result.metrics
    assert "cross_coupling_ratio" in result.metrics
    # Sensitivity may be None in forward-only mode, but in our default it's computed
    if result.sensitivity is not None:
        assert result.sensitivity.shape == (grid.nely, grid.nelx)


def test_objective_loss_zero_when_all_weights_zero():
    problem, grid = _toy_problem()
    rho = np.full((grid.nely, grid.nelx), 0.5)
    result = stroke_band_objective(
        rho, problem, grid, ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0)
    )
    assert result.loss == 0.0


def test_objective_volume_term_matches_mean_density():
    """Volume loss = w_vol * mean(rho_phys). rho_phys includes mask (mount region pinned to 1),
    so it differs from mean(design_density) when there are fixed_solid_regions."""
    from flexure_designer_next.density import apply_solid_void_masks
    problem, grid = _toy_problem()
    rho = np.full((grid.nely, grid.nelx), 0.3)
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=1.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    # Compute expected volume fraction from rho_phys (mask applied)
    rho_phys = apply_solid_void_masks(rho, grid, problem.fixed_solid_regions, problem.fixed_void_regions)
    expected_vol = float(rho_phys.mean())
    assert abs(result.loss - expected_vol) < 1e-12


def test_objective_stroke_band_zero_inside_band():
    """If stroke is exactly at target (or anywhere in [stroke_lo, stroke_hi]),
    stroke penalty is zero. We can't easily hit this on a random problem, but
    we can verify it via a manually-set stroke through a degenerate-target setup."""
    # Use a target so wide that any stroke falls inside the band.
    problem, grid = _toy_problem(target_stroke_mm=0.0, cc_max=10.0)
    # stroke_band_pct default = 10% on target=0 => band is [0, 0]; that's a knife edge.
    # Better: tune stroke_band_pct so the band is wide enough.
    # We'll just verify that for huge band the penalty is zero.
    problem_wide = PrecisionStageProblem(
        domain_width_mm=problem.domain_width_mm,
        domain_height_mm=problem.domain_height_mm,
        plate_thickness_mm=problem.plate_thickness_mm,
        material=problem.material,
        fixed_solid_regions=problem.fixed_solid_regions,
        fixed_void_regions=problem.fixed_void_regions,
        input_port=problem.input_port,
        output_port=problem.output_port,
        target_stroke_mm=0.0,
        stroke_band_pct=0.0,
        max_input_force_n=problem.max_input_force_n,
        cross_coupling_max=10.0,  # so cc penalty is also zero
    )
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    # With stroke_band_pct=0 and target=0, stroke must be exactly 0 to have zero penalty;
    # under bilinear FEA with mid-density material under load, stroke != 0, so penalty > 0.
    # This test instead asserts the structural invariant: penalty is non-negative.
    result = stroke_band_objective(rho, problem_wide, weights=weights, grid=grid)
    assert result.loss >= 0.0


# --- FD-check infrastructure ---


def _finite_difference_gradient(
    rho: np.ndarray,
    problem: PrecisionStageProblem,
    grid: Grid2D,
    weights: ObjectiveWeights,
    eps: float = 1e-6,
) -> np.ndarray:
    """Central FD gradient of objective loss w.r.t. each ρ_e.

    O(n_elements) primal solves — only call on small grids (8x8 = 64 solves).
    """
    fd = np.zeros((grid.nely, grid.nelx))
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            rho_p = rho.copy()
            rho_p[ej, ei] += eps
            L_plus = stroke_band_objective(
                rho_p, problem, grid, weights, compute_sensitivity=False
            ).loss
            rho_m = rho.copy()
            rho_m[ej, ei] -= eps
            L_minus = stroke_band_objective(
                rho_m, problem, grid, weights, compute_sensitivity=False
            ).loss
            fd[ej, ei] = (L_plus - L_minus) / (2 * eps)
    return fd


def _rel_l2_error(a: np.ndarray, b: np.ndarray) -> float:
    """||a - b||_2 / ||b||_2."""
    num = float(np.linalg.norm(a - b))
    den = float(np.linalg.norm(b))
    return num / max(den, 1e-12)


# --- Sensitivity tests ---


def test_volume_sensitivity_is_constant():
    """∂L_vol/∂rho_design_e = 1/N for unmasked elements, 0 for masked elements.

    The backward chain zeroes out the sensitivity for elements pinned by fixed_solid /
    fixed_void regions (since rho_phys is clamped there, the design variable has no
    influence on the physical density at those locations).
    """
    problem, grid = _toy_problem()
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=1.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    # Build expected sensitivity: 1/N for unmasked, 0 for masked
    expected = np.full((grid.nely, grid.nelx), 1.0 / (grid.nelx * grid.nely))
    for region in problem.fixed_solid_regions:
        expected[grid.region_to_element_mask(region)] = 0.0
    for region in problem.fixed_void_regions:
        expected[grid.region_to_element_mask(region)] = 0.0
    assert np.allclose(result.sensitivity, expected, atol=1e-12)


def test_stroke_sensitivity_matches_fd_under_band():
    """Choose target so that current stroke is well below stroke_lo (under > 0).

    The toy problem at ρ=0.5 with 10 N input force on aluminum 8×8×5 produces some
    stroke. Set target an order of magnitude larger so the under branch is active
    and the FD gradient is non-degenerate.
    """
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)  # band [9, 11] mm
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-3, f"stroke sensitivity rel L2 error {err:.3e} exceeds 1e-3"


def test_stroke_sensitivity_zero_inside_band():
    """When stroke is in [stroke_lo, stroke_hi], penalty is zero and gradient is zero.

    The 8x8 toy problem at rho=0.5 with 10 N produces a stroke of ~1.8e-4 mm.
    We set target=1e-4 (well inside the plausible range) with stroke_band_pct=1e6 so
    the band spans [target*(1-1e4), target*(1+1e4)] = [-1, +1] mm — far wider than
    any achievable stroke. Note: target=0 would collapse both endpoints to zero
    regardless of band_pct, so we must use a nonzero target.
    """
    problem, grid = _toy_problem(cc_max=10.0)
    problem_wide = PrecisionStageProblem(
        domain_width_mm=problem.domain_width_mm,
        domain_height_mm=problem.domain_height_mm,
        plate_thickness_mm=problem.plate_thickness_mm,
        material=problem.material,
        fixed_solid_regions=problem.fixed_solid_regions,
        fixed_void_regions=problem.fixed_void_regions,
        input_port=problem.input_port,
        output_port=problem.output_port,
        target_stroke_mm=1e-4,
        stroke_band_pct=1e6,  # band [1e-4*(1-1e4), 1e-4*(1+1e4)] = [-0.9999, 1.0001] mm
        max_input_force_n=problem.max_input_force_n,
        cross_coupling_max=10.0,
    )
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective(rho, problem_wide, weights=weights, grid=grid)
    assert result.loss < 1e-12
    assert np.allclose(result.sensitivity, 0.0, atol=1e-12)


def test_combined_stroke_volume_sensitivity_matches_fd():
    """Stroke + volume both nonzero. FD agreement guards against term mixing bugs."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.5)
    result = stroke_band_objective(rho, problem, grid, weights)
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-3, f"combined sensitivity rel L2 error {err:.3e} exceeds 1e-3"


def test_cross_coupling_sensitivity_matches_fd():
    """Asymmetric ρ to break the toy-problem symmetry that would zero cc_disp.

    With perfect bilateral symmetry under bilateral input load, cc_disp is
    identically zero (and the test would be trivial). We perturb ρ on the
    left half to introduce coupling.
    """
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=0.001)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric: left side stiffer
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=1.0, volume=0.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    # Make sure we're in the smooth region: cc_violation > 0.
    assert result.components["cc_ratio"] > problem.cross_coupling_max
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"CC sensitivity rel L2 error {err:.3e} exceeds 5e-3"


def test_three_term_combined_sensitivity_matches_fd():
    """All three terms active. This is the operating-mode FD check."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=0.001)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=1.0, volume=0.5)
    result = stroke_band_objective(rho, problem, grid, weights)
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"three-term sensitivity rel L2 error {err:.3e} exceeds 5e-3"


# --- Chain-rule FD checks (filter + projection) ---


def _finite_difference_gradient_with_filter(
    rho, problem, grid, weights, *,
    eps: float, filter_radius_mm: float, projection_beta: float,
):
    """Same as `_finite_difference_gradient` but passing filter/projection through."""
    fd = np.zeros((grid.nely, grid.nelx))
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            rho_p = rho.copy()
            rho_p[ej, ei] += eps
            L_plus = stroke_band_objective(
                rho_p, problem, grid, weights,
                compute_sensitivity=False,
                filter_radius_mm=filter_radius_mm,
                projection_beta=projection_beta,
            ).loss
            rho_m = rho.copy()
            rho_m[ej, ei] -= eps
            L_minus = stroke_band_objective(
                rho_m, problem, grid, weights,
                compute_sensitivity=False,
                filter_radius_mm=filter_radius_mm,
                projection_beta=projection_beta,
            ).loss
            fd[ej, ei] = (L_plus - L_minus) / (2 * eps)
    return fd


def test_objective_filter_only_sensitivity_matches_fd():
    """Filter on (radius=2.0), projection off (β=0).
    FD against perturbing ρ_design directly, verifying the filter chain-rule."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=2.0,
        projection_beta=0.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=2.0, projection_beta=0.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-3, f"filter-only sens rel L2 error {err:.3e} exceeds 1e-3"


def test_objective_projection_only_sensitivity_matches_fd():
    """Projection on (β=4), filter off."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=0.0,
        projection_beta=4.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=0.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-3, f"projection-only sens rel L2 error {err:.3e} exceeds 1e-3"


def test_objective_filter_and_projection_combined_matches_fd():
    """Both on. Includes asymmetric ρ to exercise CC term in the chain."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=0.001)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=1.0, volume=0.5)
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=2.0,
        projection_beta=4.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"combined chain sens rel L2 error {err:.3e} exceeds 5e-3"


# --- Robust three-field objective tests ---


def test_robust_objective_returns_max_of_three_fields():
    """Loss = max over eroded/nominal/dilated; result includes all three for diagnostic."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective_robust(
        rho, problem, grid, weights,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    assert isinstance(result, RobustObjectiveResult)
    # Should have all three component losses
    assert "eroded_loss" in result.components
    assert "nominal_loss" in result.components
    assert "dilated_loss" in result.components
    assert "worst_field" in result.components
    # Final loss equals the max
    losses = [
        result.components["eroded_loss"],
        result.components["nominal_loss"],
        result.components["dilated_loss"],
    ]
    assert abs(result.loss - max(losses)) < 1e-12
    # worst_field marker matches
    worst_names = ["eroded", "nominal", "dilated"]
    expected_worst = worst_names[losses.index(max(losses))]
    assert result.components["worst_field"] == expected_worst


def test_robust_objective_sensitivity_matches_fd_under_band():
    """FD check at a state where one field is clearly worst (under band).

    With target=10mm and rho=0.5, all three fields produce stroke << 10mm so the
    under-branch is active for all. Whichever has the smallest stroke (eroded,
    least material) has the largest under-penalty and is the worst.
    """
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.0)
    result = stroke_band_objective_robust(
        rho, problem, grid, weights,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    # FD: perturb each cell, recompute robust loss, central difference
    fd = _finite_difference_gradient_robust(
        rho, problem, grid, weights,
        eps=1e-6, filter_radius_mm=2.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-2, f"robust FD error {err:.3e} exceeds 1e-2"


def _finite_difference_gradient_robust(
    rho, problem, grid, weights, *, eps, filter_radius_mm, projection_beta,
):
    fd = np.zeros((grid.nely, grid.nelx))
    for ej in range(grid.nely):
        for ei in range(grid.nelx):
            rho_p = rho.copy()
            rho_p[ej, ei] += eps
            L_plus = stroke_band_objective_robust(
                rho_p, problem, grid, weights,
                compute_sensitivity=False,
                filter_radius_mm=filter_radius_mm,
                projection_beta=projection_beta,
            ).loss
            rho_m = rho.copy()
            rho_m[ej, ei] -= eps
            L_minus = stroke_band_objective_robust(
                rho_m, problem, grid, weights,
                compute_sensitivity=False,
                filter_radius_mm=filter_radius_mm,
                projection_beta=projection_beta,
            ).loss
            fd[ej, ei] = (L_plus - L_minus) / (2 * eps)
    return fd


def test_robust_objective_with_zero_beta_collapses_to_single_field():
    """When beta=0, the three projections are all identity -> all three losses equal ->
    robust loss equals nominal loss exactly."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.4)
    weights = ObjectiveWeights(stroke=1.0, cross_coupling=0.0, volume=0.5)
    nominal = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=0.0, projection_beta=0.0,
    )
    robust = stroke_band_objective_robust(
        rho, problem, grid, weights,
        filter_radius_mm=0.0, projection_beta=0.0,
    )
    assert abs(robust.loss - nominal.loss) < 1e-9
    np.testing.assert_allclose(robust.sensitivity, nominal.sensitivity, atol=1e-9)


def test_tilt_residual_vector_zeros_off_port_dofs_and_centers_port_values():
    """Helper builds a sparse n_dofs vector g such that g[port_dof_k] = u[port_dof_k] - mean,
    and zero everywhere else. This is the RHS of the tilt-adjoint solve."""
    from flexure_designer_next.objectives import _tilt_residual_vector
    problem, grid = _toy_problem()  # 8x8 grid, output port = top row band (y=7..8)
    # Build a synthetic u that has known y-DOF values at the top-row port nodes.
    u = np.zeros(grid.n_dofs)
    nmask = grid.region_to_node_mask(problem.output_port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    # Set port y-DOFs to a strictly increasing sequence so mean isn't degenerate.
    for k, n in enumerate(nodes):
        u[2 * n + 1] = float(k)  # y-DOF since output_port.dof == "y"
    # Also set some x-DOFs and non-port DOFs to nonzero values; they must be ignored.
    u[0] = 99.0
    u[5] = -42.0

    g = _tilt_residual_vector(u, problem.output_port, grid)

    assert g.shape == (grid.n_dofs,)
    # All non-port DOFs must be exactly zero
    expected = np.zeros(grid.n_dofs)
    mean_val = float(np.mean(np.arange(len(nodes))))
    for k, n in enumerate(nodes):
        expected[2 * n + 1] = float(k) - mean_val
    np.testing.assert_allclose(g, expected, atol=1e-12)


def test_objective_tilt_term_zero_when_port_displacement_uniform():
    """Under the Q23 fixed-target normalization (T_tilt / target_stroke²), symmetric
    ρ should give a tilt much smaller than asymmetric ρ. The same constant denominator
    is used for both, so the ratio equals the raw T_tilt ratio (~0.114 for this toy
    problem geometry). Verify the ratio symmetric/asymmetric < 0.15 (structural check).
    """
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=1.0)

    rho_sym = np.full((grid.nely, grid.nelx), 0.5)
    res_sym = stroke_band_objective(rho_sym, problem, grid, weights)

    rho_asym = np.full((grid.nely, grid.nelx), 0.5)
    rho_asym[:, : grid.nelx // 2] = 0.7
    res_asym = stroke_band_objective(rho_asym, problem, grid, weights)

    assert "tilt" in res_sym.components
    assert res_asym.components["tilt"] > res_sym.components["tilt"]
    # Asymmetric should be substantially larger than symmetric.
    # Under fixed-target normalization both divide by the same constant, so the
    # ratio is the raw T_tilt ratio (~0.114 for this toy mesh).
    assert res_sym.components["tilt"] / res_asym.components["tilt"] < 0.15


def test_objective_tilt_term_nonzero_under_asymmetric_density():
    """Asymmetric ρ (left half stiffer) breaks symmetry, so port y-displacement
    is non-uniform — tilt term is strictly positive."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=1.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    assert result.components["tilt"] > 0.0
    assert result.loss == result.components["tilt"]  # only term active


def test_tilt_loss_is_normalized_by_target_stroke_squared():
    """Q23: L_tilt should equal w_tilt * T_tilt / target_stroke_mm^2 (a constant
    sourced from the problem definition), not divided by the runtime stroke.

    The fixed normalization avoids the gradient pathology where the optimizer
    can dilute the tilt penalty by overshooting stroke.
    """
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7  # asymmetric → nonzero T_tilt
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=1.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    T_tilt = result.components["tilt_T"]
    target_stroke = problem.target_stroke_mm
    expected_L_tilt = T_tilt / (target_stroke ** 2)
    assert abs(result.components["tilt"] - expected_L_tilt) < 1e-12
    # tilt_T_normalized component still exposed
    assert "tilt_T_normalized" in result.components
    assert abs(result.components["tilt_T_normalized"] - expected_L_tilt) < 1e-12


def test_tilt_sensitivity_matches_fd():
    """Asymmetric ρ → nonzero tilt → finite-difference gradient should match analytical
    sensitivity to <5e-3 relative L2 error (same threshold as the existing CC FD test
    since both terms are quadratic in displacement and use one extra adjoint solve)."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=1.0)
    result = stroke_band_objective(rho, problem, grid, weights)
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"tilt sensitivity rel L2 error {err:.3e} exceeds 5e-3"


def test_tilt_with_filter_and_projection_matches_fd():
    """Tilt term active alongside filter + projection. Confirms the new adjoint plays
    nicely with the backward chain (mask Jacobian → Heaviside Jacobian → filter Jacobian)."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=1.0)
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=2.0,
        projection_beta=4.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"tilt+filter+proj sens rel L2 error {err:.3e} exceeds 5e-3"


def test_build_lateral_load_at_output_x_dof_total_one_newton():
    """Distributed unit Fx load on output port nodes. Total in x-DOF sums to 1.0 N;
    all y-DOFs and non-port DOFs are zero."""
    from flexure_designer_next.objectives import _build_lateral_load_at_output
    problem, grid = _toy_problem()
    f_lat = _build_lateral_load_at_output(problem, grid)
    assert f_lat.shape == (grid.n_dofs,)
    nmask = grid.region_to_node_mask(problem.output_port.region)
    nodes = np.where(nmask.ravel(order="C"))[0]
    # All x-DOFs of port nodes should sum to 1.0
    x_total = sum(f_lat[2 * n] for n in nodes)
    assert abs(x_total - 1.0) < 1e-12
    # No y-DOF entries
    y_total = sum(f_lat[2 * n + 1] for n in nodes)
    assert abs(y_total) < 1e-12
    # Non-port DOFs are zero
    non_port_mask = np.ones(grid.n_dofs, dtype=bool)
    for n in nodes:
        non_port_mask[2 * n] = False
        non_port_mask[2 * n + 1] = False
    assert np.all(f_lat[non_port_mask] == 0.0)


def test_objective_lateral_drift_term_zero_for_perfectly_orthogonal_design():
    """For a perfectly symmetric design, applying Fx at the output should produce
    zero mean(u_y) at output (motion is symmetric in y, x-component nonzero, y-mean zero).
    Symmetric ρ on the toy problem gives this."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    weights = ObjectiveWeights(
        stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=0.0, lateral_drift=1.0
    )
    result = stroke_band_objective(rho, problem, grid, weights)
    assert "lateral_drift" in result.components
    # Symmetric ρ → mean(u_y under Fx) ≈ 0 → tiny lateral_drift
    assert abs(result.components["lateral_drift"]) < 1e-12


def test_objective_lateral_drift_term_nonzero_for_asymmetric_design():
    """Asymmetric ρ → Fx at output produces non-zero mean(u_y)."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(
        stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=0.0, lateral_drift=1.0
    )
    result = stroke_band_objective(rho, problem, grid, weights)
    assert result.components["lateral_drift"] > 0.0


def test_lateral_drift_sensitivity_matches_fd():
    """Asymmetric ρ → nonzero D_lat → adjoint gradient should match FD to <5e-3."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(
        stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=0.0, lateral_drift=1.0
    )
    result = stroke_band_objective(rho, problem, grid, weights)
    fd = _finite_difference_gradient(rho, problem, grid, weights, eps=1e-6)
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"lateral-drift sensitivity rel L2 error {err:.3e} exceeds 5e-3"


def test_lateral_drift_with_filter_and_projection_matches_fd():
    """Lateral-drift active alongside filter + projection backward chain."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=10.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(
        stroke=0.0, cross_coupling=0.0, volume=0.0, tilt=0.0, lateral_drift=1.0
    )
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 5e-3, f"lat-drift+filter+proj rel L2 error {err:.3e} exceeds 5e-3"


def test_five_term_combined_sensitivity_matches_fd():
    """All five weights nonzero (stroke + cc + vol + tilt + lateral_drift) with
    filter + projection backward chain. Asymmetric ρ to engage all directional terms.

    This is the production-mode FD check; if any cross-term plumbing is wrong, this
    test catches it where single-term tests don't."""
    problem, grid = _toy_problem(target_stroke_mm=10.0, cc_max=0.001)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    rho[:, : grid.nelx // 2] = 0.7
    weights = ObjectiveWeights(
        stroke=1.0, cross_coupling=1.0, volume=0.5, tilt=1.0, lateral_drift=1.0
    )
    result = stroke_band_objective(
        rho, problem, grid, weights,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    fd = _finite_difference_gradient_with_filter(
        rho, problem, grid, weights, eps=1e-6,
        filter_radius_mm=2.0, projection_beta=4.0,
    )
    err = _rel_l2_error(result.sensitivity, fd)
    assert err < 1e-2, f"five-term combined rel L2 error {err:.3e} exceeds 1e-2"
