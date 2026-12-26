"""Regression for the tolerance / robustness → manufacturing-yield analysis
(``builder/tolerance.py``).

`tolerance_analysis` Monte-Carlo perturbs the flexure blades' dimensional params within the
process tolerance and reports a yield fraction + distributions + sensitivity. The per-sample
physics is the FAST linear path, so a modest sample count runs in a couple of seconds; the
discriminating cases use real perturbation and are ``slow``-marked.

Contracts pinned (linear-regime estimate, loose bands):
- a robust design reports high yield; a design with blades near the process floor reports a
  REDUCED yield with a ``min_feature`` failure mode (the printability gap the gate's warn-tier
  min-feature check misses);
- a tight stress spec produces a stress-bound yield < 1.0;
- the sensitivity ranking surfaces blade-thickness ASYMMETRY → parasitic;
- fail-closed on a no-input composition; determinism for a fixed seed.

Design + decisions: docs/experiments/2026-06-19-tool-maturation-overnight-plan.md.
"""
from __future__ import annotations

import dataclasses

import pytest

from flexure_designer_gen3.builder.architectures import get_builder
from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
from flexure_designer_gen3.builder.composition import (
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.tolerance import tolerance_analysis


def _set_blade_thickness(comp, t_mm):
    return dataclasses.replace(comp, modules=tuple(
        dataclasses.replace(m, parameters={**m.parameters, "thickness_mm": t_mm})
        if m.module_id == "fixed_guided_blade" else m for m in comp.modules))


def test_no_input_fails_closed():
    """A composition with no input anchor returns ok=False with a note, never raises."""
    g = get_builder("fact_y_guide")({})
    cd = composition_to_dict(g)
    cd["anchors"] = [a for a in cd["anchors"] if a.get("role") != "input"]
    r = tolerance_analysis(composition_from_dict(cd), "wire_edm", n_samples=10)
    assert r["ok"] is False
    assert "input" in r["note"]


def test_unlowerable_composition_fails_closed():
    """A composition that raises inside lowering (unknown module) returns ok=False, not a crash
    (reviewer High — nominal lowering was outside the try)."""
    cd = composition_to_dict(get_builder("fact_y_guide")({}))
    if cd["modules"]:
        cd["modules"][0]["module_id"] = "not_a_real_module"
    r = tolerance_analysis(composition_from_dict(cd), "wire_edm", n_samples=5)
    assert r["ok"] is False
    assert "lower" in r["note"].lower() or "module" in r["note"].lower()


@pytest.mark.slow
def test_yield_denominator_counts_all_requested_samples():
    """Yield is over ALL requested samples, not just solved ones (reviewer High): n_solved ≤
    n_samples, and yield_frac = n_pass / n_samples (a robust design still reads ~1.0)."""
    r = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=120, seed=2)
    assert r["ok"] is True
    assert r["n_samples"] == 120
    assert r["n_solved"] <= 120
    # robust design: essentially every requested sample passes
    assert r["yield_frac"] >= 0.95


@pytest.mark.slow
def test_missing_stress_fails_closed_when_required():
    """If a spec requires a stress limit but the stress proxy is unavailable, the sample fails
    (reviewer Medium) — a None stress must not silently pass a stress-gated requirement."""
    import flexure_designer_gen3.builder.tolerance as tol_mod
    orig = tol_mod._max_bending_stress_mpa
    tol_mod._max_bending_stress_mpa = lambda *a, **k: None   # force stress unavailable
    try:
        r = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=40, seed=3,
                               spec={"ratio_target": 1.0, "ratio_tol_frac": 0.5,
                                     "max_parasitic_frac": 1.0, "max_stress_mpa": 1500.0,
                                     "rated_input_stroke_mm": 1.0, "require_gate_pass": False})
    finally:
        tol_mod._max_bending_stress_mpa = orig
    assert r["ok"] is True
    assert r["yield_frac"] == 0.0
    assert r["fail_breakdown"].get("stress", 0) > 0


@pytest.mark.slow
def test_robust_design_high_yield_and_shape():
    """A healthy guide reports a well-formed result: high yield, labelled linear fidelity,
    per-metric distributions, and a sensitivity ranking led by asymmetry→parasitic."""
    r = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=150, seed=1)
    assert r["ok"] is True
    assert r["fidelity"] == "linear-regime estimate"
    assert r["yield_frac"] >= 0.95
    assert r["n_samples"] >= 100
    for k in ("ratio", "parasitic", "stress_mpa"):
        d = r["distributions"][k]
        assert {"mean", "std", "p5", "p50", "p95"} <= set(d)
    # the asymmetry predictor (std of per-blade thickness deltas) drives parasitic motion
    top = r["sensitivity"][0]
    assert top["driver"] == "std_d_thickness" and top["metric"] == "parasitic"
    assert abs(top["corr"]) > 0.5


@pytest.mark.slow
def test_thin_blade_reduces_yield_via_min_feature():
    """A blade near the wire-EDM floor (0.36 mm vs 0.35 floor) loses yield to sub-floor cuts —
    the printability failure mode the gate's warn-tier min-feature check does NOT fail on."""
    comp = _set_blade_thickness(get_builder("fact_y_guide")({}), 0.36)
    r = tolerance_analysis(comp, "wire_edm", n_samples=300, seed=5)
    assert r["ok"] is True
    assert r["yield_frac"] < 0.98          # a real scrap rate
    assert r["fail_breakdown"].get("min_feature", 0) > 0


@pytest.mark.slow
def test_tight_stress_spec_is_stress_bound():
    """A stress spec just under the distribution gives a stress-bound yield < 1 (the analysis
    responds to the requirement, not just the geometry)."""
    spec = {"ratio_target": 1.0, "ratio_tol_frac": 0.5, "max_parasitic_frac": 1.0,
            "max_stress_mpa": 645.0, "rated_input_stroke_mm": 2.0, "require_gate_pass": False}
    r = tolerance_analysis(build_bistable_toggle(), "wire_edm", n_samples=200, seed=5, spec=spec)
    assert r["ok"] is True
    assert 0.0 < r["yield_frac"] < 1.0
    assert r["fail_breakdown"].get("stress", 0) > 0


@pytest.mark.slow
def test_determinism_for_fixed_seed():
    r1 = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=80, seed=7)
    r2 = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=80, seed=7)
    assert r1["yield_frac"] == r2["yield_frac"]
    assert r1["distributions"]["stress_mpa"]["mean"] == r2["distributions"]["stress_mpa"]["mean"]


@pytest.mark.slow
def test_partial_spec_merges_over_defaults():
    """A PARTIAL spec (only max_stress_mpa) merges over the auto-derived defaults instead of
    KeyError-ing downstream — the requirements card sends partial specs."""
    r = tolerance_analysis(get_builder("fact_y_guide")({}), "wire_edm", n_samples=40, seed=1,
                           spec={"max_stress_mpa": 1500.0})
    assert r["ok"] is True
    assert r["spec"]["max_stress_mpa"] == 1500.0
    assert "ratio_target" in r["spec"] and "min_feature_mm" in r["spec"]   # filled from defaults
    assert 0.0 <= r["yield_frac"] <= 1.0


@pytest.mark.slow
def test_endpoint_round_trips():
    """POST /api/builder/tolerance returns a yield analysis for a composition."""
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app
    client = TestClient(app)
    comp = composition_to_dict(get_builder("fact_y_guide")({}))
    r = client.post("/api/builder/tolerance",
                    json={"composition": comp, "process": "wire_edm", "n_samples": 60, "seed": 1})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    assert 0.0 <= d["yield_frac"] <= 1.0
    assert "distributions" in d and "sensitivity" in d


@pytest.mark.parametrize("material,expected", [("petg", 47.0), ("Al6061T6", 276.0)])
def test_default_stress_limit_follows_material(material, expected):
    from flexure_designer_gen3.builder.materials import with_material

    guide = with_material(get_builder("fact_y_guide")({}), material)
    result = tolerance_analysis(guide, "fdm", n_samples=2, require_gate=False)
    assert result["ok"] and result["spec"]["max_stress_mpa"] == expected


def test_weakest_material_limits_mixed_batch(monkeypatch):
    from flexure_designer_gen3.builder import tolerance
    from flexure_designer_gen3.builder.materials import with_material

    guide = with_material(get_builder("fact_y_guide")({}), "spring_steel")
    blade = next(m for m in guide.modules if m.module_id == "fixed_guided_blade")
    blade.parameters["material"] = "petg"
    monkeypatch.setattr(tolerance, "_max_bending_stress_mpa", lambda *_: 48.0)
    result = tolerance_analysis(guide, n_samples=3, require_gate=False)
    assert result["spec"]["max_stress_mpa"] == 47.0
    assert result["fail_breakdown"]["stress"] == 3 and result["yield_frac"] == 0


def test_all_compliant_dimensions_perturbed_even_when_implicit():
    import numpy as np

    from flexure_designer_gen3.builder import ModuleInstance
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS
    from flexure_designer_gen3.builder.tolerance import _perturb

    widths = {
        "fixed_guided_blade": ("thickness_mm", 0.5),
        "fixed_fixed_blade": ("thickness_mm", 0.5),
        "notch_hinge": ("notch_thickness_mm", 0.4),
        "cross_spring_pivot": ("blade_width_mm", 0.5),
        "lever": ("hinge_thickness_mm", 0.5),
    }
    assert widths.keys() == COMPLIANT_MODULE_IDS
    modules = tuple(ModuleInstance(k, k, 0, 0) for k in widths)
    comp = dataclasses.replace(get_builder("fact_y_guide")({}), modules=modules)
    sample, deltas, minimum = _perturb(comp, np.random.default_rng(42), 0.02, 0.013)
    assert len(set(deltas)) == len(widths)
    for m, delta in zip(sample.modules, deltas, strict=True):
        key, nominal = widths[m.module_id]
        assert 0 < abs(delta) <= 0.02
        assert m.parameters[key] == pytest.approx(nominal + delta)
        assert m.parameters["out_of_plane_thickness_mm"] == pytest.approx(3.013)
    assert minimum == sample.modules[2].parameters["notch_thickness_mm"]
    assert all(not m.parameters for m in comp.modules)


def test_unknown_process_has_no_tolerance_band():
    result = tolerance_analysis(get_builder("fact_y_guide")({}), "laser", n_samples=1)
    assert not result["ok"] and "laser" in result["note"]
    assert "tolerance_3sigma_mm" not in result


@pytest.mark.parametrize("error", [RuntimeError, TypeError, IndexError, AttributeError])
def test_gate_exception_reports_reason_and_counts_as_scrap(monkeypatch, error):
    from flexure_designer_gen3.builder import tolerance

    def broken_gate(*args, **kwargs):
        raise error("geometry unavailable")

    monkeypatch.setattr(tolerance, "gate_manufacturability", broken_gate)
    result = tolerance_analysis(get_builder("fact_y_guide")({}), n_samples=2)
    assert f"{error.__name__}: geometry unavailable" in result["note"]
    assert result["fail_breakdown"]["gate"] == 2 and result["yield_frac"] == 0


def test_legacy_guide_without_live_analysis_fails_closed():
    from flexure_designer_gen3.builder import ModuleInstance

    module = ModuleInstance("legacy", "parallel_guide_y", 0, 0)
    comp = dataclasses.replace(get_builder("fact_y_guide")({}), modules=(module,))
    result = tolerance_analysis(comp, n_samples=1)
    assert not result["ok"] and "parallel_guide_y" in result["note"]


def test_prefilled_stress_target_cannot_relax_aluminium_strength():
    from flexure_designer_gen3.builder.examples import get_example
    from flexure_designer_gen3.builder.materials import with_material

    comp = with_material(get_example("parallel_guide"), "Al6061T6")
    comp = dataclasses.replace(comp, anchors=tuple(
        dataclasses.replace(a, max_stroke_mm=1.0) if a.role == "input" else a
        for a in comp.anchors))
    result = tolerance_analysis(comp, n_samples=30, require_gate=False,
                                spec={"max_stress_mpa": 1500})
    assert result["nominal"]["stress_mpa"] == pytest.approx(458.5, abs=1)
    assert result["spec"]["max_stress_mpa"] == 276
    assert result["yield_frac"] == 0
    assert result["fail_breakdown"]["stress"] == 30


def test_unknown_material_has_no_batch_yield():
    comp = get_builder("fact_y_guide")({})
    blade = next(m for m in comp.modules if m.module_id == "fixed_guided_blade")
    blade.parameters["material"] = "Al6061-T6"
    result = tolerance_analysis(comp, n_samples=1, require_gate=False)
    assert not result["ok"] and "strength unavailable" in result["note"]
