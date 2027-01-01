"""Compare S6 guide widths under matched wire EDM variation."""

import argparse
import json
import math
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from .composition import Composition, composition_from_dict
from .design_bench.pilot_baselines import s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec
from .design_bench.requirements import Requirements
from .materials import MATERIALS
from .reducer_mutations import SPEC, generation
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


def _limits(brief: Requirements) -> dict[str, float]:
    target = brief.ratio_in_over_out
    band = brief.resolved_ratio_band
    if target is None or target <= 0 or band is None or brief.stroke_mm is None:
        raise ValueError("S6 requires a positive ratio, ratio band and linear stroke.")
    if not math.isclose(target - band[0], band[1] - target):
        raise ValueError("The tolerance model requires a symmetric ratio band.")
    if brief.stress_fraction_max is None or brief.parasitic_max is None:
        raise ValueError("S6 requires stress and parasitic limits.")
    return {
        "ratio_target": target,
        "ratio_tol_frac": (band[1] - target) / target,
        "max_parasitic_frac": brief.parasitic_max,
        "max_stress_mpa": brief.stress_fraction_max * MATERIALS[brief.material_id].yield_mpa,
    }


def compare(widths: Iterable[float], *, samples: int = 200, seed: int = 0) -> dict[str, Any]:
    """Restart the random stream for each design so each sees the same offsets."""
    widths = list(widths)
    if not widths or any(not math.isfinite(w) or w <= 0 for w in widths):
        raise ValueError("Supply finite positive guide widths in mm.")
    if samples < 1 or seed < 0:
        raise ValueError("Use a positive sample count and a nonnegative seed.")
    brief = load_pilot_spec(SPEC)
    base = s6_reference_two_lever_guided(8.0)
    spec = _limits(brief)
    assert brief.stroke_mm is not None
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


def compare_trials(search_seed: int, *, samples: int = 200, seed: int = 0) -> dict[str, Any]:
    """Apply the same manufacturing draws to each S6 parent and child."""
    if samples < 1 or seed < 0:
        raise ValueError("Use a positive sample count and a nonnegative seed.")
    run = generation(search_seed)
    brief = load_pilot_spec(SPEC)
    spec = _limits(brief)
    trials = run["parents"] + run["children"]
    designs = [composition_from_dict(row["composition"]) for row in trials]
    # The tolerance sampler assigns feature offsets in module order.
    order = [(m.instance_id, m.module_id) for m in designs[0].modules]
    for comp in designs[1:]:
        if [(m.instance_id, m.module_id) for m in comp.modules] != order:
            raise ValueError("S6 module order differs. Cannot match variation draws.")

    rows = []
    for trial, comp in zip(trials, designs, strict=True):
        result = tolerance_analysis(comp, brief.process, n_samples=samples, seed=seed, spec=spec)
        rows.append(
            {
                "id": trial["id"],
                "parent": trial.get("parent"),
                "family": trial["family"],
                "composition": trial["composition"],
                "analysis": result,
            }
        )
    return {
        "scope": "Linear magnitude screen only. Direction and payload modes unchecked.",
        "search_seed": search_seed,
        "spec_sha256": run["spec_sha256"],
        "seed": seed,
        "samples_per_trial": samples,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("widths", type=float, nargs="*", metavar="WIDTH_MM")
    parser.add_argument(
        "--search-seed", type=int, help="Compare all seeded S6 trials instead of widths."
    )
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    try:
        if args.search_seed is None:
            report = compare(args.widths, samples=args.samples, seed=args.seed)
        elif args.widths:
            parser.error("Choose either guide widths or --search-seed.")
        else:
            report = compare_trials(args.search_seed, samples=args.samples, seed=args.seed)
        print(json.dumps(report, allow_nan=False, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
    return 0 if all(row["analysis"]["ok"] for row in report["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
