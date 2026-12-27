"""Screen plate depths for the fixed 100:1 Evolve reducer reference."""

import argparse
import json
import math
from pathlib import Path

from .design_bench.evaluate import evaluate
from .design_bench.pilot_baselines import S6_REFERENCE_NAME, s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"


def screen(depths):
    req = load_pilot_spec(SPEC)
    low, high = req.plate_depth_range_mm
    if not depths or any(not math.isfinite(d) or not low <= d <= high for d in depths):
        raise ValueError(f"Choose plate depths from {low:g} to {high:g} mm.")
    if len(set(depths)) != len(depths):
        raise ValueError("Choose distinct plate depths.")
    rows = []
    for depth in depths:
        comp = s6_reference_two_lever_guided(depth)
        card = evaluate(comp, req, tier="fast").to_dict()
        inputs = card["gate_inputs"]
        ratio = inputs.get("G2.realized_ratio_in_over_out", {}).get("value")
        lower, upper = req.resolved_ratio_band
        rows.append(
            {
                "depth_mm": depth,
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
        "reference": S6_REFERENCE_NAME,
        "requirements": req.to_dict(),
        "spec_sha256": spec_sha256(SPEC),
        "scope": "Fast simulation only. No full verification or fabrication approval.",
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--depth-mm", nargs="+", type=float, required=True)
    args = parser.parse_args()
    try:
        if args.output.exists() or not args.output.parent.is_dir():
            raise ValueError("Choose a new report path in an existing directory.")
        result = screen(args.depth_mm)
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
            f"{row['depth_mm']:g} mm",
            row["scorecard"]["verdict"],
            label,
            "negative margins:",
            ", ".join(row["missed"]) or "none recorded",
        )


if __name__ == "__main__":
    main()
