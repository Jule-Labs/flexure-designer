"""Tests for the compound-parallelogram recipe + search (Phase 2)."""
import flexure_designer_gen3.builder  # noqa: F401 — registration
import pytest

from flexure_designer_gen3.builder.compound import (
    PARAM_BOUNDS, SYMMETRIC_BASELINE_TILT, build_compound,
)
from flexure_designer_gen3.builder.compound_search import eval_compound, run_compound_search
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.precision import precision_report

_PENALTY = (1e9, 1e9, 1e9)


def _mid():
    return {k: (lo + hi) / 2 for k, (lo, hi) in PARAM_BOUNDS.items()}


def test_build_compound_lowers():
    comp = build_compound(_mid())
    lower_composition_to_model(comp)  # raises if disconnected
    pr = precision_report(comp)
    assert pr.ok
    assert abs(pr.reduction_ratio - 1.0) < 0.05


def test_build_compound_collision_guard():
    p = _mid()
    p["inner_span_mm"] = p["outer_span_mm"]  # inner as wide as outer -> collision
    with pytest.raises(ValueError):
        build_compound(p)


def test_eval_compound_penalty_on_infeasible():
    p = _mid()
    p["inner_span_mm"] = p["outer_span_mm"]
    assert eval_compound(p) == _PENALTY
    objs = eval_compound(_mid())
    assert objs != _PENALTY
    assert all(o >= 0 for o in objs) and objs[0] < 1.0  # finite positive; tilt small


def test_search_reduces_tilt():
    res = run_compound_search(pop_size=8, n_gen=4, seed=0)
    tilt, parasitic, stress = res.best_objectives
    assert tilt < SYMMETRIC_BASELINE_TILT  # search improves on the un-tuned nest
    assert stress <= 600.0
    pr = precision_report(res.best_composition)
    assert abs(pr.reduction_ratio - 1.0) < 0.05


def test_registered_example_is_clean():
    """The frozen, search-tuned compound is registered and beats the symmetric baseline."""
    from flexure_designer_gen3.builder.examples import get_example
    comp = get_example("compound_parallelogram")
    lower_composition_to_model(comp)  # raises if disconnected
    pr = precision_report(comp)
    assert pr.tilt_rad_per_mm < SYMMETRIC_BASELINE_TILT
    assert abs(pr.reduction_ratio - 1.0) < 0.05
