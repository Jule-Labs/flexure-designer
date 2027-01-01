"""Compare matching Studio width studies without rerunning the solver."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field

from .process_limits import resolve_limits
from .studio import Record, Selection
from .width_scenarios import WidthPlan, scenarios
from .width_screen import screen


class Plan(Record):
    unit: Literal["mm"]
    bias_mm: float
    variation_mm: float = Field(ge=0)
    distribution: Literal["bounds", "uniform"]
    samples: int | None = Field(default=None, gt=0, strict=True)
    seed: int | None = Field(default=None, strict=True)


class Study(NamedTuple):
    selection: Selection
    plan: Plan
    limits: dict | None
    offsets: dict
    summary: dict


def _scenarios(plan, ids, cases):
    """Match actual offsets, including sparse one-at-a-time bounds cases."""
    expected = {"nominal": {}}
    if plan.bias_mm:
        expected["bias"] = {}
    band = plan.variation_mm
    uniform = plan.distribution == "uniform"
    if uniform != (plan.samples is not None) or uniform != (plan.seed is not None):
        raise ValueError("Only uniform sampling requires a sample count and seed.")
    if uniform and band:
        if len(cases) != len(expected) + plan.samples:
            raise ValueError("Study has missing or extra samples.")
        for i in range(plan.samples):
            expected[f"sample_{i + 1}"] = None
    elif band:
        for sign, label in ((-1, "low"), (1, "high")):
            expected["all_" + label] = dict.fromkeys(ids, sign * band)
            for key in ids:
                expected[f"{key}_{label}"] = {key: sign * band}
    if len(cases) != len(expected) or {c["name"] for c in cases} != expected.keys():
        raise ValueError("Incomplete or duplicate scenario list.")
    actual = {}
    seen_sample_offsets = set()
    for case in cases:
        name, offsets = case["name"], case["offsets_mm"]
        if not isinstance(offsets, dict):
            raise ValueError("Expected feature offsets.")
        bias = 0 if name == "nominal" else plan.bias_mm
        if case["bias_mm"] != bias:
            raise ValueError("Inconsistent systematic bias.")
        if expected[name] is None:
            if offsets.keys() != ids or not all(-band <= v <= band for v in offsets.values()):
                raise ValueError("Invalid sampled offsets.")
            vector = tuple((key, offsets[key]) for key in sorted(ids))
            if vector in seen_sample_offsets:
                raise ValueError("Duplicate sampled offset vectors.")
            seen_sample_offsets.add(vector)
        elif expected[name] != offsets:
            raise ValueError("Inconsistent bounds or nominal offsets.")
        actual[name] = offsets
    if uniform and band:
        # Check the sample count above before generating any draws. Study
        # files may reorder rows or keys, but each named draw must replay.
        replay = WidthPlan.model_validate(plan.model_dump())
        for name, generated in scenarios(replay, sorted(ids)):
            if actual[name] != generated:
                raise ValueError(f"{name} offsets do not match seed {plan.seed}.")
    return actual


def _variation_names(offsets):
    """Use bias alone only when there are no sampled or bounded variations."""
    names = sorted(name for name in offsets if name not in ("nominal", "bias"))
    return names or (["bias"] if "bias" in offsets else [])


def _paired_scenarios(studies, nominal):
    """Compare matched outcomes against the lowest nominal force magnitude."""
    if not nominal:
        return None
    baseline = studies[nominal[0]].summary
    names = _variation_names(baseline["cases"])
    alternatives = {}
    groups = {
        ("pass", "pass"): "both_pass",
        ("pass", "fail"): "baseline_only_pass",
        ("fail", "pass"): "alternative_only_pass",
        ("fail", "fail"): "both_fail",
    }
    for candidate in nominal[1:]:
        other = studies[candidate].summary
        outcomes = {key: [] for key in groups.values()}
        outcomes["unresolved"] = []
        for name in names:
            pair = baseline["cases"][name]["status"], other["cases"][name]["status"]
            outcomes[groups.get(pair, "unresolved")].append(name)
        alternatives[candidate] = {
            "extra_nominal_force_n": abs(other["nominal_force_n"])
            - abs(baseline["nominal_force_n"]),
            "outcomes": outcomes,
        }
    return {
        "baseline": nominal[0],
        "evaluated_variations": len(names),
        "alternatives": alternatives,
    }


def _study(report):
    selection = Selection.model_validate(report["selection"])
    plan = Plan.model_validate(report["plan"])
    features = {}
    for module in selection.build().modules:
        if module.module_id == "rigid_island":
            continue
        key = {"fixed_guided_blade": "thickness_mm", "lever": "hinge_thickness_mm"}[
            module.module_id
        ]
        features[module.instance_id] = {
            "module": module.module_id,
            "parameter": key,
            "nominal_mm": module.parameters[key],
        }
    if features != report["features"]:
        raise ValueError("Reported features differ from the selected geometry.")
    cases = report["cases"]
    offsets = _scenarios(plan, features.keys(), cases)
    limits = None
    results = {}
    for case in cases:
        name = case["name"]
        widths = {
            k: f["nominal_mm"] + case["bias_mm"] + offsets[name].get(k, 0)
            for k, f in features.items()
        }
        if case["widths_mm"] != widths:
            raise ValueError("Finished widths do not match the scenario.")
        verdict = screen(case, selection.spec)
        current = case.get("process_limits")
        if current is None:
            verdict["status"] = "unresolved"
            verdict["reasons"].append("Process limits unavailable.")
        else:
            if current["min_feature_mm"] is None or current["min_slot_mm"] is None:
                raise ValueError("Incomplete process limits.")
            resolve_limits(
                selection.spec.process, current["min_feature_mm"], current["min_slot_mm"]
            )
            if limits is not None and current != limits:
                raise ValueError("Process limits changed between cases.")
            limits = current
        if any(width <= 0 for width in widths.values()):
            verdict["status"] = "unresolved"
            verdict["reasons"].append("Nonpositive finished width.")
        warnings = case.get("audit_warnings")
        if warnings is not None and (
            not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings)
        ):
            raise ValueError("Expected a list of audit warnings or null.")
        results[name] = {
            "audit_warnings": warnings.copy() if warnings is not None else None,
            **verdict,
            "solve_error": case.get("solve_error"),
            "gate_error": case.get("gate_error"),
            "failed_checks": sorted(
                {
                    f["check_id"]
                    for f in case.get("failures", [])
                    if f.get("severity") in ("error", "fail")
                }
            ),
        }
    nominal = next(c for c in cases if c["name"] == "nominal")
    names = _variation_names(offsets)
    passed = sum(results[n]["status"] == "pass" for n in names)
    nominal_force = nominal.get("force_n")
    if type(nominal_force) not in (int, float) or not math.isfinite(nominal_force):
        nominal_force = None
    summary = {
        "selection": selection.model_dump(mode="json"),
        "nominal_force_n": nominal_force,
        "cases_with_warnings": sorted(k for k, row in results.items() if row["audit_warnings"]),
        "cases_without_audit_data": sorted(
            k for k, row in results.items() if row["audit_warnings"] is None
        ),
        "cases": results,
        "evaluated_variations": len(names),
        "passed": passed,
        "unresolved": sum(results[n]["status"] == "unresolved" for n in names),
    }
    if plan.distribution == "uniform" and plan.variation_mm:
        summary["simulated_pass_fraction"] = passed / len(names)
    return Study(selection, plan, limits, offsets, summary)


def _sensitivity(studies, nominal, choice):
    """Bound each challenger's best case with all other pass counts held fixed."""
    bounds = {}
    challengers = []
    leading = studies[choice].summary["passed"] if choice is not None else 0
    # Nominal order already includes the force and filename tie-breakers.
    before_choice = True
    for name in nominal:
        summary = studies[name].summary
        passed = summary["passed"]
        upper = passed + summary["unresolved"]
        bounds[name] = {"confirmed": passed, "upper": upper}
        if name == choice:
            before_choice = False
        elif upper > leading or (before_choice and upper == leading > 0):
            challengers.append(name)
    return {
        "assumption": "Fixed nominal eligibility. Count every unresolved variation as a "
        "potential pass for one challenger at a time.",
        "confirmed_choice": choice,
        "pass_count_bounds": bounds,
        "challengers": challengers,
        "could_change": bool(challengers),
    }


def _recheck_comparison(ranking, fresh):
    """Compare independent draws without pairing cases or imputing solver failures."""

    def counts(summary):
        return {
            "samples": summary["evaluated_variations"],
            "passed": summary["passed"],
            "unresolved": summary["unresolved"],
        }

    original, repeat = counts(ranking), counts(fresh)
    # Equal rates cancel exactly even when the two sample counts differ.
    n, m = original["samples"], repeat["samples"]
    change = repeat["passed"] * n - original["passed"] * m
    return {
        "ranking": original,
        "fresh": repeat,
        "fresh_nominal_status": fresh["cases"]["nominal"]["status"],
        "change_percentage_points": 100 * change / (n * m),
        "possible_change_percentage_points": {
            "min": 100 * (change - original["unresolved"] * m) / (n * m),
            "max": 100 * (change + repeat["unresolved"] * n) / (n * m),
        },
        "scope": "Fresh minus ranking. Bounds cover unresolved draws only.",
    }


def compare(reports: dict, *, objective="robust", recheck=None) -> dict:
    """Rank nominally eligible designs, retaining all failed or unresolved cases."""
    if len(reports) < 2 or objective not in ("nominal", "robust"):
        raise ValueError("Choose nominal or robust and provide at least two reports.")
    studies = {name: _study(report) for name, report in reports.items()}
    base, plan, _, offsets, _ = next(iter(studies.values()))
    limits = next((s.limits for s in studies.values() if s.limits is not None), None)
    scores = {}
    for name, (selection, other, floors, candidate_offsets, summary) in studies.items():
        if selection.spec != base.spec or selection.depth != base.depth:
            raise ValueError("Candidates require the same brief, locks and stock depth.")
        if other != plan or candidate_offsets != offsets:
            raise ValueError("Candidates require identical plans and offsets.")
        if floors is not None and floors != limits:
            raise ValueError("Candidates require identical process limits.")
        if summary["cases"]["nominal"]["status"] == "pass":
            scores[name] = (abs(summary["nominal_force_n"]), name)
    nominal = sorted(scores, key=scores.get)
    robust = sorted(nominal, key=lambda n: -studies[n].summary["passed"])
    robust_choice = robust[0] if robust else None
    if robust_choice is not None:
        top = studies[robust_choice].summary
        if top["evaluated_variations"] and not top["passed"]:
            robust_choice = None
    nominal_choice = nominal[0] if nominal else None
    winner = nominal_choice if objective == "nominal" else robust_choice
    result = {
        "scope": "Width screening only. No plate verification or measured yield.",
        "objective": objective,
        "selected": winner,
        "nominal_order": nominal,
        "robust_order": robust,
        "robust_sensitivity": _sensitivity(studies, nominal, robust_choice),
        "plan": plan.model_dump(),
        "process_limits": limits,
        "offsets_mm": offsets,
        "candidates": {n: study.summary for n, study in studies.items()},
        "paired_scenarios": _paired_scenarios(studies, nominal),
    }
    if recheck is not None:
        selected, check_plan, floors, fresh, summary = _study(recheck)
        if winner is None or selected != studies[winner].selection or floors != limits:
            raise ValueError("Recheck must use the selected geometry and process limits.")
        if (
            plan.distribution != "uniform"
            or not plan.variation_mm
            or plan.seed == check_plan.seed
            or plan.model_dump(exclude={"seed", "samples"})
            != check_plan.model_dump(exclude={"seed", "samples"})
        ):
            raise ValueError("Recheck requires the same uniform assumptions and a different seed.")

        def draws(rows):
            return {tuple(sorted(v.items())) for k, v in rows.items() if k.startswith("sample_")}

        if draws(fresh) & draws(offsets):
            raise ValueError("Recheck repeats a ranking sample.")
        result["recheck"] = {
            "plan": check_plan.model_dump(),
            "offsets_mm": fresh,
            **summary,
            "comparison": _recheck_comparison(studies[winner].summary, summary),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--objective", choices=("nominal", "robust"), default="robust")
    parser.add_argument("--recheck", type=Path)
    args = parser.parse_args()

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    try:
        reports = {path.name: read(path) for path in args.reports}
        if len(reports) != len(args.reports):
            raise ValueError("Use distinct filenames to identify candidates.")
        check = read(args.recheck) if args.recheck else None
        print(
            json.dumps(
                compare(reports, objective=args.objective, recheck=check), indent=2, allow_nan=False
            )
        )
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(f"Cannot compare reports: {exc}")


if __name__ == "__main__":
    main()
