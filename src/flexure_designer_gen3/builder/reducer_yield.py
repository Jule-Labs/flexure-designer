"""Compare S6 guide widths under matched wire EDM variation."""

import argparse
import json
import math
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from .composition import Composition
from .design_bench.pilot_baselines import s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec
from .materials import MATERIALS
from .tolerance import tolerance_analysis

_GUIDES = {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}


def _variant(base: Composition, width: float, stroke: float) -> Composition:
    if not _GUIDES.issubset(
        m.instance_id for m in base.modules if m.module_id == "fixed_guided_blade"
    ):
        raise ValueError("Missing S6 guide blades.")
    return replace(
        base,
        modules=tuple(
            replace(m, parameters={**m.parameters, "thickness_mm": width})
            if m.instance_id in _GUIDES
            else m
            for m in base.modules
        ),
        anchors=tuple(
            replace(a, max_stroke_mm=stroke) if a.role == "input" else a for a in base.anchors
        ),
    )


def compare(widths: Iterable[float], *, samples: int = 200, seed: int = 0) -> dict[str, Any]:
    """Restart the random stream for each design so each sees the same offsets."""
    widths = list(widths)
    if not widths or any(not math.isfinite(w) or w <= 0 for w in widths):
        raise ValueError("Supply finite positive guide widths in mm.")
    if samples < 1 or seed < 0:
        raise ValueError("Use a positive sample count and a nonnegative seed.")
    brief = load_pilot_spec("S6_reducer_100x_edm")
    base = s6_reference_two_lever_guided(8.0)
    target = brief.ratio_in_over_out
    band = brief.resolved_ratio_band
    if target is None or target <= 0 or band is None or brief.stroke_mm is None:
        raise ValueError("S6 requires a positive ratio, ratio band and linear stroke.")
    if not math.isclose(target - band[0], band[1] - target):
        raise ValueError("The tolerance model requires a symmetric ratio band.")
    spec = {
        "ratio_target": target,
        "ratio_tol_frac": (band[1] - target) / target,
        "max_parasitic_frac": brief.parasitic_max,
        "max_stress_mpa": brief.stress_fraction_max * MATERIALS[brief.material_id].yield_mpa,
    }
    rows = []
    for width in widths:
        result = tolerance_analysis(
            _variant(base, width, brief.stroke_mm),
            brief.process,
            n_samples=samples,
            seed=seed,
            spec=spec,
        )
        rows.append({"guide_width_mm": width, "analysis": result})
    return {
        "scope": "Linear magnitude screen only. Direction and payload modes unchecked.",
        "depth_mm": 8.0,
        "seed": seed,
        "samples_per_width": samples,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("widths", type=float, nargs="+", metavar="WIDTH_MM")
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    try:
        report = compare(args.widths, samples=args.samples, seed=args.seed)
        print(json.dumps(report, allow_nan=False, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
    return 0 if all(row["analysis"]["ok"] for row in report["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
