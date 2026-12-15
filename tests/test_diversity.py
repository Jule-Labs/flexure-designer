"""Tests for diversity controls (Item 7).

Covers:

* Default (off) config reproduces the existing GA path exactly — regression
  guard for back-compat.
* ``min_per_species`` keeps mixed seed pools alive across generations.
* ``novelty_weight`` produces different selection lex keys for two
  equally-scored candidates with different behaviour signatures.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer import optimizer as optmod
from flexure_designer.optimizer import (
    _behaviour_coords,
    _novelty_scores,
    _species_aware_elite_indices,
    _species_label,
    run_ga,
    seed_compound_parallelogram,
    seed_parallel_double_blade,
)
from flexure_designer.parametric import (
    CompoundParallelogramParams,
    ParallelBladeParams,
)
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Regression: defaults change nothing
# ---------------------------------------------------------------------------


def test_diversity_defaults_are_off():
    """Default OptimizerConfig values must keep diversity controls off."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    assert spec.optimizer.diversity_min_per_species == 0
    assert spec.optimizer.novelty_weight == 0.0
    assert spec.optimizer.penalty_continuation is False


def test_run_ga_default_reproducible(monkeypatch):
    """With diversity defaults the run_ga loop matches the legacy 3-tuple
    invariants: ``_evaluate_one`` is called with 3-tuple args (no penalty
    scale), and a tiny GA still completes.
    """
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 6
    spec.optimizer.generations = 2

    seen_arity: list[int] = []

    real_eval = optmod._evaluate_one

    def spy_eval(args):
        seen_arity.append(len(args))
        return real_eval(args)

    monkeypatch.setattr(optmod, "_evaluate_one", spy_eval)
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert log["best_candidate"] is not None
    # All scoring calls used the legacy 3-tuple form (no penalty rescale).
    assert seen_arity, "expected at least one _evaluate_one call"
    assert all(n == 3 for n in seen_arity), seen_arity


# ---------------------------------------------------------------------------
# Helper unit tests (cheap — no GA)
# ---------------------------------------------------------------------------


def test_species_label_groups_by_topology_class():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    a = seed_parallel_double_blade(spec, rng_seed=0)
    b = seed_compound_parallelogram(spec, rng_seed=0)
    assert _species_label(a) == "ParallelBladeParams"
    assert _species_label(b) == "CompoundParallelogramParams"


def test_species_aware_elite_reserves_min_slots():
    """Two species, asking for 2 elites each from a 4-slot elite budget,
    must keep both species represented even if one species owns all the
    top global ranks.
    """
    # ranked = global ranking best→worst. Indices 0..3 are species A, 4..7 are B.
    ranked = [0, 1, 2, 3, 4, 5, 6, 7]
    species = ["A"] * 4 + ["B"] * 4
    selected = _species_aware_elite_indices(ranked, species, elite_n=4, min_per_species=2)
    n_a = sum(1 for i in selected if species[i] == "A")
    n_b = sum(1 for i in selected if species[i] == "B")
    assert n_a >= 2 and n_b >= 2, (n_a, n_b, selected)


def test_species_aware_elite_min_zero_is_legacy():
    """min_per_species=0 must reproduce ranked[:elite_n] exactly."""
    ranked = [3, 1, 4, 0, 2]
    species = ["X"] * 5
    selected = _species_aware_elite_indices(ranked, species, elite_n=3, min_per_species=0)
    assert selected == [3, 1, 4]


def test_novelty_scores_distinguish_different_behaviours():
    """Two candidates with identical 'raw' scores but different behaviour
    signatures must receive different novelty bonuses."""
    # Three candidates: a, b sit close together in behaviour space; c is far.
    coords = [
        (0.0, 0.0, 0.0),    # a
        (0.01, 0.01, 0.01), # b — very near a
        (5.0, 5.0, 5.0),    # c — far from both
    ]
    novelty = _novelty_scores(coords, k=1)  # only nearest neighbour
    # With k=1, a and b are nearest to each other (small dist); c's NN is at
    # ~8.7. So c is much more novel than either a or b.
    assert novelty[2] > novelty[0] * 10
    assert novelty[2] > novelty[1] * 10


def test_novelty_augmented_lex_breaks_ties():
    """Simulate the tournament-selection branch: two candidates with the
    same raw lex key (feasible, score) but different behaviour coords get
    different novelty-augmented lex keys when novelty_weight > 0.
    """
    # Two candidates with the same raw score but different behaviour coords
    raw_lex = [(True, 1.0), (True, 1.0), (True, 1.0)]
    coords = [
        (0.0, 0.0, 0.0),    # close to neighbour
        (0.05, 0.05, 0.05), # close to neighbour
        (10.0, 10.0, 10.0), # far away
    ]
    novelty = _novelty_scores(coords, k=2)
    novelty_weight = 1.0
    aug = [
        (raw_lex[i][0], raw_lex[i][1] + novelty_weight * novelty[i])
        for i in range(3)
    ]
    # Augmented lex keys differ even though raw scores are identical.
    assert aug[0] != aug[2]
    assert aug[2] > aug[0]
    assert aug[2] > aug[1]


def test_behaviour_coords_returns_none_for_degenerate():
    """Empty/missing analysis results yield None coords (no novelty bonus)."""
    assert _behaviour_coords([]) is None


# ---------------------------------------------------------------------------
# Integration: mixed seed pool + species protection keeps both alive
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_min_per_species_keeps_mixed_pool_alive(monkeypatch):
    """With a mixed parallel + compound seed pool and min_per_species=2,
    after a few generations both species are still present.

    Captures the per-generation species composition by spying on
    ``_evaluate_pop`` — when species protection is on, both species
    persist into the final generation.
    """
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 10
    spec.optimizer.generations = 3
    spec.optimizer.diversity_min_per_species = 2

    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
        SeederConfig,
        SeederTemplate,
    )

    spec.pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.FEA)],
        seeders=[
            SeederConfig(template=SeederTemplate.PARALLEL_DOUBLE_BLADE, count=5),
            SeederConfig(template=SeederTemplate.COMPOUND_PARALLEL_BLADE, count=5),
        ],
    )

    # Spy on _evaluate_one to capture the species of each candidate scored.
    species_per_call: list[str] = []
    real_eval = optmod._evaluate_one

    def spy_eval(args):
        cand = args[0]
        species_per_call.append(_species_label(cand))
        return real_eval(args)

    monkeypatch.setattr(optmod, "_evaluate_one", spy_eval)
    log = run_ga(spec, target_mesh_size=3.0, workers=1)

    assert log["best_candidate"] is not None
    # Initial pop (10) + 3 gens × 10 candidates = 40 evaluations.
    # The last 10 entries correspond to the final generation.
    final_gen_species = species_per_call[-10:]
    parallel_count = sum(
        1 for sp in final_gen_species if sp == "ParallelBladeParams"
    )
    compound_count = sum(
        1 for sp in final_gen_species if sp == "CompoundParallelogramParams"
    )
    # Species protection (min=2) guarantees both make it into the elite slot
    # set — so at least 1 of each must appear in the final-gen evaluation.
    assert parallel_count >= 1, final_gen_species
    assert compound_count >= 1, final_gen_species
