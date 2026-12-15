"""Tests for scripts/check_family_viability.py.

Three tests:

1. test_viability_parallel_guide_v0_returns_viable
   Integration: runs the gate on flexure_designer_gen3.parallel_guide_v0
   via main(). Asserts verdict == "VIABLE" (parallel_guide is a
   production-credible 1:1 family; default genome should sit well inside
   the 2x viability band around target R=1.0).

2. test_viability_bridge_compound_v1_returns_unsupported
   Integration: runs the gate on flexure_designer_gen3.bridge_compound_v1
   via main(). Asserts verdict == "UNSUPPORTED" (M5-v1-2.5 already proved
   that the default geometry achieves |R|≈1.0 while the spec declares
   target R=0.5, placing it outside the [0.25, 1.0] 2x band).

3. test_viability_verdict_function_inconclusive_on_non_converged
   Unit test of _viability_verdict() with converged=False. Asserts
   verdict == "INCONCLUSIVE". Fast (no physics).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


@pytest.fixture
def viability_module(monkeypatch):
    """Import scripts/check_family_viability.py as a module.

    Mirrors the audit_canonical_pool_cli test pattern: prepend scripts/
    to sys.path, clear any prior import, then import fresh.
    """
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    if "check_family_viability" in sys.modules:
        del sys.modules["check_family_viability"]
    import check_family_viability  # noqa: F401
    return check_family_viability


@pytest.mark.slow
def test_viability_parallel_guide_v0_returns_viable(viability_module, monkeypatch, tmp_path):
    """parallel_guide_v0 default candidate must score VIABLE (exit 0).

    Target R=1.0, viability band [0.5, 2.0] at 2x multiplier.
    The default composite (build_composite_candidate('parallel_guide', spec))
    produces a 1:1 kinematic relationship well within this band.
    """
    out_json = tmp_path / "viability_pg.json"
    monkeypatch.setattr(
        sys, "argv",
        [
            "check_family_viability.py",
            "--spec-module", "flexure_designer_gen3.parallel_guide_v0",
            "--viability-multiplier", "2.0",
            "--n-steps", "20",
            "--json", str(out_json),
        ],
    )
    exit_code = viability_module.main()
    assert exit_code == 0, f"Expected exit 0 (VIABLE) but got {exit_code}"

    # Also verify the artifact
    import json
    artifact = json.loads(out_json.read_text())
    assert artifact["verdict"] == "VIABLE", (
        f"Expected VIABLE; got {artifact['verdict']!r}. "
        f"Rationale: {artifact.get('rationale')}"
    )


@pytest.mark.slow
def test_viability_bridge_compound_v1_returns_unsupported(viability_module, monkeypatch, tmp_path):
    """bridge_compound_v1 default candidate must score UNSUPPORTED (exit 1).

    Target R=0.5 (spec declaration), viability band [0.25, 1.0] at 2x.
    M5-v1-2.5 established that the default geometry achieves |R|≈1.0,
    which sits outside the upper bound of 1.0 (exclusive at the
    boundary; surrogate sign_ok or ratio-outside-band produces UNSUPPORTED).
    """
    out_json = tmp_path / "viability_bcv1.json"
    monkeypatch.setattr(
        sys, "argv",
        [
            "check_family_viability.py",
            "--spec-module", "flexure_designer_gen3.bridge_compound_v1",
            "--viability-multiplier", "2.0",
            "--n-steps", "20",
            "--json", str(out_json),
        ],
    )
    exit_code = viability_module.main()
    assert exit_code == 1, f"Expected exit 1 (UNSUPPORTED) but got {exit_code}"

    import json
    artifact = json.loads(out_json.read_text())
    assert artifact["verdict"] == "UNSUPPORTED", (
        f"Expected UNSUPPORTED; got {artifact['verdict']!r}. "
        f"Rationale: {artifact.get('rationale')}"
    )


def test_viability_verdict_function_inconclusive_on_non_converged(viability_module):
    """_viability_verdict with converged=False returns INCONCLUSIVE.

    This is a pure unit test of the helper — no physics, no imports beyond
    the script itself.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=False,
        signed_ratio=1.0,
        sign_ok=True,
        target_R=1.0,
        multiplier=2.0,
    )
    assert verdict == "INCONCLUSIVE"
    assert "converge" in rationale.lower()


# Reviewer F1 (2026-05-15 mechanism-family-workbench-reframe packet):
# the bare multiplicative band admits R≈1.0 against target_R=0.5 because
# 1.0 sits inside [0.25, 1.0]. Add a near-unity-bypass veto that rejects
# R≈1.0 when the target is meaningfully non-unity.


def test_viability_verdict_near_unity_bypass_target_05_R_exactly_one(viability_module):
    """target_R=0.5, signed_ratio=1.0 MUST return UNSUPPORTED (near-unity bypass).

    Without the veto, |R|=1.0 sits at the upper bound of the broad band
    [0.25, 1.0] for target 0.5 — the M5 v1 P-α failure mode would slip
    through. The bypass veto rejects it explicitly.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=1.0,
        sign_ok=True,
        target_R=0.5,
        multiplier=2.0,
    )
    assert verdict == "UNSUPPORTED", (
        f"target_R=0.5 with achieved R=1.0 must be UNSUPPORTED via the "
        f"near-unity-bypass veto; got {verdict!r}. Rationale: {rationale!r}"
    )
    assert "near-unity" in rationale.lower() or "bypass" in rationale.lower()


def test_viability_verdict_near_unity_bypass_target_05_R_just_under_one(viability_module):
    """target_R=0.5, signed_ratio=0.999 MUST return UNSUPPORTED.

    The reviewer's specific concern: a small solver/noise drift to |R|=0.999
    on a non-amplifying topology should not authorize search. With the veto,
    any |R| within ±0.1 of 1.0 fails when the target is non-unity.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=0.999,
        sign_ok=True,
        target_R=0.5,
        multiplier=2.0,
    )
    assert verdict == "UNSUPPORTED", (
        f"target_R=0.5 with achieved R=0.999 must be UNSUPPORTED via the "
        f"near-unity-bypass veto; got {verdict!r}. Rationale: {rationale!r}"
    )


def test_viability_verdict_near_unity_check_moot_when_target_near_unity(viability_module):
    """target_R=1.0 (parallel_guide-class), signed_ratio=1.001 MUST stay VIABLE.

    The bypass check is moot for 1:1 families — R≈1.0 is the *intended*
    result. The veto must not over-trigger on production-credible
    near-unity families.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=1.001,
        sign_ok=True,
        target_R=1.0,
        multiplier=2.0,
    )
    assert verdict == "VIABLE", (
        f"target_R=1.0 (1:1 family) with achieved R=1.001 must be VIABLE; "
        f"got {verdict!r}. Rationale: {rationale!r}. The near-unity-bypass "
        f"check must not over-trigger on 1:1 families."
    )


def test_viability_verdict_amplifier_band_check_unchanged(viability_module):
    """Sanity: target_R=0.5, signed_ratio=0.48 (near target) stays VIABLE.

    Confirms the bypass veto doesn't accidentally over-trigger on a real
    near-target achievement.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=0.48,
        sign_ok=True,
        target_R=0.5,
        multiplier=2.0,
    )
    assert verdict == "VIABLE", (
        f"target_R=0.5 with achieved R=0.48 (near target) must be VIABLE; "
        f"got {verdict!r}. Rationale: {rationale!r}"
    )


# Reviewer F3 (2026-05-15 recheck packet): --family-id flag tests.


def test_viability_multi_composite_module_requires_family_id(
    viability_module, monkeypatch, capsys
):
    """wli_v0 enables 5 composites; calling without --family-id must exit 2.

    The error message must mention the multi-composite situation so it's
    actionable for the caller.
    """
    monkeypatch.setattr(
        sys, "argv",
        [
            "check_family_viability.py",
            "--spec-module", "flexure_designer_gen3.wli_v0",
            # --family-id intentionally omitted
        ],
    )
    exit_code = viability_module.main()
    assert exit_code == 2, (
        f"Expected exit 2 (multi-composite without --family-id) but got {exit_code}"
    )
    captured = capsys.readouterr()
    err_text = captured.err + captured.out
    # Error message should mention the multi-composite issue.
    assert any(
        keyword in err_text.lower()
        for keyword in ("enables", "composites", "multi", "family-id", "--family-id")
    ), (
        f"Expected an error message mentioning multi-composite constraint; "
        f"got stderr={captured.err!r} stdout={captured.out!r}"
    )


@pytest.mark.slow
def test_viability_multi_composite_module_with_family_id_succeeds(
    viability_module, monkeypatch, tmp_path
):
    """wli_v0 + --family-id lever_then_lever must run without CLI-selection error.

    The point of this test is that --family-id correctly routes to the named
    family. Exit code 0/1/2 is acceptable (the result depends on the
    default-genome kinematics, which is UNSUPPORTED for lever_then_lever at
    the 100:1 target — but that's a physics verdict, not a CLI error).
    The artifact must record family_id == 'lever_then_lever'.
    """
    out_json = tmp_path / "viability_wli_ltl.json"
    monkeypatch.setattr(
        sys, "argv",
        [
            "check_family_viability.py",
            "--spec-module", "flexure_designer_gen3.wli_v0",
            "--family-id", "lever_then_lever",
            "--n-steps", "20",
            "--json", str(out_json),
        ],
    )
    exit_code = viability_module.main()
    # Any physics-based exit code is acceptable; 2 from CLI error is not acceptable.
    # (Exit 2 is INCONCLUSIVE / compile-error; we expect either 0 VIABLE or 1 UNSUPPORTED.)
    assert exit_code in (0, 1), (
        f"Expected exit 0 or 1 (physics verdict, not CLI error) but got {exit_code}"
    )
    import json
    artifact = json.loads(out_json.read_text())
    assert artifact.get("family_id") == "lever_then_lever", (
        f"Expected family_id='lever_then_lever' in artifact; got {artifact.get('family_id')!r}"
    )


# Reviewer F2 (2026-05-15 algorithm-workbench-m2 packet): P2.2 + P2.3.


def test_viability_verdict_inconclusive_on_sign_ok_none(viability_module):
    """_viability_verdict with sign_ok=None must return INCONCLUSIVE.

    A scorer that does not compute a sign verdict (None) cannot confirm
    the kinematic direction is correct. The gate should refuse to call
    VIABLE on missing evidence, returning INCONCLUSIVE instead.
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=0.5,
        sign_ok=None,
        target_R=0.5,
        multiplier=2.0,
    )
    assert verdict == "INCONCLUSIVE", (
        f"sign_ok=None must produce INCONCLUSIVE; got {verdict!r}. "
        f"Rationale: {rationale!r}"
    )
    assert "missing" in rationale.lower() or "none" in rationale.lower(), (
        f"Rationale should mention missing sign verdict; got {rationale!r}"
    )


def test_viability_verdict_unsupported_on_sign_ok_false(viability_module):
    """_viability_verdict with sign_ok=False must return UNSUPPORTED.

    A converged candidate that achieves the WRONG sign is positive evidence
    that the family does not encode the requested kinematic transform.
    This is distinct from sign_ok=None (missing evidence → INCONCLUSIVE).

    Reviewer finding 2026-05-15 problem-first-ui packet P2.2: commit 5e0bd3e
    collapsed both cases to INCONCLUSIVE; this test restores the three-way
    split (True → continue, False → UNSUPPORTED, None → INCONCLUSIVE).
    """
    verdict, rationale = viability_module._viability_verdict(
        reached=True,
        converged=True,
        signed_ratio=0.5,
        sign_ok=False,
        target_R=0.5,
        multiplier=2.0,
    )
    assert verdict == "UNSUPPORTED", (
        f"sign_ok=False must produce UNSUPPORTED; got {verdict!r}. "
        f"Rationale: {rationale!r}"
    )
    assert "sign" in rationale.lower() or "opposite" in rationale.lower(), (
        f"Rationale should mention sign mismatch; got {rationale!r}"
    )


def test_viability_artifact_strict_json_no_nan(viability_module, tmp_path):
    """Artifact written with a NaN surrogate field must parse as strict JSON.

    Synthesizes a verdict dict containing float('nan') via a monkeypatched
    run_finite_stroke_surrogate, writes via main(), and confirms the output
    file parses cleanly with json.loads (no NaN literals).
    """
    import json
    import sys
    from unittest.mock import patch, MagicMock

    out_json = tmp_path / "viability_nan_test.json"

    fake_result = MagicMock()
    fake_result.reached = True
    fake_result.converged = True
    fake_result.n_steps_used = 20
    fake_result.wall_time_s = 0.1
    fake_result.finite_transform_signed_ratio = float("nan")
    fake_result.finite_transform_sign_ok = None
    fake_result.bending_stress_proxy_in_plane_mpa = float("nan")
    fake_result.q35_unwrapped_warn = False
    fake_result.max_abs_element_rotation_rad = float("nan")
    fake_result.arc_error_to_stroke_ratio = float("nan")

    sys_argv_patch = [
        "check_family_viability.py",
        "--spec-module", "flexure_designer_gen3.parallel_guide_v0",
        "--viability-multiplier", "2.0",
        "--n-steps", "20",
        "--json", str(out_json),
    ]

    with patch.object(sys, "argv", sys_argv_patch):
        with patch(
            "flexure_designer_gen3.finite_stroke_surrogate.run_finite_stroke_surrogate",
            return_value=fake_result,
        ):
            viability_module.main()

    raw = out_json.read_text()
    assert "NaN" not in raw, f"Literal NaN found in artifact JSON: {raw[:200]}"
    parsed = json.loads(raw)
    surrogate = parsed.get("surrogate", {})
    assert surrogate.get("signed_ratio") is None, (
        f"Expected null for NaN signed_ratio; got {surrogate.get('signed_ratio')!r}"
    )
