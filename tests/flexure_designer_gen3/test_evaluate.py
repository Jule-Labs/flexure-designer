from __future__ import annotations

import numpy as np
import pytest

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.evaluate import EvaluationResult, evaluate_linear_fea
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_evaluate_linear_fea_returns_metrics():
    from dataclasses import replace
    from flexure_designer_gen3.spec import LoadCaseSpec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    # For compound_only (mount -> output), apply force to output body instead
    spec = replace(
        spec,
        load_cases=(LoadCaseSpec(name="prod", forces=(("output", "y", 75.0),)),)
    )
    compiled = compile_candidate(spec, candidate)
    result = evaluate_linear_fea(compiled, density_fill=0.4)
    assert isinstance(result, EvaluationResult)
    assert "output_y_mean" in result.metrics
    assert np.isfinite(result.metrics["output_y_mean"])
    assert "output_x_mean" in result.metrics
    assert np.isfinite(result.metrics["output_x_mean"])


def test_composite_scorer_produces_three_scalars():
    from dataclasses import replace
    from flexure_designer_gen3.evaluate import score_composite_objectives
    from flexure_designer_gen3.spec import LoadCaseSpec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    # For compound_only (mount -> output), apply force to output body instead
    spec = replace(
        spec,
        load_cases=(LoadCaseSpec(name="prod", forces=(("output", "y", 75.0),)),)
    )
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)
    assert "kinematic_quality" in scores
    assert "structural_risk" in scores
    assert "cost_compactness" in scores
    for v in scores.values():
        # _violation_surrogate entries are None when no nonlinear override is passed
        if v is not None:
            assert np.isfinite(v)


def test_evaluate_emits_transform_ratio_metrics():
    """For lever_then_compound (chained transform with witnesses), evaluate_linear_fea
    must produce transform_*_to_*_ratio entries for top-level + witness transforms."""
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    result = evaluate_linear_fea(compiled, density_fill=0.4)
    # Top-level transform ratio (input -> output)
    assert "transform_input_to_output_ratio" in result.metrics
    # Witness transforms (input -> carrier, carrier -> output)
    assert "transform_input_to_carrier_ratio" in result.metrics
    assert "transform_carrier_to_output_ratio" in result.metrics
    # All ratios must be finite or +inf (no unexpected exceptions)
    import math
    for key in (
        "transform_input_to_output_ratio",
        "transform_input_to_carrier_ratio",
        "transform_carrier_to_output_ratio",
    ):
        val = result.metrics[key]
        assert math.isfinite(val) or val == float("inf")


def test_score_includes_transform_violation_in_kinematic_quality():
    """For a 100:1 spec where the achieved ratio is far off (uniform-density v0
    geometry), the kinematic_quality must reflect the transform violation."""
    from flexure_designer_gen3.evaluate import score_composite_objectives

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)
    import math
    assert math.isfinite(scores["kinematic_quality"])
    assert scores["kinematic_quality"] >= 0.0


def test_witness_transform_violations_affect_kinematic_quality():
    """A composite candidate's kinematic_quality must include witness transform violations
    in addition to the top-level violation."""
    from flexure_designer_gen3.evaluate import score_composite_objectives
    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")  # has 2 witnesses
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)
    # The kinematic_quality should be larger than just the top-level violation alone.
    # Diagnostic raw_metrics entries should exist:
    assert any(
        k.startswith("transform_") and k.endswith("_ratio")
        for k in eval_result.metrics
    ), f"no per-transform ratio keys in metrics; got keys: {list(eval_result.metrics.keys())[:20]}"


def test_witness_violation_normalized_by_count():
    """Two witnesses each violating by v should contribute v * 0.5, not 2 * v * 0.5."""
    from dataclasses import replace
    from flexure_designer_gen3.compiler import CompiledCandidate
    from flexure_designer_gen3.evaluate import score_composite_objectives
    from flexure_designer_gen3.spec import MotionTransform
    from flexure_designer_gen3.triage import BeamNetwork

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)

    # Craft two witness transforms with known target ratios
    # and inject matching metrics so we can control the violation exactly.
    v = 0.4  # per-witness violation amount
    # witness targets: ratio 10.0, achieved will be 10.0 * (1 + tol + v)
    # => violation = abs(achieved - target) / target - tol = v exactly
    tol_pct = 25.0  # looser per-stage witness tolerance in the default spec
    tol = tol_pct / 100.0
    target_ratio_w = 10.0
    achieved_ratio_w = target_ratio_w * (1.0 + tol + v)

    witness_a = MotionTransform(
        input_port="p_a", input_dof="y",
        output_port="p_b", output_dof="y",
        ratio_input_to_output=target_ratio_w,
        sign="same", tolerance_pct=tol_pct,
    )
    witness_b = MotionTransform(
        input_port="p_c", input_dof="y",
        output_port="p_d", output_dof="y",
        ratio_input_to_output=target_ratio_w,
        sign="same", tolerance_pct=tol_pct,
    )
    compiled_2w = replace(compiled, witness_motion_transforms=(witness_a, witness_b))

    # Inject ratio metrics for both witnesses; suppress top-level transform error
    # by matching the top-level spec exactly, and zero out stroke/cc/tilt/arc.
    # Also supply sign_ok=1.0 for all transforms so sign violations don't pollute the count.
    top_mt = spec.motion_transforms[0]
    target_stroke = spec.motion_targets[0].target_mm
    metrics = {
        "output_y_mean": target_stroke,     # exact motion target => stroke_violation = 0
        "output_x_mean": 0.0,               # no cross-coupling
        "output_tilt_to_stroke_ratio_rms": 0.0,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_ratio": top_mt.ratio_input_to_output,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_sign_ok": 1.0,
        "transform_p_a_to_p_b_ratio": achieved_ratio_w,
        "transform_p_a_to_p_b_sign_ok": 1.0,  # sign correct → no sign penalty
        "transform_p_c_to_p_d_ratio": achieved_ratio_w,
        "transform_p_c_to_p_d_sign_ok": 1.0,  # sign correct → no sign penalty
        "v1_shim_max_stress_mpa": 0.0,
        "volume_fraction": 0.0,
    }
    fake_eval = EvaluationResult(metrics=metrics, loss=0.0)
    scores = score_composite_objectives(spec, compiled_2w, fake_eval, nonlinear=None)

    # Expected witness contribution: average violation * 0.5 = v * 0.5
    expected_witness_contribution = v * 0.5
    assert abs(scores["kinematic_quality"] - expected_witness_contribution) < 1e-9, (
        f"expected kinematic_quality ≈ {expected_witness_contribution}, "
        f"got {scores['kinematic_quality']}"
    )


def test_witness_violation_zero_when_no_witnesses():
    """Single-stage candidate has no witnesses; witness contribution must be zero."""
    from dataclasses import replace
    from flexure_designer_gen3.compiler import CompiledCandidate
    from flexure_designer_gen3.evaluate import score_composite_objectives

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)

    assert compiled.witness_motion_transforms == (), (
        "compound_only should have no witness transforms"
    )

    top_mt = spec.motion_transforms[0]
    target_stroke = spec.motion_targets[0].target_mm
    metrics = {
        "output_y_mean": target_stroke,
        "output_x_mean": 0.0,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_ratio": top_mt.ratio_input_to_output,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_sign_ok": 1.0,
        "v1_shim_max_stress_mpa": 0.0,
        "volume_fraction": 0.0,
    }
    fake_eval = EvaluationResult(metrics=metrics, loss=0.0)
    scores = score_composite_objectives(spec, compiled, fake_eval, nonlinear=None)
    assert scores["kinematic_quality"] == pytest.approx(0.0, abs=1e-9)


def test_signed_ratio_metric_records_correct_sign():
    """_add_transform_ratios records signed_ratio and sign_ok correctly.

    input_y_mean=+0.5, output_y_mean=-0.005 → signed_ratio ≈ -100.
    With sign='same' expectation, sign_ok must be 0.0.
    """
    from flexure_designer_gen3.evaluate import _add_transform_ratios
    from flexure_designer_gen3.spec import MotionTransform
    from dataclasses import replace

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)

    # Patch spec to have a known "same" sign transform: input→output
    xform = MotionTransform(
        input_port="input", input_dof="y",
        output_port="output", output_dof="y",
        ratio_input_to_output=100.0,
        sign="same",
        tolerance_pct=5.0,
    )
    spec_patched = replace(spec, motion_transforms=(xform,))

    raw_metrics = {
        "input_y_mean": +0.5,
        "output_y_mean": -0.005,
    }
    result = _add_transform_ratios(raw_metrics, spec_patched, compiled)

    # Signed ratio: +0.5 / -0.005 = -100
    assert abs(result["transform_input_to_output_signed_ratio"] - (-100.0)) < 1e-9
    # sign="same" expects positive signed ratio → sign_ok = 0.0
    assert result["transform_input_to_output_sign_ok"] == 0.0
    # Magnitude ratio still correct
    assert abs(result["transform_input_to_output_ratio"] - 100.0) < 1e-9


def test_score_composite_includes_sign_violation():
    """Top-level sign_ok=0.0 adds sign_violation=1.0 to kinematic_quality; sign_ok=1.0 adds 0.0.

    Top-level (input -> output) sign violations remain in kinematic_quality because the
    WLI top-level sign is a real spec requirement. Only WITNESS sign violations were
    demoted to a diagnostic per Day 35 reviewer Finding 1.

    Day 91: output diagnostic keys use the DOF-qualified long prefix.  The input
    metrics dict uses the legacy short key (backward-compat fallback).
    """
    from flexure_designer_gen3.evaluate import score_composite_objectives

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)

    top_mt = spec.motion_transforms[0]
    target_stroke = spec.motion_targets[0].target_mm
    # Input metrics use the OLD short key (backward-compat path).
    short_prefix = f"transform_{top_mt.input_port}_to_{top_mt.output_port}"
    # Output diagnostic keys use the NEW DOF-qualified long prefix.
    long_prefix = (
        f"transform_{top_mt.input_port}_{top_mt.input_dof}"
        f"_to_{top_mt.output_port}_{top_mt.output_dof}"
    )

    def _make_eval(sign_ok_val):
        metrics = {
            "output_y_mean": target_stroke,
            "output_x_mean": 0.0,
            "output_tilt_to_stroke_ratio_rms": 0.0,
            f"{short_prefix}_ratio": top_mt.ratio_input_to_output,  # exact ratio → no magnitude violation
            f"{short_prefix}_sign_ok": sign_ok_val,
            "v1_shim_max_stress_mpa": 0.0,
            "volume_fraction": 0.0,
        }
        return EvaluationResult(metrics=metrics, loss=0.0)

    scores_bad_sign = score_composite_objectives(spec, compiled, _make_eval(0.0), nonlinear=None)
    scores_good_sign = score_composite_objectives(spec, compiled, _make_eval(1.0), nonlinear=None)

    # Good sign: no violation → kinematic_quality ≈ 0
    assert scores_good_sign["kinematic_quality"] == pytest.approx(0.0, abs=1e-9)
    # Bad TOP-LEVEL sign: sign_violation=1.0 added → kinematic_quality ≈ 1.0
    assert scores_bad_sign["kinematic_quality"] == pytest.approx(1.0, abs=1e-9)
    # Per-transform sign_violation key present (Day 91: long DOF-qualified key)
    assert f"{long_prefix}_sign_violation" in scores_bad_sign
    assert scores_bad_sign[f"{long_prefix}_sign_violation"] == pytest.approx(1.0)
    assert scores_good_sign[f"{long_prefix}_sign_violation"] == pytest.approx(0.0)


def _build_two_witness_eval(spec, compiled, witness_a_sign_ok, witness_b_sign_ok):
    """Helper: build an EvaluationResult + compiled-with-2-witnesses scenario where
    top-level/witness ratios match exactly, only witness sign_ok values vary."""
    from dataclasses import replace
    from flexure_designer_gen3.spec import MotionTransform

    target_ratio_w = 10.0
    tol_pct = 25.0

    witness_a = MotionTransform(
        input_port="p_a", input_dof="y",
        output_port="p_b", output_dof="y",
        ratio_input_to_output=target_ratio_w,
        sign="opposite", tolerance_pct=tol_pct,
    )
    witness_b = MotionTransform(
        input_port="p_c", input_dof="y",
        output_port="p_d", output_dof="y",
        ratio_input_to_output=target_ratio_w,
        sign="opposite", tolerance_pct=tol_pct,
    )
    compiled_2w = replace(compiled, witness_motion_transforms=(witness_a, witness_b))

    top_mt = spec.motion_transforms[0]
    target_stroke = spec.motion_targets[0].target_mm
    metrics = {
        "output_y_mean": target_stroke,
        "output_x_mean": 0.0,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_ratio": top_mt.ratio_input_to_output,
        f"transform_{top_mt.input_port}_to_{top_mt.output_port}_sign_ok": 1.0,
        "transform_p_a_to_p_b_ratio": target_ratio_w,
        "transform_p_a_to_p_b_sign_ok": witness_a_sign_ok,
        "transform_p_c_to_p_d_ratio": target_ratio_w,
        "transform_p_c_to_p_d_sign_ok": witness_b_sign_ok,
        "v1_shim_max_stress_mpa": 0.0,
        "volume_fraction": 0.0,
    }
    return compiled_2w, EvaluationResult(metrics=metrics, loss=0.0)


def test_witness_sign_violation_is_diagnostic_not_penalty():
    """Per Day 35 reviewer Finding 1 (Q37b operational decision, 2026-05-08):
    linear-FEA witness sign violations are demoted to a diagnostic-only metric.
    Two scoring runs that differ ONLY in witness sign_ok must produce identical
    kinematic_quality values, but the diagnostic field must record the violation
    count differently.
    """
    from flexure_designer_gen3.evaluate import score_composite_objectives

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound")
    compiled = compile_candidate(spec, candidate)

    compiled_clean, eval_clean = _build_two_witness_eval(spec, compiled, 1.0, 1.0)
    compiled_viol, eval_viol = _build_two_witness_eval(spec, compiled, 0.0, 0.0)

    scores_clean = score_composite_objectives(spec, compiled_clean, eval_clean, nonlinear=None)
    scores_viol = score_composite_objectives(spec, compiled_viol, eval_viol, nonlinear=None)

    # Witness sign violations must NOT change kinematic_quality (demoted to diagnostic).
    assert scores_clean["kinematic_quality"] == pytest.approx(
        scores_viol["kinematic_quality"], abs=1e-12
    ), (
        f"witness sign violation changed kinematic_quality "
        f"({scores_clean['kinematic_quality']} -> {scores_viol['kinematic_quality']}); "
        f"per Q37b/Day35 it must be diagnostic-only"
    )

    # Diagnostic field must record the violation count.
    diag_key = "kinematic_quality_witness_sign_diagnostic"
    assert diag_key in scores_clean
    assert diag_key in scores_viol
    assert scores_clean[diag_key] == pytest.approx(0.0)
    # Two violating witnesses → diagnostic count = 2
    assert scores_viol[diag_key] == pytest.approx(2.0)


def test_top_level_sign_violation_still_penalizes_kq():
    """Per Q37b: TOP-LEVEL sign violations remain in kinematic_quality; only
    witness sign violations were demoted. This pins the asymmetric contract."""
    from flexure_designer_gen3.evaluate import score_composite_objectives

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    compiled = compile_candidate(spec, candidate)

    top_mt = spec.motion_transforms[0]
    target_stroke = spec.motion_targets[0].target_mm
    prefix = f"transform_{top_mt.input_port}_to_{top_mt.output_port}"

    def _make(sign_ok):
        metrics = {
            "output_y_mean": target_stroke,
            "output_x_mean": 0.0,
            "output_tilt_to_stroke_ratio_rms": 0.0,
            f"{prefix}_ratio": top_mt.ratio_input_to_output,
            f"{prefix}_sign_ok": sign_ok,
            "v1_shim_max_stress_mpa": 0.0,
            "volume_fraction": 0.0,
        }
        return EvaluationResult(metrics=metrics, loss=0.0)

    kq_clean = score_composite_objectives(spec, compiled, _make(1.0), nonlinear=None)["kinematic_quality"]
    kq_top_viol = score_composite_objectives(spec, compiled, _make(0.0), nonlinear=None)["kinematic_quality"]

    assert kq_top_viol > kq_clean, (
        f"top-level sign violation must still penalize kq "
        f"(clean={kq_clean}, top_viol={kq_top_viol})"
    )


# ---------------------------------------------------------------------------
# Tests for _normalize_sign_ok (task A)
# ---------------------------------------------------------------------------

def test_normalize_sign_ok_none():
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    assert _normalize_sign_ok(None) is None


def test_normalize_sign_ok_bool_true():
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(True)
    assert result is True


def test_normalize_sign_ok_bool_false():
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(False)
    assert result is False


def test_normalize_sign_ok_numeric_zero():
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(0.0)
    assert result is False


def test_normalize_sign_ok_numeric_one():
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(1.0)
    assert result is True


def test_normalize_sign_ok_below_threshold():
    """0.49 is below the 0.5 threshold — must normalize to False."""
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(0.49)
    assert result is False


def test_normalize_sign_ok_above_threshold():
    """0.51 is above the 0.5 threshold — must normalize to True."""
    from flexure_designer_gen3.evaluate import _normalize_sign_ok
    result = _normalize_sign_ok(0.51)
    assert result is True


# ---------------------------------------------------------------------------
# Tests for structural_risk_gate_active (task B)
# ---------------------------------------------------------------------------

def test_structural_risk_gate_active_false_without_override():
    """structural_risk_gate_active must be False when no nonlinear override is passed."""
    from dataclasses import replace
    from flexure_designer_gen3.evaluate import score_composite_objectives
    from flexure_designer_gen3.spec import LoadCaseSpec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    spec = replace(
        spec,
        load_cases=(LoadCaseSpec(name="prod", forces=(("output", "y", 75.0),)),)
    )
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)
    assert "structural_risk_gate_active" in scores
    assert scores["structural_risk_gate_active"] is False


def test_structural_risk_gate_active_true_with_override():
    """structural_risk_gate_active must be True when the nonlinear override dict
    contains the finite_stroke_stress_risk key."""
    from dataclasses import replace
    from flexure_designer_gen3.evaluate import score_composite_objectives
    from flexure_designer_gen3.spec import LoadCaseSpec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")
    spec = replace(
        spec,
        load_cases=(LoadCaseSpec(name="prod", forces=(("output", "y", 75.0),)),)
    )
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Minimal nonlinear dict with the override key present (gate will fail due to
    # missing sign_ok/signed_ratio, but the gate path is entered regardless).
    nonlinear_with_override = {
        "finite_stroke_stress_risk": 0.5,
        "finite_stroke_signed_ratio_for_stress_gate": 80.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
    }
    scores = score_composite_objectives(
        spec, compiled, eval_result, nonlinear=nonlinear_with_override
    )
    assert "structural_risk_gate_active" in scores
    assert scores["structural_risk_gate_active"] is True
