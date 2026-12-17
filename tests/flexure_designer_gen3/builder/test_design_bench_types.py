"""A1: design_bench data model (Requirements / DesignScorecard / Diagnostic)."""
import json

import pytest

from flexure_designer_gen3.builder.design_bench import (
    DesignScorecard, Diagnostic, MultiDofContract, Num, Requirements)

FULL = "beam-coupled-CR(n_seg=16)"


def _req(**kw):
    base = dict(spec_id="S6", tier="T2", goal_text="100:1 reducer", kinematic_class="reducer",
                axis="y", process="wire_edm", material_id="spring_steel", stroke_mm=1.0,
                ratio_in_over_out=100.0, stiffness_floors={"x": 20.0})
    base.update(kw)
    return Requirements(**base)


def test_requirements_roundtrip_and_band():
    r = _req(envelope_wh_mm=(90.0, 40.0))
    assert Requirements.from_json(r.to_json()) == r
    assert r.resolved_ratio_band == pytest.approx((70.0, 130.0))
    assert _req(ratio_in_over_out=4.0).resolved_ratio_band == pytest.approx((3.6, 4.4))
    m = _req(kinematic_class="stage_multidof", multi_dof=MultiDofContract(("in_a", "in_b"), "stage"))
    assert Requirements.from_dict(json.loads(m.to_json())) == m


@pytest.mark.parametrize("kw,frag", [
    (dict(kinematic_class="wobbler"), "kinematic_class"),
    (dict(stroke_mm=0.0), "stroke_mm"),
    (dict(stroke_mm=float("nan")), "stroke_mm"),
    (dict(ratio_in_over_out=None), "ratio"),
    (dict(ratio_in_over_out=0.01), "reducer needs"),       # amplifier value on a reducer
    (dict(kinematic_class="amplifier", ratio_in_over_out=100.0), "amplifier needs"),
    (dict(process="unknown_cut"), "process"),
    (dict(material_id="unobtainium"), "material_id"),
    (dict(kinematic_class="stage_multidof", ratio_in_over_out=None), "multi_dof"),
    (dict(axis="theta"), "stroke_rad"),
])
def test_requirements_validation(kw, frag):
    with pytest.raises(ValueError, match=frag):
        _req(**kw)


def test_requirements_unknown_key_rejected():
    d = _req().to_dict()
    d["bogus"] = 1
    with pytest.raises(ValueError, match="unknown keys"):
        Requirements.from_dict(d)


def _diag(**kw):
    base = dict(gate="G1", metric="min_gap", value=0.31, limit=0.8, margin_frac=-0.61,
                offending_ids=("coupler_2", "blade_5"), fidelity="gate-geometry",
                hint="widen the gap or lengthen the member")
    base.update(kw)
    return Diagnostic(**base)


def test_scorecard_roundtrip():
    sc = DesignScorecard("S6", "full", "fail", {"G3.combined": Num(120.0, "MPa", FULL)},
                         (_diag(),), notes=("x",))
    assert sc.verdict == "fail"
    assert DesignScorecard.from_json(sc.to_json()) == sc
    clean = DesignScorecard("S6", "full", "pass", {"G3.combined": Num(120.0, "MPa", FULL)})
    assert clean.verdict == "pass"
    assert DesignScorecard.from_json(clean.to_json()) == clean


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), float("-inf")])
def test_nonfinite_gate_input_is_error_never_pass(bad):
    sc = DesignScorecard("S6", "full", "pass", {"G3.combined": Num(bad, "MPa", FULL)})
    assert sc.verdict == "error" and "G3.combined" in sc.notes[-1]
    json.loads(sc.to_json())  # strict-serialisable (allow_nan=False)
    assert DesignScorecard.from_json(sc.to_json()).verdict == "error"
    assert DesignScorecard("S6", "full", "pass", diagnostics=(_diag(value=bad, margin_frac=0.1),)).verdict == "error"


def test_fast_tier_cannot_pass_or_fail():
    nums = {"G3.combined": Num(1.0, "MPa", "beam-linear-isotropic")}
    assert DesignScorecard("S6", "fast", "pass", nums).verdict == "unjudgeable"
    assert DesignScorecard("S6", "fast", "fail", nums).verdict == "unjudgeable"


def test_pass_contradictions_and_not_checked():
    nums = {"a": Num(1.0, "mm", "gate-geometry")}
    assert DesignScorecard("S", "full", "pass", nums, (_diag(),)).verdict == "error"
    assert DesignScorecard("S", "full", "pass", nums, not_checked=("motion_clearance",)).verdict == "unjudgeable"


def test_unknown_labels_rejected():
    with pytest.raises(ValueError, match="fidelity"):
        Num(1.0, "mm", "vibes")
    with pytest.raises(ValueError, match="verdict"):
        DesignScorecard("S", "full", "maybe")
    with pytest.raises(ValueError, match="tier"):
        DesignScorecard("S", "medium", "fail")


def test_stress_gate_roundtrip_default_and_rejection():
    assert _req().stress_gate == "combined"
    r = _req(stress_gate="bending")
    assert Requirements.from_json(r.to_json()) == r and r.to_dict()["stress_gate"] == "bending"
    # backward compat: a spec dict written before the field existed loads with the default
    d = _req().to_dict()
    del d["stress_gate"]
    assert Requirements.from_dict(d).stress_gate == "combined"
    with pytest.raises(ValueError, match="stress_gate"):
        _req(stress_gate="von_mises")


def test_force_ratio_to_linear_max_roundtrip_default_and_validation():
    assert _req().force_ratio_to_linear_max is None
    r = _req(force_ratio_to_linear_max=1.25)
    assert Requirements.from_json(r.to_json()) == r and r.to_dict()["force_ratio_to_linear_max"] == 1.25
    d = _req().to_dict()
    del d["force_ratio_to_linear_max"]          # spec files written before the field existed still load
    assert Requirements.from_dict(d).force_ratio_to_linear_max is None
    for bad in (1.0, 0.5, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="force_ratio_to_linear_max"):
            _req(force_ratio_to_linear_max=bad)


def test_stage_min_platform_mm_roundtrip_default_and_validation():
    assert _req().stage_min_platform_mm is None
    r = _req(stage_min_platform_mm=(26.0, 26.0))
    assert Requirements.from_json(r.to_json()) == r and r.to_dict()["stage_min_platform_mm"] == [26.0, 26.0]
    d = _req().to_dict()
    del d["stage_min_platform_mm"]              # spec files written before the field existed still load
    assert Requirements.from_dict(d).stage_min_platform_mm is None
    for bad in ((0.0, 5.0), (5.0, -1.0), (float("nan"), 5.0), (5.0, float("inf")), (True, 5.0), (5.0,),
                (1.0, 2.0, 3.0), 26.0):
        with pytest.raises(ValueError, match="stage_min_platform_mm"):
            _req(stage_min_platform_mm=bad)
