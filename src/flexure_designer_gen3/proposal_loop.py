"""User-started, offline MCP replay for the parallel guide. No hosted model required."""

from __future__ import annotations

import argparse
import json
import math
from copy import deepcopy
from pathlib import Path

import anyio
from mcp import Client

from .builder.beam_brief import BeamBrief
from .builder.composition import composition_from_dict, composition_to_dict
from .builder.examples import get_example
from .freeform_edit import canonical
from .mcp_server import build_server
from .proposal_project import make_project

WIDTHS_MM = (0.7, 0.45, 0.4)
LOCKED = ["right_blade"]


async def _call(client, tool, **args):
    response = await client.call_tool(tool, args)
    if response.is_error:
        detail = next(
            (item.text for item in response.content if getattr(item, "text", None)), None
        )
        raise ValueError(f"{tool}: {detail or 'tool failed without error text'}")
    return response.structured_content


def _current(result, design_id, revision, *, precision=False):
    """Both the validation response and the read-back must confirm this edit."""
    match result:
        case {
            "design_id": actual_id,
            "revision": actual_revision,
            "validation": {"status": status, "label": label, "tier": tier},
            "builder_validation": {
                "state": "Current geometry",
                "current": True,
                "verified": verified,
                "last": {
                    "revision": last, "process": "wire_edm",
                    "status": saved_status, "label": saved_label,
                },
            },
        }:
            expected = ("info", "Precision", "Linear precision") if precision else (
                "pass", "Verified", "Coupled beam audit"
            )
            return (
                actual_id == design_id
                and all(type(v) is int and v == revision for v in (actual_revision, last))
                and verified is (not precision)
                and (status, label, tier) == expected
                and (saved_status, saved_label) == (status, label)
            )
        case _:
            return False


def _supports_pass(audit, stroke, tolerance):
    """Check the local guide's coupled solve and wire EDM evidence before scoring."""
    gate = audit.get("manufacturability_gate")
    actual = audit.get("coupled_actual_input_stroke_mm")
    ratio = audit.get("coupled_signed_ratio")
    stress = audit.get("max_sum_stress_mpa")
    ceiling = audit.get("stress_ceiling_mpa")
    if not all(
        type(v) in (float, int) and -math.inf < v < math.inf
        for v in (actual, ratio, stress, ceiling)
    ):
        return False
    return (
        audit.get("coupled_converged") is True
        and audit.get("coupled_failure_reason") is None
        and audit.get("coupled_sign_ok") is True
        and ratio > 0
        and audit.get("declared_input_stroke_mm") == stroke
        and audit.get("coupled_stroke_matched") is True
        and audit.get("coupled_input_stroke_ok") is True
        and abs(actual - stroke) <= tolerance * stroke
        and 0 <= stress <= ceiling
        and isinstance(gate, dict)
        and gate.get("process") == "wire_edm"
        and gate.get("passed") is True
        and gate.get("geometry_passed") is True
        and gate.get("process_limits_passed") is True
    )


def _validate_plan(widths_mm: tuple[float, ...], budget: int) -> None:
    if type(budget) is not int or not 1 <= budget <= len(widths_mm):
        raise ValueError("Choose a budget from 1 to the number of proposed widths.")
    if any(type(w) not in (int, float) or not math.isfinite(w) or w <= 0 for w in widths_mm):
        raise ValueError("Choose finite positive widths in mm.")
    if len(set(widths_mm)) != len(widths_mm):
        raise ValueError("Choose distinct widths in mm.")


async def propose(client, max_force: float, budget: int, widths_mm: tuple[float, ...] = WIDTHS_MM):
    """Compare independent copies. A new brief always starts a new evaluation."""
    _validate_plan(widths_mm, budget)
    brief = BeamBrief(
        stroke=0.1,
        ratio=1.0,
        tolerance=5.0,
        direction="same",
        max_force=max_force,
        max_stress=150.0,
        input_id="drive",
        output_id="readout",
        mounts=["baseA", "baseB"],
        input_axis="x",
        output_axis="x",
    )
    report = {
        "brief": brief.model_dump(),
        "locked": LOCKED,
        "budget": budget,
        "widths_mm": list(widths_mm),
        "model": "Linear beam estimates",
        "trials": [],
        "selected": None,
    }
    best = None
    best_composition = None
    baseline = canonical(composition_to_dict(get_example("parallel_guide")))
    seen_ids = set()
    for width in widths_mm[:budget]:
        row = {
            "design_id": None,
            "revision": None,
            "left_width_mm": width,
            "failed": [],
        }
        report["trials"].append(row)
        try:
            seed = await _call(client, "freeform_new", example_id="parallel_guide")
        except ValueError as exc:
            row["failed"] = [str(exc)]
            continue
        design_id = seed.get("design_id") if isinstance(seed, dict) else None
        revision = seed.get("revision") if isinstance(seed, dict) else None
        row["design_id"] = design_id if isinstance(design_id, str) else None
        # This replay starts each trial from the same unedited stock guide.
        if (
            not isinstance(design_id, str)
            or not design_id.strip()
            or type(revision) is not int
            or revision != 1
            or seed.get("composition") != baseline
        ):
            row["failed"] = ["missing or malformed seed geometry or identity"]
            continue
        if design_id in seen_ids:
            row["failed"] = ["reused seed design ID"]
            continue
        seen_ids.add(design_id)
        # Independently construct the only permitted edit, including the locked geometry.
        expected = deepcopy(baseline)
        for module in expected["modules"]:
            if module["instance_id"] == "left_blade":
                module["parameters"]["thickness_mm"] = width
        try:
            edited = await _call(
                client,
                "freeform_update_module",
                design_id=design_id,
                revision=revision,
                instance_id="left_blade",
                parameters={"thickness_mm": width},
            )
        except ValueError as exc:
            row["failed"] = [str(exc)]
            continue
        # The local server increments the revision once for each committed edit.
        if (
            not isinstance(edited, dict)
            or edited.get("design_id") != design_id
            or type(edited.get("revision")) is not int
            or edited["revision"] != revision + 1
            or edited.get("composition") != expected
        ):
            row["failed"] = ["stale or incomplete builder validation"]
            continue
        revision = row["revision"] = edited["revision"]
        checked = await _call(client, "validate_freeform", design_id=design_id, process="wire_edm")
        design = await _call(client, "freeform_get", design_id=design_id)
        audit = checked.get("audit") if isinstance(checked, dict) else None
        precision = isinstance(audit, dict) and audit.get("badge") == "failed"
        if (
            not isinstance(audit, dict)
            or checked.get("process") != "wire_edm"
            or not _current(checked, design_id, revision, precision=precision)
            or not _current(design, design_id, revision, precision=precision)
            or design.get("composition") != expected
        ):
            row["failed"] = ["stale or incomplete builder validation"]
            continue
        if precision:
            issues = audit.get("composition_issues")
            if isinstance(issues, list) and issues and all(
                isinstance(issue, str) and issue.strip() for issue in issues
            ):
                row["failed"] = issues
                continue
        gate = audit.get("manufacturability_gate")
        if (
            audit.get("badge") == "audit-valid"
            and isinstance(gate, dict)
            and gate.get("process") == "wire_edm"
            and gate.get("passed") is False
            and isinstance(gate.get("failures"), list)
        ):
            messages = [
                failure["message"] for failure in gate["failures"]
                if isinstance(failure, dict) and isinstance(failure.get("message"), str)
                and failure["message"].strip()
            ]
            if messages:
                row["failed"] = messages
                continue
        if audit.get("badge") != "audit-valid" or not _supports_pass(
            audit, brief.stroke, baseline["input_stroke_tolerance_frac"]
        ):
            row["failed"] = ["stale or incomplete builder validation"]
            continue
        try:
            metrics = brief.compare(composition_from_dict(design["composition"]))
        except (ValueError, ArithmeticError) as exc:
            row["failed"] = [str(exc)]
            continue
        if not all(math.isfinite(metrics[k]) for k in ("force", "stress", "ratio")):
            row["failed"] = ["incomplete beam estimate"]
            continue
        row.update(
            force_n=metrics["force"],
            stress_mpa=metrics["stress"],
            ratio=metrics["ratio"],
            failed=metrics["failed"],
        )
        if not row["failed"] and (best is None or row["force_n"] < best["force_n"]):
            best = row
            best_composition = design["composition"]

    project = None
    if best:
        # A validation applies to a design revision, never to a later edit or a new brief.
        selected = await _call(client, "freeform_get", design_id=best["design_id"])
        if (
            not _current(selected, best["design_id"], best["revision"])
            or selected.get("composition") != best_composition
        ):
            raise ValueError("Selected revision or validation changed. Run the comparison again.")
        report["selected"] = best["design_id"]
        project = make_project(
            selected["composition"], brief.model_dump(), LOCKED, best["revision"]
        )
    return report, project


async def replay(max_force: float, budget: int, widths_mm: tuple[float, ...] = WIDTHS_MM):
    async with Client(build_server()) as client:
        try:
            return await propose(client, max_force, budget, widths_mm)
        except ValueError as exc:
            # Leave the MCP task group normally so it cannot wrap the diagnostic.
            failure = exc
    raise failure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new directory for this run")
    parser.add_argument("--max-force", type=float, default=5.0, help="input force limit in N")
    parser.add_argument("--width-mm", type=float, action="append",
                        help="left blade width, repeat in trial order (default 0.70, 0.45, 0.40)")
    parser.add_argument("--budget", type=int, help="how many widths to try (default all)")
    args = parser.parse_args()
    if not math.isfinite(args.max_force) or args.max_force <= 0:
        parser.error("Choose a finite positive force limit in N.")
    widths = tuple(args.width_mm or WIDTHS_MM)
    budget = len(widths) if args.budget is None else args.budget
    try:
        _validate_plan(widths, budget)
    except ValueError as exc:
        parser.error(str(exc))
    if args.directory.exists():
        parser.error("Choose a new directory for each brief.")
    try:
        report, project = anyio.run(replay, args.max_force, budget, widths)
    except ValueError as exc:
        parser.exit(1, f"Replay stopped. {exc}\nNo report or project was written.\n")
    args.directory.mkdir(parents=True)
    for name, result in (("comparison.json", report), ("selected.flexure.json", project)):
        if result is not None:
            (args.directory / name).write_text(
                json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
    total = len(report["trials"])
    scored = sum("force_n" in row for row in report["trials"])
    if not scored:
        print("No proposal could be evaluated. See comparison.json.")
        raise SystemExit(1)
    result = "Selected " + report["selected"] if project else "No eligible proposal"
    if scored < total:
        print(f"{result}. Evaluated {scored} of {total} trials. See comparison.json.")
    else:
        print(result if project else result + ".")


if __name__ == "__main__":
    main()
