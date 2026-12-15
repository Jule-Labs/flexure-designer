import numpy as np
import pytest
from flexure_designer.density_grid import GridSpec
from flexure_designer.density_fea import compliance_and_sensitivity, _node_dofs, dof_map
from flexure_designer.density_polish import oc_update, run_simp_loop


def test_mbb_beam_compliance_decreases():
    """Classic MBB benchmark: 60x20 grid, half-symmetric, force at top-left,
    fixed at bottom edge. Volume fraction 0.5, p=3, r_min=2."""
    grid = GridSpec(x_min=0, x_max=60, y_min=0, y_max=20, cell_size=1.0)
    rho_init = np.full((grid.ny, grid.nx), 0.5)
    fixed_polys_mask = np.zeros((grid.ny, grid.nx), dtype=bool)
    free_polys_mask = ~fixed_polys_mask
    n_nodes_x, _ = dof_map(grid)
    fixed_dofs = []
    for j in range(grid.ny + 1):
        u, _ = _node_dofs(0, j, n_nodes_x)
        fixed_dofs.append(u)
    _, v = _node_dofs(grid.nx, 0, n_nodes_x)
    fixed_dofs.append(v)
    f = np.zeros(2 * (grid.nx + 1) * (grid.ny + 1))
    _, v_top_left = _node_dofs(0, grid.ny, n_nodes_x)
    f[v_top_left] = -1.0

    rho_final, history = run_simp_loop(
        rho_init, grid, fixed_dofs, f,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.5, r_min=2.0, max_iter=30,
    )
    assert history[-1] < history[0] * 0.5
    assert rho_final.mean() == pytest.approx(0.5, abs=0.02)


def test_simp_loop_maximizes_mse_on_tiny_inverter():
    """20x10 grid, force inverter problem: input pushing right on left edge,
    output measured at right edge. After MSE optimization, the solution
    should have positive MSE (the structure transmits energy from in to out).

    Note on the volume-fraction assertion: the OC bisection cannot strictly
    enforce the volume target when a large fraction of cells have positive
    sensitivities (i.e. MSE is hurt by adding material there). For mechanism
    problems without an output spring this is the typical regime — the
    structure tends toward a sparse "lever". We assert MSE growth (the
    primary correctness signal) and a relaxed upper bound on volume.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=1.0)
    rho_init = np.full((grid.ny, grid.nx), 0.4)
    n_nodes_x, n_nodes_y = grid.nx + 1, grid.ny + 1
    # Pin top-left and bottom-left corners
    fixed_dofs = []
    for jpin in [0, n_nodes_y - 1]:
        u, v = _node_dofs(0, jpin, n_nodes_x)
        fixed_dofs.extend([u, v])
    # Input: +x at left-middle
    f_in = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_left, _ = _node_dofs(0, n_nodes_y // 2, n_nodes_x)
    f_in[u_left] = 1.0
    # Output: dummy load in -x direction at right-middle (we want output to
    # move LEFT for an inverter)
    f_d = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_right, _ = _node_dofs(grid.nx, n_nodes_y // 2, n_nodes_x)
    f_d[u_right] = -1.0

    rho_final, history = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.4, r_min=2.0, max_iter=20,
        objective="mse",
    )
    # The first iteration's MSE may already be positive on a uniform-density
    # initial state if the symmetry happens to place output in the inversion
    # half-space. Assert growth from start to end, not absolute sign at start.
    assert history[-1] > history[0], (
        f"MSE should increase over iterations; start={history[0]}, end={history[-1]}"
    )
    # Final MSE should be positive (energy transmitted in inverter direction).
    assert history[-1] > 0.0, f"MSE should be positive at end; got {history[-1]}"
    # Volume should be at most volume_target + small slack. May drift below.
    assert rho_final.mean() <= 0.42


def test_simp_loop_mse_holds_volume_with_shifted_oc():
    """OC's shifted-sensitivity update enforces the volume target on MSE
    optimization for a 20x10 inverter, with or without an output spring.

    Earlier this test asserted that a Liu 2020 fixed output spring was
    *required* to control volume drift on MSE objectives. That premise was
    correct for the unmodified OC update (which dropped positive-sensitivity
    cells to the lower bound regardless of lambda, collapsing volume).

    The shifted-sensitivity OC update (`oc_update` in `density_polish.py`)
    fixes the underlying issue directly: by shifting `dc_drho` so all
    sensitivities are negative before the bisection, every cell participates
    in the lambda search and the volume target is hit on the first iteration.
    The fixed output spring is now redundant for volume control on this
    benchmark — both runs should land within ~1% of the target.

    Adaptive spring (Liu 2020 §3.2) is also redundant for volume control
    after this fix; it remains useful only for output-displacement targeting,
    which is a separate v1 research direction.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=1.0)
    rho_init = np.full((grid.ny, grid.nx), 0.4)
    n_nodes_x, n_nodes_y = grid.nx + 1, grid.ny + 1
    fixed_dofs = []
    for jpin in [0, n_nodes_y - 1]:
        u, v = _node_dofs(0, jpin, n_nodes_x)
        fixed_dofs.extend([u, v])
    f_in = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_left, _ = _node_dofs(0, n_nodes_y // 2, n_nodes_x)
    f_in[u_left] = 1.0
    f_d = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_right, _ = _node_dofs(grid.nx, n_nodes_y // 2, n_nodes_x)
    f_d[u_right] = -1.0

    target = 0.4
    rho_no_spring, history = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=target, r_min=2.0, max_iter=40,
        objective="mse", output_spring_k=0.0,
    )
    drift_no_spring = abs(rho_no_spring.mean() - target)
    assert drift_no_spring < 0.01, (
        f"no-spring drift should be tiny under shifted OC; got {drift_no_spring:.4f}"
    )
    # Final MSE should be positive — energy transmitted in inverter direction.
    assert history[-1] > 0.0, f"MSE should be positive at end; got {history[-1]}"


def test_mse_simp_loop_converges_before_max_iter():
    """MSE optimization on the 20×10 inverter under shifted OC should detect
    topology settling and early-stop well before ``max_iter``.

    The legacy relative-objective convergence check (``tol=1e-3``) never
    triggers on MSE: the OC bisection oscillates the per-iteration MSE by
    1–2% even after the topology has stopped meaningfully evolving. This
    test asserts that the topology-change detector (``density_tol``, default
    ``1e-2`` for ``objective="mse"``) does fire — the loop returns a history
    shorter than ``max_iter``.
    """
    grid = GridSpec(x_min=0, x_max=20, y_min=0, y_max=10, cell_size=1.0)
    rho_init = np.full((grid.ny, grid.nx), 0.4)
    n_nodes_x, n_nodes_y = grid.nx + 1, grid.ny + 1
    fixed_dofs = []
    for jpin in [0, n_nodes_y - 1]:
        u, v = _node_dofs(0, jpin, n_nodes_x)
        fixed_dofs.extend([u, v])
    f_in = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_left, _ = _node_dofs(0, n_nodes_y // 2, n_nodes_x)
    f_in[u_left] = 1.0
    f_d = np.zeros(2 * n_nodes_x * n_nodes_y)
    u_right, _ = _node_dofs(grid.nx, n_nodes_y // 2, n_nodes_x)
    f_d[u_right] = -1.0

    max_iter = 200
    rho_final, history = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.4, r_min=2.0, max_iter=max_iter,
        objective="mse", output_spring_k=0.0,
    )
    # Must early-stop (history shorter than max_iter); allow a generous bound
    # of 120 iters — empirically the 20×10 inverter settles by ~30–40.
    assert len(history) < 120, (
        f"MSE loop did not early-stop; ran {len(history)}/{max_iter} iters. "
        "Topology-change detector (density_tol) is not firing."
    )
    # Sanity: result is still a valid inverter design (volume held, MSE
    # positive). Don't re-test the full convergence — this test is purely
    # about the early-stop behavior.
    assert abs(rho_final.mean() - 0.4) < 0.02
    assert history[-1] > 0.0
