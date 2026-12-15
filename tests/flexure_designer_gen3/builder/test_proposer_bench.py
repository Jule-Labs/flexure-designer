"""Integrity tests for the proposer benchmark ladder."""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
from flexure_designer_gen3.builder.proposer_bench import (
    BENCH_VERSION,
    BenchGoal,
    bench_goal_extra_guidance,
    bench_goal_to_screen_spec,
    load_bench,
)
from flexure_designer_gen3.builder.tree_screen import ScreenSpec


def test_load_bench_returns_goals():
    goals = load_bench(BENCH_VERSION)
    assert len(goals) >= 4
    assert all(isinstance(g, BenchGoal) for g in goals)


def test_goal_ids_unique():
    goals = load_bench(BENCH_VERSION)
    ids = [g.id for g in goals]
    assert len(ids) == len(set(ids)), f"duplicate ids: {ids}"


def test_tiers_cover_t0_to_t3():
    tiers = {g.tier for g in load_bench(BENCH_VERSION)}
    assert {"T0", "T1", "T2", "T3"} <= tiers


def test_each_goal_builds_a_screen_spec():
    for g in load_bench(BENCH_VERSION):
        spec = bench_goal_to_screen_spec(g)
        assert isinstance(spec, ScreenSpec)
        assert spec.target_ratio == g.target_ratio


def test_dual_goal_gets_extra_guidance_others_none():
    goals = {g.id: g for g in load_bench(BENCH_VERSION)}
    dual = goals["T3_mirrored_2dof_100x"]
    assert dual.dual_z_gain is not None
    assert "MIRROR" in bench_goal_extra_guidance(dual).upper()
    single = goals["T1_reducer_10x"]
    assert single.dual_z_gain is None
    assert bench_goal_extra_guidance(single) is None


def test_unknown_version_raises():
    with pytest.raises(ValueError):
        load_bench("v999")


def test_fewshot_empty_without_winner():
    from flexure_designer_gen3.builder.proposer_bench import BenchGoal, bench_goal_fewshot
    g = BenchGoal(id="x", tier="T0", goal_text="g", target_ratio=1.0)  # no known_winner
    assert bench_goal_fewshot(g) == ""


def test_fewshot_includes_winner_topology_and_lesson():
    from flexure_designer_gen3.builder.proposer_bench import load_bench, bench_goal_fewshot
    goals = {g.id: g for g in load_bench()}
    fb2 = bench_goal_fewshot(goals["T2_printable_100x"])
    assert fb2  # winner exists → non-empty
    assert "compound_parallelogram" in fb2          # the proven topology appears
    assert "parasitic" in fb2.lower()               # the wall-targeted lesson
    fb3 = bench_goal_fewshot(goals["T3_mirrored_2dof_100x"])
    assert "mirror" in fb3.lower()
    assert "918" in fb3 or "stiff" in fb3.lower() or "first mode" in fb3.lower()


def test_reflection_block_targets_walls():
    from flexure_designer_gen3.builder.proposer_bench import load_bench, bench_goal_reflection
    goals = {g.id: g for g in load_bench()}
    r2 = bench_goal_reflection(goals["T2_printable_100x"])
    assert "parasitic" in r2.lower() and "0.05" in r2
    assert "300 Hz" not in r2  # single-train goal has no F1 line
    r3 = bench_goal_reflection(goals["T3_mirrored_2dof_100x"])
    assert "300" in r3 and ("first mode" in r3.lower() or "stiff" in r3.lower())
    # dual goal also gets the mirror-envelope hint aimed at the mir_lever wall
    assert "mir_lever" in r3 and "220" in r3


def test_fewshot_holdout_uses_sibling_winner_not_own():
    from flexure_designer_gen3.builder.proposer_bench import load_bench, bench_goal_fewshot
    goals = {g.id: g for g in load_bench()}
    # T2 holdout should reference the MIRRORED (p11) example, not its own p9.
    h2 = bench_goal_fewshot(goals["T2_printable_100x"], holdout=True)
    assert h2 and "adapt" in h2.lower() and "mirror" in h2.lower()
    # T3 holdout should reference the single-train (p9) example (no mirror op).
    h3 = bench_goal_fewshot(goals["T3_mirrored_2dof_100x"], holdout=True)
    assert h3 and "adapt" in h3.lower()
