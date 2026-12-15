"""Proposer gym benchmark runner.

Drives a Proposer through the existing propose_and_screen → (optional) verify →
manufacturability pipeline, scores each goal with proposer_score.RungScore, and
writes a scoreboard JSON + appends a leaderboard JSONL row.

Library entry point: run_bench(...). CLI: see __main__.

Usage:
    source .venv/bin/activate
    python3 scripts/run_proposer_bench.py --proposer anthropic --version v1 \\
        --tiers T0,T1,T2,T3 --depth full --n 16 --rounds 3 --lever-label baseline \\
        --out-dir runs_gen3/.proposer_bench/baseline
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import sys
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "src"))

import flexure_designer_gen3.builder  # noqa: F401,E402  — registers modules
from flexure_designer_gen3.builder.proposer import (  # noqa: E402
    Proposer,
    propose_and_screen,
)
from flexure_designer_gen3.builder.proposer_bench import (  # noqa: E402
    BENCH_VERSION,
    bench_goal_extra_guidance,
    bench_goal_fewshot,
    bench_goal_reflection,
    bench_goal_to_screen_spec,
    load_bench,
)
from flexure_designer_gen3.builder.proposer_score import (  # noqa: E402
    RungScore,
    record_partial_credit,
    score_goal,
)

logger = logging.getLogger("run_proposer_bench")


def _count_manufacturable(verified_records: list) -> int:
    """Count verified+audit-valid candidates that also have 0 wire-EDM fusing gaps."""
    from flexure_designer_gen3.builder.tree import tree_from_dict, expand_tree  # noqa: PLC0415
    from flexure_designer_gen3.builder.fabrication import refine_slot_plate  # noqa: PLC0415

    n = 0
    for vr in verified_records:
        if getattr(vr, "tier", None) != "verified" or getattr(vr, "badge", None) != "audit-valid":
            continue
        try:
            comp = expand_tree(tree_from_dict(vr.tree_dict))
            _, rep = refine_slot_plate(comp, process="wire_edm")
            if len(rep.get("fusing_gaps", [])) == 0:
                n += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "manufacturability check failed on a verified candidate "
                "(not counted): %s: %s", type(exc).__name__, exc,
            )
            continue  # un-exportable → not counted as manufacturable
    return n


def _gate_passes(comp) -> bool:
    """Whether *comp* clears the full wire-EDM manufacturability gate.

    Phase 3a: informational second opinion alongside the fusing-gaps proxy.
    Fail-closed — any error treated as not passing.
    """
    from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: PLC0415
        gate_manufacturability,
    )

    try:
        return bool(gate_manufacturability(comp, process="wire_edm").passed)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "manufacturability gate raised on a verified candidate "
            "(not counted): %s: %s", type(exc).__name__, exc,
        )
        return False


def _count_gate_manufacturable(verified_records: list) -> int:
    """Phase-3a informational count: verified+audit-valid candidates that PASS
    the full ``gate_manufacturability(..., process="wire_edm")`` gate.

    Mirrors ``_count_manufacturable``'s record filtering exactly but decides via
    the full gate instead of the 0-fusing-gaps proxy. Persisted ALONGSIDE the
    proxy (non-authoritative) so the gate vs proxy can be compared on real runs
    before Phase 3b flips authority.
    """
    from flexure_designer_gen3.builder.tree import tree_from_dict, expand_tree  # noqa: PLC0415

    n = 0
    for vr in verified_records:
        if getattr(vr, "tier", None) != "verified" or getattr(vr, "badge", None) != "audit-valid":
            continue
        try:
            comp = expand_tree(tree_from_dict(vr.tree_dict))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "gate manufacturability check could not expand a verified "
                "candidate (not counted): %s: %s", type(exc).__name__, exc,
            )
            continue
        if _gate_passes(comp):
            n += 1
    return n


def _verify_diagnostic(vr) -> dict[str, Any]:
    """Compact per-survivor verify summary — WHY it verified or failed verify."""
    return {
        "tier": getattr(vr, "tier", None),
        "badge": getattr(vr, "badge", None),
        "issues": list(getattr(vr, "issues", []) or [])[:6],
        "warnings": list(getattr(vr, "warnings", []) or [])[:6],
        "verify_error": getattr(vr, "verify_error", None),
        "verified_signed_ratio": getattr(vr, "verified_signed_ratio", None),
        "verified_converged": getattr(vr, "verified_converged", None),
        "verified_input_stroke_ok": getattr(vr, "verified_input_stroke_ok", None),
        "verified_max_combined_stress_mpa": getattr(vr, "verified_max_combined_stress_mpa", None),
        "dual_ok": getattr(vr, "dual_ok", None),
        "screen_ratio": getattr(vr, "screen_ratio", None),
    }


def _top_killed(killed_records: list, target_ratio: float | None, k: int = 5) -> list[dict[str, Any]]:
    """The k killed trees closest to passing (highest partial credit) + their reasons."""
    scored = sorted(
        killed_records,
        key=lambda r: record_partial_credit(r, target_ratio),
        reverse=True,
    )
    return [
        {
            "partial_credit": round(record_partial_credit(r, target_ratio), 6),
            "screen_ratio": r.ratio,
            "kill_reasons": list(r.kill_reasons),
        }
        for r in scored[:k]
    ]


def run_bench(
    proposer: Proposer,
    version: str = BENCH_VERSION,
    tiers: list[str] | None = None,
    depth: str = "screen",
    n_per_round: int = 8,
    max_rounds: int = 1,
    out_dir: Path | str | None = None,
    lever_label: str = "unlabeled",
    feedback_mode: str = "counts",
    fewshot: bool = False,
    fewshot_holdout: bool = False,
    reflect: bool = False,
) -> dict[str, Any]:
    """Run the benchmark and return the scoreboard dict.

    depth: "screen" (cheap, survivors + partial credit) or "full" (also verify +
    manufacturability). Writes <out_dir>/scoreboard.json and appends a row to
    <out_dir>/leaderboard.jsonl when out_dir is given.

    feedback_mode: "counts" (champion: count-only between-round feedback) or
    "metric" (Lever 1: metric-specific actionable feedback).
    """
    feedback_builder = None
    if feedback_mode == "metric":
        from flexure_designer_gen3.builder.proposer_feedback import (  # noqa: PLC0415
            build_metric_feedback,
        )
        feedback_builder = build_metric_feedback
    elif feedback_mode != "counts":
        raise ValueError(f"unknown feedback_mode {feedback_mode!r}; use 'counts' or 'metric'")

    goals = load_bench(version)
    if tiers is not None:
        goals = tuple(g for g in goals if g.tier in set(tiers))

    goal_scores: list[RungScore] = []
    diagnostics: dict[str, Any] = {}
    for goal in goals:
        screen_spec = bench_goal_to_screen_spec(goal)
        extra = bench_goal_extra_guidance(goal)
        if fewshot or fewshot_holdout:
            extra = (extra or "") + bench_goal_fewshot(goal, holdout=fewshot_holdout)
        if reflect:
            extra = (extra or "") + bench_goal_reflection(goal)
        survivors, all_records = propose_and_screen(
            goal.goal_text, screen_spec, proposer,
            n_per_round=n_per_round, max_rounds=max_rounds, extra_guidance=extra,
            feedback_builder=feedback_builder,
        )

        verified_records = None
        manuf = None
        gate_manuf = None
        if depth == "full" and survivors:
            from flexure_designer_gen3.builder.tree import tree_from_dict  # noqa: PLC0415
            from flexure_designer_gen3.builder.tree_verify import verify_records  # noqa: PLC0415
            dual_spec = screen_spec.dual_spec
            pairs = [(tree_from_dict(r.tree_dict), r) for r in survivors]
            verified_records = verify_records(pairs, dual_spec=dual_spec)
            # Phase 3b: the full gate is the AUTHORITATIVE manufacturability count
            # (drives the leaderboard via manufacturable_verified); the old
            # zero-fusing-gaps proxy is demoted to a provenance column.
            gate_manuf = _count_gate_manufacturable(verified_records)
            manuf = _count_manufacturable(verified_records)  # demoted proxy

        rs = score_goal(
            goal.id, goal.target_ratio, survivors, all_records,
            verified_records=verified_records, manufacturable_count=manuf,
            gate_manufacturable_count=gate_manuf,
        )
        goal_scores.append(rs)

        # Diagnostics: WHY survivors failed verify + the closest killed trees.
        # This is what the improvement-loop analyst reads to choose the next lever.
        killed = [r for r in all_records if r.verdict == "kill"]
        diagnostics[goal.id] = {
            "survivors_verify": (
                [_verify_diagnostic(vr) for vr in verified_records]
                if verified_records is not None else []
            ),
            "top_killed": _top_killed(killed, goal.target_ratio),
        }

    usage = getattr(proposer, "total_usage", None)
    cost = getattr(proposer, "total_cost_usd", None)
    if usage is not None and cost is not None:
        usage = {**usage, "total_cost_usd": round(float(cost), 4)}
    generated_at = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    scoreboard = {
        "schema": "proposer_gym_scoreboard_v1",
        "generated_at": generated_at,
        "bench_version": version,
        "depth": depth,
        "n_per_round": n_per_round,
        "max_rounds": max_rounds,
        "lever_label": lever_label,
        "feedback_mode": feedback_mode,
        "fewshot": fewshot,
        "fewshot_holdout": fewshot_holdout,
        "reflect": reflect,
        "goals": [rs.to_dict() for rs in goal_scores],
        "tier_rollup": _tier_rollup(goals, goal_scores),
        "usage": usage,
        "diagnostics": diagnostics,
    }

    if out_dir is not None:
        # Strict writer (NaN/Inf -> None): bench metrics can carry non-finite
        # floats; permissive json.dumps would emit invalid JSON in the exact
        # evidence path Part 3a makes durable (reviewer Part-3a-backend F2).
        from flexure_designer_gen3.builder._json_strict import dumps_strict
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "scoreboard.json").write_text(dumps_strict(scoreboard, indent=2))
        (out / "diagnostics.json").write_text(dumps_strict(diagnostics, indent=2))
        with (out / "leaderboard.jsonl").open("a") as fh:
            fh.write(dumps_strict({
                "generated_at": generated_at,
                "lever_label": lever_label,
                "bench_version": version,
                "depth": depth,
                "scores": scoreboard["goals"],
                "usage": usage,
            }) + "\n")
    return scoreboard


def _tier_rollup(goals, goal_scores) -> dict[str, Any]:
    """Per-tier summary: survivors + peak partial credit + verified counts."""
    by_id = {g.id: g for g in goals}
    rollup: dict[str, dict[str, Any]] = {}
    for rs in goal_scores:
        tier = by_id[rs.goal_id].tier
        t = rollup.setdefault(tier, {"survivors": 0, "verified": 0,
                                     "manufacturable_verified": 0,
                                     "fusing_gaps_manufacturable": 0,
                                     "peak_partial_credit": 0.0, "n_goals": 0})
        t["survivors"] += rs.survivors
        t["verified"] += rs.verified or 0
        t["manufacturable_verified"] += rs.manufacturable_verified or 0
        t["fusing_gaps_manufacturable"] += rs.fusing_gaps_manufacturable or 0
        t["peak_partial_credit"] = max(t["peak_partial_credit"], rs.best_partial_credit)
        t["n_goals"] += 1
    return rollup


def main() -> int:
    ap = argparse.ArgumentParser(description="Proposer gym benchmark runner.")
    ap.add_argument("--proposer", choices=["anthropic", "claudecli"], default="claudecli",
                    help="'claudecli' (default) = local Claude Code subscription via "
                         "the `claude -p` CLI; 'anthropic' = paid API.")
    ap.add_argument("--model", default=None,
                    help="Proposer model override (claudecli only; default = CLI session model).")
    ap.add_argument("--version", default=BENCH_VERSION)
    ap.add_argument("--tiers", default="T0,T1,T2,T3",
                    help="Comma-separated tier filter, e.g. T0,T1,T2,T3")
    ap.add_argument("--depth", choices=["screen", "full"], default="screen")
    ap.add_argument("--n", type=int, default=8, help="Trees per round.")
    ap.add_argument("--rounds", type=int, default=1, help="Max proposer rounds.")
    ap.add_argument("--lever-label", default="unlabeled")
    ap.add_argument("--feedback", choices=["counts", "metric"], default="counts",
                    help="Between-round feedback mode: 'counts' (champion) or "
                         "'metric' (Lever 1: metric-specific actionable feedback).")
    ap.add_argument("--fewshot", action="store_true",
                    help="Lever 2: append a worked-example block from each goal's "
                         "OWN known winner (replication; leaked for same rung).")
    ap.add_argument("--fewshot-holdout", action="store_true",
                    help="Lever 2b: few-shot from a RELATED different-rung winner "
                         "(non-leaked generalisation test).")
    ap.add_argument("--reflect", action="store_true",
                    help="Lever 3: append a self-check block (ratio/parasitic/F1) "
                         "asking the model to filter its own proposals.")
    ap.add_argument("--out-dir", default="runs_gen3/.proposer_bench/adhoc")
    args = ap.parse_args()

    if args.proposer == "claudecli":
        from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer
        proposer = ClaudeCodeProposer(model=args.model)
    else:
        from flexure_designer_gen3.builder.proposer import AnthropicProposer
        proposer = AnthropicProposer()

    scoreboard = run_bench(
        proposer=proposer, version=args.version,
        tiers=[t.strip() for t in args.tiers.split(",") if t.strip()],
        depth=args.depth, n_per_round=args.n, max_rounds=args.rounds,
        out_dir=args.out_dir, lever_label=args.lever_label,
        feedback_mode=args.feedback, fewshot=args.fewshot,
        fewshot_holdout=args.fewshot_holdout, reflect=args.reflect,
    )
    print(json.dumps(scoreboard["tier_rollup"], indent=2))
    print(json.dumps(scoreboard.get("usage"), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
