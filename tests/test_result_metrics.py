"""Tests for the engineering-metrics computation used by the result UI."""

from __future__ import annotations

from pathlib import Path

import pytest

from flexure_designer.analysis import AnalysisResult
from flexure_designer.encoding import Candidate
from flexure_designer.result_metrics import compute_engineering_metrics
from flexure_designer.spec import load_spec

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture
def toy_spec():
    return load_spec(EXAMPLES / "toy-z-flexure.yaml")


def _ar(
    *,
    intended_compliance: float = 0.2,
    parasitic_ratio: float = 60.0,
    peak_stress_mpa: float = 8.0,
) -> AnalysisResult:
    return AnalysisResult(
        intended_compliance=intended_compliance,
        parasitic_compliance=intended_compliance / parasitic_ratio,
        parasitic_compliance_theta=1e-4,
        peak_stress_mpa=peak_stress_mpa,
        parasitic_ratio=parasitic_ratio,
        n_dofs=100,
    )


def test_metrics_have_expected_keys(toy_spec):
    """Every well-formed result has at least the five core metrics."""
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(), toy_spec)
    for k in ("stroke", "stiffness_ratio", "stress_safety", "topology_family", "mass"):
        assert k in metrics, f"missing {k}"
        assert "label" in metrics[k]
        assert "status" in metrics[k]


def test_stroke_status_passes_when_within_tolerance(toy_spec):
    """Stroke target=1mm at 5N → C=0.2 hits exactly. Status should be pass."""
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(intended_compliance=0.2), toy_spec)
    assert metrics["stroke"]["status"] == "pass"
    assert abs(metrics["stroke"]["error_pct"]) < 1.0


def test_stroke_status_fails_for_rigid_design(toy_spec):
    """C=1e-4 → realised stroke 0.05% of target → fail."""
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(intended_compliance=1e-4), toy_spec)
    assert metrics["stroke"]["status"] == "fail"


def test_stiffness_ratio_floor(toy_spec):
    """Below the spec'd floor → fail; above → pass."""
    cand = Candidate(cuts=[])
    floor = toy_spec.fitness.parasitic_ratio_min

    low = compute_engineering_metrics(cand, _ar(parasitic_ratio=floor / 2), toy_spec)
    assert low["stiffness_ratio"]["status"] == "fail"

    high = compute_engineering_metrics(cand, _ar(parasitic_ratio=floor * 2), toy_spec)
    assert high["stiffness_ratio"]["status"] == "pass"


def test_stress_safety_pass_and_fail(toy_spec):
    """allowable = 50 / 2 = 25 MPa for the toy; 10 passes, 40 fails."""
    cand = Candidate(cuts=[])

    ok = compute_engineering_metrics(cand, _ar(peak_stress_mpa=10.0), toy_spec)
    assert ok["stress_safety"]["status"] == "pass"
    assert ok["stress_safety"]["value"] >= 1.0  # safety margin >= 1×

    bad = compute_engineering_metrics(cand, _ar(peak_stress_mpa=40.0), toy_spec)
    assert bad["stress_safety"]["status"] == "fail"


def test_topology_family_label_for_parallel_blade(toy_spec):
    from flexure_designer.optimizer import seed_parallel_double_blade
    cand = seed_parallel_double_blade(toy_spec)
    metrics = compute_engineering_metrics(cand, _ar(), toy_spec)
    assert "Parallel" in metrics["topology_family"]["value"]
    assert metrics["topology_family"]["raw_class"] == "ParallelBladeParams"


def test_topology_family_untagged(toy_spec):
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(), toy_spec)
    assert metrics["topology_family"]["value"] == "untagged"


def test_analytical_check_present_for_parallel_blade(toy_spec):
    """Parallel-blade has a closed-form formula → analytical_check populated."""
    from flexure_designer.optimizer import seed_parallel_double_blade
    cand = seed_parallel_double_blade(toy_spec)
    metrics = compute_engineering_metrics(cand, _ar(intended_compliance=0.4), toy_spec)
    assert "analytical_check" in metrics
    assert "analytical_mm_per_n" in metrics["analytical_check"]
    assert "fea_mm_per_n" in metrics["analytical_check"]
    assert "error_pct" in metrics["analytical_check"]


def test_analytical_check_omitted_for_untagged(toy_spec):
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(), toy_spec)
    assert "analytical_check" not in metrics


def test_handles_degenerate_analysis_result(toy_spec):
    """A degenerate AR (inf compliance, inf stress) must not crash; should
    surface clear failures."""
    from flexure_designer.analysis import _degenerate_result
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _degenerate_result(), toy_spec)
    assert metrics["stroke"]["status"] == "fail"


def test_mass_is_positive_for_non_empty_candidate(toy_spec):
    cand = Candidate(cuts=[])
    metrics = compute_engineering_metrics(cand, _ar(), toy_spec)
    assert metrics["mass"]["value"] is not None
    assert metrics["mass"]["value"] > 0
