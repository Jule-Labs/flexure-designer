"""Run full simulation checks on the fixed S6 reducer at one plate depth."""

import argparse
import json
import math
from pathlib import Path

from ..design_agent.bounded import bounded_evaluate
from .design_bench.pilot_baselines import S6_REFERENCE_NAME, s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"


def verify(depth_mm):
    req = load_pilot_spec(SPEC)
    low, high = req.plate_depth_range_mm
    if not math.isfinite(depth_mm) or not low <= depth_mm <= high:
        raise ValueError(f"Choose a plate depth from {low:g} to {high:g} mm.")
    comp = s6_reference_two_lever_guided(depth_mm)
    card = bounded_evaluate(comp, req, tier="full", timeout_s=300).to_dict()
    status = "inconclusive"
    if card["tier"] == "full" and card["spec_id"] == SPEC:
        status = {"pass": "verified", "fail": "failed"}.get(card["verdict"], status)
    return {
        "reference": S6_REFERENCE_NAME,
        "depth_mm": depth_mm,
        "requirements": req.to_dict(),
        "spec_sha256": spec_sha256(SPEC),
        "status": status,
        "scorecard": card,
        "scope": "S6 reference simulation only. No physical validation or fabrication approval.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--depth-mm", type=float, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists() or not args.output.parent.is_dir():
            raise ValueError("Choose a new report path in an existing directory.")
        result = verify(args.depth_mm)
        text = json.dumps(result, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"S6 simulation at {args.depth_mm:g} mm: {result['status']}")
    if result["status"] != "verified":
        print("Inspect the scorecard diagnostics and notes in", args.output)


if __name__ == "__main__":
    main()
