"""S6 depth comparisons preserve negative margins and missing model evidence."""

import json
import sys
from types import SimpleNamespace

import pytest

from flexure_designer_gen3.builder import reducer_screen as reducer


@pytest.mark.parametrize("depths", [[], [8, 2.9], [21], [8, 8], [float("nan")], [float("inf")]])
def test_invalid_plan_does_not_start_a_solve(monkeypatch, depths):
    monkeypatch.setattr(reducer, "evaluate", lambda *a, **k: pytest.fail("unexpected solve"))
    with pytest.raises(ValueError):
        reducer.screen(depths)


def test_same_brief_and_uniform_depth_preserve_incomplete_results(monkeypatch, tmp_path):
    seen = []

    def evaluate(comp, req, *, tier):
        assert tier == "fast" and req.spec_id == reducer.SPEC
        assert req.payload_kg == 0.32 and req.min_f1_hz == 150
        depths = {
            m.parameters["out_of_plane_thickness_mm"]
            for m in comp.modules
            if "out_of_plane_thickness_mm" in m.parameters
        }
        seen.append(depths)
        data = {
            "verdict": "unjudgeable",
            "gate_inputs": {"G5.oop_f1_hz": {"value": 120}},
            "diagnostics": [
                {"metric": "oop_f1_hz", "margin_frac": -0.2},
                {"metric": "unknown", "margin_frac": None},
            ],
        }
        return SimpleNamespace(to_dict=lambda: data)

    monkeypatch.setattr(reducer, "evaluate", evaluate)
    output = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["screen", str(output), "--depth-mm", "20", "3"])
    reducer.main()
    report = json.loads(output.read_text())
    assert report["requirements"]["spec_id"] == reducer.SPEC
    assert report["spec_sha256"] == reducer.spec_sha256(reducer.SPEC)
    assert [row["depth_mm"] for row in report["trials"]] == [20, 3]
    for row in report["trials"]:
        assert row["missed"] == ["oop_f1_hz"]
        assert row["in_plane_hz"] is None and row["out_of_plane_hz"] == 120
        assert row["scorecard"]["verdict"] == "unjudgeable"
    with pytest.raises(SystemExit) as exc:
        reducer.main()
    assert exc.value.code == 2
    assert seen == [{20}, {3}]


@pytest.mark.parametrize(
    "ratio, expected, label",
    [
        (47.8, False, "outside band"),
        (-100, False, "outside band"),
        (70, True, "inside band"),
        (130, True, "inside band"),
        (None, None, "ratio unavailable"),
    ],
)
def test_ratio_is_separate_from_negative_margins(
    monkeypatch, tmp_path, capsys, ratio, expected, label
):
    inputs = {} if ratio is None else {"G2.realized_ratio_in_over_out": {"value": ratio}}
    card = {"gate_inputs": inputs, "diagnostics": [], "verdict": "unjudgeable"}
    monkeypatch.setattr(reducer, "evaluate", lambda *a, **k: SimpleNamespace(to_dict=lambda: card))
    output = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["screen", str(output), "--depth-mm", "8"])
    reducer.main()
    (row,) = json.loads(output.read_text())["trials"]
    assert row["ratio_in_over_out"] == ratio
    assert row["ratio_in_band"] is expected
    assert row["missed"] == []
    assert label in capsys.readouterr().out
