"""The fixed control is a simulation fixture. Fake cards isolate the ranking rules."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from flexure_designer_gen3.builder import guide_finalists as finalists
from flexure_designer_gen3.builder import guide_search, studio

from .test_studio_routes import _card

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/guide-finalists.json"


@pytest.fixture
def record():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_recheck_uses_survivor_widths_and_ranks_only_full_passes(record, monkeypatch):
    seen = []

    def evaluate(comp, req, **kwargs):
        seen.append(guide_search.widths(comp))
        assert req.material_id == "Al6061T6" and req.process == "laser"
        assert req.stroke_mm == 1
        assert kwargs["target"].endswith(":evaluate_studio")
        return _card(
            verdict=["pass", "pass", "fail", "error"][len(seen) - 1],
            **{"G3.corrected_stress_mpa": 75, "G3.actuation_force_n": 5 - len(seen)},
        )

    monkeypatch.setattr(studio, "bounded_evaluate", evaluate)
    before = deepcopy(record)
    report = finalists.recheck(record, "protected")
    assert record == before
    rows = report["finalists"]
    assert seen == [r["widths"] for r in rows]
    assert [r["id"] for r in rows] == [0, 8, 2, 6]
    assert seen[1]["in_cA"] == 0.729 and set(seen[2]) == {"bA", "bB"}
    assert [r["verified_position"] for r in rows] == [2, 1, None, None]
    ranking = report["ranking"]
    assert ranking["screen_order"] == [0, 8, 2, 6]
    assert ranking["passing_screen_order"] == [0, 8]
    assert ranking["verified_order"] == [8, 0]
    assert ranking["failed_ids"] == [2]
    assert ranking["inconclusive_ids"] == [6]
    assert ranking["leader_changed"] is True
    assert ranking["reordered"] is True
    assert [r["verification"]["status"] for r in rows] == [
        "verified",
        "verified",
        "failed",
        "inconclusive",
    ]
    assert rows[2]["screen"]["failed"] == ["stress"]
    assert rows[2]["verification"]["scorecard"]["verdict"] == "fail"
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("passes", [True, False])
def test_removing_screen_leader_does_not_reverse_the_other_finalists(record, monkeypatch, passes):
    middle = "pass" if passes else "fail"
    cards = enumerate(["fail", middle, middle, "error"], 1)

    def evaluate(*args, **kwargs):
        force, verdict = next(cards)
        return _card(
            verdict=verdict,
            **{"G3.corrected_stress_mpa": 75, "G3.actuation_force_n": force},
        )

    monkeypatch.setattr(studio, "bounded_evaluate", evaluate)
    ranking = finalists.recheck(record, "protected")["ranking"]
    expected = [8, 2] if passes else []
    assert ranking["passing_screen_order"] == ranking["verified_order"] == expected
    assert ranking["failed_ids"] == ([0] if passes else [0, 8, 2])
    assert ranking["inconclusive_ids"] == [6]
    assert ranking["leader_changed"] is (True if passes else None)
    assert ranking["reordered"] is (False if passes else None)


@pytest.mark.parametrize(
    "change", ["lock", "blade", "wrong score", "ids", "order", "brief", "strategy"]
)
def test_mismatched_finals_stop_before_full_checks(record, change, monkeypatch):
    run = record["runs"][0]
    trial = run["trials"][6]
    if change == "lock":
        trial["widths"]["bA"] = 0.7
    elif change == "blade":
        trial["widths"]["stage1"] = 1
    elif change == "wrong score":
        trial["rank"][1] = 0
    elif change == "ids":
        run["survivors"][-1] = [0, 0]
    elif change == "order":
        run["survivors"][-1].reverse()
    elif change == "brief":
        record["brief"]["max_force"] = 100
    else:
        run["mode"] = "dimensions"
    monkeypatch.setattr(finalists, "_verify", lambda *a: pytest.fail("unexpected solve"))
    with pytest.raises(ValueError):
        finalists.recheck(record, "protected")


def test_failed_screen_can_pass_and_worker_errors_stay_visible(record, monkeypatch):
    record["runs"][0]["survivors"][-1] = [2, 6]

    def solve(selection, comp):
        if guide_search.widths(comp)["bB"] != 0.6:
            raise ValueError("mesh unavailable")
        return {
            "status": "pass",
            "checks": [{"key": "force", "value": 2}],
            "notes": [],
            "scorecard": {},
        }, None

    monkeypatch.setattr(studio, "_verify_composition", solve)
    report = finalists.recheck(record, "protected")
    assert report["ranking"]["leader_changed"] is False
    assert report["ranking"]["reordered"] is None
    first, second = report["finalists"]
    assert first["screen"]["failed"] and first["verified_position"] == 1
    assert second["verification"]["status"] == "inconclusive"
    assert second["verification"]["notes"] == ["mesh unavailable"]
    assert second["verified_position"] is None


def test_empty_pool_and_overwrite_guard(tmp_path, record, monkeypatch):
    record["runs"][0]["survivors"] = [[]]
    source = tmp_path / "run.json"
    source.write_text(json.dumps(record))
    target = tmp_path / "checked.json"
    monkeypatch.setattr(sys, "argv", ["verify", str(source), str(target), "--mode", "protected"])
    finalists.main()
    report = json.loads(target.read_text())
    assert report["finalists"] == []
    ranking = report["ranking"]
    assert ranking["screen_order"] == ranking["verified_order"] == []
    assert ranking["leader_changed"] is ranking["reordered"] is None
    with pytest.raises(SystemExit) as exc:
        finalists.main()
    assert exc.value.code == 2


@pytest.mark.slow
def test_direct_full_check_uses_two_blade_plate(record):
    record["runs"][0]["survivors"][-1] = [2]
    (row,) = finalists.recheck(record, "protected")["finalists"]
    assert row["screen"]["stress"] == pytest.approx(159.22, rel=0.01)
    checked = row["verification"]
    assert checked["scorecard"]["tier"] == "full"
    checks = {c["key"]: c["value"] for c in checked["checks"]}
    # Rebuilding the nominal folded guide here would instead give about 1.15 N.
    assert checks["force"] == pytest.approx(3.19, rel=0.02)
    assert checks["stress"] == pytest.approx(135.45, rel=0.03)
