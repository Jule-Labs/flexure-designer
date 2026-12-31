"""Parabolic notch geometry and stepped FE sections share one waist profile."""

import math
from dataclasses import replace
from typing import Any

import pytest
from shapely.geometry import LineString, Polygon

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.modules import notch_hinge as nh
from flexure_designer_gen3.builder.variable_section import ParabolicNotchProfile

BASE: dict[str, Any] = {
    "profile": "parabolic",
    "notch_thickness_mm": 0.4,
    "notch_length_mm": 8.0,
    "parabolic_depth_mm": 1.5,
    "lug_length_mm": 6.0,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 16,
}


def test_rotated_outline_has_exact_waist_and_end_widths() -> None:
    params = dict(BASE, rest_angle_deg=30.0)
    x0, y0 = 8.0, -2.0 + 3.0 * math.sqrt(3)
    cut = Polygon(nh._geometry(params, 5, -2, 60)["outline"][1])
    assert cut.is_valid
    assert cut.bounds == pytest.approx((x0 - 1.7, y0, x0 + 1.7, y0 + 8.0))
    for y, width in ((y0, 3.4), (y0 + 4.0, 0.4), (y0 + 8.0, 3.4)):
        across = LineString([(x0 - 2, y), (x0 + 2, y)])
        assert cut.intersection(across).length == pytest.approx(width)
    assert cut.area == pytest.approx(8.0 * (0.4 + 2.0 * 1.5 / 3.0), rel=2e-3)


def test_parabolic_fe_midpoint_widths_and_fragment() -> None:
    frag = nh._analysis(BASE, instance_id="para")
    nodes = {node.name: node for node in frag.nodes}
    blades = [element for element in frag.elements if element.family == "blade"]
    assert frag.instance_id == "para"
    assert {terminal.port_id for terminal in frag.port_terminals} == {"port_a", "port_b"}
    assert len(blades) == BASE["n_seg"]
    assert sum(element.length_mm for element in blades) == pytest.approx(BASE["notch_length_mm"])

    for element in blades:
        start = nodes[element.node_a]
        station_mid = start.x_mm - BASE["lug_length_mm"] + element.length_mm / 2
        u = (station_mid - BASE["notch_length_mm"] / 2) / (BASE["notch_length_mm"] / 2)
        width = BASE["notch_thickness_mm"] + 2 * BASE["parabolic_depth_mm"] * u**2
        assert element.area_mm2 == pytest.approx(BASE["out_of_plane_thickness_mm"] * width)
        assert element.inertia_mm4 == pytest.approx(
            BASE["out_of_plane_thickness_mm"] * width**3 / 12
        )


@pytest.mark.parametrize("depth", [None, 0, -1, math.inf, math.nan, True])
def test_parabolic_profile_requires_finite_positive_depth(depth: float | None) -> None:
    params = dict(BASE)
    if depth is None:
        params.pop("parabolic_depth_mm")
    else:
        params["parabolic_depth_mm"] = depth
    with pytest.raises(ValueError):
        nh._geometry(params, 0, 0)
    with pytest.raises(ValueError):
        nh._analysis(params)


def test_parabolic_audit_is_experimental_without_circular_validation_claims() -> None:
    result = nh._audit(BASE, target_output_stroke_mm=0.01)
    assert result["profile"] == "parabolic"
    assert result["profile_in_validated_range"] is None
    note = result["profile_note"].lower()
    assert "experimental" in note
    assert "circular" not in note


def test_odd_outline_resolution_still_includes_waist() -> None:
    profile = ParabolicNotchProfile(4, 1.5, 0.4)
    assert (4, 0.2) in profile.outline_half_widths(5)
    with pytest.raises(ValueError):
        profile.outline_half_widths(0)


def test_pivot_round_trip_keeps_profile_and_reports_overstress() -> None:
    design = get_example("flexure_pivot")
    (hinge,) = design.modules
    params = dict(hinge.parameters, profile="parabolic", parabolic_depth_mm=1.0, n_seg=32)
    pivot = replace(design, modules=(replace(hinge, parameters=params),))
    restored = composition_from_dict(composition_to_dict(pivot))
    assert restored.modules[0].parameters == params
    report = audit_composition(restored)
    assert report.coupled_converged
    evidence = report.per_module[0].evidence
    assert evidence["profile"] == "parabolic"
    assert evidence["parabolic_depth_mm"] == 1
    assert evidence["max_sum_stress_mpa"] > evidence["stress_ceiling_mpa"]
    assert report.badge == "audit-failed"
