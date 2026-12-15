"""Finite-angle evidence for the rotation-controlled remote-centre screen."""

import json
from math import cos, radians, sin

import numpy as np
import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.pivot_study import PivotRequest, study


@pytest.fixture(scope="module")
def comparison() -> dict:
    return study(PivotRequest())


def test_nominal_and_compensated_sweep_have_distinct_centre_metrics(comparison: dict) -> None:
    nominal, compensated = comparison["variants"]
    assert nominal["id"] == "nominal"
    assert comparison["recommended_variant"] == compensated["id"] == "compensated"
    assert nominal["passed"] and compensated["passed"]
    assert nominal["max_drift_mm"] == pytest.approx(0.0166083, abs=1e-6)
    assert compensated["max_drift_mm"] == pytest.approx(0.0156937, abs=1e-6)
    assert nominal["rest_center_offset_mm"] == pytest.approx(0.2975194, abs=1e-6)
    assert compensated["rest_center_offset_mm"] < 1e-8
    assert compensated["aim_offset_mm"] == pytest.approx(30.3054632, abs=1e-6)
    assert nominal["max_instantaneous_center_migration_mm"] == pytest.approx(1.7750, abs=1e-4)
    assert compensated["max_instantaneous_center_migration_mm"] > 1.7
    for variant in (nominal, compensated):
        assert variant["mesh_segments_per_leaf"] == [8, 16]
        assert 0 < variant["mesh_agreement_mm"] < 0.0002
        assert variant["min_relative_stiffness"] > 0.47
        assert variant["max_equilibrium_residual_n"] < 1e-6
        assert variant["screened_drift_mm"] > variant["max_drift_mm"]
    assert json.dumps(comparison, allow_nan=False)


def test_centre_at_rest_matches_clamped_beam_tip_law(comparison: dict) -> None:
    request = PivotRequest()
    nominal = comparison["variants"][0]
    alpha = radians(request.convergence_half_angle_deg)
    width = nominal["geometry"]["leaves"][1]["attach_mm"][0]
    axial = request.out_of_plane_thickness_mm * request.blade_t_mm / request.blade_len_mm
    bending = axial * (request.blade_t_mm / request.blade_len_mm) ** 2
    sine, cosine = sin(alpha), cos(alpha)
    expected_center_y = (
        -axial * sine * cosine * width
        + bending * cosine * (sine * width + request.blade_len_mm / 2)
    ) / (axial * sine**2 + bending * cosine**2)
    samples = nominal["samples"]
    actual_center = samples[len(samples) // 2]["instantaneous_center_mm"]
    assert actual_center == pytest.approx([0.0, expected_center_y], abs=1e-8)


def test_sweep_reflects_and_preserves_rigid_tip_kinematics(comparison: dict) -> None:
    for variant in comparison["variants"]:
        samples = variant["samples"]
        assert samples[0]["angle_deg"] == -1.0
        assert samples[-1]["angle_deg"] == 1.0
        assert np.all(np.diff([sample["angle_deg"] for sample in samples]) > 0)
        rest = samples[len(samples) // 2]
        assert rest["angle_deg"] == rest["drift_mm"] == rest["actuation_torque_n_mm"] == 0
        geometry = variant["geometry"]
        aim = np.array(geometry["aim_mm"])
        target = np.array(geometry["target_mm"])
        for leaf in geometry["leaves"]:
            ground, attach = np.array(leaf["ground_mm"]), np.array(leaf["attach_mm"])
            delta, ray = ground - attach, attach - aim
            assert np.linalg.norm(delta) == pytest.approx(20.0)
            assert delta[0] * ray[1] - delta[1] * ray[0] == pytest.approx(0, abs=1e-11)
        for left, right in zip(samples, reversed(samples), strict=True):
            mirror = [-1.0, 1.0]
            assert left["drift_mm"] == pytest.approx(right["drift_mm"], abs=1e-8)
            assert left["actuation_torque_n_mm"] == pytest.approx(
                -right["actuation_torque_n_mm"], abs=1e-7
            )
            np.testing.assert_allclose(
                left["target_position_mm"],
                mirror * np.array(right["target_position_mm"]),
                atol=1e-8,
            )
            angle = radians(right["angle_deg"])
            rotation = np.array([[cos(angle), -sin(angle)], [sin(angle), cos(angle)]])
            translation = np.array(right["platform_translation_mm"])
            measured_target = np.array(right["target_position_mm"])
            np.testing.assert_allclose(measured_target, translation + rotation @ target, atol=1e-10)
            assert right["drift_mm"] == pytest.approx(np.linalg.norm(measured_target - target))
            for leaf, nodes in zip(geometry["leaves"], right["leaves_mm"], strict=True):
                assert nodes[0] == pytest.approx(leaf["ground_mm"], abs=1e-12)
                np.testing.assert_allclose(
                    nodes[-1], translation + rotation @ leaf["attach_mm"], atol=1e-10
                )


def test_tighter_allowance_distinguishes_aim_variants() -> None:
    nominal, compensated = study(PivotRequest(angle_deg=0.5, allowable_drift_mm=0.0044))["variants"]
    assert nominal["resolved"] and compensated["resolved"]
    assert nominal["screened_drift_mm"] == pytest.approx(0.004762, abs=1e-6)
    assert compensated["screened_drift_mm"] == pytest.approx(0.003964, abs=1e-6)
    assert not nominal["passed"]
    assert compensated["passed"]


def test_low_rest_offset_does_not_pass_excessive_finite_drift() -> None:
    nominal, compensated = study(PivotRequest(angle_deg=5))["variants"]
    assert nominal["resolved"] and compensated["resolved"]
    assert compensated["rest_center_offset_mm"] < 1e-8
    assert compensated["max_drift_mm"] == pytest.approx(0.3909565, abs=1e-6)
    assert not nominal["passed"] and not compensated["passed"]


def test_mesh_disagreement_cannot_pass_even_with_loose_allowance() -> None:
    request = PivotRequest(
        angle_deg=20,
        allowable_drift_mm=100,
        remote_center_offset_mm=100,
        convergence_half_angle_deg=5,
        blade_len_mm=80,
        blade_t_mm=0.1,
    )
    result = study(request)
    assert result["recommended_variant"] is None
    for variant in result["variants"]:
        assert variant["screened_drift_mm"] < request.allowable_drift_mm
        assert variant["mesh_agreement_mm"] > 0.02 * variant["max_drift_mm"]
        assert not variant["resolved"] and not variant["passed"]


@pytest.mark.parametrize(
    "options",
    [
        {"blade_len_mm": 8, "blade_t_mm": 1},
        {"angle_deg": 0},
        {"angle_deg": float("inf")},
        {"allowable_drift_mm": 0},
    ],
)
def test_request_rejects_unsupported_inputs(options: dict) -> None:
    with pytest.raises(ValidationError):
        PivotRequest(**options)
