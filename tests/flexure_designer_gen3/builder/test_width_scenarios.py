import pytest
from pydantic import ValidationError

from flexure_designer_gen3.builder.width_scenarios import WidthPlan, scenarios


def test_defaults_and_validation():
    p = WidthPlan()
    assert p.unit == "mm" and p.bias_mm == 0 and p.variation_mm == 0
    assert scenarios(p, ["a"]) == []
    with pytest.raises(ValidationError):
        WidthPlan(variation_mm=float("nan"))
    with pytest.raises(ValidationError):
        WidthPlan(extra=1)
    with pytest.raises(ValidationError):
        WidthPlan(distribution="uniform")


def test_bounds_deduplicate_and_one_at_a_time():
    rows = scenarios(WidthPlan(variation_mm=0.2), ["a", "b"])
    assert rows == [
        ("all_low", {"a": -0.2, "b": -0.2}),
        ("all_high", {"a": 0.2, "b": 0.2}),
        ("a_low", {"a": -0.2}),
        ("a_high", {"a": 0.2}),
        ("b_low", {"b": -0.2}),
        ("b_high", {"b": 0.2}),
    ]
    assert len(scenarios(WidthPlan(variation_mm=1), ["a"])) == 2


def test_seeded_uniform_is_repeatable():
    p = WidthPlan(variation_mm=0.1, distribution="uniform", samples=4, seed=7)
    a = scenarios(p, ["a", "b"])
    assert a == scenarios(p, ["a", "b"])
    assert len(a) == 4
    assert all(-0.1 <= x <= 0.1 for _, row in a for x in row.values())
    with pytest.raises(ValidationError):
        WidthPlan(distribution="uniform", variation_mm=1, samples=0, seed=1)
