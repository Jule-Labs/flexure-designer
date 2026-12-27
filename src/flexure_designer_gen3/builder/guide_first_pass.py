"""Measure the first Studio pass in creation order for a seeded Evolve guide run."""

import argparse
import json
from pathlib import Path

from . import guide_evolution, guide_finalists, guide_search


def benchmark(req, mode, generations):
    """Finish the screening run before independently checking its trial sequence."""
    run = guide_evolution.run(req, mode, generations)
    attempts = []
    first = None
    for trial in run["trials"]:
        base = guide_search.build(req.selection, trial["family"])
        comp = guide_search.resized(base, trial["widths"])
        checked = guide_finalists._verify(req.selection, comp)
        attempts.append({"trial": trial, "verification": checked})
        if checked["status"] == "verified":
            first = len(attempts)
            break
    return {
        "example": guide_finalists.CONTROL,
        "mode": mode,
        "seed": req.seed,
        "locked": req.locked,
        "brief": req.brief.model_dump(),
        "control_selection": req.selection.model_dump(),
        "generations": generations,
        "screen_budget": generations * guide_evolution.POPULATION,
        "screens_completed": len(run["trials"]),
        "first_verified_at": first,
        "attempts": attempts,
        "scope": "Studio simulation only. Positions count trials from one in creation order.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=guide_evolution.MODES, required=True)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--generations", type=int, default=3)
    parser.add_argument("--lock-ba", action="store_true")
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ValueError("Choose a new report path.")
        req = guide_evolution.control(args.seed, args.lock_ba)
        result = benchmark(req, args.mode, args.generations)
        text = json.dumps(result, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError, ArithmeticError, RuntimeError) as exc:
        parser.error(str(exc))
    print("Completed screens:", result["screens_completed"])
    print("Studio attempts:", len(result["attempts"]))
    if result["first_verified_at"] is None:
        print("No verified pass in the evaluated trials.")
    else:
        print("First verified pass at evaluation", result["first_verified_at"])


if __name__ == "__main__":
    main()
