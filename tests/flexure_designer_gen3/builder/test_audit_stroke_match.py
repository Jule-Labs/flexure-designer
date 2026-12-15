"""Stroke-matched audit (match_stroke, DEFAULT True since 2026-11-11) + extreme-fibre stress field.

``match_stroke=False`` must stay bit-identical to the historical force-controlled-at-linear-estimate
audit; the default (True) finds the load that actually reaches the declared input stroke
(membrane-stiffening designs stop short otherwise).
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.builder.audit import audit_composition, audit_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.nonlinear_stress_distribution import aggregate_stress_distribution


def _double_sided():
    from tests.flexure_designer_gen3.builder.test_design_bench_evaluate import _double_sided_guide
    return _double_sided_guide()


def test_flag_off_has_no_stroke_matching_and_is_the_historical_solve():
    a = audit_composition(_double_sided(), match_stroke=False)
    assert a.coupled_load_scale_multiplier == 1.0
    assert a.coupled_stroke_matched is None
    # the stiffening design stops short at the linear-estimate load and is badged failed (as before)
    assert a.coupled_input_stroke_ok is False
    assert a.coupled_actual_input_stroke_mm == pytest.approx(0.496, abs=0.01)
    assert a.badge == "audit-failed"


def test_default_is_stroke_matched():
    """2026-11-11 (Q-AUDIT-STROKE-MATCH): the product default is the matched solve."""
    a = audit_composition(_double_sided())
    assert a.coupled_stroke_matched is True
    assert a.coupled_actual_input_stroke_mm == pytest.approx(1.0, rel=0.01)
    assert a.badge == "audit-valid"
    assert audit_to_dict(a) == audit_to_dict(audit_composition(_double_sided(), match_stroke=True))


def test_default_equals_flag_off_physics_for_a_non_stiffening_design():
    """A non-stiffening design is physically identical in both modes (m=1 kept); only the
    provenance flag differs (None = unmatched solve requested, True = matched solve ran)."""
    comp = get_example("parallel_guide")
    default = audit_to_dict(audit_composition(comp))
    off = audit_to_dict(audit_composition(comp, match_stroke=False))
    assert default["coupled_stroke_matched"] is True and off["coupled_stroke_matched"] is None
    default.pop("coupled_stroke_matched"); off.pop("coupled_stroke_matched")
    assert default == off


def test_match_multiplier_is_capped_for_an_immobile_design():
    """A design whose input does not move at the linear-estimate load must not send the matcher
    to absurd loads (observed 1e132x before the cap); it is reported as not matched."""
    from flexure_designer_gen3.builder import audit as A
    calls = []

    class _CR:
        converged = True
        trajectory = [[0.0]]
        dof_map = {"n": [0]}

    def solve(m):
        calls.append(m)
        return {}, _CR()

    _m, _s, _cr, matched = A._match_stroke_multiplier(solve, ("n", 0), 0.1)
    assert matched is False
    assert max(calls) <= A._STROKE_MATCH_MAX_MULT


def test_flag_on_is_a_no_op_for_a_non_stiffening_design():
    comp = get_example("parallel_guide")
    off = audit_to_dict(audit_composition(comp))
    on = audit_to_dict(audit_composition(comp, match_stroke=True))
    assert on["coupled_load_scale_multiplier"] == 1.0
    for k in ("badge", "max_combined_stress_mpa", "max_bending_stress_mpa", "max_sum_stress_mpa",
              "coupled_actual_input_stroke_mm", "coupled_parasitic_mm", "coupled_signed_ratio"):
        assert on[k] == off[k], k


def test_flag_on_reaches_the_stroke_on_the_stiffening_design():
    a = audit_composition(_double_sided(), match_stroke=True)
    assert a.coupled_stroke_matched is True
    assert a.coupled_actual_input_stroke_mm == pytest.approx(1.0, rel=0.01)
    assert a.coupled_input_stroke_ok is True
    assert a.max_axial_stress_mpa == pytest.approx(312.0, rel=0.10)
    assert a.max_bending_stress_mpa == pytest.approx(987.0, rel=0.05)
    assert a.coupled_load_scale_multiplier > 3.0
    assert a.coupled_force_ratio_to_linear == pytest.approx(4.9, rel=0.1)   # ~230 N vs 46.5 N linear
    assert a.coupled_actuation_force_n == pytest.approx(229.0, rel=0.05)
    assert a.max_sum_stress_mpa >= a.max_combined_stress_mpa


def test_sum_stress_is_bending_plus_axial_hand_check():
    from types import SimpleNamespace

    def mk(eid, bend, axial):
        return SimpleNamespace(element_id=eid, body_name="b", max_bending_stress_proxy_mpa=bend,
                               axial_stress_proxy_mpa=axial, strain_energy_nmm=1.0, volume_mm3=1.0)
    blob = aggregate_stress_distribution([mk("a", 100.0, 10.0), mk("b", 40.0, 70.0), mk("c", 90.0, 30.0)])
    assert blob["max_combined_stress_proxy_mpa"] == 100.0          # unchanged: per-element max(b, a)
    assert blob["max_sum_stress_proxy_mpa"] == 120.0               # element c: 90 + 30
    assert blob["max_sum_stress_proxy_mpa"] >= blob["max_combined_stress_proxy_mpa"]
    assert aggregate_stress_distribution([])["max_sum_stress_proxy_mpa"] == 0.0
