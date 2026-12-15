"""End-to-end GA quality tests.

These run a *tiny* GA with the lexicographic feasibility-then-score ranking
introduced alongside the oracle, and assert that the winner is at least
**physically feasible** — not a degenerate rigid block that gamed the smooth
fitness score.

Marked ``slow`` because the toy GA takes ~30-90 s. Run with:

    uv run pytest tests/test_ga_quality.py -m slow
"""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.analysis import evaluate_candidate
from flexure_designer.oracle import is_good_flexure
from flexure_designer.optimizer import run_ga
from flexure_designer.spec import SeederConfig, SeederTemplate, load_spec

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.mark.slow
def test_toy_ga_winner_is_feasible():
    """A short GA on the toy spec must produce a *physically feasible* winner.

    Before lexicographic ranking the GA produced rigid-block designs ("square
    with circles cut out") that scored well on the smooth fitness function but
    failed every physical sanity check. With the oracle's feasibility flag
    feeding into the GA's selection key, the winner must satisfy:
    moves under rated force, doesn't exceed yield, parasitic_ratio meets the
    spec floor, kinematic graph has a ground→output path.
    """
    spec = load_spec(EXAMPLES / "toy-z-flexure.yaml")
    # Tiny but representative: enough generations for the lex gate to push
    # everything to the feasible side.
    spec.optimizer.population = 24
    spec.optimizer.generations = 6
    spec.optimizer.seeding = [
        SeederConfig(template=SeederTemplate.PARALLEL_DOUBLE_BLADE, count=16),
        SeederConfig(template=SeederTemplate.RANDOM, count=8),
    ]

    result = run_ga(spec, target_mesh_size=2.0, workers=1)

    assert result["best_feasible"] is True, (
        f"GA winner is infeasible despite lex ranking. score={result['best_score']:.3f}"
    )

    # Verdict carries detailed reasons even if some 'is_good' checks fail
    cand = result["best_candidate"]
    ar = evaluate_candidate(cand, spec, is_top_n=True)
    verdict = is_good_flexure(cand, spec, ar=ar)
    physics_failures = [
        c for c in verdict.failures()
        if c.name in {
            "compliance_finite", "not_rigid_block", "not_overcompliant",
            "stress_within_yield", "parasitic_ratio_min",
        }
    ]
    assert not physics_failures, (
        f"GA winner failed physics oracle checks: "
        f"{[(c.name, c.message) for c in physics_failures]}"
    )


@pytest.mark.slow
def test_lex_ranking_prefers_feasible_over_higher_score():
    """Hand-craft two candidates with known feasibility/score and verify the
    GA's lex key ordering picks the feasible one even if the infeasible one
    has a higher smooth score.

    This is a direct unit test of the comparator without running the full GA.
    """
    from flexure_designer.optimizer import _feasibility_from_results
    from flexure_designer.pipeline import EvaluatorResult
    from flexure_designer.fitness import ScoreBreakdown
    from flexure_designer.analysis import AnalysisResult
    from flexure_designer.spec import EvaluatorMethod

    def _result(feasible: bool, score: float) -> list[EvaluatorResult]:
        bd = ScoreBreakdown(
            parasitic_ratio_term=0, stroke_term=0, stress_margin_term=0,
            amplification_term=0, rotational_term=0, off_axis_term=0,
            over_travel_term=0, penalty=0, total=score, feasible=feasible,
        )
        ar = AnalysisResult(
            intended_compliance=0.2, parasitic_compliance=0.001,
            parasitic_compliance_theta=0, peak_stress_mpa=0,
            parasitic_ratio=200, n_dofs=10,
        )
        return [EvaluatorResult(
            method=EvaluatorMethod.FEA, score_contribution=score,
            analysis_result=ar, breakdown=bd, diagnostics={}, elapsed_ms=0,
        )]

    feasible_low = (_feasibility_from_results(_result(True, 1.0)), 1.0)
    infeasible_high = (_feasibility_from_results(_result(False, 100.0)), 100.0)

    assert feasible_low > infeasible_high, (
        f"lex ordering broken: feasible {feasible_low} should outrank infeasible {infeasible_high}"
    )
