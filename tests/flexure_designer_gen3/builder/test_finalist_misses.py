"""Fewest-miss summaries use only explicit nominal verification failures."""

import json
import sys
from pathlib import Path

import pytest

from flexure_designer_gen3.builder import guide_finalists as finalists

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/guide-finalists.json"


@pytest.fixture
def record():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_fewest_misses_ties_follow_screen_order_and_ignore_inconclusive(record, monkeypatch):
    outcomes = iter(
        [
            ("failed", [("stress", False), ("force", True)]),
            ("inconclusive", [("stress", False)]),
            ("failed", [("travel", True), ("direction", False)]),
            ("failed", [("stress", False), ("travel", False)]),
        ]
    )

    def verify(_selection, comp):
        status, checks = next(outcomes)
        return {
            "status": status,
            "checks": [{"key": key, "ok": ok} for key, ok in checks],
            "notes": [],
        }

    monkeypatch.setattr(finalists, "_verify", verify)
    report = finalists.recheck(record, "protected")

    assert report["fewest_misses"] == [
        {"id": 0, "missed": ["stress"]},
        {"id": 2, "missed": ["direction"]},
    ]
    assert all(row["verified_position"] is None for row in report["finalists"])


def test_fewest_misses_is_empty_when_a_verified_pass_exists(record, monkeypatch):
    record["runs"][0]["survivors"][-1] = [2, 6]

    def verify(_selection, comp):
        checks = [{"key": "stress", "ok": False}]
        if finalists.guides.widths(comp)["bB"] == 0.6:
            checks = [{"key": "force", "ok": True, "value": 3.0}]
            return {"status": "verified", "checks": checks, "notes": []}
        return {"status": "failed", "checks": checks, "notes": []}

    monkeypatch.setattr(finalists, "_verify", verify)
    report = finalists.recheck(record, "protected")

    assert report["fewest_misses"] == []
    assert [row["verified_position"] for row in report["finalists"]] == [1, None]


@pytest.mark.parametrize(
    "checks",
    [
        [{"key": "stress", "ok": True}],
        [],
        [{"key": "stress"}],
        [{"key": "stress", "ok": False}, {"key": "drift", "ok": None}],
    ],
)
def test_fewest_misses_is_empty_without_explicit_failed_checks(record, monkeypatch, checks):
    record["runs"][0]["survivors"][-1] = [2]
    monkeypatch.setattr(
        finalists,
        "_verify",
        lambda *_: {"status": "failed", "checks": checks, "notes": []},
    )

    report = finalists.recheck(record, "protected")

    assert report["fewest_misses"] == []
    assert report["finalists"][0]["verified_position"] is None


@pytest.mark.parametrize(
    "ids, status, message",
    [
        ([], None, "No finalists to verify."),
        ([6], "failed", "#6 missed stress"),
        ([6], "inconclusive", "No comparable failures. Inspect verification notes."),
    ],
)
def test_no_pass_messages(record, monkeypatch, tmp_path, capsys, ids, status, message):
    record["runs"][0]["survivors"][-1] = ids
    source = tmp_path / "run.json"
    source.write_text(json.dumps(record))
    target = tmp_path / "results.json"
    monkeypatch.setattr(sys, "argv", ["verify", str(source), str(target), "--mode", "protected"])
    checked = {"status": status, "checks": [{"key": "stress", "ok": False}], "notes": []}
    monkeypatch.setattr(finalists, "_verify", lambda *_: checked)
    finalists.main()
    output = capsys.readouterr().out
    assert message in output
    if status == "failed":
        assert "see scorecard for other failures" in output
