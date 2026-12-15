"""Tests for track_b_stress_diagnostic — orchestration driver (Phase 8.1).

Test inventory (~5 tests):
1. happy_path          — canonical lever model, n_seg_levels=(1, 2), n_steps=5.
                         Verifies StressDiagnosticResult structure + 2 levels +
                         verdict in allowed set.
2. json_round_trip     — to_self_contained_dict() is JSON-serializable with
                         all Section 7 top-level keys.
3. global_peak_step    — synthetic samples_per_step where step 7 of 10 has a
                         10x higher max stress → _find_global_peak_step returns 7.
4. convergence_verdict — synthetic per_level_results at known values →
                         _compute_convergence_verdict matches spec §4 table.
5. n_seg_8_trigger     — synthetic levels: (a) converged → skip, (b) p99 out
                         of band → _should_run_n_seg_8 returns True,
                         (c) all 60% off → _should_run_n_seg_8 returns True.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from typing import Optional

import pytest

from flexure_designer_gen3.nonlinear_stress_sampling import ElementStressSample
from flexure_designer_gen3.track_b_stress_diagnostic import (
    StressDiagnosticPerLevel,
    StressDiagnosticResult,
    _compute_convergence_verdict,
    _find_global_peak_step,
    _is_converged,
    _should_run_n_seg_8,
    run_stress_diagnostic,
)

from tests.flexure_designer_gen3._fixtures import (
    _build_canonical_lever_candidate,
    _build_canonical_lever_spec,
)


# ---------------------------------------------------------------------------
# Helpers — synthetic data builders
# ---------------------------------------------------------------------------


def _make_fake_sample(
    *,
    max_bending_mpa: float = 100.0,
    strain_energy_nmm: float = 1.0,
    body: str = "body",
    element_id: str = "body__elem",
) -> ElementStressSample:
    """Create a synthetic ElementStressSample with the given stress value."""
    return ElementStressSample(
        body_name=body,
        element_id=element_id,
        segment_id=element_id,
        bending_stress_top_mpa=max_bending_mpa,
        bending_stress_bottom_mpa=-max_bending_mpa,
        max_bending_stress_proxy_mpa=max_bending_mpa,
        fiber_extreme_at_peak="top",
        axial_stress_proxy_mpa=0.0,
        strain_energy_nmm=strain_energy_nmm,
        volume_mm3=1.0,
        centroid_xy_deformed_mm=(0.0, 0.0),
    )


def _make_per_level(
    *,
    n_seg: int,
    max_stress: float,
    p99_stress: float,
    strain_energy: float,
    converged_vs_prev: Optional[bool],
) -> StressDiagnosticPerLevel:
    """Build a synthetic StressDiagnosticPerLevel with known metric values."""
    blob = {
        "max_bending_stress_proxy_mpa": max_stress,
        "bending_stress_proxy_percentiles": {"p99": p99_stress, "p95": 90.0, "p90": 80.0, "p50": 50.0},
        "strain_energy_nmm_total": strain_energy,
        "strain_energy_nmm_per_body": {},
        "vol_frac_above": {},
        "per_body_metric_summary": {},
    }
    return StressDiagnosticPerLevel(
        n_seg=n_seg,
        final_step=blob,
        global_peak_step=blob,
        localization={
            "peak_body": "body",
            "peak_element_id": "elem",
            "peak_segment_id": "elem",
            "peak_fiber": "top",
            "peak_step": 0,
            "peak_centroid_xy_deformed_mm": [0.0, 0.0],
        },
        converged_relative_to_previous=converged_vs_prev,
        wall_time_s=0.1,
    )


# ---------------------------------------------------------------------------
# Test 1 — Happy path: canonical lever, (1, 2) levels, n_steps=5
# ---------------------------------------------------------------------------


def test_happy_path_structure():
    """Run the diagnostic on the canonical lever with small settings.

    Verifies:
    - Returns a StressDiagnosticResult
    - len(per_level_results) == 2 (n_seg=1 and n_seg=2)
    - All wall_time_s > 0
    - convergence_verdict in {"converged_at_2", "non_converged"}
    - overall_wall_time_s > 0
    """
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    result = run_stress_diagnostic(
        spec,
        candidate,
        candidate_metadata={
            "candidate_id": "test_canonical_lever",
            "family": "lever_then_compound",
        },
        n_seg_levels=(1, 2),
        n_seg_conditional=None,  # don't trigger conditional level
        n_steps=5,
    )

    assert isinstance(result, StressDiagnosticResult)
    assert len(result.per_level_results) == 2

    for lvl in result.per_level_results:
        assert isinstance(lvl, StressDiagnosticPerLevel)
        assert lvl.wall_time_s > 0.0

    assert result.convergence_verdict in {"converged_at_2", "non_converged"}
    assert result.overall_wall_time_s > 0.0

    # First level has no previous → converged_relative_to_previous is None
    assert result.per_level_results[0].converged_relative_to_previous is None
    # Second level has a boolean
    assert result.per_level_results[1].converged_relative_to_previous in {True, False}

    # per_level_results ordered by n_seg
    assert result.per_level_results[0].n_seg == 1
    assert result.per_level_results[1].n_seg == 2


# ---------------------------------------------------------------------------
# Test 2 — Self-contained dict round-trip
# ---------------------------------------------------------------------------


def test_self_contained_dict_json_round_trip():
    """to_self_contained_dict() is JSON-serializable with all Section 7 keys."""
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    result = run_stress_diagnostic(
        spec,
        candidate,
        candidate_metadata={"candidate_id": "test_json", "seed": 42},
        n_seg_levels=(1, 2),
        n_seg_conditional=None,
        n_steps=5,
    )

    d = result.to_self_contained_dict()

    # All top-level Section 7 keys must be present
    required_keys = {
        "candidate_metadata",
        "compiled_geometry_summary",
        "spec_summary",
        "solver_constants",
        "per_level_results",
        "convergence_verdict",
        "overall_wall_time_s",
    }
    assert required_keys.issubset(d.keys()), (
        f"Missing keys: {required_keys - set(d.keys())}"
    )

    # Must be JSON-serializable (no numpy arrays, no dataclasses, no NaN/Inf)
    json_str = json.dumps(d)
    assert isinstance(json_str, str)
    assert len(json_str) > 0

    # Round-trip recovers the same convergence_verdict
    reloaded = json.loads(json_str)
    assert reloaded["convergence_verdict"] == result.convergence_verdict


# ---------------------------------------------------------------------------
# Test 3 — Global-peak step localization (synthetic)
# ---------------------------------------------------------------------------


def test_find_global_peak_step_identifies_correct_step():
    """_find_global_peak_step returns the step with the highest max stress.

    Construct 10 synthetic steps where step 7 has a 10x higher max stress
    than all others. The helper must return 7.
    """
    n_steps = 10
    samples_per_step = []
    for step_idx in range(n_steps):
        if step_idx == 7:
            stress = 10_000.0  # 10x higher
        else:
            stress = 1_000.0
        samples = [_make_fake_sample(max_bending_mpa=stress)]
        samples_per_step.append(samples)

    peak = _find_global_peak_step(samples_per_step)
    assert peak == 7, f"Expected global peak at step 7, got {peak}"


def test_find_global_peak_step_empty_returns_zero():
    """_find_global_peak_step with empty input returns 0 (no crash)."""
    assert _find_global_peak_step([]) == 0


def test_find_global_peak_step_single_step():
    """_find_global_peak_step with one step returns 0."""
    samples_per_step = [[_make_fake_sample(max_bending_mpa=500.0)]]
    assert _find_global_peak_step(samples_per_step) == 0


# ---------------------------------------------------------------------------
# Test 4 — Convergence verdict (synthetic per_level_results)
# ---------------------------------------------------------------------------


def test_convergence_verdict_all_within_threshold_at_2():
    """When n_seg=2 vs n_seg=1 are within 10% on all three metrics → converged_at_2."""
    # n_seg=1: max=1000, p99=900, energy=50
    # n_seg=2: max=1020, p99=918, energy=51  → all within 2% (well within 10%)
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=1020.0, p99_stress=918.0, strain_energy=51.0,
        converged_vs_prev=True,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2])
    assert verdict == "converged_at_2"


def test_convergence_verdict_p99_out_of_band_at_2_converged_at_4():
    """When p99 is 30% off at 2-vs-1 but all within 10% at 4-vs-2 → converged_at_4."""
    # n_seg=1: max=1000, p99=900, energy=50
    # n_seg=2: max=1010 (~1%), p99=630 (30% off), energy=50 → NOT converged_at_2
    # n_seg=4: max=1012 (~0.2%), p99=635 (~0.8%), energy=50.2 → converged_at_4
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=1010.0, p99_stress=630.0, strain_energy=50.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=1012.0, p99_stress=635.0, strain_energy=50.2,
        converged_vs_prev=True,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4])
    assert verdict == "converged_at_4"


def test_convergence_verdict_non_converged_when_all_large():
    """When all three metrics differ by 60% at both 2-vs-1 and 4-vs-2 → non_converged."""
    # n_seg=1: max=1000, p99=900, energy=50
    # n_seg=2: max=500 (67% off), p99=450 (67% off), energy=25 (67% off) → NOT converged
    # n_seg=4: max=250 (67% off from n_seg=2), p99=225 (67% off), energy=12 → NOT converged
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=500.0, p99_stress=450.0, strain_energy=25.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=250.0, p99_stress=225.0, strain_energy=12.0,
        converged_vs_prev=False,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4])
    assert verdict == "non_converged"


# ---------------------------------------------------------------------------
# Test 5 — Conditional n_seg=8 trigger (synthetic)
# ---------------------------------------------------------------------------


def test_should_run_n_seg_8_all_converged_no_trigger():
    """When all three metrics are within 10% between two levels, no trigger."""
    lvl2 = _make_per_level(
        n_seg=2, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=1005.0, p99_stress=905.0, strain_energy=50.5,
        converged_vs_prev=True,
    )
    # All within 1% → should NOT trigger n_seg=8
    assert _should_run_n_seg_8(lvl2, lvl4, threshold=0.10) is False


def test_should_run_n_seg_8_p99_out_of_band_triggers():
    """When p99 is 30% off (max and energy within 10%) → trigger fires."""
    lvl2 = _make_per_level(
        n_seg=2, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=1005.0, p99_stress=630.0, strain_energy=50.5,
        converged_vs_prev=False,
    )
    # p99 is 30% off → trigger
    assert _should_run_n_seg_8(lvl2, lvl4, threshold=0.10) is True


def test_should_run_n_seg_8_all_60_pct_off_triggers():
    """When all three metrics differ by 60% → trigger fires."""
    lvl2 = _make_per_level(
        n_seg=2, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=400.0, p99_stress=360.0, strain_energy=20.0,
        converged_vs_prev=False,
    )
    assert _should_run_n_seg_8(lvl2, lvl4, threshold=0.10) is True


def test_conditional_n_seg_8_skipped_when_converged_at_4():
    """Verify convergence_verdict is converged_at_4 when n_seg=4 converges.

    Uses _compute_convergence_verdict directly — tests the logic path
    where n_seg=8 was never triggered.
    """
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=500.0, p99_stress=450.0, strain_energy=25.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=502.0, p99_stress=452.0, strain_energy=25.1,
        converged_vs_prev=True,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4])
    assert verdict == "converged_at_4"


# ---------------------------------------------------------------------------
# Day 50 reviewer F1 regression tests — generic n_seg iteration
# ---------------------------------------------------------------------------


def test_convergence_verdict_non_converged_when_levels_1_2_4_8_all_fail():
    """Day 50 F1 regression: {1,2,4,8} all non-converged → non_converged.

    Verifies the generic iterator produces the same result as the former
    hardcoded {2,4,8} check for the standard n_seg set.
    """
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=700.0, p99_stress=630.0, strain_energy=35.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=490.0, p99_stress=441.0, strain_energy=24.5,
        converged_vs_prev=False,
    )
    lvl8 = _make_per_level(
        n_seg=8, max_stress=340.0, p99_stress=306.0, strain_energy=17.0,
        converged_vs_prev=False,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4, lvl8])
    assert verdict == "non_converged"


def test_convergence_verdict_converged_at_16_when_only_nseg16_converges():
    """Day 50 F1 regression: {1,2,4,8} all non-converged, n_seg=16 converged
    → converged_at_16.

    This is the cand_0083 concrete case from the Day 50 reviewer packet:
    the former hardcoded check returned non_converged even though n_seg=16
    had converged_relative_to_previous=True.
    """
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=700.0, p99_stress=630.0, strain_energy=35.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=490.0, p99_stress=441.0, strain_energy=24.5,
        converged_vs_prev=False,
    )
    lvl8 = _make_per_level(
        n_seg=8, max_stress=340.0, p99_stress=306.0, strain_energy=17.0,
        converged_vs_prev=False,
    )
    lvl16 = _make_per_level(
        n_seg=16, max_stress=342.0, p99_stress=308.0, strain_energy=17.1,
        converged_vs_prev=True,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4, lvl8, lvl16])
    assert verdict == "converged_at_16"


def test_convergence_verdict_converged_at_4_generic():
    """Day 50 F1 regression: {1,2,4} where n_seg=4 converged → converged_at_4.

    Confirms the generic iterator returns the correct label for the n_seg=4
    case, consistent with the hardcoded path it replaces.
    """
    lvl1 = _make_per_level(
        n_seg=1, max_stress=1000.0, p99_stress=900.0, strain_energy=50.0,
        converged_vs_prev=None,
    )
    lvl2 = _make_per_level(
        n_seg=2, max_stress=700.0, p99_stress=630.0, strain_energy=35.0,
        converged_vs_prev=False,
    )
    lvl4 = _make_per_level(
        n_seg=4, max_stress=704.0, p99_stress=634.0, strain_energy=35.2,
        converged_vs_prev=True,
    )
    verdict = _compute_convergence_verdict([lvl1, lvl2, lvl4])
    assert verdict == "converged_at_4"


# ---------------------------------------------------------------------------
# Day 50 reviewer F3 tests — target_yield_mpa in vol_frac_thresholds
# ---------------------------------------------------------------------------


def test_run_stress_diagnostic_includes_target_yield_threshold():
    """Day 50 F3: run_stress_diagnostic with target_yield_mpa=1200 must produce
    vol_frac_above["1200"] (non-null) in every per-level final_step blob.

    Uses the canonical lever fixture with minimal settings so the test
    finishes quickly.
    """
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    result = run_stress_diagnostic(
        spec,
        candidate,
        candidate_metadata={"candidate_id": "test_f3_1200"},
        n_seg_levels=(1, 2),
        n_seg_conditional=None,
        n_steps=5,
        target_yield_mpa=1200.0,
    )

    for lvl in result.per_level_results:
        vf = lvl.final_step.get("vol_frac_above", {})
        assert "1200" in vf, (
            f"n_seg={lvl.n_seg}: expected '1200' key in vol_frac_above, "
            f"got keys={list(vf.keys())}"
        )
        assert vf["1200"] is not None, (
            f"n_seg={lvl.n_seg}: vol_frac_above['1200'] is None"
        )


def test_run_stress_diagnostic_custom_yield_threshold_appears():
    """Day 50 F3: custom target_yield_mpa (e.g. 270 MPa for Al) must appear
    in vol_frac_above keys alongside the fixed historical thresholds.
    """
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    result = run_stress_diagnostic(
        spec,
        candidate,
        candidate_metadata={"candidate_id": "test_f3_270"},
        n_seg_levels=(1, 2),
        n_seg_conditional=None,
        n_steps=5,
        target_yield_mpa=270.0,
    )

    for lvl in result.per_level_results:
        vf = lvl.final_step.get("vol_frac_above", {})
        # 270 is already in the base thresholds; the key must still exist
        assert "270" in vf, (
            f"n_seg={lvl.n_seg}: '270' key missing from vol_frac_above"
        )
        # Historical threshold 1000 must also still be present
        assert "1000" in vf, (
            f"n_seg={lvl.n_seg}: '1000' key missing from vol_frac_above"
        )


# ---------------------------------------------------------------------------
# Day 56 — per-level finite-stroke ratio + sign_ok in StressDiagnosticPerLevel
# ---------------------------------------------------------------------------


def test_per_level_finite_transform_metrics_present():
    """The diagnostic must populate finite_transform_signed_ratio /
    finite_transform_ratio / finite_transform_sign_ok on every per-level
    record when the CR converges. These let downstream consumers
    (canonical-pool policy, leaderboard rebuilders) read refined
    finite-stroke kinematics directly off the stress-diagnostic
    artifact, without a companion verify_finite_stroke run."""
    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    result = run_stress_diagnostic(
        spec, candidate,
        candidate_metadata={"candidate_id": "test_day56_per_level_ratio"},
        n_seg_levels=(1, 2),
        n_seg_conditional=None,
        n_steps=5,
    )

    assert len(result.per_level_results) == 2
    for lvl in result.per_level_results:
        # When CR converges, all three fields are populated.
        assert lvl.finite_transform_signed_ratio is not None, (
            f"n_seg={lvl.n_seg}: finite_transform_signed_ratio missing"
        )
        assert lvl.finite_transform_ratio is not None, (
            f"n_seg={lvl.n_seg}: finite_transform_ratio missing"
        )
        # Magnitude ratio = abs(signed)
        assert lvl.finite_transform_ratio == pytest.approx(
            abs(lvl.finite_transform_signed_ratio), rel=1e-12
        )
        # Sign_ok is tri-state — None OK if no spec sign witness, otherwise bool
        assert lvl.finite_transform_sign_ok in (None, True, False)


def test_per_level_finite_transform_matches_verify_finite_stroke():
    """At n_seg=2 the diagnostic's per-level ratio must agree with what
    `verify_finite_stroke` would compute for a model refined to the same
    n_seg level. This pins the contract that the per-level field is the
    same finite-stroke ratio downstream consumers were previously
    extracting via a companion script.
    """
    import numpy as np
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.nonlinear_compiler import compile_nonlinear_model, CompileMode
    from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
    from flexure_designer_gen3.track_b_stress_diagnostic import (
        _resolve_input_output_dofs, _resolve_loads_and_fixed,
    )

    spec = _build_canonical_lever_spec()
    candidate = _build_canonical_lever_candidate()

    # Run the diagnostic at n_seg=2.
    diag = run_stress_diagnostic(
        spec, candidate,
        candidate_metadata={"candidate_id": "test_day56_match"},
        n_seg_levels=(2,),
        n_seg_conditional=None,
        n_steps=5,
    )
    assert len(diag.per_level_results) == 1
    lvl = diag.per_level_results[0]
    diag_signed = lvl.finite_transform_signed_ratio
    assert diag_signed is not None, "diagnostic did not produce a ratio"

    # Independently run verify_finite_stroke at n_seg=2 on the same model.
    compiled = compile_candidate(spec, candidate)
    base = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    model = refine_nonlinear_model(base, 2)
    in_dof, out_dof = _resolve_input_output_dofs(model, spec)
    loads, fixed = _resolve_loads_and_fixed(model, spec, in_dof)
    target = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets else 0.01
    )
    fs = verify_finite_stroke(
        model, input_dof=in_dof, output_dof=out_dof,
        target_output_stroke_mm=target,
        base_loads=loads, fixed_dofs=fixed, n_steps=5,
    )

    # The signed ratio should match within solver tolerance.
    assert fs.finite_transform_signed_ratio is not None
    assert diag_signed == pytest.approx(
        fs.finite_transform_signed_ratio, rel=1e-6, abs=1e-9
    ), (
        f"diagnostic signed ratio {diag_signed} does not match "
        f"verify_finite_stroke {fs.finite_transform_signed_ratio}"
    )
    # And sign_ok states must agree.
    assert lvl.finite_transform_sign_ok == fs.finite_transform_sign_ok
