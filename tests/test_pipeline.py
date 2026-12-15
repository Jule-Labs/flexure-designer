"""Tests for the pipeline orchestrator (v1.4 Step 2.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.pipeline import EvaluatorResult, prefilter_candidate, run_pipeline
from flexure_designer.spec import (
    EvaluatorConfig,
    EvaluatorMethod,
    ParserFallback,
    PipelineConfig,
    load_spec,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).parent.parent / "examples"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _spec_with_pipeline(pipeline: PipelineConfig):
    """Load toy spec and inject a custom pipeline config."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.pipeline = pipeline
    return spec


def _seed_candidate(spec):
    """Return a parallel-double-blade seed candidate."""
    from flexure_designer.optimizer import seed_parallel_double_blade
    return seed_parallel_double_blade(spec, rng_seed=0)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_default_pipeline_is_fea_only():
    """A spec with no pipeline: block uses FEA-only by default."""
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    assert spec.pipeline is None  # no pipeline key in YAML

    candidate = _seed_candidate(spec)
    total, results = run_pipeline(candidate, spec)

    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.FEA
    # Score should match direct evaluate_candidate + score()
    from flexure_designer.analysis import evaluate_candidate
    from flexure_designer.fitness import score as fitness_score
    ar = evaluate_candidate(candidate, spec, target_mesh_size=1.5)
    expected = fitness_score(ar, spec).total
    # Tolerance: pipeline uses same params, so scores must agree within floating noise
    assert abs(total - expected) < 1.0  # very close; exact match not guaranteed due to gmsh nondeterminism


def test_prbm_only_pipeline():
    """Pipeline with only prbm evaluator skips FEA entirely."""
    pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.PRBM, enabled=True, score_weight=1.0)],
        parser_fallback=ParserFallback.PENALTY,
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    total, results = run_pipeline(candidate, spec)

    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.PRBM
    # Score must be finite (the seed is a good candidate)
    import math
    assert math.isfinite(total)


def test_prbm_plus_fea_validation():
    """PRBM scoring + FEA validation_only=True with promote_top_n=2.

    With is_top_n=False, only PRBM runs (1 result).
    With is_top_n=True, both PRBM and FEA run (2 results).
    """
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(method=EvaluatorMethod.PRBM, enabled=True, score_weight=1.0),
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                score_weight=0.0,
                validation_only=True,
                promote_top_n=2,
            ),
        ],
        parser_fallback=ParserFallback.FEA_ONLY,
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    # Non-top-N pass: only PRBM
    total_base, results_base = run_pipeline(candidate, spec, is_top_n=False)
    assert len(results_base) == 1
    assert results_base[0].method == EvaluatorMethod.PRBM

    # Top-N pass: PRBM + FEA validation
    total_top, results_top = run_pipeline(candidate, spec, is_top_n=True)
    assert len(results_top) == 2
    methods = {r.method for r in results_top}
    assert EvaluatorMethod.PRBM in methods
    assert EvaluatorMethod.FEA in methods

    # Validation-only FEA must NOT contribute to total score
    fea_result = next(r for r in results_top if r.method == EvaluatorMethod.FEA)
    assert fea_result.score_contribution == 0.0

    # Total should match the PRBM-only run (validation doesn't change total)
    assert abs(total_top - total_base) < 1e-9


def test_parser_fallback_penalty():
    """A degenerate candidate (single small hole) with parser_fallback=penalty gets a heavy negative score."""
    pipeline = PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.PRBM, enabled=True, score_weight=1.0)],
        parser_fallback=ParserFallback.PENALTY,
    )
    spec = _spec_with_pipeline(pipeline)

    # A single tiny hole in the centre of the plate: topology parser sees 1 body, 0 necks.
    # The PRBM solver will fail (no necks) → parser_fallback=penalty → degenerate result.
    degenerate_candidate = Candidate(cuts=[
        Slot(center=(40.0, 40.0), length=2.0, width=1.0, angle_deg=0.0)
    ])

    total, results = run_pipeline(degenerate_candidate, spec)

    # Either the PRBM raised (penalty path) or the solve returned inf compliance.
    # Either way, total score must be heavily negative (degenerate penalty applies).
    assert total < -50.0, f"Expected heavy negative score, got {total}"


def test_disabled_evaluator_is_skipped():
    """Disabled evaluator should not appear in results."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(method=EvaluatorMethod.FEA, enabled=False),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)
    total, results = run_pipeline(candidate, spec)
    assert results == []
    assert total == 0.0


def test_primary_bcm_pipeline_works_phase2():
    """Phase 2 #9: BCM is now a graph-level (mechanism) plane-frame solver
    in ``bcm_mechanism``, so BCM-as-primary is allowed."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.BCM,
                enabled=True,
                score_weight=1.0,
                validation_only=False,
            ),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    # Should not raise — BCM-as-primary is wired through bcm_mechanism.
    total, results = run_pipeline(candidate, spec, is_top_n=False)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.BCM


def test_bcm_validation_only_pipeline_is_allowed():
    """BCM with validation_only=True is permitted alongside an FEA primary."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                score_weight=1.0,
                validation_only=False,
            ),
            EvaluatorConfig(
                method=EvaluatorMethod.BCM,
                enabled=True,
                score_weight=0.0,
                validation_only=True,
                promote_top_n=3,
            ),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)
    # Should NOT raise — BCM is gated only when used as primary scoring.
    total, results = run_pipeline(candidate, spec, is_top_n=False)
    # Non-top-N pass: only FEA runs.
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.FEA


def test_disabled_primary_bcm_does_not_raise():
    """A disabled BCM-primary entry should not trigger the gate."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.BCM,
                enabled=False,
                score_weight=1.0,
                validation_only=False,
            ),
            EvaluatorConfig(method=EvaluatorMethod.FEA, enabled=True, score_weight=1.0),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)
    # Should not raise — disabled evaluators are not gated.
    run_pipeline(candidate, spec, is_top_n=False)


def test_prefilter_rejects_empty_candidate_without_fea():
    """An empty Candidate (no cuts → solid plate, no flexure) must be rejected
    by the pre-filter without paying FEA cost. ``prefilter_enabled`` defaults
    to False (parse_topology cost makes it a net loss on typical workloads),
    so this test opts in via an explicit pipeline config."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                score_weight=1.0,
                prefilter_enabled=True,
            ),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    empty = Candidate(cuts=[])

    should_run, reason = prefilter_candidate(empty, spec)
    assert should_run is False
    # Must be one of the deterministic rejections (no flexure mechanism, etc.).
    assert reason  # non-empty diagnostic string

    total, results = run_pipeline(empty, spec)

    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.FEA
    assert results[0].diagnostics.get("status") == "prefiltered"
    assert "prefilter_reason" in results[0].diagnostics
    assert results[0].breakdown.feasible is False
    assert results[0].breakdown.total == pytest.approx(-1e6)
    assert total == pytest.approx(-1e6)


def test_prefilter_passes_real_seed_candidate():
    """A real seeded parallel-double-blade candidate must pass the pre-filter
    and reach FEA with a finite score."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                score_weight=1.0,
                prefilter_enabled=True,
            ),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    should_run, reason = prefilter_candidate(candidate, spec)
    assert should_run is True, f"Seed should pass pre-filter, got reason: {reason}"

    total, results = run_pipeline(candidate, spec)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.FEA
    # The pre-filter ran and let it through to FEA.
    assert results[0].diagnostics.get("status") == "ok"
    assert results[0].diagnostics.get("prefilter_reason", "").startswith("PRBM")
    import math
    assert math.isfinite(total)


def test_prefilter_disabled_via_config_runs_fea_directly():
    """prefilter_enabled=False must skip the pre-filter and run FEA on
    even a clearly-degenerate candidate."""
    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.FEA,
                enabled=True,
                score_weight=1.0,
                prefilter_enabled=False,
            ),
        ]
    )
    spec = _spec_with_pipeline(pipeline)
    empty = Candidate(cuts=[])
    total, results = run_pipeline(empty, spec)
    assert len(results) == 1
    # Must NOT have been pre-filtered.
    assert results[0].diagnostics.get("status") != "prefiltered"
    assert "prefilter_reason" not in results[0].diagnostics


def test_score_weight_scales_contribution():
    """score_weight=2.0 should double the contribution vs weight=1.0."""
    spec1 = _spec_with_pipeline(
        PipelineConfig(evaluators=[EvaluatorConfig(method=EvaluatorMethod.FEA, score_weight=1.0)])
    )
    spec2 = _spec_with_pipeline(
        PipelineConfig(evaluators=[EvaluatorConfig(method=EvaluatorMethod.FEA, score_weight=2.0)])
    )
    candidate = _seed_candidate(spec1)

    total1, _ = run_pipeline(candidate, spec1)
    total2, _ = run_pipeline(candidate, spec2)

    # Both specs have same geometry, only weight differs; scores should scale linearly.
    # (Minor numerical differences can arise from gmsh, so allow small tolerance.)
    assert abs(total2 - 2.0 * total1) < 1.0


# ---------------------------------------------------------------------------
# Phase 2 #10: parser graph cache + PRBM-as-primary positive test
# ---------------------------------------------------------------------------


def test_parser_called_once_per_candidate(monkeypatch):
    """Phase 2 #10: parse_topology must be invoked at most once per candidate
    pipeline pass, regardless of how many evaluators (PRBM, BCM, FEA + prefilter)
    request a parsed graph.
    """
    from flexure_designer import topology as topology_mod
    from flexure_designer import pipeline as pipeline_mod
    from flexure_designer import bcm_mechanism as bcm_mod

    real_parse = topology_mod.parse_topology
    counter = {"n": 0}

    def counting_parse(*args, **kwargs):
        counter["n"] += 1
        return real_parse(*args, **kwargs)

    # Patch every module that imports parse_topology by name.
    monkeypatch.setattr(topology_mod, "parse_topology", counting_parse)
    monkeypatch.setattr(pipeline_mod, "parse_topology", counting_parse, raising=False)
    monkeypatch.setattr(bcm_mod, "parse_topology", counting_parse, raising=False)

    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.PRBM,
                enabled=True,
                score_weight=1.0,
                prefilter_enabled=True,
            ),
            EvaluatorConfig(method=EvaluatorMethod.FEA, enabled=True, score_weight=1.0),
            EvaluatorConfig(method=EvaluatorMethod.BCM, enabled=True, score_weight=1.0),
        ],
        parser_fallback=ParserFallback.PENALTY,
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    counter["n"] = 0  # reset after seeding (which doesn't parse, but defensive)
    total, results = run_pipeline(candidate, spec)

    assert counter["n"] == 1, (
        f"parse_topology should be called exactly once per candidate, "
        f"got {counter['n']} calls"
    )
    # Sanity: all three evaluators ran.
    assert len(results) == 3


def test_pipeline_prbm_primary_works_phase2():
    """Phase 2 #10: PRBM-as-primary scoring evaluator must run and return a
    finite total score on a real seeded candidate."""
    import math

    pipeline = PipelineConfig(
        evaluators=[
            EvaluatorConfig(
                method=EvaluatorMethod.PRBM,
                enabled=True,
                score_weight=1.0,
                validation_only=False,
            ),
        ],
        parser_fallback=ParserFallback.PENALTY,
    )
    spec = _spec_with_pipeline(pipeline)
    candidate = _seed_candidate(spec)

    total, results = run_pipeline(candidate, spec, is_top_n=False)

    assert math.isfinite(total)
    assert len(results) == 1
    assert results[0].method == EvaluatorMethod.PRBM
