"""Compare a common finished-width offset across a seeded S6 reducer population."""

import argparse
import json
from typing import Any

from .composition import composition_from_dict
from .design_bench.pilot_specs import load_pilot_spec
from .reducer_mutations import SPEC, generation
from .width_scenarios import WidthPlan
from .width_study import study_composition


def compare(seed: int, bias_mm: float) -> dict[str, Any]:
    """Apply one signed offset to all compliant features, without random sampling."""
    plan = WidthPlan(bias_mm=bias_mm)
    run = generation(seed)
    req = load_pilot_spec(SPEC)
    rows = []
    for trial in run["parents"] + run["children"]:
        comp = composition_from_dict(trial["composition"])
        rows.append(
            {
                **trial,
                "analysis": study_composition(comp, req.process, plan),
            }
        )
    return {
        "seed": seed,
        "spec_sha256": run["spec_sha256"],
        "process": req.process,
        "bias_mm": plan.bias_mm,
        "scope": "Deterministic beam and geometry study only. No yield or payload verification.",
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True, help="S6 search seed")
    parser.add_argument("--bias-mm", type=float, required=True, help="Signed finished-width change")
    args = parser.parse_args()
    try:
        report = compare(args.seed, args.bias_mm)
        print(json.dumps(report, indent=2, allow_nan=False))
    except ValueError as exc:
        parser.error(str(exc))
    return int(any(row["analysis"]["failed_solves"] for row in report["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
