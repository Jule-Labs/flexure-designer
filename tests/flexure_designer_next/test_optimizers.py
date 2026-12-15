"""Tests for OCOptimizer: single-step math and closed-form convergence."""
import numpy as np
import pytest

from flexure_designer_next.optimizers import (
    OCOptimizer,
    OCStepResult,
    OptimizationResult,
)


# ---------------------------------------------------------------------------
# Task 1: single-step tests
# ---------------------------------------------------------------------------


def test_oc_step_uniform_negative_sensitivity_shrinks_to_volume_target():
    """All elements want to grow (negative sensitivity), but volume target is
    below current. Expected: uniform shrink toward volume target, move-limited."""
    rho = np.full((4, 4), 0.7)
    sens = np.full((4, 4), -1.0)
    opt = OCOptimizer(move_limit=0.1, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.5)
    # Move-limited: cannot drop below 0.6 in one step
    assert result.rho_new.min() >= 0.6 - 1e-9
    assert result.rho_new.max() <= 0.7 + 1e-9
    # Uniform negative sensitivity → uniform update
    assert np.allclose(result.rho_new, result.rho_new.mean(), atol=1e-9)


def test_oc_step_uniform_negative_sensitivity_grows_toward_volume_target():
    """Volume budget allows growth. Expected: move-limited grow."""
    rho = np.full((4, 4), 0.3)
    sens = np.full((4, 4), -1.0)
    opt = OCOptimizer(move_limit=0.1, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.5)
    assert result.rho_new.max() <= 0.4 + 1e-9
    assert result.rho_new.min() >= 0.3 - 1e-9
    assert result.rho_new.mean() > 0.3 + 1e-6  # actually grew


def test_oc_step_mixed_sign_sensitivity_redistributes():
    """Half the grid has -1 sensitivity (wants to grow), half has +1 (wants to shrink).
    Volume target = current volume. Expected: -1 elements grow, +1 elements shrink,
    overall volume preserved."""
    rho = np.full((4, 4), 0.5)
    sens = np.zeros((4, 4))
    sens[:, :2] = -1.0  # left half wants more material
    sens[:, 2:] = +1.0  # right half wants less
    opt = OCOptimizer(move_limit=0.2, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.5)
    # Volume preserved (within bisection tol)
    assert abs(result.rho_new.mean() - 0.5) < 1e-3
    # Left side grew, right side shrunk
    assert result.rho_new[:, :2].mean() > 0.5 + 1e-3
    assert result.rho_new[:, 2:].mean() < 0.5 - 1e-3


def test_oc_step_respects_density_bounds():
    """Move limit + ρ_min should keep ρ_new in [ρ_min, 1]."""
    rho = np.full((4, 4), 0.05)
    sens = np.full((4, 4), +1.0)  # everything wants to shrink
    opt = OCOptimizer(move_limit=0.5, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.05)
    assert result.rho_new.min() >= opt.rho_min - 1e-12
    assert result.rho_new.max() <= 1.0 + 1e-12


def test_oc_step_returns_diagnostic_info():
    rho = np.full((4, 4), 0.5)
    sens = np.full((4, 4), -1.0)
    opt = OCOptimizer()
    result = opt.step(rho, sens, volume_target=0.5)
    assert isinstance(result, OCStepResult)
    assert result.rho_new.shape == rho.shape
    assert result.lam > 0
    assert isinstance(result.max_change, float)


# ---------------------------------------------------------------------------
# Task 2: run-loop tests
# ---------------------------------------------------------------------------


def _synthetic_target_objective(target: np.ndarray):
    """Returns a callable suitable for OCOptimizer.run.

    Signature: f(rho) -> (loss, sensitivity).
    Loss = Σ (ρ_e − target_e)². Gradient = 2 (ρ_e − target_e).
    """
    def fn(rho: np.ndarray) -> tuple[float, np.ndarray]:
        diff = rho - target
        loss = float(np.sum(diff ** 2))
        sens = 2.0 * diff
        return loss, sens
    return fn


def test_oc_run_converges_to_uniform_target():
    """Target = uniform 0.5; volume budget = 0.5; init = uniform 0.3.
    Optimum is ρ = 0.5 everywhere. Should converge in <60 iters."""
    target = np.full((6, 6), 0.5)
    rho_init = np.full((6, 6), 0.3)
    objective = _synthetic_target_objective(target)
    opt = OCOptimizer(move_limit=0.05, damping=0.5, max_iters=200, convergence_tol=1e-4)
    result = opt.run(rho_init, objective, volume_target=0.5)
    assert result.converged
    assert result.n_iters < 60
    assert np.allclose(result.rho_final, 0.5, atol=5e-3)
    # Loss decreased monotonically (each step is a descent step on this convex problem)
    losses = np.array(result.loss_history)
    assert (np.diff(losses) <= 1e-9).all()


def test_oc_run_converges_to_nonuniform_target_at_correct_volume():
    """Target is a smooth gradient ρ_e = 0.2 + 0.6 * (ej / (nely-1)).
    mean(target) = 0.5. Volume budget = 0.5. Optimum is ρ = target."""
    nely, nelx = 8, 8
    target = np.zeros((nely, nelx))
    for ej in range(nely):
        target[ej, :] = 0.2 + 0.6 * (ej / (nely - 1))
    assert abs(target.mean() - 0.5) < 1e-9
    rho_init = np.full((nely, nelx), 0.5)
    objective = _synthetic_target_objective(target)
    opt = OCOptimizer(move_limit=0.05, damping=0.5, max_iters=400, convergence_tol=1e-4)
    result = opt.run(rho_init, objective, volume_target=0.5)
    assert result.converged
    err = float(np.max(np.abs(result.rho_final - target)))
    # Per-element accuracy ~5e-3 is consistent with damping + move limit + ρ_min floor
    assert err < 1e-2, f"max |ρ - target| = {err}"
    # Final volume hit the budget
    assert abs(result.rho_final.mean() - 0.5) < 5e-3


def test_oc_run_records_history():
    target = np.full((4, 4), 0.5)
    rho_init = np.full((4, 4), 0.3)
    objective = _synthetic_target_objective(target)
    opt = OCOptimizer(move_limit=0.1, damping=0.5, max_iters=50, convergence_tol=1e-4)
    result = opt.run(rho_init, objective, volume_target=0.5)
    assert isinstance(result, OptimizationResult)
    assert len(result.loss_history) == result.n_iters + 1  # initial + per-iter
    assert len(result.volume_history) == result.n_iters + 1
    assert len(result.max_change_history) == result.n_iters


# ---------------------------------------------------------------------------
# Task 3 (Day 9): active-mask tests
# ---------------------------------------------------------------------------


def test_oc_step_with_active_mask_keeps_inactive_clamped():
    """Inactive cells must remain exactly clamped after the step,
    regardless of any sensitivity at the boundary."""
    rho = np.full((4, 4), 0.5)
    # Pin top row to 1 (fake "fixed solid"), bottom row to 0 (fake "void")
    rho[-1, :] = 1.0
    rho[0, :] = 0.0
    active_mask = np.ones((4, 4), dtype=bool)
    active_mask[-1, :] = False
    active_mask[0, :] = False
    # Sensitivity that would push everything to grow
    sens = np.full((4, 4), -1.0)
    sens[-1, :] = 0.0  # caller is responsible for zeroing inactive sens too
    sens[0, :] = 0.0
    opt = OCOptimizer(move_limit=0.2, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.5, active_mask=active_mask)
    assert (result.rho_new[-1, :] == 1.0).all(), "fixed-solid row drifted"
    assert (result.rho_new[0, :] == 0.0).all(), "fixed-void row drifted"


def test_oc_step_active_mask_bisects_on_active_mean_only():
    """Volume target applies to active cells only.
    With 8 active cells (50% of grid) at init 0.5, and mount=1, void=0,
    volume_target=0.3 means active should drop to 0.3 ± move_limit."""
    rho = np.full((4, 4), 0.5)
    rho[-1, :] = 1.0
    rho[0, :] = 0.0
    active_mask = np.ones((4, 4), dtype=bool)
    active_mask[-1, :] = False
    active_mask[0, :] = False
    sens = np.zeros((4, 4))
    sens[active_mask] = -1.0  # active cells uniformly want to grow
    opt = OCOptimizer(move_limit=0.5, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.3, active_mask=active_mask)
    active_mean = result.rho_new[active_mask].mean()
    # Bisection should target active mean = 0.3
    assert abs(active_mean - 0.3) < 1e-3, f"active mean {active_mean} != 0.3"
    # Total mean is irrelevant
    inactive_solid = result.rho_new[-1, :].mean()
    inactive_void = result.rho_new[0, :].mean()
    assert inactive_solid == 1.0
    assert inactive_void == 0.0


def test_oc_run_active_mask_threaded_through():
    """run() should accept active_mask and pass it to each step."""
    target = np.full((4, 4), 0.4)
    target[-1, :] = 1.0  # forced solid
    target[0, :] = 0.0   # forced void
    active_mask = np.ones((4, 4), dtype=bool)
    active_mask[-1, :] = False
    active_mask[0, :] = False
    rho_init = target.copy()  # already at target

    def objective(rho):
        diff = rho - target
        diff[~active_mask] = 0  # only active cells contribute
        loss = float(np.sum(diff ** 2))
        sens = np.where(active_mask, 2.0 * diff, 0.0)
        return loss, sens

    opt = OCOptimizer(move_limit=0.05, damping=0.5, max_iters=50, convergence_tol=1e-4)
    result = opt.run(rho_init, objective, volume_target=0.4, active_mask=active_mask)
    # Active cells should converge to target value (uniform 0.4)
    assert np.allclose(result.rho_final[active_mask], 0.4, atol=1e-2)
    # Inactive must remain pinned
    assert (result.rho_final[-1, :] == 1.0).all()
    assert (result.rho_final[0, :] == 0.0).all()


# ---------------------------------------------------------------------------
# Task 4 (Day 10): physical_density_fn callback tests
# ---------------------------------------------------------------------------


def test_oc_step_physical_density_fn_targets_physical_mean():
    """When physical_density_fn is provided, bisection lands physical mean at target.

    Use a simple `physical_fn` that just doubles values (then clips to [0,1]) so we
    can verify the bisection adapts. With doubling: raw 0.2 → physical 0.4. Setting
    volume_target=0.4 should make raw_active_mean = 0.2.
    """
    rho = np.full((4, 4), 0.5)
    sens = np.full((4, 4), -1.0)

    def physical_fn(rho_design):
        return np.clip(rho_design * 2.0, 0.0, 1.0)

    opt = OCOptimizer(move_limit=0.5, damping=0.5)
    result = opt.step(
        rho, sens, volume_target=0.4, physical_density_fn=physical_fn
    )
    raw_mean = result.rho_new.mean()
    phys_mean = physical_fn(result.rho_new).mean()
    # Bisection should target phys_mean = 0.4
    assert abs(phys_mean - 0.4) < 1e-3, f"phys_mean {phys_mean} != 0.4"
    # Therefore raw_mean should be ~0.2 (since phys = 2*raw, clipped)
    assert abs(raw_mean - 0.2) < 1e-3, f"raw_mean {raw_mean} != 0.2"


def test_oc_step_physical_density_fn_combined_with_active_mask():
    """Both active_mask and physical_density_fn together: bisection compares
    physical density mean *over active cells* to target."""
    rho = np.full((4, 4), 0.5)
    rho[-1, :] = 1.0  # solid (inactive)
    rho[0, :] = 0.0   # void (inactive)
    active_mask = np.ones((4, 4), dtype=bool)
    active_mask[-1, :] = False
    active_mask[0, :] = False
    sens = np.zeros((4, 4))
    sens[active_mask] = -1.0

    def physical_fn(rho_design):
        # Identity for inactive (preserves pin); double + clip for active
        out = rho_design.copy()
        out[active_mask] = np.clip(rho_design[active_mask] * 2.0, 0.0, 1.0)
        return out

    opt = OCOptimizer(move_limit=0.5, damping=0.5)
    result = opt.step(
        rho, sens, volume_target=0.4,
        active_mask=active_mask, physical_density_fn=physical_fn,
    )
    phys = physical_fn(result.rho_new)
    phys_active_mean = phys[active_mask].mean()
    raw_active_mean = result.rho_new[active_mask].mean()
    assert abs(phys_active_mean - 0.4) < 1e-3, f"phys_active_mean {phys_active_mean} != 0.4"
    # raw should be ~0.2 (so 2× = 0.4)
    assert abs(raw_active_mean - 0.2) < 1e-3, f"raw_active_mean {raw_active_mean} != 0.2"
    # Inactive must be preserved
    assert (result.rho_new[-1, :] == 1.0).all()
    assert (result.rho_new[0, :] == 0.0).all()


def test_oc_step_no_physical_fn_falls_back_to_raw_bisection():
    """Backward compat: when physical_density_fn is None, bisection compares raw mean.
    This is the Day 9 behavior."""
    rho = np.full((4, 4), 0.5)
    sens = np.full((4, 4), -1.0)
    opt = OCOptimizer(move_limit=0.5, damping=0.5)
    result = opt.step(rho, sens, volume_target=0.4)  # no physical_density_fn
    assert abs(result.rho_new.mean() - 0.4) < 1e-3
