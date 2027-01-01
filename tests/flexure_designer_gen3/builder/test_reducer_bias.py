from __future__ import annotations

import pytest

from flexure_designer_gen3.builder import reducer_bias, width_study
from flexure_designer_gen3.builder.reducer_mutations import generation


def _widths(comp):
    keys = {"fixed_guided_blade": "thickness_mm", "lever": "hinge_thickness_mm"}
    return {
        module.instance_id: module.parameters[keys[module.module_id]]
        for module in comp.modules
        if module.module_id in keys
    }


def _stub_evaluate(monkeypatch):
    calls = []

    def evaluate(comp, process, widths):
        calls.append((comp, process, dict(widths)))
        return {
            "force_n": 1.0,
            "signed_input_output_ratio": 100.0,
            "peak_stress_mpa": 10.0,
            "solve_error": None,
            "gate_error": None,
            "process_limits": {},
            "motion_clearance": True,
            "slot_clearance": True,
            "geometry_passed": True,
            "process_limits_passed": True,
            "failures": [],
        }

    monkeypatch.setattr(width_study, "_evaluate", evaluate)
    return calls


@pytest.mark.parametrize("bias", [0.2, -0.2])
def test_compare_applies_shared_bias_to_all_eight_widths_and_preserves_depth(monkeypatch, bias):
    calls = _stub_evaluate(monkeypatch)
    seed = 41
    expected = generation(seed)
    result = reducer_bias.compare(seed, bias)

    assert result["seed"] == seed
    assert result["spec_sha256"] == expected["spec_sha256"]
    expected_rows = expected["parents"] + expected["children"]
    assert [row["id"] for row in result["rows"]] == [row["id"] for row in expected_rows]
    assert [row["family"] for row in result["rows"]] == [row["family"] for row in expected_rows]
    assert len(calls) == 2 * len(expected_rows)  # nominal and shared-bias references

    for row, source, (nominal_comp, _, nominal), (biased_comp, _, shifted) in zip(
        result["rows"], expected_rows, calls[::2], calls[1::2], strict=True
    ):
        assert "selection" not in row["analysis"]
        assert {"cases", "features", "observed_ranges"} <= row["analysis"].keys()
        assert nominal_comp == biased_comp
        assert len(nominal) == 8
        assert set(nominal) == set(shifted)
        assert all(shifted[key] == pytest.approx(nominal[key] + bias) for key in nominal)
        assert source["id"] == row["id"]
        assert _widths(nominal_comp) == nominal


def test_zero_bias_runs_only_nominal_and_returns_width_study_report(monkeypatch):
    calls = _stub_evaluate(monkeypatch)
    seed = 7
    result = reducer_bias.compare(seed, 0.0)
    expected = generation(seed)
    expected_rows = expected["parents"] + expected["children"]

    assert [row["id"] for row in result["rows"]] == [row["id"] for row in expected_rows]
    assert len(calls) == len(expected_rows)
    assert all(row["analysis"]["cases"][0]["name"] == "nominal" for row in result["rows"])
    assert all("selection" not in row["analysis"] for row in result["rows"])


@pytest.mark.parametrize("bias", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_bias_is_rejected_before_evaluation(monkeypatch, bias):
    calls = _stub_evaluate(monkeypatch)
    with pytest.raises((TypeError, ValueError)):
        reducer_bias.compare(1, bias)
    assert calls == []


def test_thinner_parent_still_solves_but_misses_process_floor(monkeypatch):
    run = generation(17)
    monkeypatch.setattr(
        reducer_bias,
        "generation",
        lambda seed: {**run, "parents": run["parents"][:1], "children": []},
    )
    row = reducer_bias.compare(17, -0.01)["rows"][0]
    assert row["id"] == "p0"
    nominal, thinner = row["analysis"]["cases"]
    assert nominal["process_limits_passed"]
    assert not thinner["process_limits_passed"]
    assert thinner["solve_error"] is None
    assert thinner["signed_input_output_ratio"] < nominal["signed_input_output_ratio"]
