import json
import sys
from types import SimpleNamespace

import pytest

from flexure_designer_gen3.builder import reducer_arms
from flexure_designer_gen3.builder.design_bench.pilot_baselines import s6_reference_two_lever_guided
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec


def _lever_arms(comp):
    return tuple(
        (m.parameters["input_arm_mm"], m.parameters["output_arm_mm"])
        for m in comp.modules
        if m.module_id == "lever"
    )


def _evaluate(monkeypatch, ratio=100.0):
    calls = []

    def fake(comp, req, *, tier, timeout_s):
        calls.append((comp, req, tier, timeout_s))
        value = {"verdict": "unjudgeable", "gate_inputs": {}, "diagnostics": []}
        if ratio is not None:
            value["gate_inputs"]["G2.realized_ratio_in_over_out"] = {"value": ratio}
        return SimpleNamespace(to_dict=lambda: value)

    monkeypatch.setattr(reducer_arms, "bounded_evaluate", fake)
    return calls


def test_study_mutates_both_lever_arms_and_preserves_s6_request_and_order(monkeypatch):
    calls = _evaluate(monkeypatch)
    arms = (2.0, 3.0, 4.0)
    result = reducer_arms.study(3.0, arms)

    assert [row["output_arm_mm"] for row in result["trials"]] == list(arms)
    assert len(calls) == len(arms)
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    assert all(req == s6 and tier == "fast" for _, req, tier, _ in calls)
    for arm, (comp, *_) in zip(arms, calls, strict=True):
        assert _lever_arms(comp) == ((40.0, arm), (40.0, arm))
    for row in result["trials"]:
        assert {"output_arm_mm", "ratio_in_over_out", "ratio_in_band", "scorecard"} <= row.keys()
        assert row["ratio_in_over_out"] == 100.0


def test_reference_geometry_and_outside_band(monkeypatch):
    calls = _evaluate(monkeypatch, ratio=136.8)
    report = reducer_arms.study(8, [3.6, 4.2])
    assert calls[1][0] == s6_reference_two_lever_guided(8)
    assert report["trials"][0]["ratio_in_band"] is False


def test_missing_ratio_is_reported_as_none(monkeypatch):
    _evaluate(monkeypatch, ratio=None)
    rows = reducer_arms.study(3.0, (2.0,))["trials"]
    assert rows[0]["ratio_in_over_out"] is None
    assert rows[0]["ratio_in_band"] is None


@pytest.mark.parametrize(
    "depth, arms",
    [
        (0.0, (2.0,)),
        (-1.0, (2.0,)),
        (float("nan"), (2.0,)),
        (3.0, ()),
        (3.0, (2.0, 2.0)),
        (3.0, (float("inf"),)),
        (3.0, (0.0,)),
        (3.0, (-1.0,)),
    ],
)
def test_invalid_inputs_are_rejected_before_solving(monkeypatch, depth, arms):
    calls = _evaluate(monkeypatch)
    with pytest.raises((ValueError, TypeError)):
        reducer_arms.study(depth, arms)
    assert calls == []


def test_terminal_shows_payload_miss_even_inside_ratio_band(tmp_path, monkeypatch, capsys):
    card = {
        "verdict": "unjudgeable",
        "gate_inputs": {"G2.realized_ratio_in_over_out": {"value": 99.45}},
        "diagnostics": [
            {"metric": "oop_f1_hz", "margin_frac": -0.68},
            {"metric": "info", "margin_frac": 0.0},
        ],
    }
    monkeypatch.setattr(
        reducer_arms, "bounded_evaluate", lambda *a, **k: SimpleNamespace(to_dict=lambda: card)
    )
    output = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["arms", str(output), "--depth-mm", "3", "--arm-mm", "4.2"])
    reducer_arms.main()
    assert json.loads(output.read_text())["trials"][0]["missed"] == ["oop_f1_hz"]
    text = capsys.readouterr().out
    assert "inside band" in text and "negative margins: oop_f1_hz" in text
