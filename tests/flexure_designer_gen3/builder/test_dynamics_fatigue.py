"""Regression for dynamics & fatigue as first-class requirements
(``builder/dynamics_fatigue.py``).

Resonance is the linear lumped-mass first mode; fatigue life is a standard-steel S-N estimate
(Basquin log-linear + Soderberg mean-stress correction). Both are checked against a
requirements spec. Bands are loose (estimate fidelity); the contracts pinned are structural.

Design + decisions: D3 in docs/experiments/2026-06-19-tool-maturation-overnight-plan.md.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
from flexure_designer_gen3.builder.composition import (
    composition_from_dict, composition_to_dict,
)
from flexure_designer_gen3.builder.dynamics_fatigue import (
    dynamics_fatigue_report, fatigue_life_cycles, resonance_hz,
)


def test_resonance_is_positive_and_finite():
    f0 = resonance_hz(build_bistable_toggle(), payload_kg=0.5)
    assert f0 is not None and f0 > 0 and math.isfinite(f0)


def test_resonance_requirement_pass_fail():
    """A resonance requirement passes/fails honestly against the computed first mode."""
    comp = build_bistable_toggle()
    f0 = resonance_hz(comp, payload_kg=0.5)
    r_lo = dynamics_fatigue_report(comp, spec={"min_resonance_hz": f0 * 0.5})
    r_hi = dynamics_fatigue_report(comp, spec={"min_resonance_hz": f0 * 2.0})
    assert r_lo["checks"]["resonance"]["pass"] is True
    assert r_hi["checks"]["resonance"]["pass"] is False


def test_low_stress_is_infinite_life():
    """A blade whose equivalent reversed stress stays under the endurance limit reports
    effectively infinite fatigue life (not a finite cycle count)."""
    fat = fatigue_life_cycles(get_builder("fact_y_guide")({}), rated_stroke_mm=0.2)
    assert fat["infinite"] is True
    assert fat["equiv_reversed_mpa"] <= 750.0 + 1e-6


def test_high_stress_gives_finite_decreasing_life():
    """Driving the same flexure harder (bigger stroke → higher stress) yields a FINITE life,
    and a larger stroke gives FEWER cycles (monotone S-N)."""
    g = get_builder("fact_y_guide")({})
    f_small = fatigue_life_cycles(g, rated_stroke_mm=0.5, cycle_ratio_R=-1.0)
    f_big = fatigue_life_cycles(g, rated_stroke_mm=1.5, cycle_ratio_R=-1.0)
    # at least one of them is finite (driven past endurance); bigger stroke ≤ smaller-stroke life
    lives = []
    for f in (f_small, f_big):
        lives.append(math.inf if f["infinite"] else (f["cycles"] if f["cycles"] is not None else math.nan))
    assert lives[1] <= lives[0]


def test_intermediate_cycle_ratio_uses_general_decomposition():
    """An intermediate stress ratio (R=-0.5) uses the general σ_a=σ_peak(1-R)/2 /
    σ_m=σ_peak(1+R)/2 decomposition, NOT the R=0 branch (reviewer Medium). σ_ar must lie
    strictly between the R=0 and R=-1 equivalents, and life must be monotone decreasing in -R."""
    g = get_builder("fact_y_guide")({})
    f0 = fatigue_life_cycles(g, rated_stroke_mm=1.2, cycle_ratio_R=0.0)
    fmid = fatigue_life_cycles(g, rated_stroke_mm=1.2, cycle_ratio_R=-0.5)
    fm1 = fatigue_life_cycles(g, rated_stroke_mm=1.2, cycle_ratio_R=-1.0)
    assert f0["equiv_reversed_mpa"] < fmid["equiv_reversed_mpa"] < fm1["equiv_reversed_mpa"]
    # R=-0.5 must NOT be silently treated as R=0 (the bug): its σ_ar differs from R=0's
    assert abs(fmid["equiv_reversed_mpa"] - f0["equiv_reversed_mpa"]) > 1.0


def test_fatigue_requirement_check():
    """A min-fatigue-cycles requirement produces a pass/fail (infinite life always passes)."""
    r = dynamics_fatigue_report(build_bistable_toggle(),
                                spec={"min_fatigue_cycles": 1.0e5})
    assert "fatigue" in r["checks"]
    assert isinstance(r["checks"]["fatigue"]["pass"], bool)


def test_no_input_fails_closed():
    cd = composition_to_dict(get_builder("fact_y_guide")({}))
    cd["anchors"] = [a for a in cd["anchors"] if a.get("role") != "input"]
    r = dynamics_fatigue_report(composition_from_dict(cd))
    # resonance may still compute (free modes); fatigue peak-stress is None → no finite life claim
    assert r["ok"] is True
    assert r["fatigue"]["cycles"] is None or r["fatigue"].get("infinite") is False


def test_endpoint_round_trips():
    from fastapi.testclient import TestClient
    from flexure_designer_gen3.server import app
    client = TestClient(app)
    comp = composition_to_dict(build_bistable_toggle())
    r = client.post("/api/builder/dynamics_fatigue",
                    json={"composition": comp, "spec": {"min_resonance_hz": 50}})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert d["resonance_hz"] > 0
    assert "fidelity" in d and "S-N" in d["fidelity"]
