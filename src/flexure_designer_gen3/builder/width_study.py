"""Replay a Studio selection with common and independent finished-width offsets."""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from numpy.linalg import LinAlgError
from shapely.errors import GEOSException

from .audit import audit_composition
from .lowering import compliant_body_model
from .studio import Selection, _finite
from .width_scenarios import WidthPlan, scenarios

_WIDTHS = {"fixed_guided_blade": "thickness_mm", "lever": "hinge_thickness_mm"}
_METRICS = ("force_n", "signed_input_output_ratio", "peak_stress_mpa")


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
        failures=gate.get("failures", []),
        gate_error=gate.get("error"),
        process_limits=gate.get("limits"),
    )
    for key, check in (("motion_clearance", "motion_clearance"), ("slot_clearance", "min_gap")):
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


@compliant_body_model()
def study(selection: Selection, plan: WidthPlan) -> dict:
    """Hold placement, depth, material and stroke fixed across all cases."""
    comp = selection.build()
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
        result = _evaluate(comp, selection.spec.process, widths)
        cases.append(dict(name=name, bias_mm=bias, offsets_mm=offsets, widths_mm=widths, **result))

    run("nominal", 0.0, {})
    if plan.bias_mm:
        run("bias", plan.bias_mm, {})
    for name, offsets in scenarios(plan, sorted(features)):
        run(name, plan.bias_mm, offsets)
    ranges = {}
    for key in _METRICS:
        values = [case[key] for case in cases if case[key] is not None]
        ranges[key] = [min(values), max(values)] if values else None
    return {
        "selection": selection.model_dump(mode="json"),
        "plan": plan.model_dump(),
        "features": features,
        "cases": cases,
        "observed_ranges": ranges,
        "failed_solves": sum(c["solve_error"] is not None for c in cases),
    }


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
