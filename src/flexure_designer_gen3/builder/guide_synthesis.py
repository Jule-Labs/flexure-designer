"""Reproducible target search for the stock Freeform parallel guide (#75)."""

import argparse
import json
import random
from pathlib import Path

import numpy as np

from .composition import composition_to_dict
from .examples import get_example
from .force_curve import force_displacement_curve
from .force_target import ForceTarget, score_trace
from .guide_reference import reference_force
from .guide_search import resized, widths
from .manufacturability_gate import gate_manufacturability

DEFAULT_WIDTHS = (0.4, 0.45, 0.5, 0.55, 0.6)


def _evaluate(comp, target, resolution):
    gate = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    trace = force_displacement_curve(comp, direction=target.direction, n_points=resolution)
    score = score_trace(target, trace)
    return {
        "n_points": resolution,
        "eligible": gate.passed and score["eligible"],
        "gate": gate.to_dict(),
        "score": score,
        "ended": trace.get("ended"),
        "step_check": trace.get("step_check"),
        "peak_force_n": trace.get("peak_force_n"),
        "points": trace.get("points", []),
    }


def _verify(comp, target, winner):
    fine = _evaluate(comp, target, 2 * winner["n_points"])
    old, new = winner["score"], fine["score"]
    peak = fine["peak_force_n"]
    check = {
        "finer": fine,
        "peak_delta_n": None if peak is None else peak - winner["peak_force_n"],
        "branch_changed": (
            old["branch"] != new["branch"] or len(old["branches_mm"]) != len(new["branches_mm"])
        )
        if new["branches_mm"]
        else None,
        "eligibility_changed": winner["eligible"] != fine["eligible"],
        "linear_reference": None,
        "reference_unavailable": None,
    }
    if fine["ended"] != "stroke" or not new["branches_mm"]:
        check["reference_unavailable"] = "No complete finer trace for endpoint comparison"
    else:
        end = fine["points"][-1]
        try:
            force = reference_force(comp, end["input_mm"])
        except ValueError as exc:
            check["reference_unavailable"] = str(exc)
            return check
        # Compare the tangent over the target knots and both interval ends.
        x = [p.input_mm for p in target.points]
        lo, hi = target.interval_mm
        grid = [lo, *(v for v in x if lo < v < hi), hi]
        error = abs(
            np.array([reference_force(comp, v) for v in grid])
            - np.interp(grid, x, [p.force_n for p in target.points])
        )
        tolerance = [p.tolerance_n for p in target.points]
        check["linear_reference"] = {
            "max_error_n": float(max(error)),
            "within_band": None
            if tolerance[0] is None
            else bool(np.all(error <= np.interp(grid, x, tolerance) + 1e-12)),
            "input_mm": end["input_mm"],
            "force_n": force,
            "fine_minus_linear_n": end["force_n"] - force,
        }
    return check


def search(target: ForceTarget, *, widths_mm=DEFAULT_WIDTHS, seed=75, budget=5, verify_top=1):
    """Rank guides by RMS error and recheck up to verify_top eligible widths."""
    if type(budget) is not int or budget < 1 or type(seed) is not int:
        raise ValueError("Use an integer seed and positive integer budget")
    if type(verify_top) is not int or verify_top < 1:
        raise ValueError("verify_top must be a positive integer")
    grid = sorted(set(widths_mm))
    if not grid or any(type(w) not in (float, int) or not 0.05 <= w <= 5 for w in grid):
        raise ValueError("Supply blade widths within the module range of 0.05 to 5 mm")
    base = get_example("parallel_guide")
    blades = widths(base)
    order = grid.copy()
    nominal = blades["left_blade"]
    if nominal in order:
        order.remove(nominal)
    random.Random(seed).shuffle(order)
    if nominal in grid:
        order.insert(0, nominal)

    def design(width):
        return resized(base, dict.fromkeys(blades, width))

    attempts = [{"width_mm": w, **_evaluate(design(w), target, 10)} for w in order[:budget]]
    ranked = sorted(
        (a for a in attempts if a["eligible"]),
        key=lambda a: (a["score"]["rms_error_n"], a["width_mm"]),
    )
    report = {
        "target": target.model_dump(mode="json"),
        "baseline": composition_to_dict(base),
        "seed": seed,
        "budget": budget,
        "bounds_mm": [grid[0], grid[-1]],
        "widths_mm": grid,
        "locks": "Only left_blade and right_blade thickness_mm vary together",
        "attempts": attempts,
        "ranked_widths_mm": [a["width_mm"] for a in ranked],
        "selected": None,
        "verify_top": verify_top,
        "verification": None,
        "alternatives": [],
        "failure": None,
    }
    for rank, candidate in enumerate(ranked[:verify_top], start=1):
        comp = design(candidate["width_mm"])
        check = _verify(comp, target, candidate)
        if rank == 1:
            report["selected"] = composition_to_dict(comp)
            report["verification"] = check
        else:
            report["alternatives"].append(
                {
                    "rank": rank,
                    "width_mm": candidate["width_mm"],
                    "rms_error_n": candidate["score"]["rms_error_n"],
                    "composition": composition_to_dict(comp),
                    "verification": check,
                }
            )
    if not ranked:
        rejected = sum(not a["gate"]["passed"] for a in attempts)
        report["failure"] = (
            f"Of {len(attempts)} widths tried, {rejected} failed the geometry/process gate "
            f"and {len(attempts) - rejected} passed it but missed trace or target requirements. "
            f"{len(grid) - len(attempts)} widths remain untried."
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--seed", type=int, default=75)
    parser.add_argument("--budget", type=int, default=5)
    parser.add_argument("--widths-mm", type=float, nargs="+", default=DEFAULT_WIDTHS)
    parser.add_argument(
        "--verify-top",
        type=int,
        default=1,
        help="Recheck up to this many eligible widths in rank order, including the winner",
    )
    args = parser.parse_args()
    try:
        target = ForceTarget.model_validate_json(args.target.read_bytes())
        result = search(
            target,
            seed=args.seed,
            budget=args.budget,
            widths_mm=args.widths_mm,
            verify_top=args.verify_top,
        )
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
