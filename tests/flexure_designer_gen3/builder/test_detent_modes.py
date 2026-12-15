"""Released in-plane shuttle modes, including the point-apex control."""

import json
from dataclasses import replace

import numpy as np
import pytest

from flexure_designer_gen3.builder.detent import DetentGoal, _size, _solve
from flexure_designer_gen3.builder.detent_modes import _HalfBlade, _shuttle_tangent, assess_modes
from flexure_designer_gen3.nonlinear_corotational import corotational_internal_force_and_tangent


@pytest.fixture(scope="module", params=[16, 32])
def stroke(request):
    goal = DetentGoal(
        pitch_mm=1.25, pitch_tol_mm=0.05, peak_n=20, force_tol_n=2, capacity_n=25, travel_mm=1.5
    )
    _, points, response, _ = _solve(_size(goal), request.param)
    return response, points


def test_separated_rows_pass_and_point_apex_fails(stroke):
    response, points = stroke
    shuttle = assess_modes(response, points, spacing_mm=8, shuttle_mm=8)
    assert shuttle["stable"] and shuttle["samples"] > 100
    assert shuttle["min_lateral_n_mm"] == pytest.approx(27550, rel=0.01)
    assert shuttle["min_rotation_nmm_rad"] == pytest.approx(438000, rel=0.01)

    point = assess_modes(response, points, spacing_mm=0, shuttle_mm=0)
    assert not point["stable"] and "rotational" in point["reason"]
    assert point["min_lateral_n_mm"] == pytest.approx(shuttle["min_lateral_n_mm"])
    assert point["min_rotation_nmm_rad"] == pytest.approx(-7550, rel=0.02)

    # Release the two apex DOFs directly in the original full V model.
    trace = response.trace
    x, _, angle = trace.dofs[trace.model.input_port]
    sample = trace.at(point["critical_q_mm"])
    _, tangent = corotational_internal_force_and_tangent(trace.model, sample.u)
    released = np.r_[trace.free, x, angle]
    assert sample.held
    assert np.linalg.eigvalsh(tangent[np.ix_(released, released)])[0] < 0


def test_rigid_shuttle_tangent_matches_differenced_equilibrium_reactions(stroke):
    response, _ = stroke
    sample = response.trace.at(0.75 * response.g.rise_mm)
    blade = _HalfBlade(response.trace)
    force, tangent = blade.endpoint(sample)
    spacing = width = 8.0
    scale = response.depth / 2
    analytic = _shuttle_tangent(force, tangent, spacing, width) * scale

    def centre_reaction(change):
        x, y, angle = change
        c, s = np.cos(angle), np.sin(angle)
        rotation = np.array([[c, -s], [s, c]])
        total = np.zeros(3)
        for side in (-1, 1):
            flip = np.array([1, 1, 1] if side == -1 else [-1, 1, -1])
            for row in (-1, 1):
                initial = np.array([side * width / 2, row * spacing / 2])
                arm = rotation @ initial
                tip_change = flip * np.r_[arm - initial + [x, y], angle]
                u = sample.u[blade.source].copy()
                u[blade.tip] += tip_change
                interior = blade.interior
                for _ in range(8):
                    f, k = corotational_internal_force_and_tangent(blade.model, u)
                    if np.linalg.norm(f[interior]) < 1e-7:
                        break
                    u[interior] -= np.linalg.solve(k[np.ix_(interior, interior)], f[interior])
                else:
                    pytest.fail("The perturbed blade did not equilibrate.")
                fx, fy, moment = flip * f[blade.tip]
                total += [fx, fy, moment + arm[0] * fy - arm[1] * fx]
        return total * scale

    assert centre_reaction(np.zeros(3)) == pytest.approx(
        [0, -sample.force * response.depth, 0], abs=1e-7
    )
    assert analytic[1, 1] == pytest.approx(sample.slope * response.depth, abs=1e-6)
    assert analytic[[0, 2], 1] == pytest.approx([0, 0], abs=1e-7)
    step = 1e-5
    fd = np.column_stack(
        [(centre_reaction(h) - centre_reaction(-h)) / (2 * step) for h in step * np.eye(3)]
    )
    assert fd == pytest.approx(analytic, rel=1e-5, abs=0.002)


@pytest.mark.parametrize("sign", [-1, 1])
def test_held_instability_at_each_stroke_endpoint_fails_closed(stroke, sign, monkeypatch):
    response, points = stroke
    outer = points[-1]
    q = outer.m + sign * outer.y
    trace = response.trace
    monkeypatch.setitem(trace.samples, q, replace(trace.at(q), held=False))
    failed = assess_modes(response, points, spacing_mm=8, shuttle_mm=8)
    assert not failed["stable"] and "internal blade" in failed["reason"]
    assert failed["critical_q_mm"] == q
    json.dumps(failed, allow_nan=False)
