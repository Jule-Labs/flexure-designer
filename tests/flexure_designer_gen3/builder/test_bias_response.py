"""Separate the common width bias from changes around the biased design."""

import pytest

from flexure_designer_gen3.builder import width_study
from flexure_designer_gen3.builder.width_study import Selection, WidthPlan, study

from .test_coupler_width import FOLDED_15


@pytest.fixture
def reducer():
    return Selection(spec={**FOLDED_15, "coupler_mm": 0.8}, depth=3, thickness=0.5, arm=8)


def test_seeded_changes_use_the_bias_as_reference(reducer):
    plan = WidthPlan(bias_mm=0.02, variation_mm=0.01, distribution="uniform", samples=2, seed=7)
    report = study(reducer, plan)
    nominal, bias, first, second = report["cases"]
    changes = report["response_changes"]
    assert changes["reference_case"] == "bias"
    for key in ("force_n", "signed_input_output_ratio", "peak_stress_mpa"):
        metric = changes["metrics"][key]
        assert metric["bias_delta"] == pytest.approx(bias[key] - nominal[key])
        expected = sorted(row[key] - bias[key] for row in (first, second))
        assert metric["variation_delta_range"] == pytest.approx(expected)


def test_nominal_only_has_zero_shift_and_no_variation_range(reducer):
    changes = study(reducer, WidthPlan())["response_changes"]
    assert changes["reference_case"] == "nominal"
    assert changes["metrics"]["force_n"] == {"bias_delta": 0, "variation_delta_range": None}


def test_missing_bias_metric_does_not_fall_back_to_nominal(reducer, monkeypatch):
    original = width_study._evaluate

    def missing_force(comp, process, widths):
        result = original(comp, process, widths)
        if widths["coupler"] == pytest.approx(0.82):
            result["force_n"] = None
        return result

    monkeypatch.setattr(width_study, "_evaluate", missing_force)
    plan = WidthPlan(bias_mm=0.02, variation_mm=0.01, distribution="uniform", samples=1, seed=7)
    report = study(reducer, plan)
    assert report["variation_ranges"]["metrics"]["force_n"]["range"] is not None
    metrics = report["response_changes"]["metrics"]
    assert metrics["force_n"] == {"bias_delta": None, "variation_delta_range": None}
    assert metrics["peak_stress_mpa"]["variation_delta_range"] is not None


def test_bounds_keep_available_changes_when_nominal_is_missing(reducer, monkeypatch):
    original = width_study._evaluate

    def missing_nominal(comp, process, widths):
        result = original(comp, process, widths)
        if widths["coupler"] == 0.8:
            result["force_n"] = None
        return result

    monkeypatch.setattr(width_study, "_evaluate", missing_nominal)
    report = study(reducer, WidthPlan(bias_mm=0.02, variation_mm=0.01))
    _, bias, *variations = report["cases"]
    changes = report["response_changes"]["metrics"]["force_n"]
    assert changes["bias_delta"] is None
    deltas = [row["force_n"] - bias["force_n"] for row in variations]
    assert changes["variation_delta_range"] == pytest.approx([min(deltas), max(deltas)])
