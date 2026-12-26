import math

import numpy as np
import pytest
from scipy.integrate import quad

from flexure_designer_gen3.builder.variable_section import (
    CircularNotchProfile,
    EllipticalNotchProfile,
    stepped_compliance,
    stepped_segments,
)


@pytest.mark.parametrize("args", [(0, 1, 0.5), (1, 0, 0.5), (1, 1, 0), (-1, 1, 0.5), (1, -1, 0.5)])
def test_elliptical_profile_rejects_nonpositive_parameters(args):
    with pytest.raises(ValueError):
        EllipticalNotchProfile(*args)


@pytest.mark.parametrize("args", [(math.inf, 1, 1), (1, math.nan, 1), (1, 1, math.inf)])
def test_elliptical_profile_rejects_nonfinite_parameters(args):
    with pytest.raises(ValueError):
        EllipticalNotchProfile(*args)


def test_equal_radii_match_circular_notch():
    ellipse = EllipticalNotchProfile(2.5, 2.5, 0.8)
    circle = CircularNotchProfile(2.5, 0.8)
    assert ellipse.length_mm == pytest.approx(circle.length_mm)
    assert ellipse.blank_thickness_mm == pytest.approx(circle.blank_thickness_mm)
    for s in np.linspace(0, ellipse.length_mm, 101):
        assert ellipse.thickness_at(s) == pytest.approx(circle.thickness_at(s), rel=1e-12)


def test_outline_samples_half_ellipse_by_angle():
    a, b, t = 3.0, 1.5, 0.6
    p = EllipticalNotchProfile(a, b, t)
    with pytest.raises(ValueError):
        p.outline_half_widths(0)
    pts = p.outline_half_widths(8)
    assert len(pts) == 9
    for k, (s, half_width) in enumerate(pts):
        phi = math.pi * k / 8
        assert s == pytest.approx(a * (1 - math.cos(phi)))
        assert half_width == pytest.approx((t + 2 * b * (1 - math.sin(phi))) / 2)


def test_stepped_compliance_converges_to_continuous_integral():
    p = EllipticalNotchProfile(3.0, 1.2, 0.7)
    E, depth = 2000.0, 2.0
    L = p.length_mm
    exact_c22 = quad(lambda s: (L - s) ** 2 * 12 / (E * depth * p.thickness_at(s) ** 3), 0, L)[0]
    coarse = stepped_compliance(stepped_segments(p, 24), E_mpa=E, depth_mm=depth)[1, 1]
    fine = stepped_compliance(stepped_segments(p, 192), E_mpa=E, depth_mm=depth)[1, 1]
    assert abs(fine - exact_c22) < abs(coarse - exact_c22)
    assert fine == pytest.approx(exact_c22, rel=2e-3)
