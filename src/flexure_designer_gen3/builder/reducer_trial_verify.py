"""Rebuild selected first-generation S6 trials and check them against the full brief."""

import argparse
import json
from pathlib import Path
from typing import Any

from ..design_agent.bounded import bounded_evaluate
from .composition import composition_from_dict
from .design_bench.pilot_specs import load_pilot_spec
from .reducer_mutations import SPEC, generation
from .reducer_status import simulation_status


def verify(seed: int, ids: list[str]) -> dict[str, Any]:
    """Resolve the entire request before starting any expensive simulations."""
    run = generation(seed)
    pool = {row["id"]: row for row in run["parents"] + run["children"]}
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Choose one or more distinct trial IDs.")
    unknown = [key for key in ids if key not in pool]
    if unknown:
        raise ValueError(
            f"Unknown trial IDs for seed {seed}: {', '.join(unknown)}. "
            f"Available IDs: {', '.join(pool)}."
        )

    req = load_pilot_spec(SPEC)
    trials = []
    for key in ids:
        trial = pool[key]
        comp = composition_from_dict(trial["composition"])
        card = bounded_evaluate(comp, req, tier="full", timeout_s=300).to_dict()
        trials.append({**trial, "status": simulation_status(card), "scorecard": card})
    return {
        "seed": seed,
        "spec_sha256": run["spec_sha256"],
        "requirements": req.to_dict(),
        "trials": trials,
        "scope": "Full S6 simulation only. No physical validation or fabrication approval.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--output", type=Path, help="Write a new report file instead of stdout.")
    parser.add_argument("ids", nargs="+", help="Parent or child IDs for this seed, in check order.")
    args = parser.parse_args()
    try:
        path = args.output
        if path and (path.exists() or path.is_symlink() or not path.parent.is_dir()):
            raise ValueError("Choose a new report path in an existing directory.")
        report = verify(args.seed, args.ids)
        text = json.dumps(report, indent=2, allow_nan=False)
        if path:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(text + "\n")
        else:
            print(text)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
