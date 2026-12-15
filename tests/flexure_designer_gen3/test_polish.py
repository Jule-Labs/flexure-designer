"""Smoke test for bounded SIMP polish wrapper."""
from __future__ import annotations

import numpy as np

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.polish import polish_candidate
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_polish_returns_density_and_metrics():
    """Basic smoke test: polish runs and returns expected keys.

    Uses lever_then_compound (has intermediate body, exercises OC loop fully)
    rather than compound_only (single flexure, no input port).
    """
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    result = polish_candidate(compiled, n_iters_per_stage=3, max_stage=2, seed=42)

    assert "rho" in result
    assert isinstance(result["rho"], np.ndarray)
    assert "metrics" in result
    assert "output_y_mean" in result["metrics"]
    assert "stage_history" in result
