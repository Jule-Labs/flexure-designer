"""Estimate attainable paired travel with a symmetric axial force limit."""

import argparse
import json
import math
from pathlib import Path
from typing import Any

from .composition import Composition, composition_from_dict
from .paired_actuator import paired_response


def limited_response(
    comp: Composition,
    *,
    max_force_n: float,
    stroke_mm: float | None = None,
    free_stroke_mm: float | None = None,
    actuator_stiffness_n_mm: float | None = None,
) -> dict[str, Any]:
    """Reduce a loaded or free stroke command to respect the axial force limit."""
    if type(max_force_n) not in (int, float) or not math.isfinite(max_force_n) or max_force_n < 0:
        raise ValueError("max_force_n must be a finite nonnegative force in N.")
    requested = paired_response(
        comp,
        stroke_mm=stroke_mm,
        free_stroke_mm=free_stroke_mm,
        actuator_stiffness_n_mm=actuator_stiffness_n_mm,
    )
    # The two ends transmit one axial load. Summing magnitudes would count it twice.
    required = abs(requested["inputs"][1]["force_n"])
    if required == 0:
        raise ValueError("Required force is below numerical resolution.")
    limited = required > max_force_n
    scale = max_force_n / required if limited else 1.0
    travel = requested["relative_stroke_mm"] * scale
    if max_force_n and not travel:
        raise ValueError("Attainable stroke is below numerical resolution.")

    # Keep both ends on the same linear solution, including asymmetric frames.
    inputs = []
    for port in requested["inputs"]:
        force = math.copysign(max_force_n, port["force_n"]) if limited else port["force_n"]
        inputs.append({**port, "force_n": force, "travel_mm": port["travel_mm"] * scale})
    achieved = {
        **requested,
        "inputs": inputs,
        "relative_stroke_mm": travel,
        "output_mm": requested["output_mm"] * scale,
        "signed_displacement_gain": requested["signed_displacement_gain"] if travel else None,
    }
    if free_stroke_mm is not None:
        # Reducing the command scales both frame travel and spring deflection.
        achieved["free_stroke_mm"] = free_stroke_mm * scale
        achieved["signed_free_stroke_gain"] = (
            requested["signed_free_stroke_gain"] if travel else None
        )
    return {
        "max_force_n": max_force_n,
        "required_force_n": required,
        "force_limited": limited,
        "requested": requested,
        "achieved": achieved,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("composition", type=Path)
    drive = parser.add_mutually_exclusive_group(required=True)
    drive.add_argument("--stroke-mm", type=float, help="requested loaded gap change")
    drive.add_argument("--free-stroke-mm", type=float, help="requested unloaded actuator stroke")
    parser.add_argument("--actuator-stiffness-n-mm", type=float, help="required with free stroke")
    parser.add_argument("--max-force-n", type=float, required=True, help="axial force magnitude")
    args = parser.parse_args()
    try:
        data = json.loads(args.composition.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("kind") != "builder_composition":
            raise ValueError("Supply a Freeform builder composition JSON file.")
        report = limited_response(
            composition_from_dict(data),
            stroke_mm=args.stroke_mm,
            free_stroke_mm=args.free_stroke_mm,
            actuator_stiffness_n_mm=args.actuator_stiffness_n_mm,
            max_force_n=args.max_force_n,
        )
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
