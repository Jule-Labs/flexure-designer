"""Tests for builder/tree_verify.py — P4 verify tier integration.

Coverage
--------
(a) verify_tree known-good recipe (depth-2 chained lever→guide ~3.3x amplifier):
    - tier == "verified"
    - verified_signed_ratio is finite and in a loose band of the ~|0.3| screen value
    - JSON round-trip survives json.dumps
    - warnings list may be non-empty (band warnings are OK)

(b) verify_records batch with one good tree + one forced-fail (monkeypatched):
    - batch survives; failed record has tier == "verify_failed" and verify_error set

(c) propose_screen_verify with FakeProposer (no API calls):
    - run_report.json written to artifacts_dir
    - schema_version == 1
    - candidates have both screen_* and verified_* fields

No network calls anywhere.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.tree import Leaf, Node, tree_to_dict
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec
from flexure_designer_gen3.builder.tree_verify import VerifyRecord, verify_records, verify_tree

# ---------------------------------------------------------------------------
# Shared params (mirror of test_tree.py / test_nest_search.py fixtures)
# ---------------------------------------------------------------------------

# The depth-2 chained lever→guide amplifier: measured ~3.3x (screen ratio ~0.3)
_LEVER_P = {"input_arm_mm": 8.0, "output_arm_mm": 24.0, "hinge_len_mm": 4.0, "hinge_t_mm": 0.5}
_GUIDE_Y_P = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0, "motion_axis": "y"}

_CHAINED_TREE = Node(
    op="nest_chained",
    outer=Leaf(kind="lever", params=_LEVER_P, label="lever"),
    inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="guide_y"),
    coupler_len_mm=6.0,
    coupler_t_mm=0.2,
)

# A fake ScreenRecord that approximates what the screen tier would produce for
# the above tree (screen ratio ~0.3, parasitic ~0.01, tilt ~2e-4).
_FAKE_SCREEN_RECORD = ScreenRecord(
    tree_dict=tree_to_dict(_CHAINED_TREE),
    verdict="pass",
    kill_reasons=[],
    ratio=0.30,
    signed_output="opposite",
    parasitic_frac=0.01,
    tilt_rad_per_mm=2e-4,
    buckling_load_factor=None,  # tension-dominated
    solve_ok=True,
)


# ---------------------------------------------------------------------------
# (a) verify_tree — known-good recipe
# ---------------------------------------------------------------------------

def test_verify_tree_known_good_tier_and_ratio():
    """verify_tree on the chained lever→guide tree: solve converges, ratio finite.

    The coupled FE solve at the default 20 steps is a ~seconds operation.

    The PRBM-chain-gain sign override (audit.py fix): the PRBM chain propagates
    the lever's declared inversion per-module, so kin["gain"] ≈ −3.  The coupled
    signed_ratio ≈ −0.335 (inverting). Their product is positive → sign_ok=True.
    The synthetic "same"-sign witness in lowering.py is bypassed for this chain.
    Consequently:
      - tier == "verified" (badge is audit-valid — sign check now passes)
      - verify_error is None (solver ran fine)
      - verified_converged == True
      - verified_signed_ratio ≈ −0.335 (finite, within ±0.1 of −0.335)
    """
    import math

    vr = verify_tree(_CHAINED_TREE, screen_record=_FAKE_SCREEN_RECORD)

    # verify_error must be None: the solver ran fine
    assert vr.verify_error is None, (
        f"verify_error should be None (solver ran fine), got: {vr.verify_error!r}"
    )

    # Tier is "verified" because badge is "audit-valid" (PRBM gain sign override)
    assert vr.tier == "verified", (
        f"Expected tier='verified' (PRBM gain sign override makes sign_ok=True), "
        f"got {vr.tier!r}.  badge={vr.badge!r}"
    )
    assert vr.badge == "audit-valid", (
        f"Expected badge='audit-valid', got {vr.badge!r}"
    )

    # The coupled solve must have converged
    assert vr.verified_converged is True, (
        f"verified_converged should be True (solver ran), got {vr.verified_converged!r}"
    )

    # verified_signed_ratio must be a finite number
    assert vr.verified_signed_ratio is not None, (
        "verified_signed_ratio should not be None: coupled solve converged"
    )
    assert math.isfinite(vr.verified_signed_ratio), (
        f"verified_signed_ratio={vr.verified_signed_ratio!r} is not finite"
    )

    # Loose band check: |signed_ratio| ≈ 0.3 for a ~3x amplifier
    abs_ratio = abs(vr.verified_signed_ratio)
    assert 0.1 <= abs_ratio <= 0.9, (
        f"|verified_signed_ratio|={abs_ratio:.4g} is outside the loose band [0.1, 0.9] "
        "for a ~3x amplifier.  This may indicate a solver or tier-labeling bug."
    )

    # signed_ratio must be negative (lever→guide chain is inverting)
    assert vr.verified_signed_ratio < 0, (
        f"verified_signed_ratio should be negative for inverting lever→guide chain, "
        f"got {vr.verified_signed_ratio:.4f}"
    )

    # Screen fields must be the values we supplied (not confused with verified fields)
    assert vr.screen_ratio == pytest.approx(0.30), (
        f"screen_ratio should be the value from ScreenRecord (0.30), got {vr.screen_ratio!r}"
    )

    # JSON round-trip must succeed
    d = vr.to_dict()
    serialized = json.dumps(d)  # must not raise
    loaded = json.loads(serialized)
    assert loaded["tier"] == "verified"
    assert loaded["badge"] == "audit-valid"
    assert "verified_signed_ratio" in loaded
    assert "screen_ratio" in loaded

    # verified_* and screen_* fields must be present and labeled correctly
    assert "screen_ratio" in d
    assert "verified_signed_ratio" in d
    assert "screen_parasitic_frac" in d
    assert "verified_parasitic_mm" in d

    # warnings may be non-empty (band warnings are data)
    assert isinstance(vr.warnings, list)

    # verify_wall_time_s should be a positive float (real FE call happened)
    assert vr.verify_wall_time_s is not None
    assert vr.verify_wall_time_s > 0.0


def test_verify_tree_tier_label_never_copies_screen_into_verified():
    """verified_signed_ratio must NEVER equal screen_ratio when both are finite.

    The screen ratio is |input/output| (unsigned); the coupled signed_ratio
    has a sign.  If they are equal it suggests a copy-paste bug.
    """
    import math
    vr = verify_tree(_CHAINED_TREE, screen_record=_FAKE_SCREEN_RECORD)
    if (vr.screen_ratio is not None
            and vr.verified_signed_ratio is not None
            and math.isfinite(vr.verified_signed_ratio)):
        # They should NOT be the same floating-point value for a real solve
        # (screen and verified are different fidelity tiers).
        # A strict equality check catches the copy-paste anti-pattern.
        assert vr.verified_signed_ratio != vr.screen_ratio, (
            "verified_signed_ratio == screen_ratio — looks like a tier-label copy bug. "
            "These values come from different fidelity tiers and must never be the same field."
        )


def test_verify_tree_without_screen_record():
    """verify_tree works when no screen_record is supplied (direct use case)."""
    vr = verify_tree(_CHAINED_TREE, screen_record=None)
    # screen fields should all be None
    assert vr.screen_ratio is None
    assert vr.screen_parasitic_frac is None
    assert vr.screen_tilt_rad_per_mm is None
    assert vr.screen_buckling_lf is None
    # verify fields should still be populated
    assert vr.badge in {"audit-valid", "audit-failed", "preview-valid", "failed", "placement-only", "verify_error"}


def test_verify_tree_json_serializable_keys():
    """Every field in VerifyRecord.to_dict() must round-trip through json."""
    vr = verify_tree(_CHAINED_TREE)
    d = vr.to_dict()
    # All field names follow the naming convention
    verify_keys = [k for k in d if k.startswith("verified_")]
    screen_keys = [k for k in d if k.startswith("screen_")]
    assert len(verify_keys) > 0, "No verified_* fields in VerifyRecord.to_dict()"
    assert len(screen_keys) > 0, "No screen_* fields in VerifyRecord.to_dict()"
    # Ensure no verify key accidentally equals a screen key (modulo prefix)
    verify_suffixes = {k[len("verified_"):] for k in verify_keys}
    screen_suffixes = {k[len("screen_"):] for k in screen_keys}
    # The suffixes should be different (different metrics at different tiers)
    # This is a naming-convention check, not a physics assertion
    overlap = verify_suffixes & screen_suffixes
    assert not overlap, (
        f"VerifyRecord has field(s) with identical suffix in both screen_* and verified_*: "
        f"{overlap}  — this indicates a possible tier-label confusion."
    )


# ---------------------------------------------------------------------------
# (b) verify_records batch — one good tree + one forced-fail
# ---------------------------------------------------------------------------

def test_verify_records_batch_survives_one_exception(monkeypatch):
    """verify_records batch: one good tree + audit_composition raises → batch survives.

    The failing tree gets tier='verify_failed' and verify_error set;
    the good tree (if it passes) is unaffected.
    """
    from flexure_designer_gen3.builder import audit as audit_mod

    call_count = [0]

    def _patched_audit(comp):
        call_count[0] += 1
        if call_count[0] == 1:
            # First call: raise to simulate a solver failure
            raise RuntimeError("Simulated solver failure")
        # Second call: run normally
        return audit_mod.audit_composition.__wrapped__(comp) if hasattr(
            audit_mod.audit_composition, "__wrapped__"
        ) else _original_audit(comp)

    _original_audit = audit_mod.audit_composition

    monkeypatch.setattr(audit_mod, "audit_composition", _patched_audit)
    # Also patch in the tree_verify module's import path
    from flexure_designer_gen3.builder import tree_verify as tv_mod
    monkeypatch.setattr(tv_mod, "audit_composition", _patched_audit)

    pairs = [
        (_CHAINED_TREE, _FAKE_SCREEN_RECORD),  # will be patched to raise
        (_CHAINED_TREE, _FAKE_SCREEN_RECORD),  # will run normally
    ]

    results = verify_records(pairs)

    assert len(results) == 2, f"Expected 2 records, got {len(results)}"

    # First record: forced failure
    failed = results[0]
    assert failed.tier == "verify_failed", (
        f"Expected tier='verify_failed' for forced exception, got {failed.tier!r}"
    )
    assert failed.verify_error is not None, (
        "verify_error should be set for the forced-failure record"
    )
    assert "Simulated solver failure" in failed.verify_error, (
        f"verify_error should mention the exception: {failed.verify_error!r}"
    )

    # Both records must be JSON-serializable
    for r in results:
        json.dumps(r.to_dict())  # must not raise


def test_verify_records_batch_artifacts_written(tmp_path):
    """verify_records writes NNN.json per candidate when artifacts_dir is given."""
    pairs = [(_CHAINED_TREE, _FAKE_SCREEN_RECORD)]
    results = verify_records(pairs, artifacts_dir=tmp_path)

    assert len(results) == 1
    artifact = tmp_path / "000.json"
    assert artifact.exists(), f"Expected 000.json in {tmp_path}"
    data = json.loads(artifact.read_text())
    assert "tier" in data
    assert "verified_signed_ratio" in data
    assert "screen_ratio" in data


def test_verify_records_empty_batch():
    """verify_records with empty input returns empty list without crashing."""
    results = verify_records([])
    assert results == []


# ---------------------------------------------------------------------------
# (c) propose_screen_verify — FakeProposer, no API calls
# ---------------------------------------------------------------------------

# Reuse FakeProposer pattern from test_proposer.py
from flexure_designer_gen3.builder.proposer import Proposer


class _FakeProposer(Proposer):
    """Deterministic proposer for tests — returns a single known-good tree dict."""

    def __init__(self, tree_dicts: list[dict[str, Any]]) -> None:
        self._dicts = tree_dicts
        self._called = 0

    def propose(
        self, goal: str, n: int, feedback: str | None, extra_guidance: str | None = None
    ) -> list[dict[str, Any]]:
        self._called += 1
        return self._dicts


def _make_chained_tree_dict() -> dict[str, Any]:
    return tree_to_dict(_CHAINED_TREE)


def test_propose_screen_verify_run_report_written(tmp_path):
    """propose_screen_verify writes run_report.json with schema_version 1.

    Uses FakeProposer → the known-good lever→guide tree passes the screen.
    The verify tier runs on the survivor; run_report.json is written.
    """
    fake = _FakeProposer([_make_chained_tree_dict()])

    spec = ScreenSpec(
        target_ratio=0.333,
        ratio_rel_tol=0.5,   # generous — allows ratio ~0.3
        expected_sign="opposite",
    )

    from flexure_designer_gen3.builder.proposer import propose_screen_verify

    verify_recs, screen_survivors, all_screen_records = propose_screen_verify(
        goal="3x amplifier with clean output",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=8,
    )

    # run_report.json must exist
    report_path = tmp_path / "run_report.json"
    assert report_path.exists(), f"Expected run_report.json in {tmp_path}"

    report = json.loads(report_path.read_text())

    # schema_version must be 1
    assert report["schema_version"] == 1, (
        f"run_report schema_version must be 1, got {report['schema_version']!r}"
    )

    # goal must be present
    assert report["goal"] == "3x amplifier with clean output"

    # screen_spec must be present
    assert "screen_spec" in report
    assert "target_ratio" in report["screen_spec"]

    # candidates must have both screen_* and verified_* fields
    assert "candidates" in report
    # If the screen passed at least one, candidates must be non-empty
    if screen_survivors:
        assert report["candidates"], "candidates must not be empty when there are screen survivors"
        cand = report["candidates"][0]
        assert "screen_metrics" in cand, "candidate must have screen_metrics"
        assert "verify_metrics" in cand, "candidate must have verify_metrics key"
        sm = cand["screen_metrics"]
        assert "screen_ratio" in sm, "screen_metrics must have screen_ratio"
        # If verified, verify_metrics must have verified_signed_ratio
        if cand.get("verify_metrics") is not None:
            vm = cand["verify_metrics"]
            assert "verified_signed_ratio" in vm, (
                "verify_metrics must have verified_signed_ratio"
            )
        assert "tier" in cand
        assert "badge" in cand

    # rounds_summary must be present
    assert "rounds_summary" in report
    rs = report["rounds_summary"]
    assert "screen_total" in rs
    assert "screen_passed" in rs
    assert "verified" in rs
    assert "verified_pass" in rs

    # run_report.md must also exist
    md_path = tmp_path / "run_report.md"
    assert md_path.exists(), f"Expected run_report.md in {tmp_path}"
    md_text = md_path.read_text()
    assert "tier" in md_text.lower() or "badge" in md_text.lower(), (
        "run_report.md should contain tier/badge column headers"
    )


def test_propose_screen_verify_no_survivors_empty_report(tmp_path):
    """propose_screen_verify with no screen survivors writes run_report with empty candidates."""
    # A tree that will be killed by the screen (extreme ratio requirement)
    good_dict = _make_chained_tree_dict()
    fake = _FakeProposer([good_dict])

    spec = ScreenSpec(
        target_ratio=100.0,  # impossible ratio — will kill the tree
        ratio_rel_tol=0.01,
    )

    from flexure_designer_gen3.builder.proposer import propose_screen_verify

    verify_recs, screen_survivors, all_screen_records = propose_screen_verify(
        goal="impossible ratio",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=8,
    )

    assert verify_recs == [], "No verify records expected when screen kills everything"
    assert screen_survivors == [], "No screen survivors expected"

    # run_report.json may or may not exist depending on implementation;
    # if it exists, candidates must be empty
    report_path = tmp_path / "run_report.json"
    if report_path.exists():
        report = json.loads(report_path.read_text())
        assert report["schema_version"] == 1
        assert report["candidates"] == []


# ---------------------------------------------------------------------------
# (d) depth-3 reducer tree — envelope fix end-to-end
# ---------------------------------------------------------------------------

def test_verify_tree_depth3_reducer_no_envelope_issue():
    """Depth-3 chained tree with reducer levers (ia=35, ia=30) must:
    - produce no 'outside envelope' issues (Fix 1 validation)
    - have verified_converged set (the coupled solve ran — not killed before physics)

    Badge may be audit-valid or audit-failed (stress can legitimately fail on
    an untested geometry) — we do NOT pin it.  We assert only that:
      1. No "outside envelope" string appears in the record's issues list.
      2. verified_converged is not None (the solver reached the FE call).

    Tree structure (depth-3 nested chained levers + a y-guide at the centre):
      outer lever: ia=35, oa=7,  hl=5, ht=0.3
      inner lever: ia=30, oa=10, hl=5, ht=0.3
      inner-inner guide: blade 20/0.5, span 16, motion_axis y
      all coupler joints: len=6, t=0.3
    """
    _OUTER_REDUCER = {"input_arm_mm": 35.0, "output_arm_mm": 7.0,
                      "hinge_len_mm": 5.0, "hinge_t_mm": 0.3}
    _MID_REDUCER = {"input_arm_mm": 30.0, "output_arm_mm": 10.0,
                    "hinge_len_mm": 5.0, "hinge_t_mm": 0.3}
    _CENTER_GUIDE = {"blade_len_mm": 20.0, "blade_t_mm": 0.5,
                     "span_mm": 16.0, "motion_axis": "y"}

    inner_node = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_MID_REDUCER, label="mid_lever"),
        inner=Leaf(kind="guide", params=_CENTER_GUIDE, label="guide_y"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.3,
    )
    depth3_tree = Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_OUTER_REDUCER, label="outer_lever"),
        inner=inner_node,
        coupler_len_mm=6.0,
        coupler_t_mm=0.3,
    )

    vr = verify_tree(depth3_tree, screen_record=None)

    # No "outside envelope" in issues — the pivot-shift fix must have worked
    outside_envelope_issues = [i for i in vr.issues if "outside envelope" in i.lower()]
    assert not outside_envelope_issues, (
        f"'outside envelope' found in issues — Fix 1 (pivot shift) did not work.\n"
        f"issues: {vr.issues}\n"
        f"verify_error: {vr.verify_error}"
    )

    # verified_converged must not be None: the coupled solve reached the FE call
    assert vr.verified_converged is not None, (
        f"verified_converged is None — the solver did not run at all.\n"
        f"badge={vr.badge!r}, tier={vr.tier!r}, verify_error={vr.verify_error!r}\n"
        f"issues: {vr.issues}"
    )

    # Log the result fields for the controller to inspect (pytest -s shows these)
    print(
        f"\ndepth-3 reducer tree result: badge={vr.badge!r}, tier={vr.tier!r}, "
        f"verified_signed_ratio={vr.verified_signed_ratio}, "
        f"verified_converged={vr.verified_converged}, "
        f"verified_max_combined_stress_mpa={vr.verified_max_combined_stress_mpa}"
    )


# ---------------------------------------------------------------------------
# (e) VerifyRecord issues field — populated on failing audit
# ---------------------------------------------------------------------------

def test_verify_record_issues_populated_on_failed_audit(monkeypatch):
    """VerifyRecord.issues must be populated from composition_issues when the audit
    returns issues, and must appear in to_dict().

    We monkeypatch audit_composition to return a CompositionAuditResult with a
    non-empty composition_issues tuple so the test is deterministic and fast.
    """
    from flexure_designer_gen3.builder import audit as audit_mod
    from flexure_designer_gen3.builder.audit import CompositionAuditResult
    from flexure_designer_gen3.builder import tree_verify as tv_mod

    _FAKE_ISSUE = "lever: point (-15.0, 13.0) outside envelope 97x57"

    def _patched_audit(comp):
        return CompositionAuditResult(
            badge="failed",
            per_module=(),
            composition_issues=(_FAKE_ISSUE,),
            composition_warnings=("some warning",),
            output_displacement_mm=None,
            gain_output_over_input=None,
            parasitic_x_mm=None,
            parasitic_y_mm=None,
            declared_input_stroke_mm=None,
            audit_tier="monkeypatched",
        )

    monkeypatch.setattr(audit_mod, "audit_composition", _patched_audit)
    monkeypatch.setattr(tv_mod, "audit_composition", _patched_audit)

    vr = verify_tree(_CHAINED_TREE, screen_record=None)

    # issues list must contain the injected issue
    assert _FAKE_ISSUE in vr.issues, (
        f"Expected issue {_FAKE_ISSUE!r} in vr.issues, got {vr.issues!r}"
    )

    # to_dict must include the issues field
    d = vr.to_dict()
    assert "issues" in d, "to_dict() must include 'issues' key"
    assert _FAKE_ISSUE in d["issues"], (
        f"issues not propagated through to_dict(): {d['issues']!r}"
    )

    # JSON round-trip
    loaded = json.loads(json.dumps(d))
    assert _FAKE_ISSUE in loaded["issues"]


def test_propose_screen_verify_return_types():
    """propose_screen_verify returns a 3-tuple of the correct types."""
    fake = _FakeProposer([_make_chained_tree_dict()])
    spec = ScreenSpec()  # all gates disabled / very generous

    from flexure_designer_gen3.builder.proposer import propose_screen_verify

    result = propose_screen_verify(
        goal="type check",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=None,
        verify_top_k=1,
    )

    assert len(result) == 3, f"propose_screen_verify must return a 3-tuple, got len={len(result)}"
    verify_recs_ret, screen_survivors_ret, all_records_ret = result
    assert isinstance(verify_recs_ret, list)
    assert isinstance(screen_survivors_ret, list)
    assert isinstance(all_records_ret, list)
    # All VerifyRecord elements must have .to_dict()
    for vr in verify_recs_ret:
        assert isinstance(vr, VerifyRecord)
        d = vr.to_dict()
        assert isinstance(d, dict)
    # All screen survivors must be ScreenRecord
    for sr in screen_survivors_ret:
        assert isinstance(sr, ScreenRecord)


# ---------------------------------------------------------------------------
# F6 regression: all artifact JSON files must be strict (no NaN/Infinity)
# ---------------------------------------------------------------------------

def test_verify_artifacts_are_strict_json(tmp_path, monkeypatch):
    """Reviewer F6 regression: NaN in a VerifyRecord field must NOT appear in
    the emitted verify/NNN.json as a bare NaN literal.

    We inject float('nan') into vr.verified_signed_ratio via monkeypatching
    verify_tree, then call verify_records with artifacts_dir — the emitted file
    must be valid strict JSON (no 'NaN', no 'Infinity' literals).
    """
    import math
    from flexure_designer_gen3.builder import tree_verify as tv_mod

    # Patch verify_tree to return a VerifyRecord with NaN in a numeric field.
    original_verify_tree = tv_mod.verify_tree

    def _nan_verify(tree, screen_record=None, **kwargs):
        vr = original_verify_tree(tree, screen_record=screen_record, **kwargs)
        # Inject NaN into verified_signed_ratio to simulate a degenerate solve
        object.__setattr__(vr, "verified_signed_ratio", float("nan"))
        return vr

    monkeypatch.setattr(tv_mod, "verify_tree", _nan_verify)

    pairs = [(_CHAINED_TREE, _FAKE_SCREEN_RECORD)]
    verify_records(pairs, artifacts_dir=tmp_path)

    artifact_path = tmp_path / "000.json"
    assert artifact_path.exists(), "verify/000.json must be written"

    text = artifact_path.read_text()

    # Must NOT contain NaN or Infinity as JSON literals
    assert "NaN" not in text, (
        "F6: emitted verify artifact contains 'NaN' — non-strict JSON. "
        "Non-finite floats must be replaced with null."
    )
    assert "Infinity" not in text, (
        "F6: emitted verify artifact contains 'Infinity' — non-strict JSON."
    )

    # Must round-trip as valid JSON (no parse error)
    parsed = json.loads(text)
    assert isinstance(parsed, dict)

    # The sanitised field must appear as null, not as a float
    assert parsed.get("verified_signed_ratio") is None, (
        f"F6: expected null for NaN-injected verified_signed_ratio, "
        f"got {parsed.get('verified_signed_ratio')!r}"
    )


def test_run_report_is_strict_json(tmp_path, monkeypatch):
    """Reviewer F6 regression: run_report.json must not contain NaN/Infinity literals.

    Injects NaN into verified_signed_ratio via monkeypatched verify_tree,
    then calls propose_screen_verify — the emitted run_report.json must be
    valid strict JSON.
    """
    from flexure_designer_gen3.builder import tree_verify as tv_mod
    from flexure_designer_gen3.builder.proposer import propose_screen_verify

    original_verify_tree = tv_mod.verify_tree

    def _nan_verify(tree, screen_record=None, **kwargs):
        vr = original_verify_tree(tree, screen_record=screen_record, **kwargs)
        object.__setattr__(vr, "verified_signed_ratio", float("nan"))
        return vr

    monkeypatch.setattr(tv_mod, "verify_tree", _nan_verify)

    fake = _FakeProposer([_make_chained_tree_dict()])
    spec = ScreenSpec(
        target_ratio=0.333,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
    )

    propose_screen_verify(
        goal="F6 strict JSON regression",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=1,
    )

    rr_path = tmp_path / "run_report.json"
    assert rr_path.exists(), "run_report.json must be written"
    text = rr_path.read_text()

    assert "NaN" not in text, (
        "F6: run_report.json contains 'NaN' — non-strict JSON. "
        "Non-finite floats must be replaced with null."
    )
    assert "Infinity" not in text, (
        "F6: run_report.json contains 'Infinity' — non-strict JSON."
    )

    # Full parse must succeed
    parsed = json.loads(text)
    assert parsed["schema_version"] == 1


# ---------------------------------------------------------------------------
# Phase 3 — dual_verify integration tests (WLI 2-DOF arc, 2026-06-12)
# ---------------------------------------------------------------------------

# The mirrored 100:1 reducer tree used in test_dual_drive.py.
# Tree: mirror(nest_chained(lever ia=100/oa=1/hinge 5×0.5, guide blade 30/0.4/span 16 y))
_MIRROR_LEVER_P = {
    "input_arm_mm": 100.0,
    "output_arm_mm": 1.0,
    "hinge_len_mm": 5.0,
    "hinge_t_mm": 0.5,
}
_MIRROR_GUIDE_P = {
    "blade_len_mm": 30.0,
    "blade_t_mm": 0.4,
    "span_mm": 16.0,
    "motion_axis": "y",
}
_MIRRORED_100X_TREE = Node(
    op="mirror",
    outer=Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_MIRROR_LEVER_P),
        inner=Leaf(kind="guide", params=_MIRROR_GUIDE_P),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
    ),
)


def test_dual_spec_none_no_dual_verify_key():
    """Phase 3 regression: dual_spec=None → no dual_verify / dual_ok in to_dict().

    Verifies that setting dual_spec=None (the default) produces output
    shape-identical to the pre-Phase-3 code for the existing chained tree.
    The dual_verify and dual_ok keys must be present (they are always
    serialised) but their values must be None.
    """
    vr = verify_tree(_CHAINED_TREE, screen_record=_FAKE_SCREEN_RECORD, dual_spec=None)
    d = vr.to_dict()

    # The keys must be present in to_dict() but must be None when dual_spec=None.
    assert "dual_verify" in d, "dual_verify key must always be present in to_dict()"
    assert "dual_ok" in d,     "dual_ok key must always be present in to_dict()"
    assert d["dual_verify"] is None, (
        f"dual_verify must be None when dual_spec=None, got {d['dual_verify']!r}"
    )
    assert d["dual_ok"] is None, (
        f"dual_ok must be None when dual_spec=None, got {d['dual_ok']!r}"
    )

    # The record on the dataclass must also be None.
    assert vr.dual_verify is None
    assert vr.dual_ok is None

    # badge/tier must be governed by the single-drive audit (unchanged by this PR).
    assert vr.badge in {"audit-valid", "audit-failed", "preview-valid",
                        "failed", "placement-only", "verify_error"}


def test_dual_spec_set_mirrored_tree_carries_dual_verify():
    """Phase 3: mirrored 100:1 tree + DualDriveSpec → dual_verify dict with
    common_mode_converged=True and dual_ok consistent with contents.

    The coupled common-mode solve converges on this geometry (2026-06-12
    noise-floor solver fix — see Phase 1 landing).  We do NOT mock it; the
    solve takes a few seconds and is the real verify call.

    Assertions (all non-physics, resilient to solver tuning):
      - dual_verify is a dict (not None)
      - dual_verify["audit_tier"] == exact required string
      - dual_verify["common_mode_converged"] is True
      - dual_ok is True or False (bool, not None), consistent with dual_verify["ok"]
      - badge/tier unchanged from single-drive verify (dual does not promote/demote)
      - JSON round-trip of to_dict() is strict (no NaN/Infinity)
    """
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec

    dual_spec = DualDriveSpec(target_z_per_input_mm=0.01)
    vr = verify_tree(_MIRRORED_100X_TREE, screen_record=None, dual_spec=dual_spec)

    # dual_verify must be populated
    assert vr.dual_verify is not None, (
        "dual_verify must be a dict when dual_spec is provided; got None.  "
        f"verify_error={vr.verify_error!r}"
    )
    assert isinstance(vr.dual_verify, dict), (
        f"dual_verify must be a dict, got {type(vr.dual_verify)}"
    )

    # audit_tier must be the exact required string
    expected_tier = "V1-dual: common-mode coupled + differential linear-screen"
    assert vr.dual_verify.get("audit_tier") == expected_tier, (
        f"dual_verify audit_tier mismatch.\n"
        f"  Got:      {vr.dual_verify.get('audit_tier')!r}\n"
        f"  Expected: {expected_tier!r}"
    )

    # Coupled solve must have converged (Phase 1 gate G1 landed)
    assert vr.dual_verify.get("common_mode_converged") is True, (
        f"common_mode_converged must be True after Phase 1 fix.  "
        f"dual_verify={vr.dual_verify}"
    )

    # dual_ok must be a bool and must match dual_verify["ok"]
    assert isinstance(vr.dual_ok, bool), (
        f"dual_ok must be a bool (True/False), got {vr.dual_ok!r}"
    )
    assert vr.dual_ok == vr.dual_verify.get("ok"), (
        f"dual_ok ({vr.dual_ok!r}) must equal dual_verify['ok'] "
        f"({vr.dual_verify.get('ok')!r})"
    )

    # Single-drive badge/tier must be unchanged (dual is additive)
    assert vr.badge in {"audit-valid", "audit-failed", "preview-valid",
                        "failed", "placement-only", "verify_error"}, (
        f"badge must still come from single-drive audit, got {vr.badge!r}"
    )

    # JSON strict round-trip (no NaN/Infinity)
    d = vr.to_dict()
    text = json.dumps(d)  # must not raise
    assert "NaN" not in text, "dual_verify dict contains NaN — strict JSON violated"
    assert "Infinity" not in text, "dual_verify dict contains Infinity — strict JSON violated"

    # linear_report nested dict must be present
    lr = vr.dual_verify.get("linear_report")
    assert isinstance(lr, dict), (
        f"dual_verify['linear_report'] must be a dict, got {type(lr)}"
    )


def test_dual_verify_strict_json_nan_sanitized(monkeypatch):
    """Phase 3 strict-JSON test: injecting NaN into DualVerifyResult must not
    produce a NaN literal in the emitted verify artifact.

    We monkeypatch verify_dual_drive to return a DualVerifyResult with
    common_mode_ratio=float('nan'), then call verify_records with
    artifacts_dir — the emitted 000.json must be strict JSON (no 'NaN').
    This reuses the same pattern as test_verify_artifacts_are_strict_json
    (the existing F6 regression) extended to the dual path.
    """
    import math
    from flexure_designer_gen3.builder import dual_drive as dd_mod
    from flexure_designer_gen3.builder.dual_drive import (
        DualDriveSpec,
        DualPrecisionReport,
        DualVerifyResult,
    )

    # Build a minimal DualPrecisionReport (real values, just need a valid struct)
    fake_linear_report = DualPrecisionReport(
        ok=True,
        z_gain_common=0.01,
        tilt_under_common_rad_per_mm=1e-9,
        tilt_gain_diff=0.001,
        z_under_diff_frac=0.001,
        stage_half_width_mm=5.0,
        tier="linear-2dof",
        verdict="pass",
        reasons=(),
    )

    def _nan_dual_verify(comp, spec):
        return DualVerifyResult(
            ok=False,
            linear_report=fake_linear_report,
            common_mode_converged=False,
            common_mode_ratio=float("nan"),   # inject NaN
            common_mode_residual_tilt=float("inf"),  # inject Infinity
            verify_error=None,
            audit_tier="V1-dual: common-mode coupled + differential linear-screen",
        )

    # Patch both the module attribute and the import alias used inside verify_tree.
    monkeypatch.setattr(dd_mod, "verify_dual_drive", _nan_dual_verify)
    # Also patch the lazy import inside tree_verify (via the module-level reference)
    import flexure_designer_gen3.builder.tree_verify as tv_mod  # noqa: PLC0415

    # Patch the lazy import by replacing the module in sys.modules so the
    # "from flexure_designer_gen3.builder.dual_drive import verify_dual_drive"
    # inside verify_tree picks up our replacement.
    import sys as _sys
    original_dd = _sys.modules.get("flexure_designer_gen3.builder.dual_drive")
    _sys.modules["flexure_designer_gen3.builder.dual_drive"] = dd_mod

    try:
        dual_spec = DualDriveSpec(target_z_per_input_mm=0.01)
        pairs = [(_CHAINED_TREE, _FAKE_SCREEN_RECORD)]
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            verify_records(pairs, artifacts_dir=tmp_path, dual_spec=dual_spec)

            artifact_path = tmp_path / "000.json"
            assert artifact_path.exists(), "verify/000.json must be written"

            text = artifact_path.read_text()

            # Must NOT contain NaN or Infinity as JSON literals
            assert "NaN" not in text, (
                "Phase-3 strict-JSON: emitted verify artifact contains 'NaN' — "
                "dual_verify dict must go through sanitize() before writing."
            )
            assert "Infinity" not in text, (
                "Phase-3 strict-JSON: emitted verify artifact contains 'Infinity' — "
                "dual_verify dict must go through sanitize() before writing."
            )

            # Must round-trip as valid JSON
            parsed = json.loads(text)
            assert isinstance(parsed, dict)
            dv = parsed.get("dual_verify")
            assert dv is not None, "dual_verify must be in emitted artifact when dual_spec set"
            # NaN → null
            assert dv.get("common_mode_ratio") is None, (
                f"NaN-injected common_mode_ratio must be null in output, "
                f"got {dv.get('common_mode_ratio')!r}"
            )
    finally:
        if original_dd is not None:
            _sys.modules["flexure_designer_gen3.builder.dual_drive"] = original_dd


def test_driver_screen_spec_construction():
    """Phase 3 driver test: _build_screen_spec constructs the correct ScreenSpec.

    Simulates parsing ['--goal','x','--dual-z-gain','0.01','--min-f1-clamped-hz','300']
    and asserts the built ScreenSpec has:
      - dual_spec.target_z_per_input_mm == 0.01
      - min_first_mode_clamped_hz == 300.0

    Uses _build_screen_spec directly (no subprocess) for fast deterministic test.
    """
    import sys as _sys
    import importlib.util
    # parents[3] = repo root (test file is 3 levels deep under tests/)
    scripts_dir = Path(__file__).resolve().parents[3] / "scripts"
    spec_obj = importlib.util.spec_from_file_location(
        "run_tree_proposer", scripts_dir / "run_tree_proposer.py"
    )
    mod = importlib.util.module_from_spec(spec_obj)
    spec_obj.loader.exec_module(mod)  # type: ignore[union-attr]

    # Build a minimal Namespace that matches what argparse would produce.
    import argparse
    args = argparse.Namespace(
        goal="x",
        target_ratio=0.01,
        expected_sign="opposite",
        dual_z_gain=0.01,
        min_f1_clamped_hz=300.0,
    )
    screen_spec = mod._build_screen_spec(args, None)

    assert screen_spec.dual_spec is not None, (
        "_build_screen_spec must produce a DualDriveSpec when dual_z_gain is set"
    )
    assert screen_spec.dual_spec.target_z_per_input_mm == pytest.approx(0.01), (
        f"dual_spec.target_z_per_input_mm should be 0.01, "
        f"got {screen_spec.dual_spec.target_z_per_input_mm!r}"
    )
    assert screen_spec.min_first_mode_clamped_hz == pytest.approx(300.0), (
        f"min_first_mode_clamped_hz should be 300.0, "
        f"got {screen_spec.min_first_mode_clamped_hz!r}"
    )


# ---------------------------------------------------------------------------
# Off-design stroke-mismatch exemption for dual-drive candidates (Phase 3a)
# ---------------------------------------------------------------------------


def _dual_mismatch_tree():
    from flexure_designer_gen3.builder.tree import Leaf, Node
    lever = {"input_arm_mm": 100.0, "output_arm_mm": 1.0,
             "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}
    guide = {"blade_len_mm": 30.0, "blade_t_mm": 0.4, "span_mm": 16.0,
             "motion_axis": "y"}
    return Node(op="mirror", outer=Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=lever),
        inner=Leaf(kind="guide", params=guide),
        coupler_len_mm=6.0, coupler_t_mm=0.2))


@pytest.fixture
def _unmatched_audit(monkeypatch):
    """Reproduce the pre-2026-11-11 single-drive solve (fixed linear-estimate load) so the
    stroke-mismatch condition the dual-drive exemption handles actually arises. With the new
    stroke-matched default the mirrored candidate reaches the declared stroke and the exemption is
    not needed (see test_dual_candidate_default_audit_reaches_stroke_without_exemption)."""
    import flexure_designer_gen3.builder.tree_verify as tv
    real = tv.audit_composition
    monkeypatch.setattr(tv, "audit_composition",
                        lambda comp, **k: real(comp, **{**k, "match_stroke": False}))


def test_dual_candidate_default_audit_reaches_stroke_without_exemption():
    """Q-AUDIT-STROKE-MATCH default flip: the matched audit reaches the declared input stroke for the
    mirrored lever-chain (off-design stroke 0.0565 -> 0.0500 mm), so no mismatch exemption is applied;
    the candidate still fails on the rendered-geometry gate (unchanged)."""
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec
    from flexure_designer_gen3.builder.tree_verify import verify_records

    rec = verify_records(
        [(_dual_mismatch_tree(), None)],
        dual_spec=DualDriveSpec(target_z_per_input_mm=0.01),
    )[0].to_dict()
    assert rec["verified_input_stroke_ok"] is True
    assert rec["badge"] == "audit-failed" and rec["tier"] == "verify_failed"
    assert not any("input-stroke mismatch exempted" in w for w in rec["warnings"])
    assert rec["verified_max_sum_stress_mpa"] >= rec["verified_max_combined_stress_mpa"]


def test_dual_exemption_cannot_promote_an_unmanufacturable_candidate(_unmatched_audit):
    """Phase 3b authority OVERRIDES the dual-drive stroke-mismatch exemption
    (reviewer 2026-06-15 P1). This mirrored lever-chain hits the stroke-mismatch
    exemption condition (dual_ok, off-design input_stroke_ok=False) — but its
    RENDERED geometry collides (the two mirror halves' arms overlap, the p11
    defect), so the manufacturability gate fails it. The exemption must NOT
    re-promote it: the final record stays verify_failed / audit-failed."""
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec
    from flexure_designer_gen3.builder.tree_verify import verify_records

    rec = verify_records(
        [(_dual_mismatch_tree(), None)],
        dual_spec=DualDriveSpec(target_z_per_input_mm=0.01),
    )[0].to_dict()
    assert rec["dual_ok"] is True                       # the exemption WOULD apply
    assert rec["manufacturability_gate"]["passed"] is False  # but the gate fails it
    assert rec["badge"] == "audit-failed", rec["badge"]      # so it is NOT promoted
    assert rec["tier"] == "verify_failed", rec["tier"]
    assert any("manufacturability gate failed" in w for w in rec["warnings"])

    # Control: without dual_spec the badge must NOT be promoted either.
    rec2 = verify_records([(_dual_mismatch_tree(), None)])[0].to_dict()
    assert rec2["badge"] == "audit-failed"
    assert rec2["tier"] == "verify_failed"


def test_dual_exemption_still_promotes_when_gate_passes(monkeypatch, _unmatched_audit):
    """The stroke-mismatch exemption mechanism is preserved for a candidate that
    DOES pass the gate: force the gate to pass on the mirrored mismatch tree and
    the exemption promotes it to verified/audit-valid with the provenance
    warning. (Together with the test above this pins both directions of the
    Part-3b-over-exemption contract.)"""
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec
    from flexure_designer_gen3.builder.tree_verify import verify_records
    import flexure_designer_gen3.builder.manufacturability_gate as mg

    class _Pass:
        def to_dict(self):
            return {"passed": True, "process": "wire_edm", "failures": [],
                    "checks_run": ["crossing"], "deferred_checks": []}

    # Patch BOTH call sites (audit_composition + tree_verify each run the gate).
    monkeypatch.setattr(mg, "gate_manufacturability", lambda *a, **k: _Pass())
    rec = verify_records(
        [(_dual_mismatch_tree(), None)],
        dual_spec=DualDriveSpec(target_z_per_input_mm=0.01),
    )[0].to_dict()
    assert rec["dual_ok"] is True
    assert rec["manufacturability_gate"]["passed"] is True
    assert rec["badge"] == "audit-valid", rec["badge"]
    assert rec["tier"] == "verified", rec["tier"]
    assert any("exempted" in w for w in rec["warnings"])
    assert rec["verified_input_stroke_ok"] is False  # the off-design fact stays visible


# ---------------------------------------------------------------------------
# Phase 3b — manufacturability gate is AUTHORITATIVE for verified status
# (a gate-PASSING candidate keeps its verdict; a gate-FAILING one is demoted —
#  see test_dual_exemption_cannot_promote_an_unmanufacturable_candidate).
# ---------------------------------------------------------------------------


def test_verified_record_carries_manufacturability_gate():
    """A VerifyRecord that reaches the verified tier carries a well-formed
    manufacturability_gate dict. For a gate-PASSING candidate the verdict is
    unchanged; a gate-FAILING candidate is DEMOTED (Phase 3b — the gate is
    authoritative for verified status, not informational).

    The chained lever→guide tree passes the geometry checks and reaches tier='verified' /
    badge='audit-valid'. Its 0.2 mm coupler is below the wire-EDM limit, so the gate result
    it carries says it is not manufacturing-ready (issue #40).
    """
    vr = verify_tree(_CHAINED_TREE, screen_record=_FAKE_SCREEN_RECORD)

    # The verdict must be exactly what it was before Phase 3a (non-verdict-changing).
    assert vr.tier == "verified", f"tier must stay 'verified', got {vr.tier!r}"
    assert vr.badge == "audit-valid", f"badge must stay 'audit-valid', got {vr.badge!r}"

    d = vr.to_dict()

    # The gate result must be present, a dict, and well-formed.
    assert "manufacturability_gate" in d
    gate = d["manufacturability_gate"]
    assert isinstance(gate, dict)
    assert gate["passed"] is False and gate["geometry_passed"] is True
    assert "checks_run" in gate
    # Strict-JSON safety.
    json.dumps(d, allow_nan=False)  # must not raise


def test_unverified_record_does_not_run_manufacturability_gate(monkeypatch):
    """Cost control: a candidate that does NOT reach the verified tier must NOT
    have the gate run (manufacturability_gate stays None). We force a failing
    audit so the record is tier='verify_failed'."""
    from flexure_designer_gen3.builder import audit as audit_mod
    from flexure_designer_gen3.builder.audit import CompositionAuditResult
    from flexure_designer_gen3.builder import tree_verify as tv_mod

    def _patched_audit(comp):
        return CompositionAuditResult(
            badge="failed",
            per_module=(),
            composition_issues=("forced failure",),
            composition_warnings=(),
            output_displacement_mm=None,
            gain_output_over_input=None,
            parasitic_x_mm=None,
            parasitic_y_mm=None,
            declared_input_stroke_mm=None,
            audit_tier="monkeypatched",
        )

    monkeypatch.setattr(audit_mod, "audit_composition", _patched_audit)
    monkeypatch.setattr(tv_mod, "audit_composition", _patched_audit)

    vr = verify_tree(_CHAINED_TREE, screen_record=None)
    assert vr.tier == "verify_failed"
    assert vr.manufacturability_gate is None, (
        "the gate must NOT run for an unverified candidate (cost control)"
    )
    # And it must serialise cleanly as None.
    d = vr.to_dict()
    assert d["manufacturability_gate"] is None
    json.dumps(d, allow_nan=False)
