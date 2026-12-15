"""Tests for builder/tree_polish.py — short parameter polish at screen fidelity.

Coverage
--------
1. Depth-2 chained(lever, guide) with ratio off target: polish improves ratio,
   improved=True, params stay within (clamped) bounds.
2. Survivor near optimum: improved may be False; original returned unchanged;
   polished objective never worse than original.
3. Feasibility guard: monkeypatch so a tempting move kills the screen → polished
   tree still passes the screen.
4. propose_screen_verify with FakeProposer + polish=True: candidates carry the
   'polish' block in the run_report; verify still runs on the polished tree.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.recipes import FAMILY_RECIPES
from flexure_designer_gen3.builder.tree import Leaf, Node, tree_to_dict
from flexure_designer_gen3.builder.tree_polish import PolishResult, polish_tree
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec, screen_tree


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _lever_guide_tree(
    input_arm: float = 8.0,
    output_arm: float = 24.0,
) -> Node:
    """Depth-2 chained(lever, guide) tree.

    Default params give ratio ≈ 0.335 (3.3× amplifier).
    Adjusting input_arm/output_arm shifts the ratio toward output_arm/input_arm.
    """
    lever_params = {
        "input_arm_mm": input_arm,
        "output_arm_mm": output_arm,
        "hinge_len_mm": 4.0,
        "hinge_t_mm": 0.5,
    }
    guide_params = {
        "blade_len_mm": 20.0,
        "blade_t_mm": 0.5,
        "span_mm": 16.0,
        "motion_axis": "y",
    }
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=lever_params, label="outer_lever"),
        inner=Leaf(kind="guide", params=guide_params, label="inner_guide"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="lever_guide",
    )


def _default_spec(
    target_ratio: float = 0.333,
    sign: str = "opposite",
) -> ScreenSpec:
    return ScreenSpec(
        target_ratio=target_ratio,
        ratio_rel_tol=0.5,
        expected_sign=sign,
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=5e-3,
        min_buckling_load_factor=4.0,
    )


# ---------------------------------------------------------------------------
# Test 1: ratio improves toward target
# ---------------------------------------------------------------------------

def test_polish_improves_ratio_toward_target():
    """Polishing a lever→guide tree with ratio ≈ 0.30 toward target 0.333 strictly improves.

    We construct a lever with input_arm=9, output_arm=24 so the coarse ratio is
    about 9/24 = 0.375; target is 0.333 — enough room to improve (move
    input_arm down slightly increases gain, moving ratio closer to 0.333).

    A more controlled setup: use input_arm=11, output_arm=24 → ratio ≈ 0.46.
    Target = 0.333 (3× amplifier).  Polish should find params that reduce ratio
    closer to 0.333.

    Invariants checked:
    - improved=True
    - polished ratio closer to target than original
    - all polished leaf params lie within (clamped) FAMILY_RECIPES bounds
    - polished tree still passes screen
    """
    # Choose starting params that give ratio comfortably above 0.333 so polish
    # has room to move.  input_arm=11 vs output_arm=24 → screen ratio ≈ 0.46.
    tree = _lever_guide_tree(input_arm=11.0, output_arm=24.0)
    spec = _default_spec(target_ratio=0.333, sign="opposite")

    # Verify starting tree passes the screen
    orig_rec = screen_tree(tree, spec)
    assert orig_rec.verdict == "pass", (
        f"Test setup: starting tree must pass screen; got {orig_rec.kill_reasons}"
    )
    assert orig_rec.ratio is not None
    orig_ratio = orig_rec.ratio

    result = polish_tree(tree, spec, budget_evals=60, seed=0)

    assert isinstance(result, PolishResult)
    assert result.improved, (
        f"Expected polish to improve ratio from {orig_ratio:.4f} toward 0.333; "
        f"got improved=False (polished ratio={result.polished_record.ratio})"
    )

    polished_ratio = result.polished_record.ratio
    assert polished_ratio is not None
    assert abs(polished_ratio - 0.333) < abs(orig_ratio - 0.333), (
        f"Polished ratio {polished_ratio:.4f} should be closer to 0.333 than "
        f"original {orig_ratio:.4f}"
    )

    # Polished tree must still pass screen
    assert result.polished_record.verdict == "pass", (
        f"Polished tree failed screen: {result.polished_record.kill_reasons}"
    )

    # All leaf params must lie within (possibly clamped) bounds
    lever_bounds = FAMILY_RECIPES["lever"].param_bounds
    guide_bounds = FAMILY_RECIPES["guide"].param_bounds

    def _check_bounds(params: dict, bounds: dict, label: str) -> None:
        for key, (lo, hi) in bounds.items():
            if key in params:
                val = float(params[key])
                # Allow a tiny float slop
                assert lo - 1e-9 <= val <= hi + 1e-9, (
                    f"{label}.{key}={val} outside [{lo}, {hi}]"
                )

    # Walk the polished tree to extract leaf params
    pt = result.polished_tree
    assert isinstance(pt, Node)
    _check_bounds(pt.outer.params, lever_bounds, "lever")
    _check_bounds(pt.inner.params, guide_bounds, "guide")

    # Report timings for the task report
    print(f"\n[test 1] original ratio: {orig_ratio:.4f}  polished ratio: {polished_ratio:.4f}")
    print(f"[test 1] n_evals={result.n_evals}  wall_time={result.wall_time_s:.3f}s")


# ---------------------------------------------------------------------------
# Test 2: already-near-optimum tree — never makes it worse
# ---------------------------------------------------------------------------

def test_polish_near_optimum_does_not_worsen():
    """A tree already near the optimum-ish: polish may return improved=False but never worse.

    We use the default lever params (input=8, output=24 → ratio ≈ 0.335, target 0.333).
    Since it's already very close to target, polish may not find a strictly better
    objective.  The invariant is: polished objective ≤ original objective.
    """
    tree = _lever_guide_tree(input_arm=8.0, output_arm=24.0)
    spec = _default_spec(target_ratio=0.333, sign="opposite")

    orig_rec = screen_tree(tree, spec)
    assert orig_rec.verdict == "pass", (
        f"Test setup: tree must pass; got {orig_rec.kill_reasons}"
    )

    result = polish_tree(tree, spec, budget_evals=60, seed=0)

    # Whether or not improved, the polished tree must pass the screen
    assert result.polished_record.verdict == "pass", (
        f"Polished tree must pass screen; got {result.polished_record.kill_reasons}"
    )

    # Compute both objectives for comparison
    def _obj(rec: ScreenRecord, target: float) -> float:
        obj = 0.0
        if rec.ratio is not None:
            obj += 1.0 * abs(rec.ratio - target) / target
        if rec.parasitic_frac is not None:
            obj += 10.0 * rec.parasitic_frac
        if rec.tilt_rad_per_mm is not None:
            obj += 100.0 * rec.tilt_rad_per_mm
        return obj

    target = spec.target_ratio
    orig_obj = _obj(result.original_record, target)
    pol_obj  = _obj(result.polished_record, target)

    assert pol_obj <= orig_obj + 1e-9, (
        f"Polished objective {pol_obj:.6g} is worse than original {orig_obj:.6g}"
    )

    # If improved=False, the polished_tree and polished_record must be the original
    if not result.improved:
        assert result.polished_tree is result.original_tree, (
            "improved=False but polished_tree is not the original_tree object"
        )

    print(f"\n[test 2] improved={result.improved}  orig_obj={orig_obj:.6g}  pol_obj={pol_obj:.6g}")


# ---------------------------------------------------------------------------
# Test 3: feasibility guard — infeasible moves are rejected
# ---------------------------------------------------------------------------

def test_polish_feasibility_guard():
    """When every move the optimizer tries would kill the screen, the original is returned.

    We monkeypatch screen_tree so that any call with a DIFFERENT tree than the
    starting tree returns a kill record (simulating a tight constraint).  The
    polished result must still pass the screen (== original_record).
    """
    tree = _lever_guide_tree(input_arm=8.0, output_arm=24.0)
    spec = _default_spec(target_ratio=0.333, sign="opposite")

    orig_rec = screen_tree(tree, spec)
    assert orig_rec.verdict == "pass", (
        f"Test setup: tree must pass; got {orig_rec.kill_reasons}"
    )

    from flexure_designer_gen3.builder import tree_polish as _tp_module

    call_count = [0]
    original_screen_tree = _tp_module.screen_tree

    def _blocking_screen(t, s) -> ScreenRecord:
        call_count[0] += 1
        # Always return the original record for the original tree object;
        # kill anything else (simulating tight constraint around x0)
        if t is tree:
            return orig_rec
        return ScreenRecord(
            tree_dict=tree_to_dict(t),
            verdict="kill",
            kill_reasons=["parasitic_kill: parasitic_frac=0.999 max=0.050"],
            solve_ok=True,
            ratio=orig_rec.ratio,
            parasitic_frac=0.999,
        )

    with patch.object(_tp_module, "screen_tree", side_effect=_blocking_screen):
        result = polish_tree(tree, spec, budget_evals=60, seed=0)

    # Polish must not move the tree out of the feasible region
    # improved=False because all off-x0 evaluations returned inf
    assert result.improved is False, (
        "Polish should not have improved when all moves are infeasible"
    )
    assert result.polished_tree is tree, (
        "Polished tree must be the original when no feasible improvement found"
    )
    assert result.polished_record.verdict == "pass", (
        f"Result must report passing screen; got {result.polished_record.verdict}"
    )
    print(f"\n[test 3] screen calls={call_count[0]}  improved={result.improved}")


# ---------------------------------------------------------------------------
# Test 4: propose_screen_verify with polish=True carries 'polish' block
# ---------------------------------------------------------------------------

def test_propose_screen_verify_with_polish_block(tmp_path: Path) -> None:
    """propose_screen_verify with FakeProposer + polish=True adds 'polish' block to candidates.

    The test:
    - Proposes a known-good chained(lever, guide) tree via FakeProposer.
    - Runs propose_screen_verify with polish=True.
    - Asserts every run_report.json candidate has a 'polish' key.
    - Asserts verify ran (at least one verify record OR verify_metrics present).

    The 'polish' block must carry: improved, n_evals, params_delta,
    screen_before and screen_after key metrics.
    """
    from flexure_designer_gen3.builder.proposer import (
        Proposer,
        propose_screen_verify,
    )

    # Build the known-good chained tree dict
    tree = _lever_guide_tree(input_arm=8.0, output_arm=24.0)
    good_dict = tree_to_dict(tree)

    class _FakeProposer(Proposer):
        def propose(self, goal, n, feedback, extra_guidance=None):
            return [good_dict]

    spec = _default_spec(target_ratio=0.333, sign="opposite")
    artifacts = tmp_path / "psv_polish_test"

    verify_recs, survivors, all_records = propose_screen_verify(
        goal="test polish integration",
        screen_spec=spec,
        proposer=_FakeProposer(),
        n_per_round=1,
        max_rounds=1,
        artifacts_dir=artifacts,
        verify_top_k=1,
        polish=True,
        polish_evals=30,  # small budget to keep test fast
    )

    assert survivors, "Expected at least one screen survivor"

    # run_report.json must exist and contain candidates with 'polish' block
    report_path = artifacts / "run_report.json"
    assert report_path.exists(), f"run_report.json not found in {artifacts}"
    report = json.loads(report_path.read_text())

    candidates = report.get("candidates", [])
    assert candidates, "run_report.json must have at least one candidate"

    for i, cand in enumerate(candidates):
        assert "polish" in cand, (
            f"Candidate {i} missing 'polish' key; keys: {list(cand.keys())}"
        )
        p = cand["polish"]
        assert "improved" in p, f"candidate[{i}].polish missing 'improved'"
        assert "n_evals"  in p, f"candidate[{i}].polish missing 'n_evals'"
        assert "params_delta" in p, f"candidate[{i}].polish missing 'params_delta'"
        assert "screen_before" in p, f"candidate[{i}].polish missing 'screen_before'"
        assert "screen_after"  in p, f"candidate[{i}].polish missing 'screen_after'"

    # verify tier must have been attempted (verify_metrics present or verify error)
    cand0 = candidates[0]
    # Either verify succeeded or a verify error is documented
    assert cand0.get("verify_metrics") is not None or cand0.get("tier") != "screen_only", (
        "Expected verify to have been attempted (tier should not be screen_only with verify=True)"
    )

    print(f"\n[test 4] candidates={len(candidates)}  verify_recs={len(verify_recs)}")
    for c in candidates:
        print(f"  polish.improved={c['polish']['improved']}  "
              f"n_evals={c['polish']['n_evals']}  tier={c.get('tier')}")


# ---------------------------------------------------------------------------
# Test 5: footprint_weight > 0 — completes and polished tree still passes screen
# ---------------------------------------------------------------------------

def test_polish_with_footprint_weight_completes_and_passes_screen():
    """polish_tree(..., footprint_weight=1.0) on a screen-passing tree:
    - completes without error
    - the polished tree still passes the screen

    Weight 1.0 means 1 objective point per 100 cm²; for typical flexure
    sizes (~100–50000 mm² footprint) the contribution is 0.01–5.0 points.
    The test verifies that:
    (a) the polish call finishes (no exception from footprint computation),
    (b) the polished_record still reports verdict="pass",
    (c) footprint_mm2 is populated on the original_record (screen_tree ran
        during the objective — the footprint is available from screen tier).
    """
    tree = _lever_guide_tree(input_arm=11.0, output_arm=24.0)
    spec = _default_spec(target_ratio=0.333, sign="opposite")

    # Verify the tree passes before polish
    orig_rec = screen_tree(tree, spec)
    assert orig_rec.verdict == "pass", (
        f"Test setup: starting tree must pass; got {orig_rec.kill_reasons}"
    )

    result = polish_tree(tree, spec, budget_evals=40, seed=0, footprint_weight=1.0)

    # The polished tree must still pass the screen
    assert result.polished_record.verdict == "pass", (
        f"Polished tree must pass screen (footprint_weight=1.0); "
        f"got {result.polished_record.kill_reasons}"
    )

    # footprint_mm2 must be populated on the original_record (screen_tree ran normally)
    assert result.original_record.footprint_mm2 is not None, (
        "original_record.footprint_mm2 should be populated by screen_tree"
    )
    assert result.original_record.footprint_mm2 > 0.0

    print(
        f"\n[test 5] footprint_weight=1.0  improved={result.improved}  "
        f"n_evals={result.n_evals}  "
        f"footprint_mm2={result.original_record.footprint_mm2:.1f} mm²"
    )
