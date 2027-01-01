"""Simulation regressions for common bias and independent feature offsets."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.studio import Selection, restore
from flexure_designer_gen3.builder.width_study import WidthPlan, study

from .test_coupler_width import FOLDED_15


@pytest.fixture
def guide():
    path = Path(__file__).resolve().parents[3] / "examples/guide-6061-laser.flexure.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    return Selection(spec=saved["spec"], **saved["size"])


def test_nominal_matches_studio_and_opposite_offsets(guide):
    checks = {r["key"]: r["value"] for r in restore(guide)["candidates"][0]["checks"]}
    baseline = study(guide, WidthPlan())
    (nominal,) = baseline["cases"]
    assert baseline["clearance_summary"]["variation_count"] == 0
    assert baseline["clearance_summary"]["reference_case"] == "nominal"
    assert baseline["variation_ranges"]["case_count"] == 0
    assert baseline["variation_ranges"]["metrics"]["force_n"]["range"] is None
    assert nominal["force_n"] == pytest.approx(checks["force"])
    assert nominal["peak_stress_mpa"] == pytest.approx(checks["stress"])
    assert nominal["signed_input_output_ratio"] == pytest.approx(checks["ratio"])
    report = study(guide, WidthPlan(variation_mm=0.05))
    base, low, high, first = report["cases"][:4]
    assert base == nominal
    assert low["force_n"] < nominal["force_n"] < high["force_n"]
    assert low["process_limits_passed"] is False
    assert low["geometry_passed"] is True
    assert first["widths_mm"]["bB"] == guide.thickness
    assert first["widths_mm"]["bA"] == pytest.approx(0.55)
    assert report["failed_solves"] == 0
    ranges = report["variation_ranges"]
    assert ranges["case_count"] == 10
    force = ranges["metrics"]["force_n"]
    assert force["minimum_cases"] == ["all_low"]
    assert force["maximum_cases"] == ["all_high"]
    assert force["range"] == [low["force_n"], high["force_n"]]
    assert report["observed_ranges"]["force_n"] == [low["force_n"], high["force_n"]]


def test_locked_coupler_and_replay():
    selection = Selection(spec={**FOLDED_15, "coupler_mm": 0.8}, depth=3, thickness=0.5, arm=8)
    plan = WidthPlan(bias_mm=0.02, variation_mm=0.01, distribution="uniform", samples=2, seed=7)
    saved = json.loads(json.dumps(study(selection, plan), allow_nan=False))
    base, bias, sample, _ = saved["cases"]
    assert base["widths_mm"]["coupler"] == selection.coupler_width == 0.8
    assert bias["widths_mm"]["coupler"] == pytest.approx(0.82)
    assert sample["widths_mm"]["coupler"] == pytest.approx(0.82 + sample["offsets_mm"]["coupler"])
    assert bias["force_n"] > base["force_n"]
    ranges = saved["variation_ranges"]
    assert ranges["case_count"] == 2
    assert ranges["metrics"]["force_n"]["range"] == sorted(
        row["force_n"] for row in saved["cases"][2:]
    )
    replay = study(Selection.model_validate(saved["selection"]), WidthPlan(**saved["plan"]))
    assert [r["widths_mm"] for r in replay["cases"]] == [r["widths_mm"] for r in saved["cases"]]
    assert [r["force_n"] for r in replay["cases"]] == pytest.approx(
        [r["force_n"] for r in saved["cases"]]
    )


def test_clearance_loss_is_distinct_from_failed_solve(guide):
    report = study(guide, WidthPlan(bias_mm=2.5))
    nominal, wide = report["cases"]
    summary = report["clearance_summary"]
    assert summary["reference_case"] == "bias"
    assert summary["motion_clearance"]["nominal_passed"] is True
    assert summary["motion_clearance"]["reference_passed"] is False
    assert summary["motion_clearance"]["failed_cases"] == []
    assert nominal["motion_clearance"] is True
    assert wide["motion_clearance"] is False
    assert wide["force_n"] is not None
    assert any(f["check_id"] == "motion_clearance" for f in wide["failures"])
    invalid = study(guide, WidthPlan(bias_mm=-guide.thickness))
    assert invalid["failed_solves"] == 1
    failed = invalid["cases"][1]
    assert failed["solve_error"] and failed["force_n"] is failed["motion_clearance"] is None


def test_out_of_band_width_retains_audit_warnings(guide):
    report = study(guide, WidthPlan(bias_mm=2.5))
    nominal, wide = report["cases"]
    blade_warning = "bA: thickness_mm=3.1 outside validated band"
    assert not any(blade_warning in warning for warning in nominal["audit_warnings"])
    assert wide["solve_error"] is None
    assert wide["force_n"] is not None
    assert isinstance(wide["audit_warnings"], list)
    assert any(blade_warning in warning for warning in wide["audit_warnings"])

    unavailable = study(guide, WidthPlan(bias_mm=-guide.thickness))["cases"][1]
    assert unavailable["solve_error"]
    assert unavailable["audit_warnings"] is None


def test_solver_failure_does_not_discard_later_cases(guide, monkeypatch):
    from flexure_designer_gen3.builder import width_study

    original = width_study.audit_composition

    def fail_one(comp, **kwargs):
        if comp.modules[0].parameters["thickness_mm"] < 0.6:
            raise ValueError("Simulated solver failure")
        return original(comp, **kwargs)

    monkeypatch.setattr(width_study, "audit_composition", fail_one)
    report = study(guide, WidthPlan(variation_mm=0.01, distribution="uniform", samples=2, seed=3))
    nominal, failed, later = report["cases"]
    assert report["failed_solves"] == 1
    for key in ("motion_clearance", "slot_clearance"):
        assert report["clearance_summary"][key]["unavailable_cases"] == ["sample_1"]
    assert failed["solve_error"] == "Simulated solver failure"
    assert later["force_n"] is not None
    force = report["variation_ranges"]["metrics"]["force_n"]
    assert force["unavailable_cases"] == ["sample_1"]
    assert force["minimum_cases"] == force["maximum_cases"] == ["sample_2"]
    assert report["observed_ranges"]["force_n"] == sorted([nominal["force_n"], later["force_n"]])


def test_unbuildable_plate_has_unknown_slot_and_process_checks(guide):
    guide = Selection.model_validate(
        {
            **guide.model_dump(),
            "spec": {**guide.spec.model_dump(), "holes": [{"x": 80, "y": 21.33, "diameter": 2}]},
        }
    )
    nominal, biased = study(guide, WidthPlan(bias_mm=1.3))["cases"]
    assert nominal["slot_clearance"] is True
    assert biased["slot_clearance"] is None
    assert biased["process_limits_passed"] is None
    assert biased["geometry_passed"] is False
    assert any(f["check_id"] == "plate" for f in biased["failures"])


def test_wire_edm_web_matches_studio(guide):
    guide = Selection.model_validate(
        {
            **guide.model_dump(),
            "spec": {
                **guide.spec.model_dump(),
                "process": "wire_edm",
                "holes": [{"x": 1.1, "y": 5, "diameter": 2}],
            },
        }
    )
    checks = {r["key"]: r for r in restore(guide)["candidates"][0]["checks"]}
    (nominal,) = study(guide, WidthPlan())["cases"]
    assert checks["web"]["ok"] is False
    assert nominal["process_limits_passed"] is False
    failure = next(f for f in nominal["failures"] if f["check_id"] == "min_web")
    assert failure["measured_mm"] == pytest.approx(checks["web"]["value"])
    assert failure["limit_mm"] == 0.35


def test_variation_extrema_keep_ties_and_missing_metrics(guide, monkeypatch):
    from flexure_designer_gen3.builder import width_study

    def fake(*args):
        return {
            "force_n": 1.0,
            "signed_input_output_ratio": None,
            "peak_stress_mpa": 50.0,
            "solve_error": None,
        }

    monkeypatch.setattr(width_study, "_evaluate", fake)
    plan = WidthPlan(distribution="uniform", seed=1, samples=2, variation_mm=0.01)
    metrics = study(guide, plan)["variation_ranges"]["metrics"]
    both = ["sample_1", "sample_2"]
    assert metrics["force_n"]["minimum_cases"] == metrics["force_n"]["maximum_cases"] == both
    assert metrics["signed_input_output_ratio"] == {
        "range": None,
        "minimum_cases": [],
        "maximum_cases": [],
        "unavailable_cases": both,
    }
    assert study(guide, WidthPlan(bias_mm=0.02))["variation_ranges"]["case_count"] == 0


def test_wide_bounds_separate_collisions_from_unavailable_checks(guide):
    summary = study(guide, WidthPlan(variation_mm=2.5))["clearance_summary"]
    assert summary["variation_count"] == 10
    motion = summary["motion_clearance"]
    assert motion["lost_cases"] == ["all_high", "bA_high", "bB_high"]
    assert motion["failed_cases"] == motion["lost_cases"]
    assert "all_high" in summary["slot_clearance"]["passed_cases"]
    for key in ("motion_clearance", "slot_clearance"):
        check = summary[key]
        assert "all_low" in check["unavailable_cases"]
        names = check["passed_cases"] + check["failed_cases"] + check["unavailable_cases"]
        assert len(names) == len(set(names)) == 10
        assert "nominal" not in names


@pytest.mark.parametrize("reference", [False, None])
def test_clearance_loss_requires_passing_bias_reference(reference):
    from flexure_designer_gen3.builder.width_study import _clearance_summary

    references = [
        {"name": "nominal", "motion_clearance": True},
        {"name": "bias", "motion_clearance": reference},
    ]
    variations = [{"name": "sample_1", "motion_clearance": False}]
    motion = _clearance_summary(references, variations)["motion_clearance"]
    assert motion["failed_cases"] == ["sample_1"]
    assert motion["lost_cases"] == []
