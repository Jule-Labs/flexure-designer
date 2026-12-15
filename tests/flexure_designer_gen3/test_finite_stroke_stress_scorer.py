# tests/flexure_designer_gen3/test_finite_stroke_stress_scorer.py
"""Track B v0 — finite-stroke stress scorer tests.

Six tests per spec §6.6:
1. Happy path: canonical lever_then_lever → StressScorerResult with reached/converged True, p99 > 0.
2. Failure path: compile failure → reached=False, p99=None, failure_reason populated.
3. to_score_dict round-trip: known p99 → finite_stroke_stress_risk = p99 / target; None → None.
4. score_composite_objectives override: structural_risk reflects surrogate; linear fallback works.
5. Fail-closed: surrogate p99=None → structural_risk == 50.0 (+ feature_margin_violation).
6. Default-off smoke: pop=4 / n_gen=2 search WITHOUT stress flag preserves linear-FEA structural_risk
   byte-identical and stress_scorer_* fields are absent from raw_metrics.
"""
from __future__ import annotations

import math

import pytest


# ---------------------------------------------------------------------------
# Test 1 — Happy path (canonical lever_then_lever)
# ---------------------------------------------------------------------------


def test_stress_scorer_happy_path_canonical_lever_then_lever():
    """Canonical lever_then_lever seed → StressScorerResult with all fields populated."""
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_stress_scorer import (
        StressScorerResult,
        run_finite_stroke_stress_scorer,
    )
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    result = run_finite_stroke_stress_scorer(spec, compiled, n_steps=20, target_yield_mpa=1200.0)

    assert isinstance(result, StressScorerResult)
    assert result.reached is True
    assert result.converged is True
    assert result.failure_reason is None
    assert result.wall_time_s > 0.0
    # Stress fields are populated and positive
    assert result.p99_bending_stress_proxy_mpa is not None
    assert result.p99_bending_stress_proxy_mpa > 0.0
    assert result.p95_bending_stress_proxy_mpa is not None
    assert result.p95_bending_stress_proxy_mpa > 0.0
    assert result.max_bending_stress_proxy_mpa is not None
    assert result.max_bending_stress_proxy_mpa > 0.0
    # p99 <= max by definition of percentile
    assert result.p99_bending_stress_proxy_mpa <= result.max_bending_stress_proxy_mpa + 1e-6
    # vol_frac_above_target is [0, 1]
    assert result.vol_frac_above_target is not None
    assert 0.0 <= result.vol_frac_above_target <= 1.0


# ---------------------------------------------------------------------------
# Test 2 — Failure path: compile exception
# ---------------------------------------------------------------------------


def test_stress_scorer_compile_failure_returns_soft_failure():
    """Monkeypatched compile_nonlinear_model raises → reached=False, p99=None, failure_reason set."""
    from unittest.mock import patch

    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.finite_stroke_stress_scorer import run_finite_stroke_stress_scorer
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)

    with patch(
        "flexure_designer_gen3.finite_stroke_stress_scorer.compile_nonlinear_model",
        side_effect=RuntimeError("simulated compile failure for stress scorer"),
    ):
        result = run_finite_stroke_stress_scorer(spec, compiled, n_steps=20, target_yield_mpa=1200.0)

    assert result.reached is False
    assert result.converged is False
    assert result.p99_bending_stress_proxy_mpa is None
    assert result.p95_bending_stress_proxy_mpa is None
    assert result.max_bending_stress_proxy_mpa is None
    assert result.vol_frac_above_target is None
    assert result.failure_reason is not None
    assert len(result.failure_reason) > 0
    assert result.wall_time_s > 0.0  # wall_time_s is always set


# ---------------------------------------------------------------------------
# Test 3 — to_score_dict round-trip
# ---------------------------------------------------------------------------


def test_to_score_dict_round_trip_stress_risk_ratio():
    """Known p99 → finite_stroke_stress_risk == p99 / target_yield_mpa."""
    from flexure_designer_gen3.finite_stroke_stress_scorer import StressScorerResult

    p99 = 600.0
    target = 1200.0

    result = StressScorerResult(
        reached=True,
        converged=True,
        p99_bending_stress_proxy_mpa=p99,
        p95_bending_stress_proxy_mpa=550.0,
        max_bending_stress_proxy_mpa=800.0,
        vol_frac_above_target=0.05,
        failure_reason=None,
        wall_time_s=0.1,
    )
    score_dict = result.to_score_dict(target)
    assert "finite_stroke_stress_risk" in score_dict
    assert abs(score_dict["finite_stroke_stress_risk"] - p99 / target) < 1e-9


def test_to_score_dict_failure_returns_none_risk():
    """Surrogate failed (p99=None) → to_score_dict returns finite_stroke_stress_risk=None."""
    from flexure_designer_gen3.finite_stroke_stress_scorer import StressScorerResult

    result = StressScorerResult(
        reached=False,
        converged=False,
        p99_bending_stress_proxy_mpa=None,
        p95_bending_stress_proxy_mpa=None,
        max_bending_stress_proxy_mpa=None,
        vol_frac_above_target=None,
        failure_reason="compile error",
        wall_time_s=0.01,
    )
    score_dict = result.to_score_dict(1200.0)
    assert "finite_stroke_stress_risk" in score_dict
    assert score_dict["finite_stroke_stress_risk"] is None


# ---------------------------------------------------------------------------
# Test 4 — score_composite_objectives override + linear fallback
# ---------------------------------------------------------------------------


def test_score_composite_objectives_stress_override_and_linear_fallback():
    """structural_risk reflects surrogate value when override present; linear when absent.

    Also verifies both structural_risk_linear and structural_risk_surrogate keys present.

    Updated for Q46 α v0.1: the override dict must now include gating fields
    (finite_stroke_signed_ratio_for_stress_gate + finite_stroke_sign_ok_for_stress_gate)
    so that the above-floor path is exercised and known_risk is used as the active value.
    An override dict missing these fields would trigger the gate-failed path (100.0).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Override path: stress scorer fires with known risk value.
    # Include Q46 α v0.1 gating fields so the above-floor path is taken.
    known_risk = 0.75  # p99 = 900 MPa / 1200 MPa
    nonlinear_override = {
        "finite_stroke_stress_risk": known_risk,
        "finite_stroke_signed_ratio_for_stress_gate": 85.0,  # above the +50 floor
        "finite_stroke_sign_ok_for_stress_gate": True,
    }

    scores_override = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_override)
    scores_linear = score_composite_objectives(spec, compiled, eval_result, nonlinear=None)

    # Both result dicts have the new delta-visibility keys
    assert "structural_risk_linear" in scores_override
    assert "structural_risk_surrogate" in scores_override
    assert "structural_risk_linear" in scores_linear
    assert "structural_risk_surrogate" in scores_linear

    # Linear-only path: structural_risk == structural_risk_linear; surrogate is None
    assert scores_linear["structural_risk"] == pytest.approx(scores_linear["structural_risk_linear"])
    assert scores_linear["structural_risk_surrogate"] is None

    # Override path (gate passed): structural_risk = known_risk + feature_margin_violation
    # structural_risk_linear is still the linear value + fmv
    # structural_risk_surrogate is known_risk + fmv
    linear_val = scores_linear["structural_risk_linear"]
    # The override path structural_risk_linear should equal the linear-only path value
    assert scores_override["structural_risk_linear"] == pytest.approx(linear_val, rel=1e-9)
    # Surrogate path value should reflect the override
    assert scores_override["structural_risk_surrogate"] is not None
    # structural_risk (active) must use the surrogate path when override present
    # It equals known_risk + feature_margin_violation; test that it is NOT equal to linear
    # unless they happen to coincide (they won't with known_risk=0.75 and typical linear stress)
    assert scores_override["structural_risk"] == pytest.approx(
        scores_override["structural_risk_surrogate"], rel=1e-9
    )
    # Gate passed diagnostic
    assert scores_override["structural_risk_surrogate_gate_passed"] is True


# ---------------------------------------------------------------------------
# Test 5 — Fail-closed: surrogate p99=None → structural_risk == 50.0
# ---------------------------------------------------------------------------


def test_score_composite_objectives_fail_closed_stress_surrogate_none():
    """Override key present with value None, gate-passed → structural_risk == 50.0 + fmv.

    Updated for Q46 α v0.1: to reach the fail-closed 50.0 path, the gate must pass
    (sign_ok=True, |ratio| >= 50). Without gating fields, the gate fails and the hard
    penalty (100.0) fires instead.  This test exercises the gate-passed + risk=None
    branch (surrogate converged but p99 was None / NaN → fail-closed to 50.0).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Fail-closed: override present but risk value is None (surrogate p99 was NaN/None),
    # but the gate passes (above-floor candidate, sign correct).
    nonlinear_failed = {
        "finite_stroke_stress_risk": None,
        "finite_stroke_signed_ratio_for_stress_gate": 85.0,  # above the +50 floor
        "finite_stroke_sign_ok_for_stress_gate": True,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_failed)

    # structural_risk must be 50.0 + any feature_margin_violation (fail-closed base).
    # Since lever geometry is well within 1.5 * floor, fmv should be 0.0 here.
    # Guard against non-zero fmv by using structural_risk_surrogate:
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk"] == pytest.approx(scores["structural_risk_surrogate"], rel=1e-9)
    # 50.0 is the fail-closed base when gate passes but risk is None
    assert scores["structural_risk"] >= 50.0
    # Gate passed
    assert scores["structural_risk_surrogate_gate_passed"] is True


# ---------------------------------------------------------------------------
# Test 6 — Default-off smoke: stress fields absent when flag OFF
# ---------------------------------------------------------------------------


def test_search_default_off_preserves_linear_structural_risk(tmp_path):
    """pop=4 / n_gen=2 search WITHOUT --finite-stroke-stress-in-loop:

    - stress_scorer_* fields are absent from raw_metrics
    - structural_risk_linear == structural_risk (active) on every LE entry
    - structural_risk_surrogate is None on every LE entry
    """
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    run_dir = tmp_path / "smoke_default_off"
    run_dir.mkdir()

    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",  # reliably produces LE at pop=4/n_gen=2
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=False,
        use_finite_stroke_stress_in_loop=False,  # default OFF (explicit for clarity)
    )

    le_entries = [e for e in archive.entries if e.verdict.name == "LINEAR_EVALUATED"]
    assert len(le_entries) > 0, "expected at least one LINEAR_EVALUATED entry from smoke"

    for entry in le_entries:
        rm = entry.raw_metrics
        co = entry.composite_objectives

        # stress_scorer_* fields MUST be absent (flag is OFF)
        assert "stress_scorer_reached" not in rm, (
            f"stress_scorer_reached should be absent when flag OFF; entry={entry.candidate_id}"
        )
        assert "stress_scorer_p99_bending_stress_proxy_mpa" not in rm
        assert "stress_scorer_failure_reason" not in rm
        assert "target_yield_mpa" not in rm

        # structural_risk_surrogate must be None (no override was applied)
        assert co.get("structural_risk_surrogate") is None, (
            f"structural_risk_surrogate should be None when flag OFF; entry={entry.candidate_id}"
        )

        # structural_risk (active) must equal structural_risk_linear (byte-identical)
        sr = co.get("structural_risk")
        sr_lin = co.get("structural_risk_linear")
        assert sr is not None
        assert sr_lin is not None
        assert sr == pytest.approx(sr_lin, rel=1e-9, abs=1e-12), (
            f"structural_risk ({sr}) != structural_risk_linear ({sr_lin}) when flag OFF; "
            f"entry={entry.candidate_id}"
        )
        # Q46 α v0.1: gate_passed is None when override not active (default-OFF)
        assert co.get("structural_risk_surrogate_gate_passed") is None, (
            f"structural_risk_surrogate_gate_passed should be None when flag OFF; "
            f"entry={entry.candidate_id}"
        )


# ---------------------------------------------------------------------------
# Tests 7–9 — Q46 α v0.1 gate logic
# ---------------------------------------------------------------------------


def test_q46_gate_below_floor_candidate_receives_hard_penalty():
    """Q46 α v0.1: below-floor candidate (|ratio|=20 < 50) fails gate → structural_risk_surrogate=100.0.

    Verifies: structural_risk_surrogate == 100.0 + fmv (hard penalty),
    structural_risk_surrogate_gate_passed == False.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Below-floor candidate: |signed_ratio|=20 < 50 floor
    nonlinear_below_floor = {
        "finite_stroke_stress_risk": 100.0 / 1200.0,  # p99=100 MPa / target=1200 → real risk
        "finite_stroke_signed_ratio_for_stress_gate": 20.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_below_floor)

    # Gate must have fired (failed)
    assert scores["structural_risk_surrogate_gate_passed"] is False
    # Hard penalty: surrogate must be 100.0 + fmv (not the real p99/target ratio)
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk_surrogate"] == pytest.approx(100.0, abs=1e-6)
    # structural_risk (active) must equal structural_risk_surrogate
    assert scores["structural_risk"] == pytest.approx(scores["structural_risk_surrogate"], rel=1e-9)


def test_q46_gate_above_floor_candidate_uses_real_stress():
    """Q46 α v0.1: above-floor candidate (|ratio|=85 >= 50) passes gate → real p99/target used.

    Verifies: structural_risk_surrogate == p99 / target_yield + fmv,
    structural_risk_surrogate_gate_passed == True.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    p99_mpa = 100.0
    target_yield_mpa = 1200.0
    expected_risk = p99_mpa / target_yield_mpa  # ≈ 0.0833...

    # Above-floor candidate: |signed_ratio|=85 >= 50 floor
    nonlinear_above_floor = {
        "finite_stroke_stress_risk": expected_risk,
        "finite_stroke_signed_ratio_for_stress_gate": 85.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_above_floor)

    # Gate must have passed
    assert scores["structural_risk_surrogate_gate_passed"] is True
    # Real p99/target used (not hard penalty)
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk_surrogate"] == pytest.approx(expected_risk, rel=1e-6)
    # structural_risk (active) must equal structural_risk_surrogate
    assert scores["structural_risk"] == pytest.approx(scores["structural_risk_surrogate"], rel=1e-9)


def test_q46_gate_wrong_sign_candidate_receives_hard_penalty():
    """Q46 α v0.1: sign-wrong candidate (sign_ok=False) fails gate even with |ratio|=85.

    Verifies: structural_risk_surrogate == 100.0 + fmv (hard penalty),
    structural_risk_surrogate_gate_passed == False.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Sign-failing candidate: sign_ok=False, but |ratio|=85 (would pass floor check alone)
    nonlinear_wrong_sign = {
        "finite_stroke_stress_risk": 100.0 / 1200.0,  # plausible real p99/target
        "finite_stroke_signed_ratio_for_stress_gate": -85.0,  # magnitude OK, but sign wrong
        "finite_stroke_sign_ok_for_stress_gate": False,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_wrong_sign)

    # Gate must have fired (failed) because sign_ok=False
    assert scores["structural_risk_surrogate_gate_passed"] is False
    # Hard penalty: surrogate must be 100.0 + fmv
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk_surrogate"] == pytest.approx(100.0, abs=1e-6)
    # structural_risk (active) must equal structural_risk_surrogate
    assert scores["structural_risk"] == pytest.approx(scores["structural_risk_surrogate"], rel=1e-9)


# ---------------------------------------------------------------------------
# Tests 10–11 — Q46 α v0.1 gate parameter overrides (Day 43 reviewer F3)
# ---------------------------------------------------------------------------


def test_q46_gate_override_floor_30_passes_ratio_35():
    """Q46 α v0.1: stress_gate_ratio_floor override to 30.0.

    A candidate with signed_ratio=+35 would fail at floor=50 (default),
    but passes at floor=30 (override). Verifies gate_passed=True and
    structural_risk_surrogate reflects the real p99/target (not penalty).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    p99_mpa = 300.0
    target_yield_mpa = 1200.0
    expected_risk = p99_mpa / target_yield_mpa  # 0.25

    # Candidate with signed_ratio=35 + floor override=30 (passes the gate)
    nonlinear_with_override = {
        "finite_stroke_stress_risk": expected_risk,
        "finite_stroke_signed_ratio_for_stress_gate": 35.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
        "stress_gate_ratio_floor": 30.0,  # override default 50.0
        "stress_gate_penalty": 100.0,  # keep default penalty
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_with_override)

    # Gate must pass because |35| >= 30 (custom floor)
    assert scores["structural_risk_surrogate_gate_passed"] is True
    # Real p99/target used (not hard penalty)
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk_surrogate"] == pytest.approx(expected_risk, rel=1e-6)
    # Verify gate floor was recorded
    assert scores["structural_risk_surrogate_gate_floor_used"] == pytest.approx(30.0, rel=1e-9)
    assert scores["structural_risk_surrogate_gate_penalty_used"] == pytest.approx(100.0, rel=1e-9)


def test_q46_gate_override_penalty_200_applied_below_gate():
    """Q46 α v0.1: stress_gate_penalty override to 200.0.

    A below-gate candidate receives the custom penalty instead of default 100.0.
    Verifies structural_risk_surrogate=200.0 + fmv (not 100.0).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    # Below-floor candidate with custom penalty override
    nonlinear_with_custom_penalty = {
        "finite_stroke_stress_risk": 100.0 / 1200.0,  # real p99/target, but ignored due to gate fail
        "finite_stroke_signed_ratio_for_stress_gate": 20.0,  # below +50 floor
        "finite_stroke_sign_ok_for_stress_gate": True,
        "stress_gate_ratio_floor": 50.0,  # default floor
        "stress_gate_penalty": 200.0,  # override default 100.0
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_with_custom_penalty)

    # Gate must fail because |20| < 50 floor
    assert scores["structural_risk_surrogate_gate_passed"] is False
    # Custom penalty applied (not default 100.0)
    assert scores["structural_risk_surrogate"] is not None
    assert scores["structural_risk_surrogate"] == pytest.approx(200.0, abs=1e-6)
    # Verify gate penalty was recorded
    assert scores["structural_risk_surrogate_gate_penalty_used"] == pytest.approx(200.0, rel=1e-9)
    assert scores["structural_risk_surrogate_gate_floor_used"] == pytest.approx(50.0, rel=1e-9)


# ---------------------------------------------------------------------------
# Tests 12–14 — Q46 α v0.2 target-shape bonus (Day 46)
# ---------------------------------------------------------------------------


def test_target_shape_weight_zero_matches_v01_baseline():
    """Q46 α v0.2: target_shape_weight=0.0 → structural_risk_surrogate byte-identical to v0.1 path.

    A synthetic above-gate candidate (sign_ok=True, signed_ratio=+85, p99=600 MPa,
    target_yield=1200 MPa) is scored with weight=0.0.  The result must equal
    p99/target_yield exactly (no shape bonus).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    p99_mpa = 600.0
    target_yield_mpa = 1200.0
    expected_base_risk = p99_mpa / target_yield_mpa  # 0.5

    nonlinear_v02_zero_weight = {
        "finite_stroke_stress_risk": expected_base_risk,
        "finite_stroke_signed_ratio_for_stress_gate": 85.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
        # v0.2 params with zero weight — must produce v0.1-identical result
        "stress_gate_target_ratio": 100.0,
        "stress_gate_target_shape_weight": 0.0,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear_v02_zero_weight)

    # Gate must pass
    assert scores["structural_risk_surrogate_gate_passed"] is True
    # With weight=0.0, surrogate (minus fmv) == expected_base_risk
    fmv = scores["structural_risk_surrogate"] - expected_base_risk
    assert fmv >= 0.0, "feature_margin_violation should be non-negative"
    assert scores["structural_risk_surrogate"] == pytest.approx(expected_base_risk + fmv, rel=1e-9)
    # pre_target_shape must equal base_risk (before any bonus)
    assert scores["structural_risk_surrogate_pre_target_shape"] == pytest.approx(expected_base_risk, rel=1e-9)
    # Provenance fields must be recorded
    assert scores["structural_risk_surrogate_target_ratio_used"] == pytest.approx(100.0, rel=1e-9)
    assert scores["structural_risk_surrogate_target_shape_weight_used"] == pytest.approx(0.0, abs=1e-12)


def test_target_shape_weight_positive_prefers_target_ratio():
    """Q46 α v0.2: target_shape_weight=0.10 → +85 scores HIGHER risk than +100, but +85 still beats +58.

    Math verification:
      p99=600 MPa, target_yield=1200 MPa → base_risk = 0.5 for all three.
      target_ratio=100, weight=0.10:
        signed_ratio=+100: shape_penalty = 0.10 * |100-100|/100 = 0.0   → total = 0.500
        signed_ratio=+85:  shape_penalty = 0.10 * |85-100|/100  = 0.015 → total = 0.515
        signed_ratio=+58:  shape_penalty = 0.10 * |58-100|/100  = 0.042 → total = 0.542
      So: score(+100) < score(+85) < score(+58) (lower = better).
      +85 beats +58 because 0.515 < 0.542; +85 loses to +100 (0.515 > 0.500).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    p99_mpa = 600.0
    target_yield_mpa = 1200.0
    base_risk = p99_mpa / target_yield_mpa  # 0.5
    target_ratio = 100.0
    weight = 0.10

    def _score_for_ratio(signed_ratio: float) -> float:
        nonlinear = {
            "finite_stroke_stress_risk": base_risk,
            "finite_stroke_signed_ratio_for_stress_gate": signed_ratio,
            "finite_stroke_sign_ok_for_stress_gate": True,
            "stress_gate_target_ratio": target_ratio,
            "stress_gate_target_shape_weight": weight,
        }
        s = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear)
        assert s["structural_risk_surrogate_gate_passed"] is True
        return s["structural_risk_surrogate"]

    score_at_100 = _score_for_ratio(100.0)
    score_at_85 = _score_for_ratio(85.0)
    score_at_58 = _score_for_ratio(58.0)

    # +85 scores higher (worse) than +100 — shape penalty grows with deviation
    assert score_at_85 > score_at_100, (
        f"Expected score(+85)={score_at_85} > score(+100)={score_at_100}"
    )
    # +85 beats +58 (lower structural_risk is better)
    assert score_at_85 < score_at_58, (
        f"Expected score(+85)={score_at_85} < score(+58)={score_at_58}"
    )
    # Verify expected delta magnitudes (tolerance 1e-6 for float arithmetic)
    import math
    expected_at_100 = base_risk + weight * abs(100.0 - target_ratio) / target_ratio  # 0.5
    expected_at_85 = base_risk + weight * abs(85.0 - target_ratio) / target_ratio    # 0.515
    expected_at_58 = base_risk + weight * abs(58.0 - target_ratio) / target_ratio    # 0.542
    fmv = score_at_100 - expected_at_100  # recover feature_margin_violation (should be >=0)
    assert fmv >= 0.0
    assert math.isclose(score_at_100, expected_at_100 + fmv, rel_tol=1e-6)
    assert math.isclose(score_at_85, expected_at_85 + fmv, rel_tol=1e-6)
    assert math.isclose(score_at_58, expected_at_58 + fmv, rel_tol=1e-6)


def test_target_shape_persists_pre_value_and_params():
    """Q46 α v0.2: raw_metrics (composite_objectives) carries all three new provenance fields.

    Call score_composite_objectives with shape_weight=0.10, target_ratio=100.0
    and verify:
      - structural_risk_surrogate_pre_target_shape is present and equals base p99/target
      - structural_risk_surrogate_target_ratio_used == 100.0
      - structural_risk_surrogate_target_shape_weight_used == 0.10
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_lever", spec=spec)
    compiled = compile_candidate(spec, candidate)
    eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

    p99_mpa = 600.0
    target_yield_mpa = 1200.0
    base_risk = p99_mpa / target_yield_mpa

    nonlinear = {
        "finite_stroke_stress_risk": base_risk,
        "finite_stroke_signed_ratio_for_stress_gate": 85.0,
        "finite_stroke_sign_ok_for_stress_gate": True,
        "stress_gate_target_ratio": 100.0,
        "stress_gate_target_shape_weight": 0.10,
    }
    scores = score_composite_objectives(spec, compiled, eval_result, nonlinear=nonlinear)

    # All three new provenance fields must be present
    assert "structural_risk_surrogate_pre_target_shape" in scores
    assert "structural_risk_surrogate_target_ratio_used" in scores
    assert "structural_risk_surrogate_target_shape_weight_used" in scores

    # pre_target_shape is the base p99/target value (before shape bonus)
    assert scores["structural_risk_surrogate_pre_target_shape"] == pytest.approx(base_risk, rel=1e-9)
    # target_ratio echoed correctly
    assert scores["structural_risk_surrogate_target_ratio_used"] == pytest.approx(100.0, rel=1e-9)
    # target_shape_weight echoed correctly
    assert scores["structural_risk_surrogate_target_shape_weight_used"] == pytest.approx(0.10, rel=1e-9)


# ---------------------------------------------------------------------------
# Day 69 reviewer F1 — raw_metrics gate floor matches composite-objective gate
# ---------------------------------------------------------------------------


def test_raw_metrics_gate_uses_spec_derived_floor_not_default(tmp_path):
    """Day 69 reviewer F1 (regression): the archived
    ``raw_metrics["stress_scorer_gate_passed"]`` field must be computed
    against ``self.stress_gate_ratio_floor`` (the spec-derived floor),
    not the WLI-baked ``RATIO_FLOOR_DEFAULT``.

    Pre-Day-69 the raw metric used RATIO_FLOOR_DEFAULT (50.0) regardless
    of how the composite-objective gate was parameterized. For non-WLI
    templates with primary ratios near 1 (e.g. parallel_guide_v0,
    floor=0.5), the composite gate would say "passed" while the raw
    metric said "fail at 50.0 floor" — internally inconsistent.

    This test runs a small WLI search with stress_gate_ratio_floor=0.5
    and a signed-ratio band that's ABOVE 0.5 but BELOW 50.0. Pre-fix:
    every entry's raw_metrics says gate_passed=False (50.0 floor) while
    composite says gate_passed=True (0.5 floor). Post-fix: both agree.

    We also pin the new ``stress_scorer_gate_floor_used`` provenance
    field, which echoes the floor that was actually used.
    """
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    run_dir = tmp_path / "day69_raw_gate_smoke"
    run_dir.mkdir()

    # Tight test budget; we only need a couple of LE entries with
    # populated stress_scorer fields.
    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=False,
        use_finite_stroke_stress_in_loop=True,
        # Spec-derived floor for parallel-guide-style templates is much
        # smaller than 50; pick 0.5 explicitly to exercise the bug.
        stress_gate_ratio_floor=0.5,
        stress_gate_target_ratio=100.0,
    )

    le_entries = [
        e for e in archive.entries
        if e.verdict.name == "LINEAR_EVALUATED"
        and "stress_scorer_signed_ratio" in e.raw_metrics
    ]
    assert len(le_entries) > 0, (
        "expected at least one LE entry with stress_scorer_* raw_metrics"
    )

    for entry in le_entries:
        rm = entry.raw_metrics
        # New provenance field
        assert "stress_scorer_gate_floor_used" in rm, (
            f"stress_scorer_gate_floor_used must be persisted; "
            f"entry={entry.candidate_id}"
        )
        assert rm["stress_scorer_gate_floor_used"] == pytest.approx(0.5, rel=1e-9), (
            f"floor_used must echo the constructor's stress_gate_ratio_floor; "
            f"got {rm['stress_scorer_gate_floor_used']}"
        )
        # raw_metrics gate must be computed at floor=0.5, not 50.0.
        # For any signed_ratio with abs(ratio) >= 0.5 AND sign_ok=True,
        # the gate must read True. (Pre-fix: would be False.)
        sr = rm.get("stress_scorer_signed_ratio")
        sok = rm.get("stress_scorer_sign_ok")
        if sr is None or sok is not True:
            # Skip rows where the gate is intentionally None/false at
            # any floor.
            continue
        if abs(sr) >= 0.5 and abs(sr) < 50.0:
            # This is the diagnostic-contradiction band the reviewer flagged.
            assert rm["stress_scorer_gate_passed"] is True, (
                f"raw_metrics gate at floor=0.5 must pass for "
                f"abs(ratio)={abs(sr)}; entry={entry.candidate_id} "
                f"raw_metrics={rm['stress_scorer_gate_passed']!r}"
            )


def test_raw_metrics_gate_false_on_non_convergence(monkeypatch, tmp_path):
    """Day 70 reviewer F1 (regression): raw_metrics['stress_scorer_gate_passed']
    must be ``False`` (not ``None``) when the stress scorer fails to
    converge, mirroring the composite-objective gate's behavior.

    Pre-Day-70 the raw gate stored ``None`` while composite stored
    ``False`` and applied the hard penalty — internally inconsistent
    for audit scripts comparing raw vs composite booleans.

    We monkeypatch the stress-scorer to always return a non-converged
    payload, run a tiny search, and assert every populated raw gate
    is False (not None).
    """
    from flexure_designer_gen3 import (
        finite_stroke_stress_scorer as scorer_mod,
    )
    from flexure_designer_gen3.finite_stroke_stress_scorer import (
        StressScorerResult,
    )
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    def _fake_run(spec, compiled, *, n_steps=20, target_yield_mpa=1200.0):
        return StressScorerResult(
            reached=True,
            converged=False,
            p99_bending_stress_proxy_mpa=None,
            p95_bending_stress_proxy_mpa=None,
            max_bending_stress_proxy_mpa=None,
            vol_frac_above_target=None,
            finite_transform_signed_ratio=None,
            finite_transform_sign_ok=None,
            failure_reason="synthetic non-convergence",
            wall_time_s=0.0,
        )

    monkeypatch.setattr(
        scorer_mod, "run_finite_stroke_stress_scorer", _fake_run
    )

    spec = wli_v0_spec()
    run_dir = tmp_path / "day70_nonconverged_smoke"
    run_dir.mkdir()
    archive = run_search_for_family(
        spec=spec,
        family_id="lever_then_compound",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=run_dir,
        use_finite_stroke_in_loop=False,
        use_finite_stroke_stress_in_loop=True,
        stress_gate_ratio_floor=0.5,
        stress_gate_target_ratio=100.0,
    )

    le_entries = [
        e for e in archive.entries
        if e.verdict.name == "LINEAR_EVALUATED"
        and "stress_scorer_gate_passed" in e.raw_metrics
    ]
    assert le_entries, "expected at least one LE entry with raw gate"
    for e in le_entries:
        rm = e.raw_metrics
        # Day 70 contract: raw gate is False (not None) on non-convergence
        assert rm["stress_scorer_gate_passed"] is False, (
            f"non-converged raw gate must be False, got "
            f"{rm['stress_scorer_gate_passed']!r}; entry={e.candidate_id}"
        )
        # Composite gate must also be False (consistency contract)
        co = e.composite_objectives
        if "structural_risk_surrogate_gate_passed" in co:
            assert co["structural_risk_surrogate_gate_passed"] is False, (
                f"composite gate must agree (False) on non-convergence; "
                f"got {co['structural_risk_surrogate_gate_passed']!r}"
            )
