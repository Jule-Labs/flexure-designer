"""One passing and one failing cut blank for the #23 plate comparison."""

import math

import pytest
from shapely.geometry import LineString

from flexure_designer_gen3.builder.notch_plate_check import (
    elliptical_notch_plate_compliance,
    elliptical_specimen_polygon,
    specimen_polygon,
)
from flexure_designer_gen3.builder.variable_section import (
    EllipticalNotchProfile,
    ProfileChain,
    UniformProfile,
    stepped_compliance,
    stepped_segments,
)


@pytest.mark.parametrize("a", [1.5, 3, 6])
def test_ellipse_cut_keeps_both_end_blocks(a):
    notch = EllipticalNotchProfile(a, 3, 1)
    blank = elliptical_specimen_polygon(notch, 7)
    assert blank.bounds == pytest.approx((-7, -3.5, 2 * a + 7, 3.5))
    assert blank.area == pytest.approx(7 * (2 * a + 14) - math.pi * a * 3, rel=1e-5)
    for x in (0, a / 2, a, 2 * a):
        cut = blank.intersection(LineString([(x, -4), (x, 4)]))
        assert cut.length == pytest.approx(notch.thickness_at(x), abs=5e-5)
    if a == 3:
        assert blank.equals(specimen_polygon(3, 1, 7))


@pytest.mark.parametrize("a,expected", [(1.5, (-0.2681, -0.2721)), (6, (-0.0342, -0.0375))])
def test_compliance_error_against_plate(a, expected):
    block = UniformProfile(7, 7)
    profile = ProfileChain((block, EllipticalNotchProfile(a, 3, 1), block))
    beam = stepped_compliance(stepped_segments(profile, 64), E_mpa=200_000, depth_mm=3)
    plate = elliptical_notch_plate_compliance(
        a, 3, 1, block_mm=7, E_mpa=200_000, poisson=0.3, depth_mm=3, elements_across=8
    )
    errors = beam[2, 2] / plate.moment_compliance - 1, beam[1, 1] / plate.force_compliance - 1
    assert errors == pytest.approx(expected, abs=0.005)
