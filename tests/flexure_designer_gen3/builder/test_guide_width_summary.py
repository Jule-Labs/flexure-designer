"""Classification of each finalist's nominal and width-variation outcomes."""

from flexure_designer_gen3.builder import guide_finalists


def _row(trial_id, screen_position, nominal, low, high, verified_position=None):
    return {
        "id": trial_id,
        "screen_position": screen_position,
        "verified_position": verified_position,
        "verification": {"status": nominal},
        "width_cases": [
            {"offset_mm": -0.01, "verification": {"status": low}},
            {"offset_mm": 0.01, "verification": {"status": high}},
        ],
    }


def test_width_summary_requires_all_three_verified_and_uses_verified_order():
    results = [
        _row(8, 1, "verified", "verified", "verified", verified_position=2),
        _row(3, 2, "verified", "verified", "verified", verified_position=1),
        _row(5, 3, "verified", "verified", "verified", verified_position=3),
    ]

    assert guide_finalists._width_summary(results) == {
        "passing_ids": [3, 8, 5],
        "failed_ids": [],
        "inconclusive_ids": [],
    }


def test_width_summary_failure_takes_precedence_over_inconclusive_in_screen_order():
    results = [
        _row(9, 1, "failed", "inconclusive", "verified"),  # nominal failure
        _row(4, 2, "verified", "inconclusive", "failed"),  # mixed width outcomes
        _row(7, 3, "verified", "inconclusive", "verified"),
        _row(2, 4, "inconclusive", "verified", "verified"),
    ]

    assert guide_finalists._width_summary(results) == {
        "passing_ids": [],
        "failed_ids": [9, 4],
        "inconclusive_ids": [7, 2],
    }


def test_width_summary_handles_no_results():
    assert guide_finalists._width_summary([]) == {
        "passing_ids": [],
        "failed_ids": [],
        "inconclusive_ids": [],
    }
