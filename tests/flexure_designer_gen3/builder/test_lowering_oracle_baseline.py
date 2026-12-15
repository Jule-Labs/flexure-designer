"""Oracle baseline for the lowering adapter cross-check.

The gen3 compound_parallelogram v0 STAGE is the known-convergent reference
(ratio 0.999939). Tier-2 (Task 6) asserts the builder-composed compound
parallelogram lands in the same kinematic ballpark. This test pins the
oracle so a future gen3 change that breaks it is caught here, not silently
in Task 6. It also serves as the verify-API-then-code gate: if the imports
or the convergence drift, the whole lowering plan rests on a wrong target.
"""
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.compound_parallelogram_v0 import compound_parallelogram_v0_spec
from flexure_designer_gen3.families import _single_stage
from flexure_designer_gen3.nonlinear_compiler import CompileMode, compile_nonlinear_model
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.track_b_stress_diagnostic import (
    _resolve_input_output_dofs,
    _resolve_loads_and_fixed,
)


def test_compound_parallelogram_v0_stage_oracle_converges():
    spec = compound_parallelogram_v0_spec()
    stage = _single_stage("compound_parallelogram", "compound_parallelogram")
    compiled = compile_candidate(spec, stage)
    base = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    refined = refine_nonlinear_model(base, 16)
    in_dof, out_dof = _resolve_input_output_dofs(refined, spec)
    loads, fixed = _resolve_loads_and_fixed(refined, spec, in_dof)

    fs = verify_finite_stroke(
        refined,
        input_dof=in_dof,
        output_dof=out_dof,
        target_output_stroke_mm=0.5,
        base_loads=loads,
        fixed_dofs=fixed,
        n_steps=20,
    )
    assert fs.converged, fs.failure_reason
    assert abs(fs.finite_transform_signed_ratio - 1.0) < 0.05, fs.finite_transform_signed_ratio
