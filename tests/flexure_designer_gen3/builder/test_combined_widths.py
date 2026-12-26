"""Cross-check simultaneous width changes against raw Studio screen results."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.studio import Selection
from flexure_designer_gen3.builder.width_study import WidthPlan, study

from .test_coupler_width import FOLDED_15


def _check_combined(report, reference):
    rows = {case["name"]: case for case in report["cases"]}
    features = rows[reference]["widths_mm"]
    for side in ("low", "high"):
        metrics = report["feature_effects"]["combined"][side]["metrics"]
        for key in ("force_n", "signed_input_output_ratio", "peak_stress_mpa"):
            base = rows[reference][key]
            combined = rows[f"all_{side}"][key] - base
            added = sum(rows[f"{feature}_{side}"][key] - base for feature in features)
            assert metrics[key]["combined_delta"] == pytest.approx(combined)
            assert metrics[key]["sum_of_deltas"] == pytest.approx(added)
            assert metrics[key]["residual"] == pytest.approx(combined - added)


def test_guide_combined_changes_include_process_failures():
    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    guide = Selection(spec=saved["spec"], **saved["size"])
    report = study(guide, WidthPlan(variation_mm=0.05))
    assert len(report["cases"]) == 11
    low = next(row for row in report["cases"] if row["name"] == "all_low")
    assert low["process_limits_passed"] is False
    _check_combined(report, "nominal")


def test_locked_reducer_combined_changes_count_bias_once():
    reducer = Selection(spec={**FOLDED_15, "coupler_mm": 0.8}, depth=3, thickness=0.5, arm=8)
    report = study(reducer, WidthPlan(bias_mm=0.02, variation_mm=0.01))
    rows = {row["name"]: row for row in report["cases"]}
    assert rows["bias"]["force_n"] != rows["nominal"]["force_n"]
    assert rows["all_high"]["widths_mm"]["coupler"] == pytest.approx(0.83)
    _check_combined(report, "bias")


def test_missing_prediction_affects_only_dependent_deltas(monkeypatch):
    from flexure_designer_gen3.builder import width_study

    def evaluate(comp, process, widths):
        changed = sum(w > 0.6 for w in widths.values())
        return {
            "force_n": None if changed == 1 else 2 + changed,
            "peak_stress_mpa": None if changed == 4 else 20 + changed,
            "signed_input_output_ratio": 1,
            "solve_error": None,
            "motion_clearance": True,
            "slot_clearance": True,
            "geometry_passed": True,
            "process_limits_passed": True,
        }

    monkeypatch.setattr(width_study, "_evaluate", evaluate)
    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    guide = Selection(spec=saved["spec"], **saved["size"])
    report = study(guide, WidthPlan(variation_mm=0.05))
    metrics = report["feature_effects"]["combined"]["high"]["metrics"]
    assert metrics["force_n"] == {"combined_delta": 4, "sum_of_deltas": None, "residual": None}
    assert metrics["peak_stress_mpa"] == {
        "combined_delta": None,
        "sum_of_deltas": 4,
        "residual": None,
    }
    assert metrics["signed_input_output_ratio"]["residual"] == 0
