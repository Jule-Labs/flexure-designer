"""Compare Evolve guide strategies across matched seeds using beam screening only."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from itertools import groupby

from . import guide_evolution as evolution
from .guide_survivors import survivors


def _selection_changes(result: dict) -> list[dict]:
    """Compare one selection at a time, keeping the actual protected parents."""
    trials = result["trials"]
    generations = groupby(trials, key=lambda row: row["generation"])
    parents = []
    changes = []
    for (generation, children), ids in zip(generations, result["survivors"], strict=True):
        ordinary = survivors(parents + list(children), evolution.POPULATION, protect=False)
        parents = [trials[i] for i in ids]
        ordinary_ids = {row["id"] for row in ordinary}
        added = [i for i in ids if i not in ordinary_ids]
        if added:
            displaced = [row["id"] for row in ordinary if row["id"] not in ids]
            changes.append({
                "generation": generation,
                "added_ids": added,
                "displaced_ids": displaced,
                "promising_delta": (
                    sum(trials[i]["status"] == "promising" for i in added)
                    - sum(trials[i]["status"] == "promising" for i in displaced)
                ),
            })
    return changes


def _summary(seed: int, result: dict) -> dict:
    trials = result["trials"]
    promising = [t for t in trials if t["status"] == "promising"]
    children = [t for t in promising if t["generation"] > 0]
    failed = [t for t in trials if t["status"] == "failed"]
    unresolved = [t for t in trials if t["status"] == "inconclusive"]
    final = [trials[i] for i in result["survivors"][-1]]
    best = min(promising, key=lambda t: (t["rank"], t["id"]), default=None)
    summary = {
        "seed": seed,
        "mode": result["mode"],
        "evaluated": len(trials),
        "promising": len(promising),
        "promising_children": len(children),
        "failed": len(failed),
        "inconclusive": len(unresolved),
        "first_promising_evaluation": promising[0]["id"] + 1 if promising else None,
        "first_promising_child_evaluation": children[0]["id"] + 1 if children else None,
        "best_promising_id": best["id"] if best else None,
        "best_promising_force_n": best["metrics"]["force"] if best else None,
        "promising_families": sorted({t["family"] for t in promising}),
        "survivor_families": sorted({t["family"] for t in final}),
        "missed_checks": dict(
            Counter(k for t in failed for k in sorted(set(t["metrics"]["failed"])))
        ),
        "inconclusive_reasons": dict(Counter(t["reason"] for t in unresolved)),
    }
    if result["mode"] == "protected":
        summary["selection_changes"] = _selection_changes(result)
    return summary


def batch(seeds: list[int], generations: int, lock: bool) -> dict:
    """Run every strategy on the same control and budget for each distinct seed."""
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Provide one or more distinct seeds.")
    controls = [evolution.control(seed, lock) for seed in seeds]
    return {
        "example": "guide-6061-laser",
        "evidence": "Linear beam and geometry screening only",
        "brief": controls[0].brief.model_dump(),
        "locked": controls[0].locked,
        "generations": generations,
        "budget_per_mode": evolution.POPULATION * generations,
        "rows": [
            _summary(req.seed, evolution.run(req, mode, generations))
            for req in controls
            for mode in evolution.MODES
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", nargs="+", type=int, required=True)
    parser.add_argument("--generations", type=int, default=3, help="includes the starting designs")
    parser.add_argument("--lock-ba", action="store_true", help="hold blade bA at 0.6 mm")
    args = parser.parse_args()
    try:
        report = batch(args.seeds, args.generations, args.lock_ba)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
