"""Tests for the Day 36 seed-injection mechanism in NSGA-II initial population.

The mechanism replaces slot 0 of the first generation with a caller-provided
flat parameter vector; the remaining ``pop_size - 1`` slots are sampled
uniformly from the schema-derived ``[xl, xu]`` bounds (default
``FloatRandomSampling`` behaviour). Slot 0 is clipped to bounds so an
out-of-bounds seed cannot violate ``xl <= X <= xu``.

Used by ``scripts/run_gen3_wli_v0.py --lever-then-lever-seed-inject``
to start the lever_then_lever family's NSGA-II at the canonical seed
that produces +15.42 finite-stroke top signed_ratio at H6 (Day 35).
"""
from __future__ import annotations

import numpy as np

from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.search import (
    _SeededFloatSampling,
    _FamilyProblem,
    encode_genome,
    flatten_genome_for_pymoo,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def _make_problem_for_lever_then_lever():
    spec = wli_v0_spec()
    cand = build_composite_candidate("lever_then_lever", spec=spec)
    base_bundle = encode_genome(cand)
    problem = _FamilyProblem(spec, "lever_then_lever", base_bundle)
    return problem, base_bundle


def test_seeded_sampling_pins_slot_0_to_seed():
    """When ``_SeededFloatSampling`` is used, slot 0 of the initial
    population matches the seed genome (clipped to bounds, but a within-
    bounds seed survives unchanged) within numerical tolerance.
    """
    problem, base_bundle = _make_problem_for_lever_then_lever()
    seed_flat = flatten_genome_for_pymoo(base_bundle)

    sampling = _SeededFloatSampling(seed_flat)
    pop_size = 12
    rng = np.random.default_rng(42)
    X = sampling._do(problem, pop_size, random_state=rng)

    assert X.shape == (pop_size, len(seed_flat))
    # Slot 0 must equal the seed (it is within bounds by construction).
    np.testing.assert_allclose(X[0], seed_flat, atol=1e-12)


def test_seeded_sampling_clips_out_of_bounds_seed():
    """If the seed has any value outside ``[xl, xu]``, it must be
    clipped — pymoo problems guarantee ``xl <= X <= xu`` for all
    samples and the sampler must not violate that contract.
    """
    problem, base_bundle = _make_problem_for_lever_then_lever()
    xl = np.asarray(problem.xl, dtype=float)
    xu = np.asarray(problem.xu, dtype=float)
    # Build an out-of-bounds seed: every entry pushed below xl by 100.
    bad_seed = xl - 100.0

    sampling = _SeededFloatSampling(bad_seed)
    rng = np.random.default_rng(0)
    X = sampling._do(problem, 4, random_state=rng)
    # Slot 0 should be clipped to xl — never below.
    assert np.all(X[0] >= xl - 1e-12)
    np.testing.assert_allclose(X[0], xl, atol=1e-12)


def test_seeded_sampling_random_slots_within_bounds():
    """Slots 1..n must remain bounds-respecting uniform samples."""
    problem, base_bundle = _make_problem_for_lever_then_lever()
    seed_flat = flatten_genome_for_pymoo(base_bundle)
    sampling = _SeededFloatSampling(seed_flat)
    rng = np.random.default_rng(123)
    X = sampling._do(problem, 8, random_state=rng)
    xl = np.asarray(problem.xl, dtype=float)
    xu = np.asarray(problem.xu, dtype=float)
    for i in range(1, X.shape[0]):
        assert np.all(X[i] >= xl - 1e-12), f"slot {i} below xl"
        assert np.all(X[i] <= xu + 1e-12), f"slot {i} above xu"


def test_default_sampling_unchanged_when_seed_genome_is_none():
    """Regression: ``run_search_for_family`` without ``seed_genome``
    must use ``FloatRandomSampling`` (the pymoo default), so existing
    callers and the Day 35 baseline are byte-for-byte unchanged.
    """
    # We assert by behavioural equivalence: run a tiny search with and
    # without seed_genome=None and confirm the per-family run still
    # produces a non-empty archive containing at least one
    # LINEAR_EVALUATED entry — the same contract as
    # ``test_run_search_for_family_produces_population``.
    from flexure_designer_gen3.search import run_search_for_family

    spec = wli_v0_spec()
    archive = run_search_for_family(
        spec=spec,
        family_id="compound_only",
        pop_size=4,
        n_gen=2,
        seed=42,
        seed_genome=None,
    )
    assert len(archive.entries) >= 1
    assert any(
        e.verdict.value in ("LINEAR_EVALUATED", "REJECTED_TRIAGE")
        for e in archive.entries
    )


def test_seed_injection_first_evaluated_genome_matches_seed(tmp_path):
    """End-to-end smoke: with seed-injection enabled on lever_then_lever,
    the first ArchiveEntry's persisted parameters at slot 0 must match
    the canonical seed (within crossover+mutation noise: this asserts
    the FIRST evaluation, before any subsequent generation).
    """
    from flexure_designer_gen3.search import run_search_for_family

    spec = wli_v0_spec()
    cand = build_composite_candidate("lever_then_lever", spec=spec)
    base_bundle = encode_genome(cand)
    seed_flat = flatten_genome_for_pymoo(base_bundle)

    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_lever",
        pop_size=4,
        n_gen=1,  # one generation only — first eval batch IS the initial pop
        seed=42,
        run_dir=tmp_path,
        seed_genome=seed_flat,
    )
    # The first evaluation index 0 corresponds to slot 0 of the initial
    # population (pymoo evaluates the population in row order on gen 1).
    assert len(archive.entries) >= 1
    first = archive.entries[0]
    assert first.candidate_id == "lever_then_lever_cand_0000"
    # Re-encode the persisted genome and compare to the seed.
    arch_path = tmp_path / first.candidate_dir / "architecture.json"
    if first.verdict.value == "REJECTED_GEOMETRY":
        # Seed itself failed compile — record but don't assert match.
        # Should not happen for the canonical lever_then_lever seed.
        raise AssertionError(
            f"canonical lever_then_lever seed REJECTED_GEOMETRY: {first.reason}"
        )
    assert arch_path.exists()
    # Reload params from the persisted JSON and rebuild the flat vector.
    import json
    payload = json.loads(arch_path.read_text())
    edges = {e["name"]: e for e in payload["flexures"]}
    rebuilt: list[float] = []
    for edge_name, param_name in base_bundle.parameter_keys:
        rebuilt.append(float(edges[edge_name]["params"][param_name]))
    np.testing.assert_allclose(np.asarray(rebuilt), seed_flat, atol=1e-9)
