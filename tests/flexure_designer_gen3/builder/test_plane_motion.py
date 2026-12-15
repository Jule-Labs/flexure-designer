import json

import numpy as np
import pytest
from scipy import sparse
from shapely.geometry import MultiPolygon, box

from flexure_designer_gen3.builder import plane_motion, realized_mesh

_YOUNG = 200000.0
_POISSON = 0.3
_DEPTH = 3.0


def _triangle():
    corners = np.array([[0.5, 1.0], [1.8, 1.1], [1.1, 2.2]])
    midpoints = 0.5 * (corners + np.roll(corners, -1, axis=0))
    points = np.vstack((corners, midpoints))
    conn = np.array([[0, 1, 2, 3, 4, 5]])
    return points, conn, plane_motion._Plate(points, conn, _DEPTH, _YOUNG, _POISSON)


def test_finite_rigid_rotation_and_translation_are_stress_free():
    points, _, plate = _triangle()
    theta = 1.7
    c, s = np.cos(theta), np.sin(theta)
    rotation = np.array([[c, -s], [s, c]])
    displacement = points @ rotation.T + [3.0, -4.5] - points
    response = plate.evaluate(displacement.ravel(), tangent=True)
    np.testing.assert_allclose(response.internal_force, 0, atol=1e-8)
    np.testing.assert_allclose(response.von_mises, 0, atol=1e-8)
    assert response.min_det == pytest.approx(1.0)


def test_affine_uniaxial_plane_stress_matches_closed_form():
    points, _, plate = _triangle()
    strain_xx = 0.04
    stretch_x = np.sqrt(1 + 2 * strain_xx)
    stretch_yz = np.sqrt(1 - 2 * _POISSON * strain_xx)
    displacement = points * [stretch_x - 1, stretch_yz - 1]
    response = plate.evaluate(displacement.ravel(), tangent=False)
    expected_stress = _YOUNG * strain_xx * stretch_x / stretch_yz**2
    np.testing.assert_allclose(response.von_mises, expected_stress, rtol=1e-12)
    np.testing.assert_allclose(response.energy_density, 0.5 * _YOUNG * strain_xx**2)


def test_nonlinear_tangent_differentiates_internal_force_and_matches_linear_limit():
    points, conn, plate = _triangle()
    rng = np.random.default_rng(42)
    displacement = rng.normal(0.0, 0.03, plate.size)
    direction = rng.normal(0.0, 1.0, plate.size)
    response = plate.evaluate(displacement, tangent=True)
    step = 1e-6
    plus = plate.evaluate(displacement + step * direction, tangent=False).internal_force
    minus = plate.evaluate(displacement - step * direction, tangent=False).internal_force
    np.testing.assert_allclose(
        response.stiffness @ direction, (plus - minus) / (2 * step), rtol=1e-8
    )
    reference = realized_mesh.assemble_stiffness(points, conn, plate.material, _DEPTH)
    at_rest = plate.evaluate(np.zeros(plate.size), tangent=True).stiffness
    np.testing.assert_allclose(at_rest.toarray(), reference.toarray(), atol=1e-8)


def test_indefinite_free_tangent_with_positive_diagonal_is_rejected():
    with pytest.raises(ValueError, match="nonpositive_free_tangent"):
        plane_motion._positive_factor(sparse.csc_matrix([[1.0, 2.0], [2.0, 1.0]]))


def _trace(polygon, targets, **kwargs):
    settings = {
        "depth_mm": _DEPTH,
        "fixed_x_mm": 10.0,
        "drive_xy": (0.0, 0.0),
        "drive_radius_mm": 0.25,
        "resolution": 1,
        **kwargs,
    }
    return plane_motion.trace_plate(polygon, targets_mm=targets, **settings)


def test_clamped_strip_has_correct_small_deflection_and_finite_motion_response():
    strip = box(-10.0, -0.3, 10.0, 0.3)
    targets = [0.0, 1e-4, 0.25, 0.5, 0.0, -1e-4, -0.25, -0.5]
    result = _trace(strip, targets)
    assert result["resolved"], result["reason"]
    json.dumps(result, allow_nan=False)
    samples = result["samples"]
    assert [sample["travel_mm"] for sample in samples] == targets

    moment = _DEPTH * 0.6**3 / 12
    stiffness = 192 * _YOUNG * moment / 20.0**3
    assert samples[1]["force_n"] / targets[1] == pytest.approx(stiffness, rel=0.05)
    assert samples[1]["tangent_n_per_mm"] == pytest.approx(stiffness, rel=0.05)
    assert samples[3]["force_n"] > 1.4 * stiffness * targets[3]
    assert samples[-1]["force_n"] == pytest.approx(-samples[3]["force_n"], rel=0.002)
    assert samples[4]["force_n"] == samples[4]["energy_n_mm"] == 0
    assert samples[3]["stress_mpa"] > samples[1]["stress_mpa"] > 0
    assert samples[3]["peak_stress_mpa"] >= samples[3]["stress_mpa"]
    assert max(sample["residual_n"] for sample in samples) < 1e-4


def test_failed_leg_cannot_jump_to_next_target_but_can_reset(monkeypatch):
    advance = plane_motion._advance

    def requires_stable_positive_state(plate, previous, travel, *args):
        if travel > 0.13:
            raise ValueError("nonpositive_free_tangent")
        return advance(plate, previous, travel, *args)

    monkeypatch.setattr(plane_motion, "_advance", requires_stable_positive_state)
    result = _trace(box(-10, -0.3, 10, 0.3), [0, 0.1, 0.2, 0.3, 0, -0.1])
    assert not result["resolved"]
    assert result["reason"] == "nonpositive_free_tangent"
    assert result["reached_travel_mm"] == pytest.approx(0.13, abs=1e-3)
    assert result["target_travel_mm"] == 0.2
    assert [sample["target_index"] for sample in result["samples"]] == [0, 1, 4, 5]


def test_disconnected_or_unresolved_boundaries_are_rejected():
    separated = MultiPolygon([box(-10, -1, -3, 1), box(3, -1, 10, 1)])
    assert _trace(separated, [0, 0.1])["reason"] == "invalid_connected_polygon"
    assert _trace(box(-10, -1, 9.5, 1), [0, 0.1])["reason"] == "fixed_edges_unresolved"
    assert _trace(box(-10, 1, 10, 2), [0, 0.1])["reason"] == "drive_land_unresolved"
