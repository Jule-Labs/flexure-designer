"""Parabolic notch geometry and stepped-beam compliance (#23)."""

import math

import pytest
from scipy.integrate import quad

from flexure_designer_gen3.builder.variable_section import (
    ParabolicNotchProfile,
    stepped_compliance,
    stepped_segments,
)


def test_parabolic_notch_profile_shape_and_clamped_ends():
    profile = ParabolicNotchProfile(half_length_mm=10.0, cut_depth_mm=2.0, min_thickness=0.8)

    assert profile.length_mm == pytest.approx(20.0)
    assert profile.blank_thickness_mm == pytest.approx(4.8)
    assert profile.thickness_at(10.0) == pytest.approx(0.8)
    assert profile.thickness_at(5.0) == pytest.approx(1.8)
    assert profile.thickness_at(0.0) == pytest.approx(profile.blank_thickness_mm)
    assert profile.thickness_at(20.0) == pytest.approx(profile.blank_thickness_mm)
    assert profile.thickness_at(-2.0) == pytest.approx(profile.blank_thickness_mm)
    assert profile.thickness_at(22.0) == pytest.approx(profile.blank_thickness_mm)


@pytest.mark.parametrize("field", ["half_length_mm", "cut_depth_mm", "min_thickness"])
@pytest.mark.parametrize("value", [0.0, -1.0, float("nan"), float("inf")])
def test_parabolic_notch_rejects_nonpositive_or_nonfinite_dimensions(field, value):
    values = {"half_length_mm": 10.0, "cut_depth_mm": 2.0, "min_thickness": 0.8}
    values[field] = value
    with pytest.raises(ValueError):
        ParabolicNotchProfile(**values)


def test_128_segment_pure_moment_compliance_matches_independent_quadrature():
    profile = ParabolicNotchProfile(half_length_mm=10.0, cut_depth_mm=2.0, min_thickness=0.8)
    modulus_mpa, depth_mm = 200_000.0, 3.0
    reference = quad(
        lambda s: 12.0 / (modulus_mpa * depth_mm * (0.8 + 0.04 * (s - 10)**2) ** 3),
        0.0,
        profile.length_mm,
        points=[profile.half_length_mm],
        epsabs=0.0,
        epsrel=1e-12,
        limit=400,
    )[0]
    stepped = stepped_compliance(
        stepped_segments(profile, 128), E_mpa=modulus_mpa, depth_mm=depth_mm
    )[2, 2]

    assert math.isfinite(stepped)
    assert stepped == pytest.approx(reference, rel=5e-4)
