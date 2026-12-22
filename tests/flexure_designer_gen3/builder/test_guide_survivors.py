from flexure_designer_gen3.builder.guide_survivors import survivors


def test_scarce_family_gets_two_when_capacity_allows():
    rows = [
        {"id": 1, "family": "a", "rank": (1,)},
        {"id": 2, "family": "a", "rank": (2,)},
        {"id": 3, "family": "a", "rank": (3,)},
        {"id": 4, "family": "b", "rank": (4,)},
        {"id": 5, "family": "b", "rank": (5,)},
        {"id": 6, "family": "c", "rank": (6,)},
        {"id": 7, "family": "c", "rank": (7,)},
    ]
    assert [r["id"] for r in survivors(rows, 6, True)] == [1, 2, 4, 5, 6, 7]


def test_unresolved_excluded_and_disabled_uses_global_top():
    rows = [
        {"id": 4, "family": "b", "rank": (1,)},
        {"id": 3, "family": "a", "rank": (1,)},
        {"id": 1, "family": "a", "rank": None},
        {"id": 2, "family": "a", "rank": (2,)},
    ]
    assert [r["id"] for r in survivors(rows, 2, False)] == [3, 4]


def test_protect_fills_remaining_seats_globally_and_handles_small_capacity():
    rows = [
        {"id": 1, "family": "a", "rank": (1,)},
        {"id": 2, "family": "a", "rank": (2,)},
        {"id": 3, "family": "b", "rank": (3,)},
        {"id": 4, "family": "b", "rank": (4,)},
    ]
    assert [r["id"] for r in survivors(rows, 4, True)] == [1, 2, 3, 4]
    assert [r["id"] for r in survivors(rows, 3, True)] == [1, 2, 3]
    assert survivors(rows, 0, True) == []
