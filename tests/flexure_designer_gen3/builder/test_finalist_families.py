"""Family totals use only the nominal Studio passes in the final pool."""

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder import guide_finalists as finalists


@pytest.fixture
def record():
    path = Path(__file__).resolve().parents[3] / "examples/guide-finalists.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_family_leaders_follow_verified_force_and_id_tiebreak(record, monkeypatch, capsys):
    # Screen order is 0, 8 (compound), 2, 6 (direct).
    forces = iter([4.0, 2.0, 3.0, 3.0])

    def verify(*args):
        return {"status": "verified", "checks": [{"key": "force", "value": next(forces)}]}

    monkeypatch.setattr(finalists, "_verify", verify)
    result = finalists.recheck(record, "protected")
    finalists._print_families(result["families"])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert (
        "compound: 2 finalists, 2 verified, 0 failed, 0 inconclusive, best #8 at 2.000 N" in lines
    )
    assert result["passing_family_count"] == 2
    assert result["families"] == {
        "compound": {
            "finalists": 2,
            "verified": 2,
            "failed": 0,
            "inconclusive": 0,
            "best_id": 8,
            "best_force_n": 2.0,
        },
        "direct": {
            "finalists": 2,
            "verified": 2,
            "failed": 0,
            "inconclusive": 0,
            "best_id": 2,
            "best_force_n": 3.0,
        },
    }


@pytest.mark.parametrize("ids", [[], [2, 6]])
def test_absent_family_and_no_verified_members(record, monkeypatch, ids):
    record["runs"][0]["survivors"][-1] = ids
    outcomes = iter(["failed", "inconclusive"])
    monkeypatch.setattr(finalists, "_verify", lambda *_: {"status": next(outcomes), "checks": []})
    result = finalists.recheck(record, "protected")
    assert result["passing_family_count"] == 0
    empty = {
        "finalists": 0,
        "verified": 0,
        "failed": 0,
        "inconclusive": 0,
        "best_id": None,
        "best_force_n": None,
    }
    assert result["families"]["compound"] == empty
    assert result["families"]["direct"] == {
        **empty,
        "finalists": len(ids),
        "failed": int(bool(ids)),
        "inconclusive": int(bool(ids)),
    }
