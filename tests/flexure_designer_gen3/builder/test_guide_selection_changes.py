"""Selection differences between protected and ordinary guide survivor pools."""

from flexure_designer_gen3.builder import guide_batch


def _trial(trial_id, generation, family, rank):
    return {
        "id": trial_id,
        "generation": generation,
        "parent": None,
        "family": family,
        "widths": {},
        "status": "promising",
        "rank": rank,
    }


def test_selection_changes_uses_survivors_and_excludes_discarded_children():
    trials = [
        _trial(0, 0, "direct", [0, 0.10, 0.0]),
        _trial(1, 0, "direct", [0, 0.20, 0.0]),
        _trial(2, 0, "compound", [0, 0.30, 0.0]),
        _trial(3, 0, "compound", [0, 0.40, 0.0]),
        _trial(4, 1, "direct", [0, 0.05, 0.0]),
        _trial(5, 1, "direct", [0, 0.06, 0.0]),
        _trial(6, 1, "direct", [0, 0.07, 0.0]),  # ordinary survivor, discarded by protection
        _trial(7, 1, "compound", [0, 0.90, 0.0]),
        _trial(8, 2, "direct", [0, 0.80, 0.0]),
        _trial(9, 2, "direct", [0, 0.81, 0.0]),
        _trial(10, 2, "compound", [0, 0.82, 0.0]),
        _trial(11, 2, "compound", [0, 0.83, 0.0]),
    ]
    result = {
        "mode": "protected",
        "trials": trials,
        "survivors": [
            [0, 1, 2, 3],
            [4, 5, 2, 3],
            [4, 5, 2, 3],
        ],
    }

    assert guide_batch._selection_changes(result) == [
        {
            "generation": 1,
            "added_ids": [2, 3],
            "displaced_ids": [6, 0],
            "promising_delta": 0,
        }
    ]


def test_selection_changes_returns_empty_for_empty_or_unchanged_results():
    assert (
        guide_batch._selection_changes({"mode": "protected", "trials": [], "survivors": []}) == []
    )

    trials = [
        _trial(0, 0, "direct", [0, 0.1, 0.0]),
        _trial(1, 0, "direct", [0, 0.2, 0.0]),
        _trial(2, 0, "compound", [0, 0.3, 0.0]),
        _trial(3, 0, "compound", [0, 0.4, 0.0]),
    ]
    result = {"mode": "protected", "trials": trials, "survivors": [[0, 1, 2, 3]]}
    assert guide_batch._selection_changes(result) == []
