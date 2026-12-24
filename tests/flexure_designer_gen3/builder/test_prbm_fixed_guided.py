"""Pseudo-rigid-body constants and the fixed-guided 2R model against beam solutions (issue #2).

The reference is the elastica: an inextensible Euler-Bernoulli beam, solved here as a boundary
value problem without any Flexure Designer code. The co-rotational frame is a second reference.
Forces are normalised by EI/L^2 and lengths by L.
"""

from __future__ import annotations

import functools
import math

import numpy as np
import pytest
from scipy.integrate import solve_bvp

from flexure_designer.prbm import (
    PrbBeamState,
    PrbModel,
    prbm_2r_fixed_guided,
    legacy_prbm_fixed_guided_compliance,
    solve_mechanism_prbm,
)

L, T, DEPTH, E = 30.0, 0.2, 3.0, 200_000.0  # mm, MPa
EI = E * DEPTH * T**3 / 12
UNIT_N = EI / L**2


@functools.cache
def elastica(f: float, p: float = 0.0, guided: bool = True) -> tuple[float, float]:
    """(transverse, axial) end displacement / L for end forces f (transverse) and p (axial)."""
    s = np.linspace(0, 1, 201)
    y = np.zeros((4, s.size))  # theta, theta', x, y
    y[2] = s

    def bc(a, b):
        return np.array([a[0], b[0] if guided else b[1], a[2], a[3]])

    for load in np.linspace(0.1, 1, 10):

        def rhs(_, y, load=load):
            bend = -load * (f * np.cos(y[0]) - p * np.sin(y[0]))
            return np.vstack([y[1], bend, np.cos(y[0]), np.sin(y[0])])

        sol = solve_bvp(rhs, bc, s, y, tol=1e-8, max_nodes=50_000)
        assert sol.success, sol.message
        s, y = sol.x, sol.y
    return float(y[3, -1]), float(y[2, -1] - 1)


def model_2r(f: float, p: float = 0.0) -> tuple[float, float]:
    r = prbm_2r_fixed_guided(L, EI, f * UNIT_N, p * UNIT_N)
    return r.transverse_mm / L, r.axial_mm / L


def rel(value: float, reference: float) -> float:
    return abs(value / reference - 1)


# ---------------------------------------------------------------------------
# PRB-1R
# ---------------------------------------------------------------------------


def _spring_1r(length: float, ei: float) -> float:
    model = PrbModel.prb_1r()
    state = PrbBeamState(np.zeros(2), model.segments[:, 0] * length, 0.0, length, ei, model)
    return float(state.k_thetas[1])


def test_prb1r_spring_is_howell_eq_5_72():
    """K = gamma K_Theta EI / l with Table 5.1, n = 0 (Howell 2001, pp. 151 and 157)."""
    assert PrbModel.prb_1r().segments[1, 0] == 0.8517
    assert _spring_1r(L, EI) == pytest.approx(0.8517 * 2.67617 * EI / L, rel=1e-12)


@pytest.mark.parametrize("f,allowed", [(0.01, 0.05), (1.0, 0.04), (2.0, 0.02)])
def test_prb1r_force_matches_elastica(f, allowed):
    """Force for the elastica's deflection. Without gamma in the spring it is 19 to 23 % high."""
    gamma = 0.8517
    theta = math.asin(elastica(f, guided=False)[0] / gamma)
    spring = _spring_1r(L, EI) * L / EI
    force = spring * theta / (gamma * math.cos(theta))
    assert rel(force, f) < allowed
    assert rel(force / gamma, f) > 0.15


# ---------------------------------------------------------------------------
# Fixed-guided PRB-2R
# ---------------------------------------------------------------------------


def test_2r_coefficients_are_the_zero_load_limit_of_liu_and_yan():
    """Eqs. (12), (15) and (23) of Mech. Sci. 8:359-368, 2017, evaluated at f = p = 0."""
    b_f = 25 * 420 * 12**2 + 90 * (-70) * 5 * 12 + 36 * 5**2 * 420
    gamma = 8750 * 12**2 / b_f
    k_theta = gamma * 5250 * 12**2 * 5 / b_f
    seg = PrbModel.prb_2r_fixed_guided().segments
    assert seg[:, 0] == pytest.approx([(1 - gamma) / 2, gamma, (1 - gamma) / 2])
    assert seg[1:, 2] == pytest.approx([2 * k_theta, 2 * k_theta])
    assert seg[:, 0].sum() == pytest.approx(1.0)


@pytest.mark.parametrize("length,ei", [(30.0, 6250.0), (30.0, 1.0e6), (10.0, 1.0e4), (60.0, 833.0)])
def test_2r_small_deflection_limit(length, ei):
    """L^3/(12 EI), load stiffening 1.2 P/L and shortening 0.6 Y^2/L for any geometry."""
    unit = ei / length**2
    force = 1e-3 * unit
    r = prbm_2r_fixed_guided(length, ei, force)
    assert r.transverse_mm / force == pytest.approx(length**3 / (12 * ei), rel=1e-6)
    assert r.axial_mm == pytest.approx(-0.6 * r.transverse_mm**2 / length, rel=1e-6)
    for p in (-3.0, 3.0):
        loaded = prbm_2r_fixed_guided(length, ei, force, p * unit)
        stiffness = force / loaded.transverse_mm
        assert stiffness == pytest.approx(12 * ei / length**3 + 1.2 * p * unit / length, rel=1e-6)


# (f, largest deflection error, largest shortening error); f = 15 is 0.66 L
TRANSVERSE = [
    (0.01, 1e-4, 1e-3),
    (0.6, 1e-3, 2e-3),
    (1.2, 1e-3, 2e-3),
    (2.4, 0.003, 0.006),
    (3.6, 0.006, 0.013),
    (5.0, 0.011, 0.02),
    (7.0, 0.011, 0.03),
    (10.0, 0.011, 0.043),
    (12.0, 0.011, 0.043),
    (15.0, 0.011, 0.043),
]


@pytest.mark.parametrize("f,dy_allowed,dx_allowed", TRANSVERSE)
def test_2r_matches_elastica(f, dy_allowed, dx_allowed):
    (dy, dx), (ref_dy, ref_dx) = model_2r(f), elastica(f)
    assert rel(dy, ref_dy) < dy_allowed
    assert rel(dx, ref_dx) < dx_allowed


@pytest.mark.parametrize("p", [-5.0, -2.5, 2.5, 5.0, 10.0])
@pytest.mark.parametrize("deflection", [0.02, 0.1, 0.2, 0.3])
def test_2r_with_axial_force_matches_elastica(p, deflection):
    f = deflection * (12 + 1.2 * p)
    (dy, dx), (ref_dy, ref_dx) = model_2r(f, p), elastica(f, p)
    assert rel(dy, ref_dy) < 0.01
    assert rel(dx, ref_dx) < 0.03


@pytest.mark.parametrize("p,low,high", [(-8.0, 0.03, 0.05), (40.0, 0.02, 0.035)])
def test_2r_error_outside_the_axial_range_is_as_documented(p, low, high):
    f = 0.02 * (12 + 1.2 * p)
    assert low < rel(model_2r(f, p)[0], elastica(f, p)[0]) < high


@pytest.mark.parametrize("f", [0.6, 3.6, 10.0])
def test_2r_matches_corotational_frame(f):
    import flexure_designer_gen3.builder  # noqa: F401  (registers the modules)
    from flexure_designer_gen3.builder.registry import resolve_model
    from flexure_designer_gen3.nonlinear import NonlinearModel
    from flexure_designer_gen3.nonlinear_corotational import solve_corotational

    frag = resolve_model("fixed_guided_blade.analysis")(
        {"length_mm": L, "thickness_mm": T, "out_of_plane_thickness_mm": DEPTH}, instance_id="ref"
    )
    ports = {t.port_id: t.node_name for t in frag.port_terminals}
    first, end = ports["fixed_end"], ports["guided_end"]
    model = NonlinearModel(
        nodes=frag.nodes,
        elements=frag.elements,
        input_port=first,
        output_port=first,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    res = solve_corotational(
        model,
        loads={end: (0.0, f * UNIT_N, 0.0)},
        fixed_dofs=[(first, 0), (first, 1), (first, 2), (end, 2)],
    )
    assert res.converged, res.failure_reason
    dx, dy = (float(res.displacements_mm[res.dof_map[end][k]]) for k in (0, 1))
    r = prbm_2r_fixed_guided(L, EI, f * UNIT_N)
    assert rel(r.transverse_mm, dy) < 0.011
    assert rel(r.axial_mm, dx) < 0.043


def test_2r_sign_and_zero_force():
    up, down = (prbm_2r_fixed_guided(L, EI, s * UNIT_N) for s in (1.0, -1.0))
    assert down.transverse_mm == -up.transverse_mm
    assert down.pivot_angle_rad == -up.pivot_angle_rad
    assert down.axial_mm == up.axial_mm < 0
    rest = prbm_2r_fixed_guided(L, EI, 0.0, 5 * UNIT_N)
    assert (rest.transverse_mm, rest.axial_mm, rest.pivot_angle_rad) == (0.0, 0.0, 0.0)


def test_2r_rejects_buckling_and_bad_input():
    prbm_2r_fixed_guided(L, EI, UNIT_N, -9.9 * UNIT_N)
    for p in (-10.0, -12.0):
        with pytest.raises(ValueError, match="buckling"):
            prbm_2r_fixed_guided(L, EI, UNIT_N, p * UNIT_N)
    for args in ((0.0, EI, 1.0), (L, 0.0, 1.0), (L, EI, math.nan), (L, EI, math.inf)):
        with pytest.raises(ValueError):
            prbm_2r_fixed_guided(*args)


def test_2r_is_rejected_by_the_multi_body_solver():
    with pytest.raises(ValueError, match="end rotation"):
        solve_mechanism_prbm(None, None, prb_model=PrbModel.prb_2r_fixed_guided())


# ---------------------------------------------------------------------------
# Legacy PRB-3R stays as it was
# ---------------------------------------------------------------------------


def test_legacy_prb3r_is_unchanged():
    """The coefficients and the documented 11 % small-deflection offset (issue #2)."""
    seg = PrbModel.legacy_prb_3r().segments
    assert seg[:, 0].tolist() == [0.11, 0.40, 0.35, 0.15]
    assert seg[1:, 2].tolist() == [3.51, 2.99, 2.58]
    ratio = legacy_prbm_fixed_guided_compliance(30.0, 1.0e6) / (30.0**3 / 12.0e6)
    assert ratio == pytest.approx(1.111, abs=1e-3)


def test_three_pivot_small_load_end_compliance():
    """Recover both end DOFs from the model's energy Hessian and kinematics."""
    model = PrbModel.prb_3r()
    lengths = L * model.segments[:, 0]
    state = PrbBeamState(np.zeros(4), lengths, 0.0, L, EI, model)
    # First segment is clamped. Linearized tip y and rotation from the free angles.
    jac = np.array([lengths[1:], [0., 0., 1.]])
    stiffness = state.spring_hessian()[1:, 1:]
    compliance = jac @ np.linalg.solve(stiffness, jac.T)
    expected = np.array([[L**3 / 3, L**2 / 2], [L**2 / 2, L]]) / EI
    np.testing.assert_allclose(compliance, expected, rtol=1e-12)
    guided = compliance[0, 0] - compliance[0, 1]**2 / compliance[1, 1]
    assert guided == pytest.approx(L**3 / (12 * EI), rel=1e-12)


@pytest.mark.parametrize("f", [0.01, 0.5, 1.0])
def test_three_pivot_rotating_tip_vs_elastica(f):
    """Solve the discrete energy equilibrium against an independent continuous beam."""
    from scipy.optimize import root

    model = PrbModel.prb_3r()
    lengths = L * model.segments[:, 0]
    state = PrbBeamState(np.zeros(4), lengths, 0.0, L, EI, model)

    def gradient(angles):
        state.thetas[1:] = angles
        return state.spring_gradient()[1:] - f * UNIT_N * lengths[1:] * np.cos(angles)

    solution = root(gradient, np.zeros(3))
    assert solution.success
    state.thetas[1:] = solution.x
    x, y = state.tip_position()
    expected_y, expected_dx = elastica(f, guided=False)
    assert rel(y / L, expected_y) < 0.02
    assert rel(x / L - 1, expected_dx) < 0.10
