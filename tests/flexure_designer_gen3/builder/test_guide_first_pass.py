import sys

import pytest

from flexure_designer_gen3.builder import (
    guide_evolution,
    guide_finalists,
    guide_first_pass,
    guide_search,
)
from flexure_designer_gen3.builder.guide_evolution import control


def _run(monkeypatch, statuses, *, generations=1, children_only=False, max_attempts=None):
    seen = []

    def verify(selection, comp):
        seen.append(guide_search.widths(comp))
        return {"status": statuses[len(seen) - 1], "checks": [], "notes": []}

    monkeypatch.setattr(guide_finalists, "_verify", verify)
    result = guide_first_pass.benchmark(
        control(17, True),
        "protected",
        generations,
        children_only=children_only,
        max_attempts=max_attempts,
    )
    return result, seen


def test_stops_on_first_verified(monkeypatch):
    result, seen = _run(monkeypatch, ["failed", "inconclusive", "verified", "verified"])

    assert result["first_verified_at"] == 3
    assert result["screens_completed"] == result["screen_budget"] == 4
    assert result["max_attempts"] is None
    assert result["eligible_trials"] == 4
    assert result["stop_reason"] == "verified"
    assert len(result["attempts"]) == len(seen) == 3
    assert [a["trial"]["id"] for a in result["attempts"]] == [0, 1, 2]
    assert [a["trial"]["widths"] for a in result["attempts"]] == seen
    assert [a["verification"]["status"] for a in result["attempts"]] == [
        "failed",
        "inconclusive",
        "verified",
    ]


def test_all_failures_use_four_screens(monkeypatch):
    result, seen = _run(monkeypatch, ["failed"] * 4)

    assert result["first_verified_at"] is None
    assert result["stop_reason"] == "exhausted"
    assert result["screens_completed"] == 4
    assert len(result["attempts"]) == len(seen) == 4
    assert [a["trial"]["id"] for a in result["attempts"]] == [0, 1, 2, 3]
    assert [a["trial"]["widths"] for a in result["attempts"]] == seen
    assert all(a["verification"]["status"] == "failed" for a in result["attempts"])


def test_stopped_search_counts_only_generated_trials(monkeypatch):
    def unresolved(*args):
        raise ValueError("unresolved screen")

    monkeypatch.setattr(guide_search, "_check", unresolved)
    monkeypatch.setattr(
        guide_finalists, "_verify", lambda *_: {"status": "inconclusive", "notes": ["no mesh"]}
    )
    result = guide_first_pass.benchmark(control(17, True), "protected", 3)
    assert result["screen_budget"] == 12
    assert result["screens_completed"] == len(result["attempts"]) == 4
    assert result["first_verified_at"] is None
    assert result["attempts"][0]["trial"]["reason"] == "unresolved screen"


def test_children_only_skips_generation_zero(monkeypatch):
    monkeypatch.setattr(guide_finalists, "_verify", lambda *_: {"status": "verified"})
    result = guide_first_pass.benchmark(control(17, True), "protected", 2, children_only=True)

    assert result["screens_completed"] == 8
    assert result["first_verified_at"] == 1
    assert [attempt["trial"]["id"] for attempt in result["attempts"]] == [4]


def test_attempt_cap_on_children_reports_budget_reached_when_trials_remain(monkeypatch):
    result, _ = _run(
        monkeypatch,
        ["inconclusive", "inconclusive"],
        generations=2,
        children_only=True,
        max_attempts=2,
    )

    assert result["screens_completed"] == 8
    assert result["eligible_trials"] == 4
    assert result["max_attempts"] == 2
    assert len(result["attempts"]) == 2
    assert result["stop_reason"] == "budget_reached"


def test_verified_pass_at_attempt_boundary_takes_precedence_over_cap(monkeypatch):
    result, _ = _run(monkeypatch, ["failed", "inconclusive", "verified"], max_attempts=3)

    assert result["first_verified_at"] == 3
    assert result["max_attempts"] == 3 < result["eligible_trials"]
    assert len(result["attempts"]) == 3
    assert result["stop_reason"] == "verified"


def test_exact_attempt_cap_with_no_pass_is_exhausted(monkeypatch):
    result, _ = _run(monkeypatch, ["failed"] * 4, max_attempts=4)

    assert result["eligible_trials"] == result["max_attempts"] == 4
    assert len(result["attempts"]) == 4
    assert result["stop_reason"] == "exhausted"


def test_zero_eligible_children_is_exhausted(monkeypatch):
    result, _ = _run(monkeypatch, [], children_only=True, max_attempts=2)

    assert result["eligible_trials"] == 0
    assert result["max_attempts"] == 2
    assert result["attempts"] == []
    assert result["stop_reason"] == "exhausted"


def test_missing_output_parent_errors_before_benchmark(tmp_path, monkeypatch):
    output = tmp_path / "missing" / "report.json"
    monkeypatch.setattr(sys, "argv", ["benchmark", str(output), "--mode", "protected"])
    monkeypatch.setattr(
        guide_first_pass, "benchmark", lambda *_args, **_kwargs: pytest.fail("benchmark ran")
    )

    with pytest.raises(SystemExit) as exc:
        guide_first_pass.main()

    assert exc.value.code == 2
    assert not output.parent.exists()


def test_existing_report_is_preserved(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    output.write_text("keep")
    monkeypatch.setattr(sys, "argv", ["benchmark", str(output), "--mode", "protected"])
    with pytest.raises(SystemExit) as exc:
        guide_first_pass.main()
    assert exc.value.code == 2
    assert output.read_text() == "keep"


def test_zero_attempt_cap_is_rejected_before_screening(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        sys, "argv", ["benchmark", str(output), "--mode", "protected", "--max-attempts", "0"]
    )
    monkeypatch.setattr(
        guide_evolution,
        "run",
        lambda *args: pytest.fail("screening ran before cap validation"),
    )

    with pytest.raises(SystemExit) as exc:
        guide_first_pass.main()

    assert exc.value.code == 2
    assert not output.exists()
