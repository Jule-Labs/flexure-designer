"""Batch-level summaries for the parallel-guide experiment."""

import pytest

from flexure_designer_gen3.builder import guide_batch
from flexure_designer_gen3.builder.guide_evolution import MODES


def test_batch_is_seed_major_and_summarizes_real_runs():
    result = guide_batch.batch([17, 18], generations=1, lock=True)

    assert result["budget_per_mode"] == 4
    assert result["locked"] == ["bA"]
    assert result["evidence"]
    rows = result["rows"]
    assert [(row["seed"], row["mode"]) for row in rows] == [
        (seed, mode) for seed in (17, 18) for mode in MODES
    ]
    for row in rows:
        if row["mode"] == "protected":
            assert row["selection_changes"] == []
        else:
            assert "selection_changes" not in row
        assert row["evaluated"] == 4
        assert row["promising"] + row["failed"] + row["inconclusive"] == row["evaluated"]
        assert row["promising"] == 1
        assert row["promising_children"] == 0
        assert row["first_promising_evaluation"] == 1
        assert row["first_promising_child_evaluation"] is None
        assert row["best_promising_id"] == 0
        assert row["promising_families"] == ["compound"]
        assert row["survivor_families"] == ["compound", "direct"]
        assert row["missed_checks"]["stress"] >= 1
        assert row["inconclusive_reasons"] == {}


def test_child_evaluations_follow_the_shared_starts():
    rows = guide_batch.batch([17], generations=2, lock=True)["rows"]
    for row in rows:
        assert row["first_promising_child_evaluation"] == 5
        assert row["promising_children"] == row["promising"] - 1
        assert row["best_promising_force_n"] == pytest.approx(1.028, abs=0.001)


@pytest.mark.parametrize("seeds", [[], [17, 17]])
def test_batch_rejects_empty_or_duplicate_seeds(seeds):
    with pytest.raises(ValueError):
        guide_batch.batch(seeds, generations=1, lock=False)


def test_all_inconclusive_batch_has_no_promise_evidence(monkeypatch):
    def unresolved(*args):
        raise ValueError("unresolved displacement")

    monkeypatch.setattr(guide_batch.evolution.guides, "_check", unresolved)
    result = guide_batch.batch([42], generations=2, lock=False)

    assert len(result["rows"]) == len(MODES)
    for row in result["rows"]:
        assert row["evaluated"] == 4
        assert row["promising"] == row["promising_children"] == row["failed"] == 0
        assert row["inconclusive"] == 4
        assert row["first_promising_evaluation"] is None
        assert row["promising_families"] == row["survivor_families"] == []
        assert row["missed_checks"] == {}
        assert row["inconclusive_reasons"] == {"unresolved displacement": 4}


def test_matched_selection_uses_the_protected_pool_and_no_extra_screens(monkeypatch):
    check = guide_batch.evolution.guides._check
    calls = 0

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return check(*args, **kwargs)

    monkeypatch.setattr(guide_batch.evolution.guides, "_check", counted)
    rows = guide_batch.batch([17], generations=3, lock=True)["rows"]
    assert calls == sum(row["evaluated"] for row in rows) == 36
    protected = next(row for row in rows if row["mode"] == "protected")
    assert protected["selection_changes"] == [
        {"generation": 1, "added_ids": [2, 6], "displaced_ids": [7, 5], "promising_delta": 0},
        {"generation": 2, "added_ids": [2, 6], "displaced_ids": [4, 9], "promising_delta": -2},
    ]
