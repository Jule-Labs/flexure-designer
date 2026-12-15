# tests/flexure_designer_gen3/test_finite_stroke_surrogate.py
"""Track A v0 — finite-stroke surrogate scorer tests."""
from __future__ import annotations

import math

import pytest


def test_surrogate_result_dataclass_instantiation_and_fields():
    from flexure_designer_gen3.finite_stroke_surrogate import SurrogateResult

    result = SurrogateResult(
        reached=False,
        converged=False,
        finite_transform_ratio=None,
        finite_transform_signed_ratio=None,
        finite_transform_sign_ok=None,
        n_steps_used=0,
        max_abs_element_rotation_rad=None,
        max_abs_element_rotation_element_id=None,
        max_abs_element_rotation_step=None,
        max_abs_unwrapped_chord_rotation_rad=None,
        max_abs_unwrapped_chord_rotation_element_id=None,
        max_abs_unwrapped_chord_rotation_step=None,
        max_abs_unwrapped_theta_bar_rad=None,
        max_abs_unwrapped_theta_bar_element_id=None,
        max_abs_unwrapped_theta_bar_step=None,
        q35_unwrapped_warn=False,
        arc_error_to_stroke_ratio=None,
        stress_proxy_mpa=None,
        failure_reason="placeholder",
        wall_time_s=0.0,
    )
    assert result.reached is False
    assert result.converged is False
    assert result.finite_transform_ratio is None
    assert result.q35_unwrapped_warn is False
    assert result.failure_reason == "placeholder"
    # Frozen dataclass invariant
    with pytest.raises(Exception):
        result.reached = True  # noqa: S101 — dataclass is frozen


def _make_surrogate_result(
    *,
    reached=True,
    converged=True,
    finite_transform_ratio=15.42,
    finite_transform_signed_ratio=15.42,
    finite_transform_sign_ok=True,
    n_steps_used=20,
):
    from flexure_designer_gen3.finite_stroke_surrogate import SurrogateResult
    return SurrogateResult(
        reached=reached,
        converged=converged,
        finite_transform_ratio=finite_transform_ratio,
        finite_transform_signed_ratio=finite_transform_signed_ratio,
        finite_transform_sign_ok=finite_transform_sign_ok,
        n_steps_used=n_steps_used,
        max_abs_element_rotation_rad=0.193,
        max_abs_element_rotation_element_id="lever_main__output_arm",
        max_abs_element_rotation_step=10,
        max_abs_unwrapped_chord_rotation_rad=0.193,
        max_abs_unwrapped_chord_rotation_element_id="lever_main__output_arm",
        max_abs_unwrapped_chord_rotation_step=10,
        max_abs_unwrapped_theta_bar_rad=0.017,
        max_abs_unwrapped_theta_bar_element_id="mount_anchor__fallback",
        max_abs_unwrapped_theta_bar_step=10,
        q35_unwrapped_warn=False,
        arc_error_to_stroke_ratio=1.5e-3,
        stress_proxy_mpa=53.4,
        failure_reason=None,
        wall_time_s=0.025,
    )


def test_to_score_dict_emits_port_keyed_override_keys_and_zero_arc_error():
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port

    result = _make_surrogate_result(
        finite_transform_ratio=15.42,
        finite_transform_signed_ratio=15.42,
        finite_transform_sign_ok=True,
    )
    score_dict = result.to_score_dict(spec.motion_transforms)

    # Port-keyed magnitude + sign_ok + diagnostic signed_ratio
    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_ratio"] == 15.42
    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_sign_ok"] is True
    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_signed_ratio"] == 15.42

    # arc_error_mm explicitly 0.0 to suppress the existing nonlinear arc-error path
    assert score_dict["arc_error_mm"] == 0.0


def test_to_score_dict_failure_keys_are_none_when_surrogate_failed():
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port

    result = _make_surrogate_result(
        reached=False,
        converged=False,
        finite_transform_ratio=None,
        finite_transform_signed_ratio=None,
        finite_transform_sign_ok=None,
    )
    score_dict = result.to_score_dict(spec.motion_transforms)

    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_ratio"] is None
    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_sign_ok"] is None
    assert score_dict[f"finite_transform_{in_port}_to_{out_port}_signed_ratio"] is None
    assert score_dict["arc_error_mm"] == 0.0


def test_run_finite_stroke_surrogate_happy_path_canonical_lever_then_lever():
    """Canonical lever_then_lever seed should reproduce the +15.42 finite-stroke ratio.

    Reference value comes from runs_gen3/wli_v0/canonical_seed_h6/canonical_seed_h6_smoke.json
    and the Day 35 / Day 38 logs.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import (
        SurrogateResult,
        run_finite_stroke_surrogate,
    )
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert isinstance(result, SurrogateResult)
    assert result.reached is True
    assert result.converged is True
    assert result.failure_reason is None
    assert result.n_steps_used == 20
    assert result.finite_transform_ratio is not None
    assert result.finite_transform_sign_ok is True
    # Canonical seed reads +15.42 at finite stroke (pre-Q45).  Q45 doubles the
    # mount_anchor stiffness (parallel_blade dedicated compiler: 2×n_blade_pairs
    # blades instead of n_blade_pairs-equivalent fallback), shifting the ratio to
    # ~14.5.  Accept 14.0..16.0 to cover both pre- and post-Q45 physics; the sign
    # and magnitude range are the invariants, not the exact numeric value.
    assert 14.0 < result.finite_transform_ratio < 16.0
    assert 14.0 < result.finite_transform_signed_ratio < 16.0
    assert result.q35_unwrapped_warn is False  # canonical seed is in safe rotation regime
    assert result.wall_time_s > 0.0


def test_run_finite_stroke_surrogate_compile_failure_returns_soft_failure():
    """Compile exception → reached=False, ratio/sign_ok = None, no exception leak.

    Implementation discretion (per plan task 4 step 2): if the dataclass-replace
    approach below doesn't actually trigger a compile exception in the current
    codebase, monkeypatch compile_nonlinear_model to raise instead. The
    contract under test is what matters; how we trigger the failure is
    implementation discretion.
    """
    from unittest.mock import patch

    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    # Monkeypatch the nonlinear compiler to raise — the cleanest way to test
    # the compile-failure soft-fallback contract.
    with patch(
        "flexure_designer_gen3.finite_stroke_surrogate.compile_nonlinear_model",
        side_effect=RuntimeError("simulated lever geometry mismatch"),
    ):
        result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert result.reached is False
    assert result.converged is False
    assert result.finite_transform_ratio is None
    assert result.finite_transform_signed_ratio is None
    assert result.finite_transform_sign_ok is None
    assert result.failure_reason is not None
    assert "compile" in result.failure_reason.lower() or "geometry" in result.failure_reason.lower()
    assert result.wall_time_s > 0.0


def test_run_finite_stroke_surrogate_handles_nan_ratio_gracefully():
    """Synthetic NaN ratio (e.g. denominator near noise floor) → ratio/sign_ok None."""
    from dataclasses import replace
    from unittest.mock import patch

    from flexure_designer_gen3 import nonlinear_finite_stroke
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    real_verify = nonlinear_finite_stroke.verify_finite_stroke

    def fake_verify(*args, **kwargs):
        result = real_verify(*args, **kwargs)
        return replace(
            result,
            finite_transform_ratio=float("nan"),
            finite_transform_signed_ratio=float("nan"),
        )

    with patch(
        "flexure_designer_gen3.finite_stroke_surrogate.verify_finite_stroke",
        side_effect=fake_verify,
    ):
        result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert result.reached is True
    assert result.converged is True
    assert result.finite_transform_ratio is None
    assert result.finite_transform_signed_ratio is None
    assert result.finite_transform_sign_ok is None
    assert result.failure_reason is not None
    assert "nan" in result.failure_reason.lower()


def test_run_finite_stroke_surrogate_sets_q35_unwrapped_warn_above_threshold():
    """Synthetic FiniteStrokeResult with unwrapped chord rotation > 1.0 rad → q35_unwrapped_warn=True."""
    from dataclasses import replace
    from unittest.mock import patch

    from flexure_designer_gen3 import nonlinear_finite_stroke
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    real_verify = nonlinear_finite_stroke.verify_finite_stroke

    def fake_verify(*args, **kwargs):
        result = real_verify(*args, **kwargs)
        return replace(result, max_abs_unwrapped_chord_rotation_rad=1.37)

    with patch(
        "flexure_designer_gen3.finite_stroke_surrogate.verify_finite_stroke",
        side_effect=fake_verify,
    ):
        result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert result.q35_unwrapped_warn is True
    assert result.max_abs_unwrapped_chord_rotation_rad == 1.37
    # Ratio is still set (warn is diagnostic, not a failure)
    assert result.finite_transform_ratio is not None


def test_run_finite_stroke_surrogate_q35_warn_false_in_safe_regime():
    """Canonical seed (max unwrapped < 1.0 rad) → q35_unwrapped_warn=False."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert result.q35_unwrapped_warn is False


def test_score_composite_objectives_consumes_override_for_top_level_only():
    """Override dict from to_score_dict → top-level transform_violation reflects surrogate.

    At surrogate ratio=99.5 (very close to +100 target with 1% band), the resulting
    top-level magnitude_violation is ~0; sign_ok=True → 0 sign_violation. Linear-FEA
    transform_violation persists in result["transform_*_violation_linear"] for delta-visibility.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port
    # finite_transform_* injection keys use the old short-form (unchanged).
    short_prefix = f"transform_{in_port}_to_{out_port}"
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{in_port}_{mt.input_dof}_to_{out_port}_{mt.output_dof}"
    )

    # Surrogate near target, sign-correct
    nonlinear_override = {
        f"finite_transform_{in_port}_to_{out_port}_ratio": 99.5,
        f"finite_transform_{in_port}_to_{out_port}_sign_ok": True,
        f"finite_transform_{in_port}_to_{out_port}_signed_ratio": 99.5,
        "arc_error_mm": 0.0,
    }
    scores_with_override = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_override)
    scores_linear_only = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)

    # Linear-FEA top-level violation persists for diagnostics
    assert f"{long_prefix}_violation_linear" in scores_with_override
    assert f"{long_prefix}_violation_linear" in scores_linear_only
    # Surrogate violation persists when override path used
    assert scores_with_override[f"{long_prefix}_violation_surrogate"] is not None
    assert scores_linear_only[f"{long_prefix}_violation_surrogate"] is None

    # The "active" violation differs: override → near-zero (within tolerance band)
    target_ratio = mt.ratio_input_to_output
    tol = mt.tolerance_pct / 100.0
    expected_override_magnitude = max(0.0, abs(99.5 - target_ratio) / target_ratio - tol)
    assert abs(scores_with_override[f"{long_prefix}_violation"] - expected_override_magnitude) < 1e-6
    # Linear has its own number — different from override-path number
    assert scores_linear_only[f"{long_prefix}_violation"] == scores_linear_only[f"{long_prefix}_violation_linear"]


def test_score_composite_objectives_linear_fallback_when_override_keys_absent():
    """nonlinear=None and nonlinear={no override keys} both preserve linear-FEA path byte-exact."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    scores_none = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)
    scores_other = score_composite_objectives(
        spec, compiled, eval_result,
        nonlinear={"some_other_key": 42, "arc_error_mm": 0.0},
    )

    mt = spec.motion_transforms[0]
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}_to_{mt.output_port}_{mt.output_dof}"
    )

    assert scores_none["kinematic_quality"] == scores_other["kinematic_quality"]
    assert scores_none[f"{long_prefix}_violation"] == scores_other[f"{long_prefix}_violation"]
    # In both linear-fallback cases the surrogate-violation field is None
    assert scores_none[f"{long_prefix}_violation_surrogate"] is None
    assert scores_other[f"{long_prefix}_violation_surrogate"] is None


def test_score_composite_objectives_fail_closed_when_override_present_but_none():
    """Override keys present with ratio=None and sign_ok=None → top-level transform contribution = 2.0."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    mt = spec.motion_transforms[0]
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}_to_{mt.output_port}_{mt.output_dof}"
    )

    nonlinear_failed = {
        f"finite_transform_{mt.input_port}_to_{mt.output_port}_ratio": None,
        f"finite_transform_{mt.input_port}_to_{mt.output_port}_sign_ok": None,
        "arc_error_mm": 0.0,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_failed)

    # Fail-closed: 1.0 magnitude + 1.0 sign = 2.0 total, persisted as scalar surrogate violation
    assert scores[f"{long_prefix}_violation"] == 1.0
    assert scores[f"{long_prefix}_sign_violation"] == 1.0
    assert scores[f"{long_prefix}_violation_surrogate"] == 2.0


def test_score_composite_objectives_sign_strict_gating():
    """Override with sign_ok=False (real magnitude) → adds sign_violation = 1.0 to active total."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    mt = spec.motion_transforms[0]
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}_to_{mt.output_port}_{mt.output_dof}"
    )

    nonlinear_signfail = {
        f"finite_transform_{mt.input_port}_to_{mt.output_port}_ratio": 100.0,  # at target magnitude
        f"finite_transform_{mt.input_port}_to_{mt.output_port}_sign_ok": False,
        "arc_error_mm": 0.0,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_signfail)

    # Magnitude at target → magnitude_violation ≈ 0 (within tol)
    assert scores[f"{long_prefix}_violation"] < 0.01
    # Sign failure → sign_violation = 1.0
    assert scores[f"{long_prefix}_sign_violation"] == 1.0
    assert scores[f"{long_prefix}_violation_surrogate"] == pytest.approx(1.0, abs=0.01)


def test_score_composite_objectives_sign_magnitude_separation():
    """signed_ratio must NOT influence magnitude_violation arithmetic.

    Two calls with identical (ratio, sign_ok) but DIFFERENT signed_ratio values should
    produce IDENTICAL kinematic_quality. signed_ratio is diagnostic-only.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port

    nonlinear_pos = {
        f"finite_transform_{in_port}_to_{out_port}_ratio": 50.0,
        f"finite_transform_{in_port}_to_{out_port}_sign_ok": True,
        f"finite_transform_{in_port}_to_{out_port}_signed_ratio": +50.0,
        "arc_error_mm": 0.0,
    }
    nonlinear_neg = {
        f"finite_transform_{in_port}_to_{out_port}_ratio": 50.0,
        f"finite_transform_{in_port}_to_{out_port}_sign_ok": True,  # same: sign_ok is the truth
        f"finite_transform_{in_port}_to_{out_port}_signed_ratio": -50.0,
        "arc_error_mm": 0.0,
    }

    scores_pos = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_pos)
    scores_neg = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_neg)

    assert scores_pos["kinematic_quality"] == scores_neg["kinematic_quality"]


def test_score_composite_objectives_to_score_dict_does_not_inject_finite_arc_error():
    """to_score_dict's arc_error_mm = 0.0 prevents finite-stroke arc-error from kq.

    Verifies the contract: an adapter dict from a successful surrogate call must
    produce kinematic_quality identical (modulo deliberate transform_violation
    override) to a control call where nonlinear=None.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Adapter dict from a "success" SurrogateResult, but with surrogate ratio = exactly
    # whatever linear-FEA reported, so the override is a no-op in active-violation terms.
    # That isolates the test to the arc_error_mm path: kq must not include any
    # finite-stroke arc-error contribution.
    m = eval_result.metrics
    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port
    linear_ratio = abs(m.get(f"transform_{in_port}_to_{out_port}_ratio", math.inf))
    linear_sign_ok = bool(m.get(f"transform_{in_port}_to_{out_port}_sign_ok", 0.0) >= 0.5)

    adapter_dict = {
        f"finite_transform_{in_port}_to_{out_port}_ratio": linear_ratio,
        f"finite_transform_{in_port}_to_{out_port}_sign_ok": linear_sign_ok,
        f"finite_transform_{in_port}_to_{out_port}_signed_ratio": linear_ratio,
        "arc_error_mm": 0.0,  # the contract
    }

    scores_with_adapter = score_composite_objectives(spec, compiled, eval_result, nonlinear=adapter_dict)
    scores_linear_only = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)

    # When the surrogate matches linear, kq should be identical.
    assert scores_with_adapter["kinematic_quality"] == pytest.approx(
        scores_linear_only["kinematic_quality"], rel=1e-9
    )


def test_search_with_finite_stroke_in_loop_persists_surrogate_fields(tmp_path):
    """End-to-end: pop=4 / n_gen=2 search with surrogate ON populates surrogate_* fields.

    Uses lever_then_compound (not lever_then_lever) because the latter produces only
    REJECTED_TRIAGE with pop=4/n_gen=2 — too small a population to escape triage.
    lever_then_compound reliably yields 2+ LINEAR_EVALUATED entries at these settings.
    """
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    run_dir = tmp_path / "smoke"
    run_dir.mkdir()

    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=True,
    )

    # Find any LINEAR_EVALUATED entry
    le_entries = [e for e in archive.entries if e.verdict.name == "LINEAR_EVALUATED"]
    assert len(le_entries) > 0, "expected at least one LINEAR_EVALUATED entry from smoke"

    sample = le_entries[0]
    rm = sample.raw_metrics

    # Surrogate fields must be present in every LE entry's raw_metrics
    assert "surrogate_reached" in rm
    assert "surrogate_converged" in rm
    assert "surrogate_finite_transform_signed_ratio" in rm
    assert "surrogate_finite_transform_sign_ok" in rm
    assert "surrogate_finite_transform_ratio" in rm
    assert "surrogate_n_steps_used" in rm
    assert "surrogate_max_abs_unwrapped_chord_rotation_rad" in rm
    assert "surrogate_q35_unwrapped_warn" in rm
    assert "surrogate_failure_reason" in rm
    assert "surrogate_wall_time_s" in rm


def test_search_without_finite_stroke_in_loop_omits_surrogate_fields(tmp_path):
    """With use_finite_stroke_in_loop=False: surrogate fields are NOT in raw_metrics.

    Uses lever_then_compound for the same reason as the test above.
    Note: post-Day 40 reviewer Rec 1, the default is ON; we explicitly pass False here.
    """
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    run_dir = tmp_path / "smoke_off"
    run_dir.mkdir()

    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=False,  # explicitly OFF for this test
    )

    le_entries = [e for e in archive.entries if e.verdict.name == "LINEAR_EVALUATED"]
    assert len(le_entries) > 0
    sample = le_entries[0]
    rm = sample.raw_metrics

    # No surrogate fields when flag is OFF
    assert "surrogate_reached" not in rm
    assert "surrogate_converged" not in rm


def test_surrogate_fields_round_trip_through_archive_json(tmp_path):
    """Run surrogate-on smoke; reload archive.json; surrogate_* fields are present."""
    import json

    from flexure_designer_gen3.archive import write_archive
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    run_dir = tmp_path / "roundtrip"
    run_dir.mkdir()

    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",  # reliably produces LE at pop=4/n_gen=2
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=True,
    )

    # Write the archive to disk
    write_archive(archive)

    archive_path = run_dir / "archive.json"
    assert archive_path.exists()

    with archive_path.open() as fh:
        archive_data = json.load(fh)

    # Locate LINEAR_EVALUATED entries in the persisted JSON
    le_entries = [e for e in archive_data["entries"] if e["verdict"] == "LINEAR_EVALUATED"]
    assert len(le_entries) > 0

    sample = le_entries[0]
    assert "surrogate_reached" in sample["raw_metrics"]
    assert "surrogate_finite_transform_signed_ratio" in sample["raw_metrics"]
    assert "surrogate_q35_unwrapped_warn" in sample["raw_metrics"]
    assert "surrogate_failure_reason" in sample["raw_metrics"]


def test_driver_argparse_accepts_finite_stroke_in_loop_scorer_flag():
    """The driver's argparse defines --finite-stroke-in-loop-scorer as a bool flag, default ON post Day 40 reviewer Rec 1."""
    import importlib.util
    from pathlib import Path

    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "run_gen3_wli_v0.py"
    assert script_path.exists()

    spec = importlib.util.spec_from_file_location("run_gen3_wli_v0", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    parser = module._build_argparser()

    # Default ON
    args_default = parser.parse_args([])
    assert args_default.finite_stroke_in_loop_scorer is True

    # Explicit on still works
    args_on = parser.parse_args(["--finite-stroke-in-loop-scorer"])
    assert args_on.finite_stroke_in_loop_scorer is True


def test_driver_argparse_accepts_no_finite_stroke_in_loop_scorer_opt_out():
    """The driver's argparse exposes --no-finite-stroke-in-loop-scorer as the explicit opt-out."""
    import importlib.util
    from pathlib import Path

    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "run_gen3_wli_v0.py"
    spec = importlib.util.spec_from_file_location("run_gen3_wli_v0", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    parser = module._build_argparser()
    args_off = parser.parse_args(["--no-finite-stroke-in-loop-scorer"])
    assert args_off.finite_stroke_in_loop_scorer is False


def test_score_composite_objectives_emits_split_diagnostic_fields():
    """Reviewer Finding 1: emit explicit magnitude/sign/total split for both linear and surrogate."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    mt = spec.motion_transforms[0]
    in_port, out_port = mt.input_port, mt.output_port
    # finite_transform_* injection keys use the old short-form (unchanged).
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{in_port}_{mt.input_dof}_to_{out_port}_{mt.output_dof}"
    )

    # Surrogate near target, sign-correct
    nonlinear_override = {
        f"finite_transform_{in_port}_to_{out_port}_ratio": 99.5,
        f"finite_transform_{in_port}_to_{out_port}_sign_ok": True,
        f"finite_transform_{in_port}_to_{out_port}_signed_ratio": 99.5,
        "arc_error_mm": 0.0,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_override)

    # New split fields exist for both linear and surrogate
    for stem in ("linear", "surrogate"):
        assert f"{long_prefix}_magnitude_violation_{stem}" in scores
        assert f"{long_prefix}_sign_violation_{stem}" in scores
        assert f"{long_prefix}_total_violation_{stem}" in scores

    # Total is sum of magnitude + sign (within float tolerance)
    for stem in ("linear", "surrogate"):
        mag = scores[f"{long_prefix}_magnitude_violation_{stem}"]
        sgn = scores[f"{long_prefix}_sign_violation_{stem}"]
        tot = scores[f"{long_prefix}_total_violation_{stem}"]
        if mag is not None and sgn is not None and tot is not None:
            assert abs((mag + sgn) - tot) < 1e-9, f"{stem}: {mag} + {sgn} != {tot}"

    # Total_*_linear matches the existing _violation_linear (back-compat)
    assert scores[f"{long_prefix}_total_violation_linear"] == scores[f"{long_prefix}_violation_linear"]
    # Total_*_surrogate matches the existing _violation_surrogate (back-compat)
    assert scores[f"{long_prefix}_total_violation_surrogate"] == scores[f"{long_prefix}_violation_surrogate"]


def test_score_composite_objectives_split_fields_none_when_surrogate_absent():
    """When nonlinear is None or no override keys: surrogate split fields are all None."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)

    mt = spec.motion_transforms[0]
    # Day 91: score output diagnostic keys use the DOF-qualified long prefix.
    long_prefix = (
        f"transform_{mt.input_port}_{mt.input_dof}_to_{mt.output_port}_{mt.output_dof}"
    )

    assert scores[f"{long_prefix}_magnitude_violation_surrogate"] is None
    assert scores[f"{long_prefix}_sign_violation_surrogate"] is None
    assert scores[f"{long_prefix}_total_violation_surrogate"] is None
    # Linear split fields must always be populated
    assert scores[f"{long_prefix}_magnitude_violation_linear"] is not None
    assert scores[f"{long_prefix}_sign_violation_linear"] is not None
    assert scores[f"{long_prefix}_total_violation_linear"] is not None


# ---------------------------------------------------------------------------
# Q42 (option B, 2026-05-09): bending_stress_proxy_in_plane_mpa on SurrogateResult
# ---------------------------------------------------------------------------


def test_surrogate_result_has_in_plane_field_with_default_none():
    """SurrogateResult must carry bending_stress_proxy_in_plane_mpa with default None.

    The default allows existing code that constructs SurrogateResult without
    this field (e.g. archived test helpers) to continue working without change.
    """
    from dataclasses import fields as dc_fields

    from flexure_designer_gen3.finite_stroke_surrogate import SurrogateResult

    field_names = {f.name for f in dc_fields(SurrogateResult)}
    assert "bending_stress_proxy_in_plane_mpa" in field_names

    # Default is None (backward-compat)
    for f in dc_fields(SurrogateResult):
        if f.name == "bending_stress_proxy_in_plane_mpa":
            assert f.default is None
            return
    pytest.fail("bending_stress_proxy_in_plane_mpa field not found")


def test_surrogate_result_existing_instantiation_backward_compat():
    """Instantiation WITHOUT bending_stress_proxy_in_plane_mpa must still work.

    The _make_surrogate_result helper in this file doesn't pass the new field;
    this test verifies that pattern still works (default=None kicks in).
    """
    result = _make_surrogate_result()
    # New field defaults to None when not passed
    assert result.bending_stress_proxy_in_plane_mpa is None


def test_run_finite_stroke_surrogate_happy_path_populates_in_plane_field():
    """Canonical lever_then_lever: successful run populates bending_stress_proxy_in_plane_mpa.

    The in-plane proxy must be:
    - not None (run converged, so it should be computed)
    - positive (non-trivial bending moments exist)
    - strictly less than stress_proxy_mpa (h_plate > t for lever blade geometry)
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import (
        SurrogateResult,
        run_finite_stroke_surrogate,
    )
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert isinstance(result, SurrogateResult)
    assert result.reached is True
    assert result.converged is True
    assert result.failure_reason is None

    # New field is populated on successful run
    assert result.bending_stress_proxy_in_plane_mpa is not None
    assert result.bending_stress_proxy_in_plane_mpa > 0.0

    # In-plane proxy is smaller than legacy proxy for WLI geometry
    # (h_plate >> t for typical WLI blade → legacy over-estimates by 2.8–7.4x)
    assert result.stress_proxy_mpa is not None
    assert result.bending_stress_proxy_in_plane_mpa < result.stress_proxy_mpa, (
        f"Expected in_plane ({result.bending_stress_proxy_in_plane_mpa:.4f}) < "
        f"legacy ({result.stress_proxy_mpa:.4f})"
    )


def test_run_finite_stroke_surrogate_compile_failure_in_plane_field_is_none():
    """On compile failure, bending_stress_proxy_in_plane_mpa must be None."""
    from unittest.mock import patch

    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    with patch(
        "flexure_designer_gen3.finite_stroke_surrogate.compile_nonlinear_model",
        side_effect=RuntimeError("simulated compile failure"),
    ):
        result = run_finite_stroke_surrogate(spec, compiled, n_steps=20)

    assert result.reached is False
    assert result.bending_stress_proxy_in_plane_mpa is None
