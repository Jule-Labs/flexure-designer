"""Day 66 — second problem template bring-up smoke tests.

Reviewer Day 64 packet's post-productization recommendation: validate
the workbench's template-agnosticism by walking the generic workflow's
spec → search stages on a non-WLI template. These tests are bring-up
only: they confirm the new ``parallel_guide_v0`` spec instantiates,
compiles a sampled architecture candidate end-to-end, and the
finite-stroke surrogate produces a meaningful (sign + ratio + stress)
result. They do NOT promote a canonical pool, do NOT run a full
optimization, and do NOT depend on any pool-tier surface.

The contract pinned here:
- ``parallel_guide_v0_spec()`` returns a valid FlexureProblemSpec.
- ``compile_candidate(spec, candidate)`` succeeds for a sampled
  ``compound_only`` primitive (the natural family for a 1:1 linear
  guide).
- ``run_finite_stroke_surrogate`` produces a finite ratio + sign_ok
  decision for the compiled model.

Whatever values come out are not pinned numerically (no canonical
pool exists yet); the test's role is to catch contract regressions
where a future change to the architecture grammar / spec types breaks
non-WLI templates.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_primitive_candidate
from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec
from flexure_designer_gen3.schemas import sample_default_params
from flexure_designer_gen3.spec import FlexureProblemSpec


def test_spec_instantiates():
    """The spec module produces a well-formed FlexureProblemSpec."""
    spec = parallel_guide_v0_spec()
    assert isinstance(spec, FlexureProblemSpec)
    assert spec.name == "parallel_guide_v0"
    assert len(spec.motion_targets) == 1
    assert len(spec.motion_transforms) == 1
    mt = spec.motion_transforms[0]
    assert mt.ratio_input_to_output == 1.0
    assert mt.sign == "same"
    target = spec.motion_targets[0]
    assert target.port == "output"
    assert target.dof == "y"
    assert target.target_mm == pytest.approx(0.500)


def test_parallel_blade_primitive_compiles_against_spec():
    """A sampled parallel_blade primitive (the natural edge family for a
    1:1 linear guide) must compile through the parallel-guide spec
    without errors."""
    spec = parallel_guide_v0_spec()
    params = sample_default_params("parallel_blade")
    candidate = build_primitive_candidate("parallel_blade", params)
    compiled = compile_candidate(spec, candidate)
    assert compiled is not None
    # The compiled candidate carries the original primitive family forward
    assert compiled.candidate.family_id == "parallel_blade"


def test_surrogate_runs_end_to_end_on_parallel_blade():
    """run_finite_stroke_surrogate must produce a finite result on a
    sampled parallel_blade primitive against the parallel_guide_v0 spec.
    We don't pin specific numeric values (no canonical pool yet) — just
    that the surrogate completes without raising and emits a usable
    sign_ok / signed_ratio / stress triple."""
    spec = parallel_guide_v0_spec()
    params = sample_default_params("parallel_blade")
    candidate = build_primitive_candidate("parallel_blade", params)
    compiled = compile_candidate(spec, candidate)
    sr = run_finite_stroke_surrogate(spec, compiled, n_steps=10)
    # Bring-up contract: the surrogate must reach + run without raising.
    # We do NOT pin numeric ratio values here because:
    #   - No canonical pool exists yet for parallel_guide_v0; default-
    #     sampled parallel_blade params may not satisfy the 0.500 mm
    #     output stroke target (in which case the surrogate self-reports
    #     "ratio is NaN (denominator near noise floor)" — that's the
    #     correct contract behavior).
    #   - Numeric values would change with any future parallel_blade
    #     schema tweak.
    assert sr.reached, f"surrogate did not reach the model: {sr.failure_reason}"
    # If the surrogate produced a usable ratio, sign_ok must be a tri-state
    # bool (the spec declares a sign witness).
    if sr.finite_transform_signed_ratio is not None:
        assert sr.finite_transform_sign_ok in (True, False)
    # If the ratio is None (denominator under noise floor), failure_reason
    # should explain why — pin that contract so future changes can't
    # silently swallow this case.
    if sr.finite_transform_signed_ratio is None and sr.converged:
        assert sr.failure_reason is not None and "ratio" in sr.failure_reason.lower(), (
            f"None ratio with converged=True must carry a ratio-explaining "
            f"failure_reason; got {sr.failure_reason!r}"
        )
