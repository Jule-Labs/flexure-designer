"""Reproduce the two full-plate traces for each example, in the main thread."""

import argparse
import json

from flexure_designer_gen3.builder.indexer import Request
from flexure_designer_gen3.builder.indexer_plate import (
    EXAMPLES,
    FAMILIES,
    assess,
    compute,
    inputs,
    outline,
    width_case,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("family", choices=FAMILIES)
    parser.add_argument(
        "--save", action="store_true", help="Replace this example's recorded traces"
    )
    parser.add_argument("--bias", type=float, choices=(-0.015, 0.0, 0.015), default=0.0)
    args = parser.parse_args()
    req = Request(family=args.family)
    if args.bias:
        req = width_case(req, args.bias)
    records = []
    for level in (1, 2):
        data = compute(req, level)
        print(level, data["nodes"], data["reason"], flush=True)
        if not data["resolved"]:
            raise SystemExit("Incomplete solve. The existing example was left alone.")
        # Keep the measured response at every requested displacement, including misses.
        records.append(
            {
                **{
                    k: data[k] for k in ("signature", "resolution", "nodes", "elements", "resolved")
                },
                "samples": [
                    {
                        k: p[k]
                        for k in (
                            "travel_mm",
                            "force_n",
                            "tangent_n_per_mm",
                            "stress_mpa",
                            "peak_stress_mpa",
                            "residual_n",
                        )
                    }
                    for p in data["samples"]
                ],
            }
        )
    summary = assess(req, records, "fresh")
    for level in summary["levels"]:
        print({k: v for k, v in level.items() if k != "curve"})
    print(summary["reason"])
    if args.save:
        # The signature check compares the plate with this outline.
        records[0] = {"outline": outline(inputs(req)[0]).wkt, **records[0]}
        EXAMPLES.mkdir(exist_ok=True)
        name = args.family + (f"{args.bias:+.3f}" if args.bias else "")
        (EXAMPLES / (name + ".json")).write_text(
            json.dumps(records, allow_nan=False, indent=1) + "\n"
        )


if __name__ == "__main__":
    main()
