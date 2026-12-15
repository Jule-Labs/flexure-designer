"""Guided pairs can change transmission without changing the stack angle."""

from dataclasses import replace
from math import dist

import pytest

from flexure_designer_gen3.builder.stage_crank import seeds
from flexure_designer_gen3.builder.stage_evolution import crank_variants, edits, topology
from flexure_designer_gen3.builder.stage_layout import StageSpec
from flexure_designer_gen3.builder.stage_search import families, identifier, search


@pytest.fixture
def spec():
    return StageSpec(
        family="inclined",
        pair_path="auto",
        pair_seats="guided",
        orientation="standard",
        stack_angle=67,
        height=60,
        stack_length=30,
        stroke=0.02,
        drive="piezo",
        ratio=0.5,
        max_force=100,
        max_spread=25,
        max_stack_side=2,
        max_seat_skew=1,
    )


def test_transmission_constraints(spec):
    assert families(spec) == ("inclined", "crank")
    legacy = StageSpec(**spec.model_dump(exclude={"pair_path"}))
    assert families(legacy) == ("inclined",)
    assert families(spec.model_copy(update={"pair_seats": "direct"})) == ("inclined",)
    locked = spec.model_copy(update={"pair_path": "crank"})
    assert families(locked) == ("crank",)
    with pytest.raises(ValueError, match="guided seats"):
        families(locked.model_copy(update={"pair_seats": "direct"}))
    with pytest.raises(ValueError, match="45°"):
        families(locked.model_copy(update={"stack_angle": 40}))
    with pytest.raises(ValueError, match="straight or automatic"):
        families(locked.model_copy(update={"guidance": "nested"}))


def test_swap_guided_transmission_both_ways(spec):
    parent = next(seeds(spec))
    for target in ("inclined", "crank"):
        child = next(p for p, _ in edits(spec, parent, families(spec)) if p.family == target)
        assert child.stack_angle == parent.stack_angle
        assert (child.link, child.coupler, child.rows) == (parent.link, parent.coupler, parent.rows)
        assert all(p.family != target for p, _ in edits(spec, parent, (parent.family,)))
        parent = child


@pytest.mark.slow
def test_fixed_angle_search_compares_cranks_and_straight_links(spec):
    result, patterns = search(spec)
    choices = result["candidates"]
    assert {c["angles"]["Stack angle"] for c in choices} == {67}
    assert any(c["family"] == "inclined" and not c["crank_paths"] for c in choices)
    winner = choices[0]
    assert winner["family"] == "crank" and not winner["failed"]
    pattern = patterns[winner["id"]]
    assert winner["id"] == identifier(spec, pattern)
    assert len(winner["crank_paths"]) == len(winner["seat_paths"]) == 2
    assert winner["dimensions"]["Output arm"] == pattern.output_arm
    assert winner["beam"]["travel_mm"] == pytest.approx(0.04, rel=0.05)


@pytest.mark.parametrize("direction", ["inward", "outward", "auto"])
def test_crank_direction_constraints_apply_to_seeding_and_edits(spec, direction):
    constrained = spec.model_copy(update={"crank_direction": direction})
    patterns = list(crank_variants(constrained, seeds(constrained)))
    expected = {False, True} if direction == "auto" else {direction == "outward"}
    assert {p.outward for p in patterns} == expected
    parent = patterns[0]
    straight = next(
        p for p, _ in edits(constrained, parent, families(constrained)) if p.family == "inclined"
    )
    inserted = [
        p for p, _ in edits(constrained, straight, families(constrained)) if p.family == "crank"
    ]
    assert {p.outward for p in inserted} == expected
    if direction == "auto":
        assert topology(patterns[0]) != topology(patterns[1])
        assert identifier(constrained, patterns[0]) != identifier(constrained, patterns[1])
    else:
        assert all(p.outward == parent.outward for p, _ in edits(constrained, parent, ("crank",)))


@pytest.mark.slow
@pytest.mark.parametrize("gain", [2, 3])
def test_rotational_stiffness_search_keeps_matched_control(spec, gain):
    request = spec.model_copy(
        update={
            "ratio": 1 / gain,
            "pair_path": "crank",
            "crank_direction": "auto",
            "min_rotation": 1500,
            "orientation": "standard" if gain == 2 else "explore",
            "stack_angle": 67 if gain == 2 else 45,
        }
    )
    result, patterns = search(request)
    winner = result["candidates"][0]
    control = next(c for c in result["candidates"] if c["id"] == winner["compare_id"])
    assert winner["architecture"]["direction"] == "outward"
    assert not winner["failed"]
    assert control["compare_id"] == winner["id"]
    assert control["architecture"]["direction"] == "inward"
    assert "rotation" in control["failed"]
    assert winner["beam"]["rotation"] >= request.min_rotation > control["beam"]["rotation"]
    assert replace(patterns[winner["id"]], outward=False) == patterns[control["id"]]
    for design in (winner, control):
        assert dist(*design["rail_links"]) == pytest.approx(
            design["dimensions"]["Rail link spacing"]
        )
    assert dist(*winner["rail_links"]) + dist(*control["rail_links"]) == pytest.approx(
        request.width
    )
