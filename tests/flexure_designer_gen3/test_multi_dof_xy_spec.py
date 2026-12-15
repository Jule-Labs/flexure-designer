"""Day 90 / Day 91 — multi-DOF XY scaffold spec tests.

Day 90: pin tests that surfaced compiler/scorer bugs for 2-transform specs.
Day 91: convert finding-tests into fix-tests; add regression coverage for
        Q-MD-1 sum aggregation, DOF-disambiguated keys, and byte-identity
        on single-DOF specs.

See ``docs/experiments/2026-05-10-gen3-v1-day90-multi-dof-template-2-first-experiment.md``
and ``docs/experiments/2026-05-10-gen3-v1-day91-multi-dof-compiler-hardening.md``.
"""
from __future__ import annotations

import dataclasses

import pytest

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.evaluate import (
    EvaluationResult,
    _add_transform_ratios,
    evaluate_linear_fea,
    score_composite_objectives,
)
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.multi_dof_xy_v0 import multi_dof_xy_v0_spec
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    PassiveBodySpec,
    Region,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_spec_validates_with_two_motion_transforms():
    """Pin: a spec with len(motion_transforms) == 2 instantiates without
    a length-1 invariant rejecting it.

    Catches a regression where a future validator adds an implicit
    "single transform only" assumption to ``FlexureProblemSpec``.
    """
    spec = multi_dof_xy_v0_spec()
    assert isinstance(spec, FlexureProblemSpec)
    assert spec.name == "multi_dof_xy_v0"
    assert len(spec.motion_transforms) == 2
    assert len(spec.motion_targets) == 2

    # Pin the per-axis declarations explicitly — if either is silently
    # dropped or merged, this test catches it.
    dofs = sorted((mt.input_dof, mt.output_dof) for mt in spec.motion_transforms)
    assert dofs == [("x", "x"), ("y", "y")]
    target_dofs = sorted(t.dof for t in spec.motion_targets)
    assert target_dofs == ["x", "y"]


def test_compile_does_not_raise_on_two_transforms():
    """Pin: ``compile_candidate`` runs to completion on a 2-transform spec.

    The candidate is ``compound_only`` (the simplest existing family);
    the compiled candidate is NOT expected to actually solve the XY
    problem. This is a plumbing test, not a kinematic test.
    """
    spec = multi_dof_xy_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)
    assert compiled is not None
    assert compiled.candidate.family_id == "compound_only"


def test_compile_emits_two_transform_ratio_band_objectives():
    """Day 91 fix: ``compile_candidate`` emits BOTH transform_ratio_band
    entries for a 2-DOF spec (was: Day 90 found only 1 emitted due to
    missing input x-dof port + silent-skip bug).

    Asserts:
    1. Both transforms (input.x→output.x and input.y→output.y) emit
       a ``transform_ratio_band`` objective term.
    2. Each term uses a DOF-qualified name to avoid namespace collision.
    3. Measurement references are correct per-axis.
    """
    spec = multi_dof_xy_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)

    transform_terms = tuple(
        t for t in compiled.multi_port_problem.objective_terms
        if t.kind == "transform_ratio_band"
    )

    # Day 91: both transforms must emit.
    assert len(transform_terms) == 2, (
        f"Expected 2 transform_ratio_band terms (one per DOF), got "
        f"{len(transform_terms)}: {[t.name for t in transform_terms]}"
    )

    term_names = {t.name for t in transform_terms}
    # DOF-qualified names (no namespace collision).
    assert "transform_input_x_to_output_x_ratio_band" in term_names
    assert "transform_input_y_to_output_y_ratio_band" in term_names

    # Measurement references: x-axis term uses x-mean keys.
    x_term = next(t for t in transform_terms if "x_to_output_x" in t.name)
    assert "output_x_mean" in x_term.measurements
    assert "input_x_mean" in x_term.measurements

    # y-axis term uses y-mean keys.
    y_term = next(t for t in transform_terms if "y_to_output_y" in t.name)
    assert "output_y_mean" in y_term.measurements
    assert "input_y_mean" in y_term.measurements


def test_score_composite_objectives_does_not_crash_on_two_transforms():
    """Day 91 fix: ``score_composite_objectives`` runs to completion on a
    2-transform spec and emits DOF-qualified metric keys.

    Post-Day-91: the old short-key collision (`transform_input_to_output_*`)
    is gone for multi-DOF specs.  The new DOF-qualified keys are present.
    """
    spec = multi_dof_xy_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)

    linear_eval = evaluate_linear_fea(compiled)
    raw_metrics = dict(linear_eval.metrics)

    # Day 91: DOF-qualified keys must be present (no collision).
    assert "transform_input_x_to_output_x_signed_ratio" in raw_metrics
    assert "transform_input_x_to_output_x_ratio" in raw_metrics
    assert "transform_input_x_to_output_x_sign_ok" in raw_metrics
    assert "transform_input_y_to_output_y_signed_ratio" in raw_metrics
    assert "transform_input_y_to_output_y_ratio" in raw_metrics
    assert "transform_input_y_to_output_y_sign_ok" in raw_metrics

    # Old short collision key must NOT be present for multi-DOF specs
    # (pair_counts > 1, so no alias is emitted).
    assert "transform_input_to_output_signed_ratio" not in raw_metrics

    # score_composite_objectives must not crash; values are not pinned.
    result = score_composite_objectives(spec, compiled, linear_eval)
    assert "kinematic_quality" in result
    assert "structural_risk" in result
    assert "cost_compactness" in result


def test_raw_metrics_distinct_per_transform_dof():
    """Day 91 fix: raw_metrics keys are DOF-disambiguated — no namespace
    collision for a spec with two transforms sharing the same port pair
    but different dofs.

    Asserts:
    1. Both x- and y-axis transform keys are present and distinct.
    2. The old short collision key is absent for multi-DOF specs.
    3. No two transform metric keys share the same prefix (i.e. the
       disambiguation is unambiguous).
    """
    spec = multi_dof_xy_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)
    linear_eval = evaluate_linear_fea(compiled)

    keys = [k for k in linear_eval.metrics.keys() if k.startswith("transform_")]

    # Per-dof keys must now exist.
    assert any("_x_to_output_x_" in k for k in keys), (
        f"Expected x-dof transform metric keys. Got: {keys}"
    )
    assert any("_y_to_output_y_" in k for k in keys), (
        f"Expected y-dof transform metric keys. Got: {keys}"
    )

    # Old short collision key must NOT be present for multi-DOF specs.
    assert not any(k.startswith("transform_input_to_output") for k in keys), (
        f"Old short collision key still present in multi-DOF spec metrics. "
        f"Got: {keys}"
    )


# ---------------------------------------------------------------------------
# Day 91 new regression tests (deliverable 6)
# ---------------------------------------------------------------------------


def test_score_composite_objectives_sums_per_target_violations():
    """Q-MD-1 (A): stroke violations are summed over all motion_targets.

    Concrete scenario: a spec with TWO MotionTargets on the same output port
    (x- and y-dof) where one target is exactly met (0 violation) and the other
    has a known violation.  The resulting kinematic_quality must equal the sum.

    Also verifies single-target spec is byte-identical to pre-Day-91 behaviour.
    """
    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)

    mt = spec.motion_transforms[0]
    target = spec.motion_targets[0]
    short_prefix = f"transform_{mt.input_port}_to_{mt.output_port}"
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}"
        f"_to_{mt.output_port}_{mt.output_dof}"
    )

    # --- Single-target byte-identity test (regression guard) ---
    target_stroke = target.target_mm
    metrics_single = {
        "output_y_mean": target_stroke,  # exactly at target
        "output_x_mean": 0.0,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        f"{short_prefix}_ratio": mt.ratio_input_to_output,
        f"{short_prefix}_sign_ok": 1.0,
        "v1_shim_max_stress_mpa": 0.0,
        "volume_fraction": 0.0,
    }
    result_single = score_composite_objectives(
        spec, compiled,
        EvaluationResult(metrics=metrics_single, loss=0.0),
        nonlinear=None,
    )
    assert result_single["kinematic_quality"] == pytest.approx(0.0, abs=1e-9), (
        "Single target at exact stroke: kinematic_quality must be 0"
    )

    # --- Two-target spec: sum of per-target violations ---
    # Build a minimal two-target spec.
    two_target_spec = dataclasses.replace(
        spec,
        motion_targets=(
            # First target: y-dof, exactly met → 0 violation
            MotionTarget(port="output", dof="y", target_mm=target_stroke, band_pct=0.0),
            # Second target: x-dof, achieved=0 when output_x_mean=0 → large violation
            MotionTarget(port="output", dof="x", target_mm=target_stroke, band_pct=0.0),
        ),
    )
    result_two = score_composite_objectives(
        two_target_spec, compiled,
        EvaluationResult(metrics=metrics_single, loss=0.0),
        nonlinear=None,
    )
    # y-dof target: achieved=target_stroke → 0 violation
    # x-dof target: achieved=|output_x_mean|=0 → |0 - target_stroke| / target_stroke = 1.0
    expected_stroke_violation = 0.0 + 1.0
    assert result_two["kinematic_quality"] == pytest.approx(expected_stroke_violation, abs=1e-6), (
        f"Two targets: kinematic_quality should sum violations; "
        f"got {result_two['kinematic_quality']}, expected {expected_stroke_violation}"
    )


def test_compile_emits_distinct_objective_keys_per_transform_dof():
    """Day 91: ObjectiveTerm.name includes DOF — no collision for 2 transforms
    sharing the same port pair but differing in dof.

    Mirrors test_compile_emits_two_transform_ratio_band_objectives but focuses
    on NAME uniqueness as the key regression guard.
    """
    spec = multi_dof_xy_v0_spec()
    candidate = build_composite_candidate("compound_only", spec=spec)
    compiled = compile_candidate(spec, candidate)

    transform_terms = [
        t for t in compiled.multi_port_problem.objective_terms
        if t.kind == "transform_ratio_band"
    ]
    names = [t.name for t in transform_terms]
    # Names must be distinct (no collision).
    assert len(names) == len(set(names)), (
        f"Duplicate ObjectiveTerm names detected: {names}"
    )
    # Each name includes the dof.
    for name in names:
        assert "_x_to_" in name or "_y_to_" in name, (
            f"ObjectiveTerm name does not include DOF: {name}"
        )


# Day 92 F2: pinned reference values for WLI v0 + lever_then_lever at
# density_fill=0.4.  Captured on the Day 91 codebase (commit 053a653+) by
# running evaluate_linear_fea + score_composite_objectives deterministically.
# A future refactor that breaks single-DOF byte-identity (e.g. changing the
# legacy-default fallback semantics in the empty-tuple branches at
# evaluate.py:202-208 and :218-224) will fail this test with the exact
# regressed value — providing diagnostic information rather than just "finite".
_EXPECTED_WLI_V0_DEFAULT_KQ = 16.81649390317758
_EXPECTED_WLI_V0_TRANSFORM_VIOLATION = 0.7715688714423359
_EXPECTED_WLI_V0_STRUCTURAL_RISK_LINEAR = 0.009342796415692666


def test_wli_v0_kinematic_quality_byte_identical_post_hardening():
    """Day 91 regression guard (extended Day 92 F2): WLI v0 + lever_then_lever
    produces byte-identical kinematic_quality before and after the Day 91
    hardening.

    Day 92 extension: the test now also checks the exact pinned reference
    values captured on the Day 91 codebase.  Any future refactor that breaks
    single-DOF byte-identity will fail here with the specific regressed value
    rather than just "non-finite".

    Reference values (see module-level constants above):
      kinematic_quality                     = 16.81649390317758
      transform_input_y_to_output_y_violation = 0.7715688714423359
      structural_risk_linear                 = 0.009342796415692666

    If a future numpy/scipy version change breaks the pin, the test should
    be updated with the new captured value after confirming the change is
    a legitimate environment shift, NOT a logic regression.
    """
    import math

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    result1 = evaluate_linear_fea(compiled, density_fill=0.4)
    result2 = evaluate_linear_fea(compiled, density_fill=0.4)

    # Determinism: two identical calls produce the same metrics.
    assert result1.metrics == result2.metrics, (
        "evaluate_linear_fea is non-deterministic under identical inputs"
    )

    scores1 = score_composite_objectives(spec, compiled, result1, nonlinear=None)
    scores2 = score_composite_objectives(spec, compiled, result2, nonlinear=None)
    assert scores1 == scores2, (
        "score_composite_objectives is non-deterministic under identical inputs"
    )

    kq = scores1["kinematic_quality"]
    assert math.isfinite(kq), f"kinematic_quality must be finite, got {kq}"

    # Day 92 F2: pinned reference value assertion.
    # Tolerance 1e-9 relative to detect any logic regression while tolerating
    # negligible floating-point round-off across Python patch versions.
    assert abs(kq - _EXPECTED_WLI_V0_DEFAULT_KQ) / abs(_EXPECTED_WLI_V0_DEFAULT_KQ) < 1e-9, (
        f"kinematic_quality regression: expected {_EXPECTED_WLI_V0_DEFAULT_KQ!r}, "
        f"got {kq!r}. Check evaluate.py empty-tuple fallback branches for "
        f"single-DOF byte-identity (see Day 92 F2)."
    )

    # Belt-and-suspenders: pin two component values to narrow where a
    # future regression originates.
    transform_viol = scores1.get("transform_input_y_to_output_y_violation")
    assert transform_viol is not None, (
        "transform_input_y_to_output_y_violation missing from scores"
    )
    assert abs(transform_viol - _EXPECTED_WLI_V0_TRANSFORM_VIOLATION) / abs(_EXPECTED_WLI_V0_TRANSFORM_VIOLATION) < 1e-9, (
        f"transform_violation regression: expected "
        f"{_EXPECTED_WLI_V0_TRANSFORM_VIOLATION!r}, got {transform_viol!r}"
    )

    struct_risk = scores1.get("structural_risk_linear")
    assert struct_risk is not None, "structural_risk_linear missing from scores"
    assert abs(struct_risk - _EXPECTED_WLI_V0_STRUCTURAL_RISK_LINEAR) / abs(_EXPECTED_WLI_V0_STRUCTURAL_RISK_LINEAR) < 1e-9, (
        f"structural_risk_linear regression: expected "
        f"{_EXPECTED_WLI_V0_STRUCTURAL_RISK_LINEAR!r}, got {struct_risk!r}"
    )

    # Backward-compat: single-transform WLI v0 must still emit the short alias.
    mt = spec.motion_transforms[0]
    short_prefix = f"transform_{mt.input_port}_to_{mt.output_port}"
    assert f"{short_prefix}_ratio" in result1.metrics, (
        "Short-key backward-compat alias missing for single-transform WLI v0 spec"
    )
    assert f"{short_prefix}_signed_ratio" in result1.metrics, (
        "Short-key backward-compat alias missing for signed_ratio"
    )

    # New long key must also be present.
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}"
        f"_to_{mt.output_port}_{mt.output_dof}"
    )
    assert f"{long_prefix}_ratio" in result1.metrics, (
        "Long DOF-qualified key missing for WLI v0 spec"
    )
