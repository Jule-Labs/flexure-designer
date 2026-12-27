"""Measure the first Studio pass in creation order for a seeded Evolve guide run."""

import argparse
import json
from pathlib import Path

from . import guide_evolution, guide_finalists, guide_search


def benchmark(req, mode, generations, *, children_only=False):
    """Finish the screening run before independently checking its trial sequence."""
    run = guide_evolution.run(req, mode, generations)
    attempts = []
    first = None
    for trial in run["trials"]:
        if children_only and trial["generation"] == 0:
            continue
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
        "children_only": children_only,
        "scope": "Studio simulation only. Positions count attempts from one in creation order.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=guide_evolution.MODES, required=True)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--generations", type=int, default=3)
    parser.add_argument("--lock-ba", action="store_true")
    parser.add_argument(
        "--children-only", action="store_true", help="Skip shared starts during verification."
    )
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ValueError("Choose a new report path.")
        if not args.output.parent.is_dir():
            raise ValueError("Choose an existing output directory.")
        req = guide_evolution.control(args.seed, args.lock_ba)
        result = benchmark(req, args.mode, args.generations, children_only=args.children_only)
        text = json.dumps(result, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError, ArithmeticError, RuntimeError) as exc:
        parser.error(str(exc))
    print("Completed screens:", result["screens_completed"])
    print("Studio attempts:", len(result["attempts"]))
    if not result["attempts"]:
        print("No children were generated for verification.")
    elif result["first_verified_at"] is None:
        print("No verified pass in the evaluated trials.")
    else:
        print("First verified pass at evaluation", result["first_verified_at"])


if __name__ == "__main__":
    main()
