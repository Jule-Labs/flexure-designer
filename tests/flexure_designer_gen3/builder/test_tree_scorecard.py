"""Tests for builder/tree_scorecard.py — tier-labeled multi-metric scorecard.

Coverage
--------
1. scorecard_for_tree on depth-2 chained(lever, guide) fixture:
     - all four sections present (robustness, thermal, modal, out_of_plane)
     - each section carries a "tier" key (string)
     - to_dict() is JSON-round-trippable
     - no "error" keys in any section
2. Exception isolation: monkeypatch thermal_drift_report to raise →
     - scorecard still returns (no exception propagated)
     - thermal section carries "error" key
     - other sections intact
3. propose_screen_verify with FakeProposer + scorecard config:
     - run_report candidates carry "scorecard" block only on verified candidates
4. scorecard=None → no "scorecard" key anywhere in run_report (backward compat)
"""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
from flexure_designer_gen3.builder.proposer import (
    Proposer,
    propose_screen_verify,
)
from flexure_designer_gen3.builder.tree import Leaf, Node, tree_to_dict
from flexure_designer_gen3.builder.tree_scorecard import (
    Scorecard,
    ScorecardConfig,
    scorecard_for_tree,
)
from flexure_designer_gen3.builder.tree_screen import ScreenSpec


# ---------------------------------------------------------------------------
# Fixtures — shared tree dicts
# ---------------------------------------------------------------------------

_CP_OUTER = {
    "blade_len_mm": CP["outer_blade_len_mm"],
    "blade_t_mm": CP["outer_blade_t_mm"],
    "span_mm": CP["outer_span_mm"],
}
_CP_INNER = {
    "blade_len_mm": CP["inner_blade_len_mm"],
    "blade_t_mm": CP["inner_blade_t_mm"],
    "span_mm": CP["inner_span_mm"],
}


def _make_compound_tree() -> Node:
    """depth-2 nest_series(guide, guide) — the compound parallelogram."""
    return Node(
        op="nest_series",
        outer=Leaf(kind="guide", params=_CP_OUTER, label="outer"),
        inner=Leaf(kind="guide", params=_CP_INNER, label="inner"),
        host_body_id="stage",
        label="compound_parallelogram",
    )


def _make_compound_tree_dict() -> dict[str, Any]:
    return tree_to_dict(_make_compound_tree())


def _make_chained_lever_guide_tree() -> Node:
    """depth-2 nest_chained(lever, guide) — a chained amplifier.

    Uses default lever params that pass the cheap screen.
    The lever params mirror the default recipe defaults used in test_tree.py.
    """
    lever_params = {
        "input_arm_mm": 8.0,
        "output_arm_mm": 24.0,
        "hinge_len_mm": 5.0,
        "hinge_t_mm": 0.5,
        "blade_len_mm": 0.0,
        "blade_t_mm": 0.0,
        "span_mm": 0.0,
        "motion_axis": "x",
    }
    guide_params = {
        "blade_len_mm": 20.0,
        "blade_t_mm": 0.5,
        "span_mm": 16.0,
        "motion_axis": "y",
        "input_arm_mm": 0.0,
        "output_arm_mm": 0.0,
        "hinge_len_mm": 0.0,
        "hinge_t_mm": 0.0,
    }
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=lever_params, label="lever"),
        inner=Leaf(kind="guide", params=guide_params, label="guide"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.3,
        label="chained_lever_guide",
    )


# ---------------------------------------------------------------------------
# 1. All four sections present, tier labels present, JSON round-trip, no errors
# ---------------------------------------------------------------------------

def test_scorecard_all_sections_present_no_errors():
    """scorecard_for_tree on compound-parallelogram: four sections, tier labels, no errors."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5, expected_sign="same")
    config = ScorecardConfig(
        robustness_regimes=("wire_edm", "fdm"),
        robustness_samples=5,   # small for test speed
        robustness_seed=42,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    assert isinstance(sc, Scorecard)

    d = sc.to_dict()

    # --- Robustness section ---
    rob = d["robustness"]
    assert isinstance(rob, dict), f"robustness must be a dict; got {type(rob)}"
    for regime in ("wire_edm", "fdm"):
        assert regime in rob, f"robustness must contain key '{regime}'"
        regime_d = rob[regime]
        assert "error" not in regime_d, f"robustness[{regime!r}] has error: {regime_d.get('error')}"
        assert regime_d.get("tier") == "screen-fidelity-monte-carlo", (
            f"robustness[{regime!r}] tier mismatch: {regime_d.get('tier')!r}"
        )

    # --- Thermal section ---
    therm = d["thermal"]
    assert isinstance(therm, dict), f"thermal must be a dict; got {type(therm)}"
    assert "error" not in therm, f"thermal has error: {therm.get('error')}"
    assert therm.get("tier") == "linear-fe", (
        f"thermal tier mismatch: {therm.get('tier')!r}"
    )

    # --- Modal section ---
    modal = d["modal"]
    assert isinstance(modal, dict), f"modal must be a dict; got {type(modal)}"
    assert "error" not in modal, f"modal has error: {modal.get('error')}"
    assert modal.get("tier") == "linear-fe-lumped-mass", (
        f"modal tier mismatch: {modal.get('tier')!r}"
    )

    # --- Out-of-plane section ---
    oop = d["out_of_plane"]
    assert isinstance(oop, dict), f"out_of_plane must be a dict; got {type(oop)}"
    assert "error" not in oop, f"out_of_plane has error: {oop.get('error')}"
    assert oop.get("tier") == "closed-form-proxy", (
        f"out_of_plane tier mismatch: {oop.get('tier')!r}"
    )

    # --- wall_time_s present ---
    assert "wall_time_s" in d
    assert isinstance(d["wall_time_s"], float)


def test_scorecard_json_round_trip():
    """Scorecard.to_dict() → json.dumps → json.loads → structural identity."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    config = ScorecardConfig(robustness_samples=3, robustness_seed=0)

    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()

    # Must be JSON-serializable (no non-serializable objects)
    serialized = json.dumps(d)
    recovered = json.loads(serialized)

    # Top-level keys must survive round-trip
    for key in ("robustness", "thermal", "modal", "out_of_plane", "wall_time_s"):
        assert key in recovered, f"Key {key!r} missing after JSON round-trip"

    # Regime keys within robustness must survive
    for regime in ("wire_edm", "fdm"):
        assert regime in recovered["robustness"], (
            f"robustness[{regime!r}] missing after JSON round-trip"
        )


def test_scorecard_chained_lever_guide_fixture():
    """scorecard_for_tree on depth-2 chained(lever, guide): no errors in any section."""
    tree = _make_chained_lever_guide_tree()
    screen_spec = ScreenSpec(target_ratio=0.333, ratio_rel_tol=0.8)
    config = ScorecardConfig(robustness_samples=3, robustness_seed=7)

    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()

    # All four sections must be present (even if OOP has 0 blades for a lever)
    for section in ("robustness", "thermal", "modal", "out_of_plane"):
        assert section in d, f"Section {section!r} missing from scorecard"

    # No "error" key in any top-level section
    for section in ("thermal", "modal", "out_of_plane"):
        assert "error" not in d[section], (
            f"Section {section!r} has unexpected error: {d[section].get('error')}"
        )
    for regime in ("wire_edm", "fdm"):
        if regime in d["robustness"]:
            assert "error" not in d["robustness"][regime], (
                f"robustness[{regime!r}] has unexpected error: "
                f"{d['robustness'][regime].get('error')}"
            )


# ---------------------------------------------------------------------------
# 2. Exception isolation: monkeypatched thermal raises → error key, others intact
# ---------------------------------------------------------------------------

def test_exception_isolation_thermal_error(monkeypatch):
    """When thermal_drift_report raises, scorecard.thermal carries 'error'; others intact."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    config = ScorecardConfig(robustness_samples=3, robustness_seed=0)

    def _boom(*args, **kwargs):
        raise RuntimeError("injected thermal failure")

    monkeypatch.setattr(
        "flexure_designer_gen3.builder.thermal.thermal_drift_report",
        _boom,
    )

    # scorecard_for_tree must NOT raise
    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()

    # Thermal section must carry an "error" key
    assert "error" in d["thermal"], (
        f"thermal section must carry 'error' when thermal_drift_report raises; "
        f"got: {d['thermal']}"
    )
    assert "injected thermal failure" in d["thermal"]["error"]

    # Other sections must be present and intact (no error)
    assert "error" not in d["modal"], (
        f"modal section must be intact when thermal fails; got: {d['modal']}"
    )
    assert "error" not in d["out_of_plane"], (
        f"out_of_plane section must be intact when thermal fails; got: {d['out_of_plane']}"
    )
    # Robustness runs independently of thermal — check at least one regime has no error
    rob = d["robustness"]
    any_rob_ok = any(
        isinstance(v, dict) and "error" not in v
        for v in rob.values()
    )
    assert any_rob_ok, (
        f"At least one robustness regime must be intact when thermal fails; "
        f"got: {rob}"
    )


def test_exception_isolation_modal_error(monkeypatch):
    """When first_mode_hz raises, scorecard.modal carries 'error'; thermal intact."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec()
    config = ScorecardConfig(robustness_samples=2, robustness_seed=0)

    def _boom(*args, **kwargs):
        raise ValueError("injected modal failure")

    monkeypatch.setattr(
        "flexure_designer_gen3.modal.first_mode_hz",
        _boom,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()

    assert "error" in d["modal"], (
        f"modal section must carry 'error' when first_mode_hz raises; got: {d['modal']}"
    )
    # Thermal should still be intact
    assert "error" not in d["thermal"], (
        f"thermal must be intact when modal fails; got: {d['thermal']}"
    )


# ---------------------------------------------------------------------------
# 3. propose_screen_verify + scorecard config: verified candidates get scorecard
# ---------------------------------------------------------------------------

class _FakeProposer(Proposer):
    """FakeProposer returning canned tree dicts for wiring tests."""

    def __init__(self, canned_rounds: list[list[dict[str, Any]]]) -> None:
        self._rounds = canned_rounds
        self._call_idx = 0

    def propose(
        self, goal: str, n: int, feedback: str | None, extra_guidance: str | None = None
    ) -> list[dict[str, Any]]:
        if self._call_idx < len(self._rounds):
            result = self._rounds[self._call_idx]
        else:
            result = []
        self._call_idx += 1
        return result


def test_propose_screen_verify_with_scorecard(tmp_path):
    """propose_screen_verify with ScorecardConfig: verified candidates get 'scorecard' block.

    Uses the compound parallelogram (known-good tree) as the single proposed candidate.
    The screen spec is generous so it survives to the verify tier.
    The scorecard sections must be present in run_report.json candidates.
    """
    good_dict = _make_compound_tree_dict()
    fake = _FakeProposer(canned_rounds=[[good_dict]])

    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
    )
    scorecard_cfg = ScorecardConfig(
        robustness_samples=2,
        robustness_seed=0,
    )

    verify_recs, screen_survivors, all_screen_records = propose_screen_verify(
        goal="precision 1:1 guide",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=1,
        polish=False,
        scorecard=scorecard_cfg,
    )

    # run_report.json must exist
    rr_path = tmp_path / "run_report.json"
    assert rr_path.exists(), "run_report.json must be written"

    rr = json.loads(rr_path.read_text())
    candidates = rr.get("candidates", [])
    assert candidates, "run_report must have at least one candidate"

    # At least one verified candidate must have a scorecard block
    sc_found = False
    for cand in candidates:
        vm = cand.get("verify_metrics")
        if vm is not None:
            # This candidate was verified
            if cand.get("scorecard") is not None:
                sc_found = True
                sc = cand["scorecard"]
                # Check top-level keys
                for key in ("robustness", "thermal", "modal", "out_of_plane"):
                    assert key in sc, (
                        f"scorecard in run_report must have '{key}' section; "
                        f"got keys: {list(sc.keys())}"
                    )
                # Verify tier labels
                therm = sc.get("thermal", {})
                if "error" not in therm:
                    assert therm.get("tier") == "linear-fe", (
                        f"thermal tier must be 'linear-fe'; got {therm.get('tier')!r}"
                    )
                modal = sc.get("modal", {})
                if "error" not in modal:
                    assert modal.get("tier") == "linear-fe-lumped-mass", (
                        f"modal tier must be 'linear-fe-lumped-mass'; "
                        f"got {modal.get('tier')!r}"
                    )
                oop = sc.get("out_of_plane", {})
                if "error" not in oop:
                    assert oop.get("tier") == "closed-form-proxy", (
                        f"out_of_plane tier must be 'closed-form-proxy'; "
                        f"got {oop.get('tier')!r}"
                    )

    assert sc_found, (
        "At least one verified candidate must have a 'scorecard' block; "
        f"candidates: {[list(c.keys()) for c in candidates]}"
    )


# ---------------------------------------------------------------------------
# 4. scorecard=None → no "scorecard" key anywhere (backward compat)
# ---------------------------------------------------------------------------

def test_propose_screen_verify_no_scorecard_backward_compat(tmp_path):
    """propose_screen_verify with scorecard=None: no 'scorecard' key in run_report."""
    good_dict = _make_compound_tree_dict()
    fake = _FakeProposer(canned_rounds=[[good_dict]])

    spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5, expected_sign="same")

    verify_recs, _, _ = propose_screen_verify(
        goal="backward compat test",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=1,
        polish=False,
        scorecard=None,  # explicitly None
    )

    rr_path = tmp_path / "run_report.json"
    assert rr_path.exists(), "run_report.json must be written"

    rr = json.loads(rr_path.read_text())
    candidates = rr.get("candidates", [])

    for i, cand in enumerate(candidates):
        assert "scorecard" not in cand, (
            f"Candidate {i} must NOT have 'scorecard' key when scorecard=None "
            f"(backward compat); keys: {list(cand.keys())}"
        )


# ---------------------------------------------------------------------------
# F1 regression: scorecard must NOT be attached to verify_failed candidates
# ---------------------------------------------------------------------------

def test_scorecard_absent_on_verify_failed_candidate(tmp_path, monkeypatch):
    """Reviewer F1 regression: verify_failed candidates must NOT get a scorecard.

    Setup:
      - One good compound-parallelogram tree that passes the screen.
      - audit_composition is monkeypatched to always raise RuntimeError so the
        verify tier records tier='verify_failed'.
      - propose_screen_verify is called with a ScorecardConfig.

    Assert:
      - run_report.json has exactly one candidate.
      - That candidate has tier == 'verify_failed'.
      - That candidate does NOT carry a 'scorecard' key.
    """
    from flexure_designer_gen3.builder import audit as audit_mod
    from flexure_designer_gen3.builder import tree_verify as tv_mod

    def _always_fail(comp):
        raise RuntimeError("forced verify failure for F1 regression")

    monkeypatch.setattr(audit_mod, "audit_composition", _always_fail)
    monkeypatch.setattr(tv_mod, "audit_composition", _always_fail)

    good_dict = _make_compound_tree_dict()
    fake = _FakeProposer(canned_rounds=[[good_dict]])

    spec = ScreenSpec(
        target_ratio=1.0,
        ratio_rel_tol=0.5,
        expected_sign="same",
    )
    scorecard_cfg = ScorecardConfig(
        robustness_samples=2,
        robustness_seed=0,
    )

    verify_recs, screen_survivors, _ = propose_screen_verify(
        goal="F1 regression - verify_failed must not get scorecard",
        screen_spec=spec,
        proposer=fake,
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=tmp_path,
        verify_top_k=1,
        polish=False,
        scorecard=scorecard_cfg,
    )

    rr_path = tmp_path / "run_report.json"
    assert rr_path.exists(), "run_report.json must be written"
    rr = json.loads(rr_path.read_text())
    candidates = rr.get("candidates", [])

    # The screen must have passed the good tree
    assert screen_survivors, "Good tree should have survived the screen"

    # The verify tier must have failed (audit always raises)
    assert any(vr.tier == "verify_failed" for vr in verify_recs), (
        f"Expected at least one verify_failed record; got tiers: "
        f"{[vr.tier for vr in verify_recs]}"
    )

    # In the report, verify_failed candidates must NOT have a scorecard
    for i, cand in enumerate(candidates):
        if cand.get("tier") == "verify_failed":
            assert "scorecard" not in cand, (
                f"Candidate {i} (tier='verify_failed') must NOT carry a 'scorecard' "
                f"block — reviewer F1 contract; keys: {list(cand.keys())}"
            )


# ---------------------------------------------------------------------------
# 5. ScorecardConfig defaults document WLI ground truth
# ---------------------------------------------------------------------------

def test_scorecard_config_defaults():
    """ScorecardConfig defaults reflect the WLI ground truth."""
    cfg = ScorecardConfig()
    assert cfg.payload_kg == 0.5, "Default payload_kg should be 0.5 (WLI head)"
    assert "wire_edm" in cfg.robustness_regimes
    assert "fdm" in cfg.robustness_regimes
    assert cfg.robustness_samples == 30
    assert abs(cfg.alpha_per_k - 12e-6) < 1e-9, "Default alpha_per_k should be 12e-6 (spring steel)"
    assert cfg.run_robustness is True
    assert cfg.run_thermal is True
    assert cfg.run_modal is True
    assert cfg.run_out_of_plane is True


# ---------------------------------------------------------------------------
# 6. Selective disable: run_thermal=False → thermal section empty dict
# ---------------------------------------------------------------------------

def test_scorecard_selective_disable_thermal():
    """ScorecardConfig(run_thermal=False) → thermal section is empty dict."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec()
    config = ScorecardConfig(
        run_robustness=False,
        run_thermal=False,
        run_modal=False,
        run_out_of_plane=False,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()

    assert d["thermal"] == {}, (
        f"thermal must be empty dict when run_thermal=False; got: {d['thermal']}"
    )
    assert d["robustness"] == {}, (
        f"robustness must be empty dict when run_robustness=False; got: {d['robustness']}"
    )
    assert d["modal"] == {}, (
        f"modal must be empty dict when run_modal=False; got: {d['modal']}"
    )
    assert d["out_of_plane"] == {}, (
        f"out_of_plane must be empty dict when run_out_of_plane=False; got: {d['out_of_plane']}"
    )


# ---------------------------------------------------------------------------
# 7. Modal section carries "input_clamped" key with frequencies_hz list
# ---------------------------------------------------------------------------

def test_modal_section_contains_input_clamped():
    """modal section must have 'input_clamped' with a frequencies_hz list (no error)."""
    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    config = ScorecardConfig(
        run_robustness=False,
        run_thermal=False,
        run_modal=True,
        run_out_of_plane=False,
        robustness_samples=2,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    d = sc.to_dict()
    modal = d["modal"]

    assert "error" not in modal, f"modal section has unexpected error: {modal.get('error')}"
    assert "input_clamped" in modal, (
        f"modal section must contain 'input_clamped' key; got keys: {list(modal.keys())}"
    )

    clamped = modal["input_clamped"]
    assert "error" not in clamped, (
        f"input_clamped must not have error; got: {clamped.get('error')}"
    )
    assert "frequencies_hz" in clamped, (
        f"input_clamped must have 'frequencies_hz'; got keys: {list(clamped.keys())}"
    )
    assert isinstance(clamped["frequencies_hz"], list), (
        f"input_clamped['frequencies_hz'] must be a list; got {type(clamped['frequencies_hz'])}"
    )
    assert len(clamped["frequencies_hz"]) >= 1, (
        f"input_clamped must have at least one frequency; got: {clamped['frequencies_hz']}"
    )


# ---------------------------------------------------------------------------
# 8. _extract_scorecard_summary returns first_mode_clamped_hz key
# ---------------------------------------------------------------------------

def test_extract_scorecard_summary_has_clamped_key():
    """_extract_scorecard_summary must return 'first_mode_clamped_hz' key (not None)."""
    from flexure_designer_gen3.builder.tree_scorecard import _extract_scorecard_summary

    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    config = ScorecardConfig(
        run_robustness=False,
        run_thermal=False,
        run_modal=True,
        run_out_of_plane=False,
        robustness_samples=2,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    summary = _extract_scorecard_summary(sc.to_dict())

    assert "first_mode_clamped_hz" in summary, (
        f"_extract_scorecard_summary must return 'first_mode_clamped_hz'; "
        f"got keys: {list(summary.keys())}"
    )
    # The value must be a float (not None) when modal runs successfully.
    val = summary["first_mode_clamped_hz"]
    assert val is not None, (
        "first_mode_clamped_hz must not be None when modal section succeeds"
    )
    assert isinstance(val, float), (
        f"first_mode_clamped_hz must be a float; got {type(val)}: {val!r}"
    )


# ---------------------------------------------------------------------------
# 9. build_scorecard_table_md contains the new column header
# ---------------------------------------------------------------------------

def test_build_scorecard_table_md_has_clamped_column():
    """build_scorecard_table_md must include the first_mode_clamped_hz column header."""
    from flexure_designer_gen3.builder.tree_scorecard import build_scorecard_table_md

    tree = _make_compound_tree()
    screen_spec = ScreenSpec(target_ratio=1.0, ratio_rel_tol=0.5)
    config = ScorecardConfig(
        run_robustness=False,
        run_thermal=False,
        run_modal=True,
        run_out_of_plane=False,
        robustness_samples=2,
    )

    sc = scorecard_for_tree(tree, screen_spec, config)
    # build_scorecard_table_md expects the candidates list from run_report.json format.
    candidates = [{"scorecard": sc.to_dict()}]
    table_md = build_scorecard_table_md(candidates)

    assert table_md, "build_scorecard_table_md must return non-empty string"
    assert "first_mode_clamped_hz" in table_md, (
        f"Markdown table must contain 'first_mode_clamped_hz' column header; "
        f"got:\n{table_md}"
    )
