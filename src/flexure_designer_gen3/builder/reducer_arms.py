"""Screen matched output-arm lengths on the two-stage S6 reducer."""

import argparse
import json
import math
from pathlib import Path

from ..design_agent.bounded import bounded_evaluate
from .design_bench.oop_payload import with_plate_depth
from .design_bench.pilot_baselines import _s6_two_lever_into_compound
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"


def study(depth_mm, arms_mm):
    req = load_pilot_spec(SPEC)
    low, high = req.plate_depth_range_mm
    if not math.isfinite(depth_mm) or not low <= depth_mm <= high:
        raise ValueError(f"Choose a plate depth from {low:g} to {high:g} mm.")
    if not arms_mm or any(not math.isfinite(a) or a <= 0 for a in arms_mm):
        raise ValueError("Choose finite positive output arms in mm.")
    if len(set(arms_mm)) != len(arms_mm):
        raise ValueError("Choose distinct output arms.")
    lower, upper = req.resolved_ratio_band
    trials = []
    for arm in arms_mm:
        layout = _s6_two_lever_into_compound(True, 20.0, output_arm_mm=arm)
        comp = with_plate_depth(layout, depth_mm)
        card = bounded_evaluate(comp, req, tier="fast", timeout_s=300).to_dict()
        inputs = card["gate_inputs"]
        ratio = inputs.get("G2.realized_ratio_in_over_out", {}).get("value")
        trials.append(
            {
                "output_arm_mm": arm,
                "ratio_in_over_out": ratio,
                "ratio_in_band": lower <= ratio <= upper if ratio is not None else None,
                "in_plane_hz": inputs.get("G5.payload_f1_hz", {}).get("value"),
                "out_of_plane_hz": inputs.get("G5.oop_f1_hz", {}).get("value"),
                "missed": [
                    d["metric"]
                    for d in card["diagnostics"]
                    if d["margin_frac"] is not None and d["margin_frac"] < 0
                ],
                "scorecard": card,
            }
        )
    return {
        "requirements": req.to_dict(),
        "spec_sha256": spec_sha256(SPEC),
        "depth_mm": depth_mm,
        "input_arm_mm": 40.0,
        "scope": "Single-mesh simulation only. No verified designs.",
        "trials": trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--depth-mm", type=float, required=True)
    parser.add_argument("--arm-mm", type=float, nargs="+", required=True)
    args = parser.parse_args()
    try:
        if args.output.exists() or not args.output.parent.is_dir():
            raise ValueError("Choose a new report path in an existing directory.")
        result = study(args.depth_mm, args.arm_mm)
        text = json.dumps(result, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(result["scope"])
    for row in result["trials"]:
        ratio = row["ratio_in_over_out"]
        label = "ratio unavailable"
        if ratio is not None:
            band = "inside band" if row["ratio_in_band"] else "outside band"
            label = f"ratio {ratio:.6g} ({band})"
        print(
            f"{row['output_arm_mm']:g} mm",
            label,
            row["scorecard"]["verdict"],
            "negative margins:",
            ", ".join(row["missed"]) or "none recorded",
        )


if __name__ == "__main__":
    main()
