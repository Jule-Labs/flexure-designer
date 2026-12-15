"""Tests for NSGA-II multi-objective optimisation."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from flexure_designer.analysis import AnalysisResult
from flexure_designer.encoding import Candidate
from flexure_designer.optimizer import run_ga
from flexure_designer.optimizer_nsga import (
    _OBJECTIVES,
    extract_objectives,
    run_nsga,
)
from flexure_designer.spec import load_spec


FIXTURE_SPEC = Path(__file__).resolve().parent / "fixtures" / "toy-flexure.yaml"


def _reasonable_ar() -> AnalysisResult:
    """A plausible AnalysisResult with all fields finite and positive."""
    return AnalysisResult(
        intended_compliance=0.05,            # mm/N
        parasitic_compliance=1e-4,           # mm/N
        parasitic_compliance_theta=1e-6,     # rad/(N·mm)
        peak_stress_mpa=10.0,
        parasitic_ratio=500.0,
        n_dofs=12,
        achieved_amplification=1.0,
        actuator_compliance=0.05,
        off_axis_coupling=0.005,
    )


# ---------------------------------------------------------------------------
# extract_objectives
# ---------------------------------------------------------------------------


def test_extract_objectives_handles_all_names():
    """Every objective name should produce a finite float for a sane AR."""
    spec = load_spec(FIXTURE_SPEC)
    ar = _reasonable_ar()
    for name in _OBJECTIVES:
        out = extract_objectives(ar, spec, [name])
        assert len(out) == 1, name
        assert math.isfinite(out[0]), f"{name} produced non-finite value: {out[0]!r}"


def test_extract_objectives_unknown_name_raises():
    spec = load_spec(FIXTURE_SPEC)
    ar = _reasonable_ar()
    with pytest.raises(ValueError, match="Unknown objective"):
        extract_objectives(ar, spec, ["definitely_not_a_real_objective"])


def test_extract_objectives_handles_nan_and_inf():
    """NaN/inf inputs in the AnalysisResult should not crash and should be sentinel-mapped."""
    spec = load_spec(FIXTURE_SPEC)
    ar = AnalysisResult(
        intended_compliance=float("nan"),
        parasitic_compliance=float("nan"),
        parasitic_compliance_theta=float("nan"),
        peak_stress_mpa=float("inf"),
        parasitic_ratio=0.0,
        n_dofs=0,
        achieved_amplification=float("nan"),
        actuator_compliance=0.0,
        off_axis_coupling=float("nan"),
    )
    out = extract_objectives(ar, spec, list(_OBJECTIVES.keys()))
    assert len(out) == len(_OBJECTIVES)
    for v in out:
        assert math.isfinite(v), f"got non-finite sentinel: {v!r}"


# ---------------------------------------------------------------------------
# run_nsga end-to-end smoke
# ---------------------------------------------------------------------------


def test_run_nsga_returns_pareto_frontier():
    """Tiny smoke test on the toy spec: pop=4, gens=1."""
    spec = load_spec(FIXTURE_SPEC)
    spec.optimizer.population = 4
    spec.optimizer.generations = 1
    spec.optimizer.multi_objective = True

    log = run_nsga(spec, target_mesh_size=5.0, workers=1)

    assert "pareto_frontier" in log
    assert "objective_names" in log
    assert log["multi_objective"] is True
    assert isinstance(log["pareto_frontier"], list)
    assert len(log["pareto_frontier"]) >= 1, "Pareto frontier should be non-empty"

    for entry in log["pareto_frontier"]:
        assert isinstance(entry, tuple) and len(entry) == 2
        cand, obj_tuple = entry
        assert isinstance(cand, Candidate)
        assert isinstance(obj_tuple, tuple)
        assert len(obj_tuple) == len(log["objective_names"])
        for v in obj_tuple:
            assert isinstance(v, float)

    # best_candidate is a representative drawn from front 0
    assert isinstance(log["best_candidate"], Candidate)
    assert "n_evaluations" in log and log["n_evaluations"] > 0


def test_run_nsga_via_run_ga_dispatch():
    """Setting multi_objective on the spec should make run_ga dispatch to NSGA-II."""
    spec = load_spec(FIXTURE_SPEC)
    spec.optimizer.population = 3
    spec.optimizer.generations = 1
    spec.optimizer.multi_objective = True

    log = run_ga(spec, target_mesh_size=5.0, workers=1)
    assert log.get("multi_objective") is True
    assert "pareto_frontier" in log


def test_run_nsga_does_not_crash_when_objective_evaluation_returns_inf(monkeypatch):
    """If every pipeline call returns degenerate, we should still finish with a (sentinel) frontier."""
    spec = load_spec(FIXTURE_SPEC)
    spec.optimizer.population = 3
    spec.optimizer.generations = 1
    spec.optimizer.multi_objective = True

    # Force every pipeline run to raise → _evaluate_one_mo returns sentinel tuple.
    import flexure_designer.optimizer_nsga as nsga_mod

    def _always_fail(candidate, spec, is_top_n=False):
        raise RuntimeError("forced failure")

    monkeypatch.setattr("flexure_designer.pipeline.run_pipeline", _always_fail)

    log = nsga_mod.run_nsga(spec, target_mesh_size=5.0, workers=1)
    # Even with all-sentinel objectives, NSGA-II must still return a frontier.
    assert "pareto_frontier" in log
    assert len(log["pareto_frontier"]) >= 1


# ---------------------------------------------------------------------------
# Regression: scalar GA path unchanged when flag is off
# ---------------------------------------------------------------------------


def test_scalar_run_ga_unchanged_when_multi_objective_false():
    """When multi_objective=False (default), run_ga returns the legacy scalar shape."""
    spec = load_spec(FIXTURE_SPEC)
    spec.optimizer.population = 3
    spec.optimizer.generations = 1
    # Default; explicit for clarity:
    spec.optimizer.multi_objective = False

    log = run_ga(spec, target_mesh_size=5.0, workers=1)
    # Legacy keys present:
    assert "best_score" in log
    assert "best_score_per_gen" in log
    assert "mean_score_per_gen" in log
    assert "best_candidate" in log
    # NSGA-specific keys should NOT be set (or at least not flagged).
    assert log.get("multi_objective") is not True
