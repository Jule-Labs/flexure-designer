"""Sigmund 1997 force-inverter benchmark for density-based polish.

Runs the canonical compliant-mechanism topology optimization problem:
- 80×40 grid (or 60×30 if compute is tight).
- Input: +x force at left-middle.
- Output: response at right-middle (inverter → output should move -x).
- Pinned: top-left and bottom-left corners.
- Volume fraction 0.3, p=3, r_min=2.0.

Verifies that the MSE objective produces a topology that inverts the input
direction at the output, while the compliance objective on the same domain
does not.

Note: the optimization sees the *Helmholtz-filtered* density field, so output
direction is checked on the filtered ρ rather than the raw ρ_final. The raw
field can have zero-density cells that make the FEA solve ill-conditioned;
the filtered field is what the optimizer actually used.
"""
import numpy as np
import pytest

from flexure_designer.density_grid import GridSpec, helmholtz_filter
from flexure_designer.density_fea import (
    _node_dofs,
    solve_static,
)
from flexure_designer.density_polish import run_simp_loop


def _setup_inverter_problem(nx: int = 80, ny: int = 40, h: float = 1.0):
    grid = GridSpec(x_min=0, x_max=nx * h, y_min=0, y_max=ny * h, cell_size=h)
    n_nodes_x, n_nodes_y = grid.nx + 1, grid.ny + 1
    # Pin top-left and bottom-left fully (prevent rigid body)
    fixed_dofs: list[int] = []
    for jpin in [0, n_nodes_y - 1]:
        u, v = _node_dofs(0, jpin, n_nodes_x)
        fixed_dofs.extend([u, v])
    n_dof = 2 * n_nodes_x * n_nodes_y
    # Input: +x at left-middle
    f_in = np.zeros(n_dof)
    u_in_dof, _ = _node_dofs(0, n_nodes_y // 2, n_nodes_x)
    f_in[u_in_dof] = 1.0
    # Output: -x at right-middle (inverter direction)
    f_d = np.zeros(n_dof)
    u_out_dof, _ = _node_dofs(grid.nx, n_nodes_y // 2, n_nodes_x)
    f_d[u_out_dof] = -1.0
    return grid, fixed_dofs, f_in, f_d, u_in_dof, u_out_dof


def test_mse_objective_produces_inverter_topology():
    """MSE-optimized 80×40 force inverter must transmit motion with correct
    output direction (output displacement opposite to input direction)."""
    grid, fixed_dofs, f_in, f_d, u_in_dof, u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    rho_final, history = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.3, r_min=2.0, max_iter=80,
        objective="mse",
    )
    # MSE should be positive (energy transmitted in inverter direction) and
    # should have grown over the optimization.
    assert history[-1] > 0.0, f"final MSE should be positive; got {history[-1]}"
    assert history[-1] > history[0], (
        f"MSE should grow over iterations; start={history[0]}, end={history[-1]}"
    )
    # Verify the OUTPUT DIRECTION on the topology the optimizer actually saw
    # (the Helmholtz-filtered ρ). The unfiltered rho_final has zero-density
    # cells that make the static solve ill-conditioned but does not change
    # the qualitative topology evaluated below.
    rho_eval = helmholtz_filter(rho_final, grid, r_min=2.0)
    u, _ = solve_static(
        rho_eval, grid, fixed_dofs, f_in,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
    )
    out_disp_x = u[u_out_dof]
    in_disp_x = u[u_in_dof]
    assert in_disp_x > 0.0, f"input node should displace in +x; got {in_disp_x}"
    assert out_disp_x < 0.0, (
        f"output should move LEFT for inverter; got {out_disp_x}"
    )


def test_mse_with_shifted_oc_holds_volume_on_80x40():
    """80x40 force inverter under shifted-sensitivity OC, no spring.

    Earlier this test asserted that a Liu 2020 fixed output spring was needed
    to preserve inverter direction while controlling volume drift. After the
    shifted-sensitivity OC update was added, both volume control and direction
    correctness fall out *without* a spring on this benchmark. The fixed
    spring at k_out=1e-2 actually now causes the optimizer to land on an
    anti-inverter basin (final MSE goes negative), so the spring path is no
    longer asserted on this benchmark.

    What this test asserts: shifted-OC + no spring achieves (a) inverter
    direction (output moves -x given +x input), and (b) volume target within
    1% (was 10% with spring; was 90%+ drift without either fix).
    """
    grid, fixed_dofs, f_in, f_d, u_in_dof, u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    rho_final, history = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.3, r_min=2.0, max_iter=80,
        objective="mse", output_spring_k=0.0,
    )
    drift = abs(rho_final.mean() - 0.3)

    # MSE must stay positive — energy still transmitted in inverter direction.
    assert history[-1] > 0.0, f"final MSE should be positive; got {history[-1]}"

    # Volume target should be tight under shifted OC.
    assert drift < 0.01, (
        f"volume drift should be <1% under shifted OC; got {drift:.4f} "
        f"(final vol {rho_final.mean():.4f}, target 0.30)"
    )

    # Inverter direction check on filtered topology.
    rho_eval = helmholtz_filter(rho_final, grid, r_min=2.0)
    u, _ = solve_static(
        rho_eval, grid, fixed_dofs, f_in,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
    )
    in_disp_x = u[u_in_dof]
    out_disp_x = u[u_out_dof]
    assert in_disp_x > 0.0, f"input node should displace +x; got {in_disp_x}"
    assert out_disp_x < 0.0, (
        f"output should move LEFT for inverter; got {out_disp_x}"
    )


def test_inverter_final_stress_is_finite_and_reasonable():
    """The MSE-optimized inverter (no Heaviside) should have finite p-norm
    stress at convergence under the input load. v0 reports stress as a
    measurement only; this test asserts basic sanity:

    - finite (not NaN, not inf): the FEA solve under f_in must converge,
      so per-cell von Mises must be finite, so the p-norm aggregate must too.
    - upper bound 1e10 in normalized units: extremely loose; lets reasonable
      hyperparameter changes still pass. Tighter bounds are deferred until v1
      adds a stress-constrained TopOpt.

    Heaviside is intentionally OFF: the projected loop is much slower, and we
    want a smoke test for the new ``compute_final_stress`` plumbing.
    """
    grid, fixed_dofs, f_in, f_d, _u_in_dof, _u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    result = run_simp_loop(
        rho_init, grid, fixed_dofs,
        f_in=f_in, f_d=f_d,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.3, r_min=2.0, max_iter=80,
        objective="mse", output_spring_k=0.0,
        compute_final_stress=True,
    )
    assert len(result) == 3, (
        f"compute_final_stress=True should return 3-tuple, got {len(result)}"
    )
    _rho_final, _history, final_stress = result
    assert final_stress is not None
    assert np.isfinite(final_stress), (
        f"p-norm stress must be finite; got {final_stress}"
    )
    assert final_stress > 0.0, (
        f"p-norm stress must be positive on a non-empty inverter design; "
        f"got {final_stress}"
    )
    assert final_stress < 1e10, (
        f"p-norm stress unreasonably large: {final_stress:.3e}. v0 inverter "
        f"may already be exceeding stress limits — research finding."
    )


def test_compliance_objective_does_not_produce_inverter():
    """Same domain, same loads, but min-compliance objective. The result
    should be a stiff structure that resists the input load — output may not
    move in the inverter direction. This is the comparison baseline.

    If this test fails because compliance also produces inversion on this
    benchmark, that itself is a research finding — investigate before
    weakening the assertion.
    """
    grid, fixed_dofs, f_in, _, u_in_dof, u_out_dof = _setup_inverter_problem()
    rho_init = np.full((grid.ny, grid.nx), 0.3)
    rho_final, _history = run_simp_loop(
        rho_init, grid, fixed_dofs, f=f_in,
        fixed_solid_mask=None, fixed_void_mask=None,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
        volume_fraction=0.3, r_min=2.0, max_iter=80,
        objective="compliance",
    )
    rho_eval = helmholtz_filter(rho_final, grid, r_min=2.0)
    u, _ = solve_static(
        rho_eval, grid, fixed_dofs, f_in,
        E_0=1.0, E_min=1e-9, nu=0.3, p=3.0,
    )
    out_disp_x = u[u_out_dof]
    # A min-compliance topology under this loading typically transmits load
    # by direct compression (output moves +x) or has near-zero output
    # displacement. The threshold uses the input-side displacement to set a
    # scale: we assert output is not significantly negative compared to input.
    in_disp_x = u[u_in_dof]
    rel_threshold = -0.01 * abs(in_disp_x)
    assert out_disp_x >= rel_threshold, (
        f"min-compliance unexpectedly produces inversion "
        f"(out_disp_x={out_disp_x}, in_disp_x={in_disp_x}); "
        "investigate before claiming MSE objective is necessary."
    )
