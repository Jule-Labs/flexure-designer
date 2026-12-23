"""Reproducibility and evidence boundaries of the parallel-guide control."""

import json
import sys

import pytest

from flexure_designer_gen3.builder import guide_evolution as evolution


def test_matched_budgets_families_locks_and_replay():
    req = evolution.control(17, lock=True)
    results = [evolution.run(req, mode, 3) for mode in evolution.MODES]
    assert results[-1] == evolution.run(req, "protected", 3)
    for result in results:
        trials = result["trials"]
        assert len(trials) == 12
        assert trials[:4] == results[0]["trials"][:4]
        assert len({(t["family"], tuple(t["widths"].items())) for t in trials}) == 12
        assert all(t["widths"]["bA"] == 0.6 for t in trials)
        assert trials[0]["status"] == "promising"
        assert "stress" in trials[2]["metrics"]["failed"]
        for generation in (1, 2):
            new = [t for t in trials if t["generation"] == generation]
            assert all(t["parent"] in result["survivors"][generation - 1] for t in new)
            switches = sum(t["family"] != trials[t["parent"]]["family"] for t in new)
            assert switches == (0 if result["mode"] == "dimensions" else 1)
            if result["mode"] == "protected":
                families = [trials[i]["family"] for i in result["survivors"][generation]]
                assert families.count("direct") == families.count("compound") == 2


def test_no_resolved_parent_stops_search(monkeypatch):
    def unresolved(*args):
        raise ValueError("unresolved displacement <input>")

    monkeypatch.setattr(evolution.guides, "_check", unresolved)
    result = evolution.run(evolution.control(42), "structural", 3)
    assert result["survivors"] == [[]]
    assert len(result["trials"]) == 4
    from flexure_designer_gen3.builder.guide_generation import gallery

    html = gallery(
        {"seed": 42, "generations": 3, "budget_per_mode": 12, "locked": [], "runs": [result]}
    )
    assert "Structural · 4 screens completed" in html
    assert "planned up to 12" in html
    assert html.count("unresolved displacement &lt;input&gt;") == 4
    assert html.count("New trials (4)") == 1
    assert html.count("Search stopped earlier.") == 2
    assert "Download generation" not in html
    for row in result["trials"]:
        assert row["rank"] is None and row["status"] == "inconclusive"
        assert row["reason"] == "unresolved displacement <input>"


def test_failed_survivors_are_editable_and_do_not_gain_evidence(tmp_path, monkeypatch):
    def missed(*args):
        return {
            "failed": ["stress"],
            "force": 3.0,
            "error": 0.01,
            "stress": 180,
            "direction": "verified",
        }

    monkeypatch.setattr(evolution.guides, "_check", missed)
    out = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", ["evolve", str(out), "--generations", "7", "--lock-ba"])
    evolution.main()
    saved = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert saved["budget_per_mode"] == 28
    html = (out / "index.html").read_text(encoding="utf-8")
    assert html.count("Download generation") == 21 and "failed</strong> stress" in html
    assert "28 screens completed" in html
    for run in saved["runs"]:
        project = json.loads((out / f"{run['mode']}-1.flexure.json").read_text(encoding="utf-8"))
        assert [d["id"] for d in project["designs"]] == run["survivors"][1]
        for d in project["designs"]:
            assert "failed" in d["label"]
            assert "analysis" not in d["data"]
            assert d["data"]["source"]["search"]["budget"] == evolution.control(42).budget
    with pytest.raises(SystemExit):
        evolution.main()
