"""Tests for the proposer benchmark scorer."""
from __future__ import annotations

from flexure_designer_gen3.builder.proposer_score import (
    RungScore,
    best_partial_credit,
    record_partial_credit,
    score_goal,
)
from flexure_designer_gen3.builder.tree_screen import ScreenRecord


def _kill(reasons, ratio=None):
    return ScreenRecord(tree_dict={}, verdict="kill", kill_reasons=list(reasons), ratio=ratio)


def test_no_kill_data_scores_zero():
    rec = _kill(["solve_failed: boom"])
    assert record_partial_credit(rec, target_ratio=100.0) == 0.0


def test_interference_credit_monotonic_decreasing_in_overlap():
    small = _kill(["interference_kill: a~b overlap=0.5mm2"])
    big = _kill(["interference_kill: a~b overlap=20.0mm2"])
    cs = record_partial_credit(small, target_ratio=None)
    cb = record_partial_credit(big, target_ratio=None)
    assert 0.0 < cb < cs <= 1.0
    assert abs(cs - 1.0 / 1.5) < 1e-9
    assert abs(cb - 1.0 / 21.0) < 1e-9


def test_overlap_summed_across_reasons():
    rec = _kill([
        "interference_kill: a~b overlap=1.0mm2",
        "interference_kill: c~d overlap=2.0mm2",
    ])
    assert abs(record_partial_credit(rec, target_ratio=None) - 0.25) < 1e-9


def test_ratio_credit_monotonic_in_error():
    near = _kill(["ratio_kill: ..."], ratio=90.0)
    far = _kill(["ratio_kill: ..."], ratio=10.0)
    cn = record_partial_credit(near, target_ratio=100.0)
    cf = record_partial_credit(far, target_ratio=100.0)
    assert 0.0 < cf < cn <= 1.0
    assert abs(cn - 1.0 / 1.1) < 1e-9


def test_combined_credit_is_product():
    rec = _kill(["interference_kill: a~b overlap=1.0mm2", "ratio_kill: ..."], ratio=90.0)
    expected = (1.0 / 2.0) * (1.0 / 1.1)
    assert abs(record_partial_credit(rec, target_ratio=100.0) - expected) < 1e-9


def test_best_partial_credit_takes_max_over_killed():
    recs = [
        _kill(["interference_kill: a~b overlap=20.0mm2"]),
        _kill(["interference_kill: a~b overlap=0.5mm2"]),
    ]
    assert abs(best_partial_credit(recs, target_ratio=None) - 1.0 / 1.5) < 1e-9


def test_best_partial_credit_empty_is_zero():
    assert best_partial_credit([], target_ratio=None) == 0.0


def _pass(ratio):
    return ScreenRecord(tree_dict={}, verdict="pass", kill_reasons=[], ratio=ratio, solve_ok=True)


def test_rungscore_key_orders_lexicographically():
    a = RungScore("g", manufacturable_verified=None, verified=None, survivors=1, best_partial_credit=0.1)
    b = RungScore("g", manufacturable_verified=None, verified=None, survivors=0, best_partial_credit=0.99)
    assert a.key() > b.key()


def test_rungscore_none_counts_below_zero():
    screen_only = RungScore("g", None, None, survivors=5, best_partial_credit=0.5)
    full_zero = RungScore("g", manufacturable_verified=0, verified=0, survivors=0, best_partial_credit=0.0)
    assert full_zero.key() > screen_only.key()


def test_score_goal_screen_only_uses_survivors_and_credit():
    survivors = [_pass(100.0)]
    killed = [ScreenRecord(tree_dict={}, verdict="kill",
                           kill_reasons=["interference_kill: a~b overlap=1.0mm2"])]
    rs = score_goal("T2_x", target_ratio=100.0, survivors=survivors,
                    all_records=survivors + killed, verified_records=None)
    assert rs.manufacturable_verified is None
    assert rs.verified is None
    assert rs.survivors == 1
    assert rs.best_partial_credit > 0.0


def test_score_goal_zero_survival_still_scores_credit():
    killed = [ScreenRecord(tree_dict={}, verdict="kill",
                           kill_reasons=["interference_kill: a~b overlap=0.5mm2"])]
    rs = score_goal("T3_x", target_ratio=100.0, survivors=[], all_records=killed,
                    verified_records=None)
    assert rs.survivors == 0
    assert abs(rs.best_partial_credit - 1.0 / 1.5) < 1e-9


def test_score_goal_3b_gate_is_authoritative_manufacturable_count():
    # Phase 3b: manufacturable_verified (the top key() driver) is the FULL
    # gate count; the old zero-fusing-gaps proxy is demoted to a provenance field.
    from flexure_designer_gen3.builder.proposer_score import score_goal

    class _VR:
        tier = "verified"
        badge = "audit-valid"

    rs = score_goal("g", None, survivors=[], all_records=[],
                    verified_records=[_VR(), _VR()],
                    manufacturable_count=2,        # proxy says 2
                    gate_manufacturable_count=1)   # gate says 1
    assert rs.manufacturable_verified == 1         # gate drives the score
    assert rs.fusing_gaps_manufacturable == 2      # proxy demoted, provenance only
    assert rs.key()[0] == 1                         # leaderboard sorts on the gate count
