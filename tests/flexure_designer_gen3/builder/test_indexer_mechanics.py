import numpy as np
import pytest
from scipy.integrate import cumulative_trapezoid
from scipy.optimize import brentq

from flexure_designer_gen3.builder import indexer
from flexure_designer_gen3.builder.indexer_outline import clearance

_SEGMENTS = 8


@pytest.fixture(scope="module")
def wave():
    request = indexer.Request()
    geometry = indexer.size(request)
    return geometry, request.brief, indexer.solve(geometry, request.brief, _SEGMENTS)


def _trace(geometry, brief):
    trace = indexer._beam(geometry, _SEGMENTS, brief.young_gpa)
    trace.at(0)
    return trace


def test_series_samples_balance_and_match_their_force_and_energy(wave):
    geometry, brief, sweep = wave
    points = np.asarray(sweep.positions)
    travel, force, energy, a, z = points.T
    assert np.all(np.diff(travel) > 0)
    np.testing.assert_allclose(travel, a - z, atol=1e-12)
    np.testing.assert_allclose(travel, -travel[::-1], atol=1e-12)
    np.testing.assert_allclose(force, -force[::-1], atol=1e-12)
    np.testing.assert_allclose(energy, energy[::-1], atol=1e-12)
    np.testing.assert_allclose(a, z[::-1], atol=1e-12)
    work = cumulative_trapezoid(force, travel, initial=0)
    np.testing.assert_allclose(energy - energy[0], work, atol=0.015)

    scale = 2 * brief.depth_mm / 3
    trace = _trace(geometry, brief)
    for y, load, _, qa, qz in points[len(points) // 2 :: 4]:
        state_a, state_z = trace.at(qa), trace.at(qz)
        assert state_a.held and state_z.held
        assert abs(state_a.force + state_z.force) * scale < 1e-5
        assert load == pytest.approx(state_a.force * scale, abs=1e-7)
        internal = state_a.slope + state_z.slope
        assert internal > 0

        def direct_force(travel, qz):
            def balance(z):
                return trace.at(travel + z).force + trace.at(z).force

            z = brentq(balance, qz - 0.01, qz + 0.01, xtol=1e-11)
            return scale * trace.at(travel + z).force

        step = 1e-4
        measured_slope = (direct_force(y + step, qz) - direct_force(y - step, qz)) / (2 * step)
        serial_slope = scale * state_a.slope * state_z.slope / internal
        assert measured_slope == pytest.approx(serial_slope, abs=0.005)


def test_released_center_configurations_share_a_readout(wave):
    geometry, brief, sweep = wave
    trace = _trace(geometry, brief)
    rest, crest, end = [
        trace.at(q) for q in (0, sweep.metrics["saddle_mm"], sweep.metrics["pitch_mm"])
    ]
    assert all(abs(state.force) < 1e-7 for state in (rest, crest, end))
    assert rest.released and end.released
    assert crest.held and crest.slope < 0
    # At centre, both cells have the same q. Perturbing the internal coordinate moves
    # both cells together, so its stiffness has the sign of the individual slope.
    for state, sign in ((rest, 1), (crest, -1), (end, 1)):
        h = 1e-4
        internal_derivative = (trace.at(state.x + h).force - trace.at(state.x - h).force) / h
        assert sign * internal_derivative > 0

    # The centre-connected trace shows the normal rest once. The second centre
    # configuration puts both cells at the end and must be checked as its own pose.
    centre = [point for point in sweep.positions if point[0] == 0]
    assert len(centre) == 1
    assert centre[0][3:] == [0.0, 0.0]
    q, _, shape, _ = sweep.poses[-1]
    alternate = clearance(geometry, [(q, q, shape, shape)])
    assert alternate["at_mm"] == 0
    assert alternate["min_gap_mm"] > brief.clearance_mm


@pytest.mark.parametrize("load", [-0.67, 0.0, 0.67])
def test_relaxed_rotation_tangent_matches_dead_load_potential(load):
    ka = np.array([[23.0, 3.0], [3.0, 12.0]])
    kb = np.array([[17.0, -4.0], [-4.0, 8.0]])
    z, distance, offset = 0.7, 19.0, 7.0
    backward = np.diag([1, -1])

    def rotate(angle, vector):
        c, s = np.cos(angle), np.sin(angle)
        return np.array([[c, -s], [s, c]]) @ vector

    def potential(q):
        outer_x, alpha, inner_x, beta = q
        outer = q[:2]
        inner = backward @ q[2:]
        drive = np.array([outer_x, 0.0])
        drive += rotate(alpha, [inner_x, z - distance])
        drive += rotate(alpha + beta, [0.0, -offset])
        downward = -(drive[1] + distance - z + offset)
        return (outer @ ka @ outer + inner @ kb @ inner) / 2 - load * downward

    h = 1e-4
    perturbations = h * np.eye(4)
    tangent = np.array(
        [
            [
                (potential(i + j) - potential(i - j) - potential(-i + j) + potential(-i - j))
                / (4 * h * h)
                for j in perturbations
            ]
            for i in perturbations
        ]
    )
    translations, rotations = [0, 2], [1, 3]
    coupling = tangent[np.ix_(translations, rotations)]
    relaxed = tangent[np.ix_(rotations, rotations)] - coupling.T @ np.linalg.solve(
        tangent[np.ix_(translations, translations)], coupling
    )
    expected = np.linalg.eigvalsh(relaxed)[0]
    assert indexer._rotational_margin(ka, kb, load, z, distance, offset) == pytest.approx(
        expected, abs=2e-6
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"camber": 0.0}, "An internal leaf mode is unstable"),
        ({"spacing_mm": 1.0, "shuttle_mm": 3.0}, "A free rotation loses stiffness"),
    ],
)
def test_negative_controls_reject_unstable_held_modes(wave, changes, message):
    geometry, brief, _ = wave
    with pytest.raises(ValueError, match=message):
        indexer.solve(geometry.model_copy(update=changes), brief, _SEGMENTS)
