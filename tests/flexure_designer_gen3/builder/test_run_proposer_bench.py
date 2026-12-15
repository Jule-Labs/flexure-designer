"""End-to-end runner tests with a self-contained FakeProposer (no API)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder.proposer import Proposer

_REPO = Path(__file__).resolve().parents[3]
_RUNNER = _REPO / "scripts" / "run_proposer_bench.py"


def _load_runner():
    spec = importlib.util.spec_from_file_location("run_proposer_bench", _RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeProposer(Proposer):
    """Returns canned tree dicts round-by-round; ignores feedback."""

    def __init__(self, canned_rounds: list[list[dict[str, Any]]]) -> None:
        self._rounds = canned_rounds
        self._idx = 0

    def propose(self, goal, n, feedback, extra_guidance=None):
        out = self._rounds[self._idx] if self._idx < len(self._rounds) else []
        self._idx += 1
        return out


def _guide_tree_dict():
    """A real 1:1 guide tree that screens-pass for target_ratio=1.0."""
    return {
        "version": 1,
        "tree": {
            "type": "leaf", "kind": "guide",
            "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0,
                       "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                       "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
            "label": "guide"},
    }


def _lever_tree_dict():
    return {
        "version": 1,
        "tree": {
            "type": "leaf", "kind": "lever",
            "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                       "motion_axis": "y", "input_arm_mm": 100.0, "output_arm_mm": 1.0,
                       "hinge_len_mm": 5.0, "hinge_t_mm": 0.5},
            "label": "lever"},
    }


def test_run_bench_screen_only_scores_a_survivor(tmp_path):
    import json
    mod = _load_runner()
    fake = _FakeProposer([[_guide_tree_dict()]])
    scoreboard = mod.run_bench(
        proposer=fake, version="v1", tiers=["T0"], depth="screen",
        n_per_round=1, max_rounds=1, out_dir=tmp_path,
    )
    by_id = {g["goal_id"]: g for g in scoreboard["goals"]}
    t0 = by_id["T0_guide_1to1"]
    assert t0["survivors"] >= 1
    assert t0["manufacturable_verified"] is None  # screen depth
    assert (tmp_path / "leaderboard.jsonl").exists()
    assert (tmp_path / "scoreboard.json").exists()
    row = json.loads((tmp_path / "leaderboard.jsonl").read_text().splitlines()[0])
    assert "generated_at" in row and row["generated_at"].endswith("Z")
    assert "generated_at" in scoreboard


def test_run_bench_screen_only_zero_survival_records_credit(tmp_path):
    mod = _load_runner()
    fake = _FakeProposer([[_lever_tree_dict()]])
    scoreboard = mod.run_bench(
        proposer=fake, version="v1", tiers=["T2"], depth="screen",
        n_per_round=1, max_rounds=1, out_dir=tmp_path,
    )
    t2 = {g["goal_id"]: g for g in scoreboard["goals"]}["T2_printable_100x"]
    assert t2["survivors"] == 0
    assert 0.0 <= t2["best_partial_credit"] <= 1.0


def _reducer_tree_dict():
    """A 10:1 reducer tree (lever ia=80 oa=8 → guide) that verifies at coupled-FE.

    The plain 1:1 guide (_guide_tree_dict) screens-pass but fails the audit with
    "outside envelope" issues (bB and stage extend below y=0 in the default 90×46
    envelope).  This reducer tree clears both the T1 screen (ratio ≈ 10, tol 50%)
    and the full coupled-FE audit (badge == "audit-valid").
    """
    return {
        "version": 1,
        "tree": {
            "type": "node", "op": "nest_chained",
            "coupler_len_mm": 6.0, "coupler_t_mm": 0.2,
            "outer": {
                "type": "leaf", "kind": "lever",
                "params": {"input_arm_mm": 80.0, "output_arm_mm": 8.0,
                           "hinge_len_mm": 4.0, "hinge_t_mm": 0.5,
                           "blade_len_mm": 0.0, "blade_t_mm": 0.0,
                           "span_mm": 0.0, "motion_axis": "y"},
                "label": "lever"},
            "inner": {
                "type": "leaf", "kind": "guide",
                "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0,
                           "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                           "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
                "label": "guide"},
        },
    }


def test_run_bench_full_depth_counts_verified(tmp_path):
    """Full-depth e2e test: verify + manufacturability path exercises real coupled-FE.

    The plain 1:1 guide tree (_guide_tree_dict) screens-pass for T0 but fails the
    coupled-FE audit with "outside envelope" issues, so the test uses a known-good
    T1 reducer tree (lever ia=80/oa=8 → guide, ratio ≈ 10) that both screens-pass
    and reaches tier="verified"/badge="audit-valid" at coupled-FE fidelity.
    """
    mod = _load_runner()
    fake = _FakeProposer([[_reducer_tree_dict()]])
    scoreboard = mod.run_bench(
        proposer=fake, version="v1", tiers=["T1"], depth="full",
        n_per_round=1, max_rounds=1, out_dir=tmp_path,
    )
    goals_by_id = {g["goal_id"]: g for g in scoreboard["goals"]}
    # T1 has two goals; check the 10x one (which our reducer tree targets)
    t1 = goals_by_id["T1_reducer_10x"]
    # Full depth → verified + manufacturable_verified are measured ints (not None).
    assert t1["verified"] is not None
    assert t1["manufacturable_verified"] is not None
    assert t1["verified"] >= 1, (
        "the 10:1 reducer (lever ia=80/oa=8 → guide) should verify at coupled-FE fidelity"
    )


def test_full_depth_persists_verify_diagnostics(tmp_path):
    """Full depth must persist WHY each survivor verified or failed verify."""
    import json
    mod = _load_runner()
    fake = _FakeProposer([[_reducer_tree_dict()]])
    scoreboard = mod.run_bench(
        proposer=fake, version="v1", tiers=["T1"], depth="full",
        n_per_round=1, max_rounds=1, out_dir=tmp_path,
    )
    assert (tmp_path / "diagnostics.json").exists()
    diag = json.loads((tmp_path / "diagnostics.json").read_text())
    t1 = diag["T1_reducer_10x"]
    assert len(t1["survivors_verify"]) >= 1
    sv = t1["survivors_verify"][0]
    for k in ("badge", "tier", "issues", "verify_error", "verified_signed_ratio"):
        assert k in sv
    assert sv["tier"] == "verified"
    # also exposed in-memory on the returned scoreboard
    assert scoreboard["diagnostics"]["T1_reducer_10x"]["survivors_verify"]


def test_screen_depth_persists_top_killed(tmp_path):
    """Screen depth must persist the best killed trees + their kill reasons."""
    import json
    mod = _load_runner()
    fake = _FakeProposer([[_lever_tree_dict()]])
    mod.run_bench(
        proposer=fake, version="v1", tiers=["T2"], depth="screen",
        n_per_round=1, max_rounds=1, out_dir=tmp_path,
    )
    diag = json.loads((tmp_path / "diagnostics.json").read_text())
    tk = diag["T2_printable_100x"]["top_killed"]
    assert len(tk) >= 1
    assert "kill_reasons" in tk[0] and "partial_credit" in tk[0]
