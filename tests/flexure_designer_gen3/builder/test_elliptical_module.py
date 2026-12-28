"""Elliptical notch geometry and the stepped beam must describe the same cut."""

import math

import pytest
from shapely.geometry import LineString, Polygon

from flexure_designer_gen3.builder.modules import notch_hinge as nh

BASE = {
    "profile": "elliptical",
    "notch_thickness_mm": 0.4,
    "notch_length_mm": 8.0,
    "lug_length_mm": 6.0,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 16,
}


def test_equal_axes_reproduce_circular_outline_and_sections():
    ellipse = dict(BASE, ellipse_depth_mm=4.0)
    circle = dict(BASE, profile="circular")
    ring = Polygon(nh._geometry(ellipse, 0, 0)["outline"][1])
    reference = Polygon(nh._geometry(circle, 0, 0)["outline"][1])
    assert ring.hausdorff_distance(reference) < 1e-9

    def sections(params):
        return [
            (e.length_mm, e.area_mm2, e.inertia_mm4)
            for e in nh._analysis(params).elements if e.family == "blade"
        ]

    for actual, expected in zip(sections(ellipse), sections(circle), strict=True):
        assert actual == pytest.approx(expected)


def test_rotated_ellipse_outline_and_section_midpoints():
    # A 60 degree placement and 30 degree rest angle put the neck along world +y.
    params = dict(BASE, ellipse_depth_mm=1.5, rest_angle_deg=30.0)
    x0, y0 = 5.0 + 3.0, -2.0 + 3.0 * math.sqrt(3)
    cut = Polygon(nh._geometry(params, 5, -2, 60)["outline"][1])
    assert cut.is_valid
    assert cut.bounds == pytest.approx((x0 - 1.7, y0, x0 + 1.7, y0 + 8))
    waist = LineString([(x0 - 2, y0 + 4), (x0 + 2, y0 + 4)])
    assert cut.intersection(waist).length == pytest.approx(0.4)
    assert cut.area == pytest.approx(8 * 3.4 - math.pi * 4 * 1.5, rel=2e-3)

    frag = nh._analysis(params, 5, -2, 60)
    nodes = {node.name: node for node in frag.nodes}
    blades = [e for e in frag.elements if e.family == "blade"]
    assert len(blades) == 16
    s = 0.0
    for e in blades:
        start = nodes[e.node_a]
        assert (start.x_mm, start.y_mm) == pytest.approx((x0, y0 + s))
        u = (s + e.length_mm / 2 - 4) / 4
        width = 0.4 + 3 * (1 - math.sqrt(1 - u**2))
        assert e.area_mm2 == pytest.approx(3 * width)
        assert e.inertia_mm4 == pytest.approx(3 * width**3 / 12)
        s += e.length_mm
    assert s == pytest.approx(8)


@pytest.mark.parametrize("depth", [None, 0, -1, math.inf, math.nan])
def test_ellipse_requires_positive_finite_depth(depth):
    params = dict(BASE)
    if depth is not None:
        params["ellipse_depth_mm"] = depth
    with pytest.raises(ValueError):
        nh._geometry(params, 0, 0)
    with pytest.raises(ValueError):
        nh._analysis(params)
