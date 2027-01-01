"""Replay a Studio selection with common and independent finished-width offsets."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

from numpy.linalg import LinAlgError
from shapely.errors import GEOSException

from .audit import audit_composition
from .composition import Composition
from .fabrication import _PROCESS_FLOOR_MM, minimum_web_between_loops, refine_slot_plate
from .lowering import compliant_body_model
from .manufacturability_gate import PROCESS_LIMIT_CHECKS, GateFailure
from .studio import Selection, _finite, _web_below_floor
from .width_scenarios import WidthPlan, scenarios

_WIDTHS = {"fixed_guided_blade": "thickness_mm", "lever": "hinge_thickness_mm"}
_METRICS = ("force_n", "signed_input_output_ratio", "peak_stress_mpa")


def _feature_effects(plan: WidthPlan, cases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compare single-width bounds against the same common bias."""
    if plan.distribution != "bounds" or not plan.variation_mm:
        return None

    def checks(row: dict[str, Any]) -> dict[str, bool | None]:
        return {
            key: row[key]
            for key in (
                "motion_clearance",
                "slot_clearance",
                "geometry_passed",
                "process_limits_passed",
            )
        }

    reference = next(c for c in cases if c["name"] == ("bias" if plan.bias_mm else "nominal"))

    def deltas(case: dict[str, Any]) -> dict[str, float | None]:
        return {
            key: case[key] - reference[key]
            if case[key] is not None and reference[key] is not None
            else None
            for key in _METRICS
        }

    effects: dict[str, dict[str, Any]] = {}
    for case in cases:
        # With one feature, all_low and all_high are already the individual cases.
        if len(case["offsets_mm"]) != 1:
            continue
        ((feature, offset),) = case["offsets_mm"].items()
        effects.setdefault(feature, {})["low" if offset < 0 else "high"] = {
            "case": case["name"],
            "finished_width_mm": case["widths_mm"][feature],
            "delta": deltas(case),
            "checks": checks(case),
        }

    # Compare like-for-like shifts about the same reference. A missing
    # individual result must never silently contribute a zero to the sum.
    combined = {}
    for side in ("low", "high"):
        joint = next(row for row in cases if row["name"] == f"all_{side}")
        metrics = {}
        for key, actual in deltas(joint).items():
            parts = [effects[name][side]["delta"][key] for name in joint["offsets_mm"]]
            total = math.fsum(parts) if parts and None not in parts else None
            metrics[key] = {
                "combined_delta": actual,
                "sum_of_deltas": total,
                "residual": actual - total if actual is not None and total is not None else None,
            }
        combined[side] = {"case": joint["name"], "metrics": metrics}

    return {
        "combined": combined,
        "reference_case": reference["name"],
        "reference_checks": checks(reference),
        "by_feature": effects,
    }


def _evaluate(comp, process, widths):
    row = dict.fromkeys(_METRICS)
    row.update(
        solve_error=None,
        gate_error=None,
        process_limits=None,
        motion_clearance=None,
        slot_clearance=None,
        geometry_passed=None,
        process_limits_passed=None,
        failures=[],
    )
    if any(w <= 0 for w in widths.values()):
        row["solve_error"] = "Nonpositive finished width. No solve attempted."
        return row

    def resize(m):
        if m.instance_id not in widths:
            return m
        key = _WIDTHS[m.module_id]
        return replace(m, parameters={**m.parameters, key: widths[m.instance_id]})

    changed = replace(comp, modules=tuple(resize(m) for m in comp.modules))
    try:
        audit = audit_composition(changed, match_stroke=True, process=process)
    except (ValueError, ArithmeticError, LinAlgError, GEOSException) as exc:
        row["solve_error"] = str(exc) or type(exc).__name__
        return row
    gate = audit.manufacturability_gate or {}
    row.update(
        geometry_passed=gate.get("geometry_passed"),
        process_limits_passed=gate.get("process_limits_passed"),
        failures=list(gate.get("failures", [])),
        gate_error=gate.get("error"),
        process_limits=gate.get("limits"),
    )
    plate_unavailable = bool(row["gate_error"]) or any(
        f["check_id"] == "plate" and f["severity"] == "error" for f in row["failures"]
    )
    if gate and not plate_unavailable:
        try:
            plate, _ = refine_slot_plate(changed, process=process)
            web = minimum_web_between_loops(plate)
        except (ValueError, ArithmeticError, GEOSException) as exc:
            plate_unavailable = True
            row["gate_error"] = str(exc) or type(exc).__name__
        else:
            if _web_below_floor(web, process) and not any(
                f["check_id"] == "min_web" for f in row["failures"]
            ):
                floor = _PROCESS_FLOOR_MM[process]
                row["failures"].append(
                    GateFailure(
                        check_id="min_web",
                        severity="fail",
                        offending_ids=(),
                        bbox_mm=None,
                        message=f"Web {web:.4g} mm is below the {floor:g} mm {process} floor.",
                        measured_mm=web,
                        limit_mm=floor,
                    ).to_dict()
                )
    process_failures = [f for f in row["failures"] if f["check_id"] in PROCESS_LIMIT_CHECKS]
    if any(f["severity"] == "fail" for f in process_failures):
        row["process_limits_passed"] = False
    elif plate_unavailable or any(f["severity"] == "error" for f in process_failures):
        row["process_limits_passed"] = None
    for key, check in (("motion_clearance", "motion_clearance"), ("slot_clearance", "min_gap")):
        if plate_unavailable and key == "slot_clearance":
            continue
        if check in gate.get("checks_run", []):
            hits = [f for f in row["failures"] if f["check_id"] == check]
            if not any(f["severity"] == "error" for f in hits):
                row[key] = not any(f["severity"] == "fail" for f in hits)
    if audit.coupled_input_stroke_ok and audit.coupled_converged:
        row.update(
            force_n=_finite(audit.coupled_actuation_force_n),
            signed_input_output_ratio=_finite(audit.coupled_signed_ratio),
            peak_stress_mpa=_finite(audit.max_sum_stress_mpa),
        )
    else:
        row["solve_error"] = (
            audit.coupled_failure_reason
            or "; ".join(audit.composition_issues[:2])
            or "Input stroke could not be reached."
        )
    return row


def _clearance_summary(references, variations):
    """Compare bias to nominal, then independent offsets to the same shared bias."""
    reference = references[-1]
    result = {"reference_case": reference["name"], "variation_count": len(variations)}
    for key in ("motion_clearance", "slot_clearance"):
        baseline = reference.get(key)
        failed = [row["name"] for row in variations if row.get(key) is False]
        result[key] = {
            "nominal_passed": references[0].get(key),
            "reference_passed": baseline,
            "passed_cases": [row["name"] for row in variations if row.get(key) is True],
            "failed_cases": failed,
            "unavailable_cases": [row["name"] for row in variations if row.get(key) is None],
            "lost_cases": failed if baseline is True else [],
        }
    return result


def _variation_ranges(rows):
    """Summarize independent offsets separately from nominal and bias references."""
    metrics = {}
    for key in _METRICS:
        values = {row["name"]: row[key] for row in rows if row[key] is not None}
        low = min(values.values(), default=None)
        high = max(values.values(), default=None)
        metrics[key] = {
            "range": [low, high] if values else None,
            "minimum_cases": [name for name, value in values.items() if value == low],
            "maximum_cases": [name for name, value in values.items() if value == high],
            "unavailable_cases": [row["name"] for row in rows if row[key] is None],
        }
    return {"case_count": len(rows), "metrics": metrics}


def _response_changes(nominal, reference, variation_ranges):
    """Separate the shared shift from independent offsets about that same reference."""
    metrics = {}
    for key in _METRICS:
        base = reference[key]
        bounds = variation_ranges["metrics"][key]["range"]
        metrics[key] = {
            "bias_delta": base - nominal[key]
            if base is not None and nominal[key] is not None
            else None,
            "variation_delta_range": [value - base for value in bounds]
            if base is not None and bounds is not None
            else None,
        }
    return {"reference_case": reference["name"], "metrics": metrics}


@compliant_body_model()
def study(selection: Selection, plan: WidthPlan) -> dict:
    """Hold placement, depth, material and stroke fixed across all cases."""
    report = study_composition(selection.build(), selection.spec.process, plan)
    return {"selection": selection.model_dump(mode="json"), **report}


@compliant_body_model()
def study_composition(comp: Composition, process: str, plan: WidthPlan) -> dict[str, Any]:
    """Evaluate an existing composition with the same beam model as Studio."""

    features = {}
    for m in comp.modules:
        if m.module_id == "rigid_island":
            continue
        if m.module_id not in _WIDTHS:
            raise ValueError(f"Unsupported width dimension for {m.module_id}")
        key = _WIDTHS[m.module_id]
        features[m.instance_id] = {
            "module": m.module_id,
            "parameter": key,
            "nominal_mm": m.parameters[key],
        }
    cases = []

    def run(name, bias, offsets):
        widths = {k: f["nominal_mm"] + bias + offsets.get(k, 0) for k, f in features.items()}
        result = _evaluate(comp, process, widths)
        cases.append(dict(name=name, bias_mm=bias, offsets_mm=offsets, widths_mm=widths, **result))

    run("nominal", 0.0, {})
    if plan.bias_mm:
        run("bias", plan.bias_mm, {})
    reference = cases[-1]
    variation_start = len(cases)
    for name, offsets in scenarios(plan, sorted(features)):
        run(name, plan.bias_mm, offsets)
    ranges = {}
    for key in _METRICS:
        values = [case[key] for case in cases if case[key] is not None]
        ranges[key] = [min(values), max(values)] if values else None
    report = {
        "plan": plan.model_dump(),
        "features": features,
        "feature_effects": _feature_effects(plan, cases),
        "cases": cases,
        "observed_ranges": ranges,
        "variation_ranges": _variation_ranges(cases[variation_start:]),
        "clearance_summary": _clearance_summary(cases[:variation_start], cases[variation_start:]),
        "failed_solves": sum(c["solve_error"] is not None for c in cases),
    }
    report["response_changes"] = _response_changes(cases[0], reference, report["variation_ranges"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("plan", type=Path)
    args = parser.parse_args()
    saved = json.loads(args.project.read_text(encoding="utf-8"))
    if saved.get("format") != "flexure-designer-studio" or saved.get("version") != 1:
        parser.error("Expected a version 1 Studio project.")
    selection = Selection(spec=saved["spec"], **saved["size"])
    plan = WidthPlan.model_validate_json(args.plan.read_text(encoding="utf-8"))
    print(json.dumps(study(selection, plan), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
