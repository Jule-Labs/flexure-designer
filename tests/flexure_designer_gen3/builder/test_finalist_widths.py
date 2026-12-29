"""Width tolerance checks for protected guide finalists."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from flexure_designer_gen3.builder import guide_finalists, guide_search

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/guide-finalists.json"


@pytest.fixture
def record():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_rechecks_nominal_then_low_and_high_widths_for_both_families(record, monkeypatch):
    calls = []

    def verify(selection, comp):
        widths = guide_search.widths(comp)
        calls.append(widths)
        return {"status": "inconclusive", "checks": [], "notes": []}

    monkeypatch.setattr(guide_finalists, "_verify", verify)
    before = deepcopy(record)
    report = guide_finalists.recheck(record, "protected", variation_mm=0.01)

    assert report["width_summary"] == {
        "passing_ids": [], "failed_ids": [0, 8, 2, 6], "inconclusive_ids": []
    }
    assert record == before
    rows = report["finalists"]
    assert {row["family"] for row in rows} == {"compound", "direct"}
    cursor = 0
    for row in rows:
        nominal = row["widths"]
        assert calls[cursor] == nominal
        cursor += 1
        cases = row["width_cases"]
        assert [case["offset_mm"] for case in cases] == [-0.01, 0.01]
        for case, offset in zip(cases, (-0.01, 0.01), strict=True):
            expected = {key: value + offset for key, value in nominal.items()}
            assert case["widths"] == pytest.approx(expected)
            if offset < 0:
                # The locked bA starts at the laser floor in every example finalist.
                assert expected["bA"] < record["min_web_mm"]
                assert case["verification"]["status"] == "failed"
                assert "process minimum" in case["verification"]["notes"][0]
                continue
            assert case["verification"] == {"status": "inconclusive", "checks": [], "notes": []}
            assert calls[cursor] == pytest.approx(expected)
            cursor += 1
    assert cursor == len(calls)


@pytest.mark.parametrize("variation", [-0.01, float("inf"), float("nan")])
def test_invalid_variation_rejected_before_solving(record, monkeypatch, variation):
    monkeypatch.setattr(
        guide_finalists, "_verify", lambda *args: pytest.fail("must reject before solving")
    )
    with pytest.raises(ValueError):
        guide_finalists.recheck(record, "protected", variation_mm=variation)


def test_default_recheck_has_no_width_cases(record, monkeypatch):
    monkeypatch.setattr(
        guide_finalists,
        "_verify",
        lambda *args: {"status": "inconclusive", "checks": [], "notes": []},
    )
    report = guide_finalists.recheck(record, "protected")
    assert "width_summary" not in report
    assert all("width_cases" not in row for row in report["finalists"])


def test_offsets_are_independent_and_do_not_change_nominal_rank(record, monkeypatch):
    record["locked"] = []
    record["runs"][0]["survivors"][-1] = [2]
    trial = record["runs"][0]["trials"][2]
    trial["widths"] = {"bA": 0.65, "bB": 0.65}
    req = guide_finalists._control(guide_finalists._Experiment.model_validate(record))
    comp = guide_search.resized(guide_search.build(req.selection, "direct"), trial["widths"])
    metrics = guide_search._check(req, comp)
    trial["rank"] = [len(metrics["failed"]), metrics["force"], metrics["error"]]
    seen = []

    def verify(selection, comp):
        seen.append(guide_search.widths(comp)["bA"])
        if len(seen) == 1:
            return {"status": "verified", "checks": [{"key": "force", "value": 4.0}]}
        return {"status": "failed", "checks": []}

    monkeypatch.setattr(guide_finalists, "_verify", verify)
    report = guide_finalists.recheck(record, "protected", variation_mm=0.01)
    (row,) = report["finalists"]
    assert report["ranking"]["verified_order"] == [2]
    assert report["width_summary"]["failed_ids"] == [2]
    assert seen == pytest.approx([0.65, 0.64, 0.66])
    assert row["verified_position"] == 1
    assert all(case["verification"]["status"] == "failed" for case in row["width_cases"])


def test_terminal_distinguishes_width_floor_from_failed_solve():
    checked = {"status": "failed", "checks": [], "notes": ["Below process minimum."]}
    case = {"offset_mm": -0.01, "verification": checked}
    assert guide_finalists._case_summary(case) == "-0.01 mm: failed — Below process minimum."
    checked["checks"] = [{"key": "force", "ok": True}, {"key": "stress", "ok": False}]
    case["offset_mm"] = 0.01
    assert guide_finalists._case_summary(case) == "+0.01 mm: failed — missed stress"


def test_cli_shows_low_width_misses_alongside_nominal_passes(tmp_path, monkeypatch, capsys):
    output = tmp_path / "widths.json"
    monkeypatch.setattr(sys, "argv", [
        "guide_finalists", str(EXAMPLE), str(output),
        "--mode", "protected", "--variation-mm", "0.01"
    ])

    def nominal_or_high(selection, comp):
        return {"status": "verified", "checks": [{"key": "force", "value": 2.0}], "notes": []}

    monkeypatch.setattr(guide_finalists, "_verify", nominal_or_high)
    guide_finalists.main()
    report = json.loads(output.read_text())
    assert report["ranking"]["verified_order"] == [0, 2, 6, 8]
    assert report["width_summary"]["passing_ids"] == []
    assert "Failed at least one width [0, 8, 2, 6]" in capsys.readouterr().out


def test_cli_preserves_partial_misses_when_width_checks_time_out(tmp_path, monkeypatch, capsys):
    output = tmp_path / "widths.json"
    monkeypatch.setattr(sys, "argv", [
        "guide_finalists", str(EXAMPLE), str(output),
        "--mode", "protected", "--variation-mm", "0.01"
    ])
    partial = {"status": "inconclusive", "checks": [{"key": "z", "ok": False}], "notes": []}
    monkeypatch.setattr(guide_finalists, "_verify", lambda *args: partial)
    monkeypatch.setattr(guide_finalists, "_width_case", lambda req, comp, offset: {
        "offset_mm": offset, "verification": partial,
    })
    guide_finalists.main()
    summary = json.loads(output.read_text())["width_summary"]
    assert summary["inconclusive_ids"] == [0, 8, 2, 6]
    assert not summary["failed_ids"] and not summary["passing_ids"]
    text = capsys.readouterr().out
    assert "Inconclusive, no width case marked failed [0, 8, 2, 6]" in text
    assert "Nominal width missed z" in text
    assert "+0.01 mm: inconclusive — missed z" in text


@pytest.mark.parametrize(
    ("failure", "expected_detail"),
    [
        ({"checks": [{"key": "z", "ok": False}], "notes": []}, "Nominal width missed z"),
        ({"checks": [{"key": "z", "ok": True}], "notes": ["scorecard limit missed"]},
         "Nominal width — scorecard limit missed"),
    ],
)
def test_cli_shows_nominal_failure_when_another_finalist_passes(
    tmp_path, monkeypatch, capsys, failure, expected_detail
):
    output = tmp_path / "widths.json"
    monkeypatch.setattr(sys, "argv", [
        "guide_finalists", str(EXAMPLE), str(output),
        "--mode", "protected", "--variation-mm", "0.01"
    ])

    def verify(selection, comp):
        if guide_search.widths(comp).get("in_cA") == 0.729:  # Nominal trial 8
            return {"status": "failed", **failure}
        return {"status": "verified", "checks": [{"key": "force", "value": 2.0}], "notes": []}

    monkeypatch.setattr(guide_finalists, "_verify", verify)
    guide_finalists.main()

    text = capsys.readouterr().out
    assert "8 failed None" in text
    assert expected_detail in text
    assert "0 verified 1" in text
