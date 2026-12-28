"""Rectangular and stepped curved profiles for the notch hinge (issue #23)."""

import dataclasses

import pytest

import flexure_designer_gen3.builder  # noqa: F401  (registers modules)
from flexure_designer_gen3.builder.modules import notch_hinge as nh
from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

from ._formula_ref import circular_notch_rotation_compliance

BASE = {
    "notch_thickness_mm": 0.4,
    "notch_length_mm": 8.0,
    "lug_length_mm": 6.0,
    "rest_angle_deg": 0.0,
    "out_of_plane_thickness_mm": 3.0,
}


def _model(frag, port):
    return NonlinearModel(
        nodes=frag.nodes,
        elements=frag.elements,
        input_port=port,
        output_port=port,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


def test_default_profile_is_the_unchanged_rectangular_neck():
    a = nh._analysis(dict(BASE), instance_id="h")
    b = nh._analysis(dict(BASE, profile="rectangular"), instance_id="h")
    assert a == b
    assert len([e for e in a.elements if e.family == "blade"]) == 8
    assert len({e.inertia_mm4 for e in a.elements if e.family == "blade"}) == 1
    assert nh._geometry(dict(BASE), 0, 0) == nh._geometry(dict(BASE, profile="rectangular"), 0, 0)


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="profile"):
        nh._analysis(dict(BASE, profile="unknown"))
    audit = nh._audit(dict(BASE, profile="unknown"))
    assert audit["ok"] is False and "profile" in audit["error"]


def test_circular_fragment_is_a_stepped_neck():
    frag = nh._analysis(dict(BASE, profile="circular"), instance_id="h")
    neck = [e for e in frag.elements if e.family == "blade"]
    assert len(neck) == nh.CIRCULAR_DEFAULT_N_SEG
    t_of = [(12 * e.inertia_mm4 / 3.0) ** (1 / 3) for e in neck]
    # neck at mid-length; with an even count the two middle segments sit just off the minimum
    assert t_of[7] == pytest.approx(min(t_of)) and t_of[8] == pytest.approx(min(t_of))
    assert min(t_of) == pytest.approx(0.4, rel=0.05)
    assert t_of[0] > 3.0 and t_of[-1] > 3.0  # towards the blank height t + 2r = 8.4
    assert sum(e.length_mm for e in neck) == pytest.approx(8.0)
    names = {n.name for n in frag.nodes}
    assert {"h::a", "h::b", "h::k0", f"h::k{len(neck)}"} <= names


def test_circular_neck_rotational_compliance_matches_lobontiu():
    """Neck alone (clamp k0, moment at the last neck node) vs Lobontiu (2021) Eq. (A3.1), p. 135."""
    p = dict(BASE, profile="circular", rest_angle_deg=25.0)
    frag = nh._analysis(p, rotation_deg=40.0, instance_id="h")
    first, last = "h::k0", f"h::k{nh.CIRCULAR_DEFAULT_N_SEG}"
    res = solve_linear_frame(
        _model(frag, last),
        loads={last: (0.0, 0.0, 1.0)},
        fixed_dofs=[(first, 0), (first, 1), (first, 2)],
    )
    theta = res.displacements_mm[res.dof_map[last][2]]
    E = frag.elements[0].E_mpa
    ref = circular_notch_rotation_compliance(4.0, 0.4, E, 3.0)
    assert theta == pytest.approx(ref, rel=5e-3)


@pytest.mark.parametrize("length, in_range", [(8.0, True), (0.8, False)])
def test_circular_audit_converges_and_reports_range(length, in_range):
    audit = nh._audit(dict(BASE, profile="circular", notch_length_mm=length, rest_angle_deg=30.0))
    assert audit["converged"] is True, audit
    assert audit["profile"] == "circular"
    assert audit["radius_to_thickness"] == pytest.approx(length / 2 / 0.4)
    assert audit["profile_in_validated_range"] is in_range
    assert audit["actual_output_stroke_mm"] == pytest.approx(0.03, rel=1e-3)


def test_circular_outline_is_the_true_cut():
    from shapely.geometry import LineString, Polygon

    ring = nh._geometry(dict(BASE, profile="circular"), 0.0, 0.0)["outline"][1]
    poly = Polygon(ring)
    assert poly.is_valid
    # notch spans x = 6 .. 14 (after the 6 mm lug); width at mid-length t, at the ends t + 2r
    mid = LineString([(10.0, -5), (10.0, 5)]).intersection(poly)
    assert mid.length == pytest.approx(0.4, abs=1e-3)
    end = LineString([(6.0 + 1e-6, -5), (6.0 + 1e-6, 5)]).intersection(poly)
    assert end.length == pytest.approx(8.4, abs=0.01)
    # exact area of the blank minus two half discs: (t + 2r) 2r - pi r^2
    assert poly.area == pytest.approx(8.4 * 8.0 - 3.14159265 * 16.0, rel=2e-3)


@pytest.mark.parametrize("profile", [{"profile": "circular"},
                                     {"profile": "elliptical", "ellipse_depth_mm": 2.5}])
def test_curved_profile_in_a_composition_audits(profile):
    """Smoke: the flexure-pivot example with a curved notch still audits valid; lugs, ports
    and mount pads are those of the rectangular profile."""
    from flexure_designer_gen3.builder.audit import audit_composition
    from flexure_designer_gen3.builder.examples import _flexure_pivot

    comp = _flexure_pivot(notch=10.0)
    m = comp.modules[0]
    params = {k: v for k, v in m.parameters.items() if k != "n_seg"}
    params.update(profile)
    comp = dataclasses.replace(comp, modules=(dataclasses.replace(m, parameters=params),))
    r = audit_composition(comp)
    assert r.coupled_converged is True
    assert r.badge == "audit-valid", list(r.composition_issues)


def test_elliptical_audit_reports_ratios_without_claiming_validation():
    params = dict(BASE, profile="elliptical", ellipse_depth_mm=2.0, rest_angle_deg=30.0)
    audit = nh._audit(params)
    assert audit["converged"], audit
    assert audit["profile"] == "elliptical"
    assert audit["axial_to_radial_ratio"] == pytest.approx(2)
    assert audit["depth_to_thickness"] == pytest.approx(5)
    assert audit["profile_in_validated_range"] is None
    assert "stress concentration" in audit["profile_note"]
    assert audit["actual_output_stroke_mm"] == pytest.approx(0.03, rel=1e-3)
