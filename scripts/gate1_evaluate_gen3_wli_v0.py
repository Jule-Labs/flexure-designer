"""Gen 3 Gate 1 evaluator.

Per spec section 'Gate 1 - Gen 3 v0 Useful Evolver':
1. >= 50 valid architecture candidates across >= 3 family ids
2. Triage rejects with explicit reasons (no crashes)
3. >= 10 candidates reach linear FEA (verdict in {LINEAR_FAIL, ARCHITECTURAL_PASS, ...})
4. >= 3 candidates reach polish or final linear ranking
5. >= 1 candidate reaches nonlinear verification
6. Archive includes per-candidate explanations
7. Top candidate visually recognizable as a flexure
8. If 100:1 reduction requested: at least one composite reaches linear FEA
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def evaluate(run_dir: Path) -> dict:
    archive = json.loads((run_dir / "archive.json").read_text())
    entries = archive["entries"]
    family_count = len({e["family_id"] for e in entries})

    # Read config.json if available to determine expected minimum family count
    min_family_count = 3  # legacy default
    if (run_dir / "config.json").exists():
        config = json.loads((run_dir / "config.json").read_text())
        if "families" in config:
            min_family_count = len(config["families"])

    valid_count = sum(1 for e in entries if e["verdict"] != "REJECTED_GEOMETRY")
    reached_fea = sum(
        1 for e in entries
        if e["verdict"] in {"LINEAR_FAIL", "LINEAR_EVALUATED", "ARCHITECTURAL_PASS", "POLISH_FAIL", "POLISH_REJECTED", "NONLINEAR_FAIL", "PARETO_SURVIVOR", "TRUE_PASS"}
    )
    reached_polish = sum(
        1 for e in entries
        if e["verdict"] in {"POLISH_REJECTED", "POLISH_FAIL", "NONLINEAR_FAIL", "PARETO_SURVIVOR", "TRUE_PASS"}
    )
    # Phase H5 (2026-05-08): check 5 counts via the ``nonlinear_reached``
    # metric, NOT via verdict replacement. This preserves archive truth for
    # POLISH_REJECTED entries (their verdict stays POLISH_REJECTED even after
    # Phase H verification) while still recognising that Phase H was applied.
    # The verdict-based fallback fires ONLY when the metric is absent, so
    # pre-H5 archives generated before the metric existed still count via
    # their post-verify verdict (back-compat-only; do not extend).
    def _entry_reached_nonlinear(e: dict) -> bool:
        nl_reached = e.get("raw_metrics", {}).get("nonlinear_reached")
        if nl_reached is not None:
            try:
                return int(nl_reached) >= 1
            except (TypeError, ValueError):
                return False
        # back-compat for pre-H5 archives that don't carry the metric
        return e["verdict"] in {"NONLINEAR_FAIL", "PARETO_SURVIVOR", "TRUE_PASS"}

    reached_nonlinear = sum(1 for e in entries if _entry_reached_nonlinear(e))
    composite_reached_fea = sum(
        1 for e in entries
        if "_then_" in e["family_id"] or e["family_id"] == "stacked_compound"
        if e["verdict"] in {"LINEAR_FAIL", "LINEAR_EVALUATED", "ARCHITECTURAL_PASS", "POLISH_FAIL", "POLISH_REJECTED", "NONLINEAR_FAIL", "PARETO_SURVIVOR", "TRUE_PASS"}
    )

    checks = {
        "1_valid_count_50": valid_count >= 50,
        "1_family_count_meets_default": family_count >= min_family_count,
        "2_explicit_rejection_reasons": all(e.get("reason") for e in entries if e["verdict"].startswith("REJECTED")),
        "3_reached_fea_10": reached_fea >= 10,
        "4_reached_polish_3": reached_polish >= 3,
        "5_reached_nonlinear_1": reached_nonlinear >= 1,
        "6_archive_has_explanations": all(e.get("reason") for e in entries),
        "7_topology_observation_present": (run_dir / "topology_observation.json").exists(),
        "8_composite_reached_fea_when_100to1": composite_reached_fea >= 1,
    }
    verdict = "GATE1_PASS" if all(checks.values()) else "GATE1_FAIL"
    return {"verdict": verdict, "checks": checks, "summary": {
        "total_entries": len(entries),
        "valid_count": valid_count,
        "family_count": family_count,
        "min_family_count": min_family_count,
        "reached_fea": reached_fea,
        "reached_polish": reached_polish,
        "reached_nonlinear": reached_nonlinear,
    }}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    result = evaluate(args.run_dir)
    (args.run_dir / "gate1_evaluation.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["verdict"] == "GATE1_PASS" else 1)


if __name__ == "__main__":
    main()
