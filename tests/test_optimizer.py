from pathlib import Path

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.optimizer import (
    mutate,
    run_ga,
    seed_bridge_amplifier_fixed,
    seed_bridge_amplifier_parametric,
    seed_parallel_double_blade,
    seed_random,
    spatial_crossover,
)
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).parent.parent / "examples"


def test_seed_parallel_double_blade():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    c = seed_parallel_double_blade(spec, rng_seed=0)
    assert isinstance(c, Candidate)
    assert any(isinstance(cut, Slot) for cut in c.cuts)
    assert len(c.cuts) >= 2  # at least two slots framing the blades


def test_seed_random_count():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    c = seed_random(spec, rng_seed=0)
    assert isinstance(c, Candidate)


def test_mutate_changes_or_returns_new_candidate():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    c = seed_parallel_double_blade(spec, rng_seed=0)
    import random

    rng = random.Random(0)
    new = mutate(c, spec, rng)
    assert isinstance(new, Candidate)


def test_crossover_produces_valid_child():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    a = seed_parallel_double_blade(spec, rng_seed=0)
    b = seed_random(spec, rng_seed=1)
    import random

    rng = random.Random(2)
    child = spatial_crossover(a, b, rng)
    assert isinstance(child, Candidate)


def test_run_ga_smoke():
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    # Override to tiny pop/gens so the test runs in seconds
    spec.optimizer.population = 8
    spec.optimizer.generations = 3
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert log["best_score_per_gen"]
    assert len(log["best_score_per_gen"]) == 3
    assert log["best_candidate"] is not None


def test_run_ga_returns_pipeline_summary():
    """run_ga result includes pipeline_summary key after pipeline wiring."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 4
    spec.optimizer.generations = 2
    log = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert "pipeline_summary" in log
    assert isinstance(log["pipeline_summary"], list)


def test_top_n_validation_uses_new_generation_ranking(monkeypatch):
    """Regression test: top-N validation must rank against the NEW population's
    scores, not reuse OLD population indices (`ranked`). Before the fix, after
    population replacement the indices in `ranked` no longer pointed at the
    same candidates, so validation evaluated wrong individuals.
    """
    from flexure_designer import optimizer as optmod

    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 6
    spec.optimizer.generations = 1

    # Configure pipeline so a validation_only evaluator with promote_top_n=2
    # triggers the top-N validation pass.
    from flexure_designer.spec import (
        EvaluatorConfig,
        EvaluatorMethod,
        PipelineConfig,
    )

    spec.pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(method=EvaluatorMethod.PRBM, enabled=True),
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                validation_only=True,
                promote_top_n=2,
            ),
        ]
    )

    # Score candidates deterministically by len(cuts), giving each a unique
    # score. Record which candidate identities (by id) were validated.
    validation_call_ids: list[int] = []
    non_validation_calls: list[tuple[int, float]] = []  # (id, score)

    def fake_evaluate_one(args):
        candidate, _spec, is_top_n = args
        # Score = len(cuts) + 0.001*(hash mod). Use repr for stability.
        score = float(len(candidate.cuts)) + (hash(repr(candidate.cuts)) % 1000) / 1e6
        if is_top_n:
            validation_call_ids.append(id(candidate))
            return score, []
        non_validation_calls.append((id(candidate), score))
        return score, []

    monkeypatch.setattr(optmod, "_evaluate_one", fake_evaluate_one)

    log = optmod.run_ga(spec, target_mesh_size=3.0, workers=1)

    # The non_validation_calls list contains: initial pop (6) + new pop (6) = 12 entries.
    # The last 6 entries are the new population's scores in population-index order.
    assert len(non_validation_calls) == 12
    new_pop_scored = non_validation_calls[6:]
    new_pop_scores = [s for _, s in new_pop_scored]
    new_pop_ids = [i for i, _ in new_pop_scored]

    # Compute the "true" top-2 by new-population score.
    expected_top_2 = sorted(
        range(len(new_pop_scores)), key=lambda i: new_pop_scores[i], reverse=True
    )[:2]
    expected_ids = {new_pop_ids[i] for i in expected_top_2}

    # The validation pass must have evaluated exactly those candidates.
    assert len(validation_call_ids) == 2
    assert set(validation_call_ids) == expected_ids, (
        f"Validation evaluated wrong candidates. "
        f"Got ids {validation_call_ids}, expected {expected_ids}. "
        f"New-pop scores: {new_pop_scores}"
    )

    # Also sanity-check log shape.
    assert log["best_score_per_gen"]


def test_bridge_amplifier_fixed_produces_real_topology():
    from flexure_designer.geometry import realize_candidate, plate_polygon
    from flexure_designer.topology import parse_topology

    spec = load_spec(EXAMPLES / "bridge-amplifier.yaml")
    cand = seed_bridge_amplifier_fixed(spec)
    poly = realize_candidate(cand, spec)
    plate = plate_polygon(spec)
    assert 0.30 * plate.area < poly.area < 0.80 * plate.area
    graph = parse_topology(poly, spec)
    assert len(graph.bodies) >= 3, f"expected >=3 bodies, got {len(graph.bodies)}"
    assert len(graph.necks) >= 2, f"expected >=2 necks, got {len(graph.necks)}"


def test_bridge_amplifier_parametric_actually_varies():
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.spec import load_spec as _ls

    spec = _ls(EXAMPLES / "bridge-amplifier.yaml")
    poly_a = realize_candidate(seed_bridge_amplifier_parametric(spec, rng_seed=0), spec)
    poly_b = realize_candidate(seed_bridge_amplifier_parametric(spec, rng_seed=42), spec)
    assert abs(poly_a.area - poly_b.area) > 5.0


def test_bridge_amplifier_fixed_v_angle_param_changes_topology():
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.spec import load_spec as _ls

    spec = _ls(EXAMPLES / "bridge-amplifier.yaml")
    poly_30 = realize_candidate(seed_bridge_amplifier_fixed(spec, v_angle_deg=30), spec)
    poly_50 = realize_candidate(seed_bridge_amplifier_fixed(spec, v_angle_deg=50), spec)
    assert abs(poly_30.area - poly_50.area) > 2.0
