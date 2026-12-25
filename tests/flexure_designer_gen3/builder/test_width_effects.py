"""One-at-a-time sensitivity of Studio finished widths."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.studio import Selection
from flexure_designer_gen3.builder.width_study import WidthPlan, _feature_effects, study

from .test_coupler_width import FOLDED_15


def test_single_blade_effects_exclude_common_shifts():
    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    guide = Selection(spec=saved["spec"], **saved["size"])
    report = study(guide, WidthPlan(variation_mm=0.05))
    effects = report["feature_effects"]
    assert effects["reference_case"] == "nominal"
    assert effects["reference_checks"]["process_limits_passed"]
    assert effects["by_feature"].keys() == report["features"].keys()
    rows = {r["name"]: r for r in report["cases"]}
    for feature, pair in effects["by_feature"].items():
        for side in ("low", "high"):
            effect = pair[side]
            assert effect["case"] == f"{feature}_{side}"
            row = rows[effect["case"]]
            assert effect["finished_width_mm"] == row["widths_mm"][feature]
            for metric in ("force_n", "signed_input_output_ratio", "peak_stress_mpa"):
                expected = row[metric] - rows["nominal"][metric]
                assert effect["delta"][metric] == pytest.approx(expected)
            for key in effects["reference_checks"]:
                assert effect["checks"][key] is row[key]
    assert effects["by_feature"]["bB"]["low"]["checks"]["process_limits_passed"] is False


def test_locked_coupler_effect_is_relative_to_bias():
    selection = Selection(spec={**FOLDED_15, "coupler_mm": 0.8}, depth=3, thickness=0.5, arm=8)
    report = study(selection, WidthPlan(bias_mm=0.02, variation_mm=0.01))
    effects = report["feature_effects"]
    assert effects["reference_case"] == "bias"
    high = effects["by_feature"]["coupler"]["high"]
    assert high["finished_width_mm"] == pytest.approx(0.83)
    forces = {r["name"]: r["force_n"] for r in report["cases"]}
    assert high["delta"]["force_n"] == pytest.approx(forces["coupler_high"] - forces["bias"])
    assert forces["bias"] != forces["nominal"]


def test_unavailable_evidence_and_single_feature_bounds():
    reference = {
        "name": "nominal",
        "offsets_mm": {},
        "widths_mm": {"blade": 0.6},
        "force_n": 1,
        "signed_input_output_ratio": None,
        "peak_stress_mpa": 20,
        "motion_clearance": True,
        "slot_clearance": None,
        "geometry_passed": True,
        "process_limits_passed": True,
    }
    low = dict(
        reference,
        name="all_low",
        offsets_mm={"blade": -0.1},
        widths_mm={"blade": 0.5},
        force_n=None,
        motion_clearance=None,
        process_limits_passed=False,
    )
    high = dict(
        reference,
        name="all_high",
        offsets_mm={"blade": 0.1},
        widths_mm={"blade": 0.7},
        signed_input_output_ratio=1,
        motion_clearance=False,
        peak_stress_mpa=18,
    )
    cases = [reference, low, high]
    result = _feature_effects(WidthPlan(variation_mm=0.1), cases)
    high_metrics = result["combined"]["high"]["metrics"]
    assert high_metrics["peak_stress_mpa"]["residual"] == 0
    assert high_metrics["signed_input_output_ratio"]["residual"] is None
    assert result["combined"]["low"]["metrics"]["force_n"]["sum_of_deltas"] is None
    pair = result["by_feature"]["blade"]
    assert pair["low"]["delta"]["force_n"] is None
    assert pair["low"]["checks"]["motion_clearance"] is None
    assert pair["high"]["delta"]["signed_input_output_ratio"] is None
    assert pair["high"]["delta"]["peak_stress_mpa"] == -2
    assert pair["high"]["checks"]["motion_clearance"] is False
    assert _feature_effects(WidthPlan(), cases[:1]) is None
    sampled = WidthPlan(distribution="uniform", variation_mm=0.1, seed=7, samples=2)
    assert _feature_effects(sampled, cases) is None
