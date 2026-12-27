import sys

import pytest

from flexure_designer_gen3.builder import guide_finalists, guide_first_pass, guide_search
from flexure_designer_gen3.builder.guide_evolution import control


def _run(monkeypatch, statuses):
    seen = []

    def verify(selection, comp):
        seen.append(guide_search.widths(comp))
        return {"status": statuses[len(seen) - 1], "checks": [], "notes": []}

    monkeypatch.setattr(guide_finalists, "_verify", verify)
    result = guide_first_pass.benchmark(control(17, True), "protected", 1)
    return result, seen


def test_stops_on_first_verified(monkeypatch):
    result, seen = _run(monkeypatch, ["failed", "inconclusive", "verified", "verified"])

    assert result["first_verified_at"] == 3
    assert result["screens_completed"] == result["screen_budget"] == 4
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
