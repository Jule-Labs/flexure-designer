"""Recheck one Evolve guide strategy against the original Studio plate brief."""

import argparse
import json
import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely.errors import GEOSException

from . import guide_search as guides
from . import studio
from .beam_brief import BeamBrief
from .fabrication import _PROCESS_FLOOR_MM
from .library import example

CONTROL = "guide-6061-laser"
MODES = ("dimensions", "structural", "protected")


class _Record(BaseModel):
    # Read only verification inputs. Never accept a saved verdict or geometry.
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class _Trial(_Record):
    id: int = Field(ge=0)
    family: Literal["compound", "direct"]
    widths: dict[str, float]
    rank: list[float] | None


class _Run(_Record):
    mode: Literal["dimensions", "structural", "protected"]
    trials: list[_Trial]
    survivors: list[list[int]] = Field(min_length=1)


class _Experiment(_Record):
    example: Literal["guide-6061-laser"]
    seed: int
    locked: list[str]
    brief: BeamBrief
    process: str
    min_web_mm: float
    runs: list[_Run]


def _control(data):
    source = example(CONTROL)
    spec = source["brief"]["spec"]
    brief = BeamBrief(
        **{k: spec[k] for k in BeamBrief.model_fields if k in spec},
        input_id="in_drive",
        output_id="in_readout",
        mounts=["mA", "mB"],
        input_axis="y",
        output_axis="y",
        direction="same",
    )
    if (
        data.brief != brief
        or data.process != spec["process"]
        or data.min_web_mm != _PROCESS_FLOOR_MM[spec["process"]]
        or data.locked not in ([], ["bA"])
    ):
        raise ValueError("The record does not match the fixed 6061 guide control.")
    return guides.GuideSearch(
        composition=source["data"]["composition"],
        selection={"spec": spec, **source["brief"]["size"]},
        brief=brief,
        seed=data.seed,
        locked=data.locked,
        process=data.process,
        min_web=data.min_web_mm,
    )


def _verified_force(row):
    return next(c["value"] for c in row["verification"]["checks"] if c["key"] == "force")


def _family_summary(results):
    """Use the nominal Studio ranking, including its trial ID tie-break."""
    families = {}
    for family in guides.FAMILIES:
        members = [row for row in results if row["family"] == family]
        passing = [row for row in members if row["verified_position"] is not None]
        best = min(passing, key=lambda row: row["verified_position"], default=None)
        families[family] = {
            "finalists": len(members),
            "verified": len(passing),
            "failed": sum(r["verification"]["status"] == "failed" for r in members),
            "inconclusive": sum(r["verification"]["status"] == "inconclusive" for r in members),
            "best_id": best["id"] if best else None,
            "best_force_n": _verified_force(best) if best else None,
        }
    return {
        "passing_family_count": sum(group["verified"] > 0 for group in families.values()),
        "families": families,
    }


def _print_families(families):
    for name, group in families.items():
        line = (
            f"{name}: {group['finalists']} finalists, {group['verified']} verified, "
            f"{group['failed']} failed, {group['inconclusive']} inconclusive"
        )
        if group["best_id"] is not None:
            line += f", best #{group['best_id']} at {group['best_force_n']:.3f} N"
        print(line)


def _replay(req, trial):
    base = guides.build(req.selection, trial.family)
    nominal = guides.widths(base)
    if trial.widths.keys() != nominal.keys() or any(
        not req.min_web <= w <= 2 or (key in req.locked and w != nominal[key])
        for key, w in trial.widths.items()
    ):
        raise ValueError(f"Trial {trial.id} has invalid or changed locked widths.")
    comp = guides.resized(base, trial.widths)
    metrics = guides._check(req, comp)
    score = [len(metrics["failed"]), metrics["force"], metrics["error"]]
    if (
        not trial.rank
        or len(trial.rank) != 3
        or not all(
            math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-9)
            for x, y in zip(score, trial.rank, strict=True)
        )
    ):
        raise ValueError(f"Trial {trial.id} does not reproduce its recorded screen score.")
    if metrics["direction"] == "verified":
        metrics["direction"] = "matches brief"
    return comp, metrics


def _fewest_misses(results):
    """Keep ties in screen order. An unknown check cannot count as a pass."""
    candidates = []
    for row in results:
        checked = row["verification"]
        checks = checked["checks"]
        if checked["status"] != "failed" or any(c.get("ok") is None for c in checks):
            continue
        missed = [c["key"] for c in checks if c["ok"] is False]
        if missed:
            candidates.append({"id": row["id"], "missed": missed})
    minimum = min((len(c["missed"]) for c in candidates), default=0)
    return [c for c in candidates if len(c["missed"]) == minimum]


def _verify(selection, comp):
    try:
        candidate, _ = studio._verify_composition(selection, comp)
    except (ValueError, ArithmeticError, RuntimeError, GEOSException) as exc:
        return {"status": "inconclusive", "checks": [], "notes": [str(exc)]}
    return {
        "status": {"pass": "verified", "fails": "failed", "incomplete": "inconclusive"}[
            candidate["status"]
        ],
        "checks": candidate["checks"],
        "notes": candidate["notes"],
        "scorecard": candidate["scorecard"],
    }


def _width_summary(results):
    """Filter the nominal ranking to designs that passed all three simulations."""
    passing, failed, inconclusive = [], [], []
    for row in results:
        statuses = [row["verification"]["status"]]
        statuses.extend(case["verification"]["status"] for case in row["width_cases"])
        if "failed" in statuses:
            failed.append(row["id"])
        elif statuses == ["verified"] * 3:
            passing.append(row)
        else:
            inconclusive.append(row["id"])
    passing.sort(key=lambda row: row["verified_position"])
    return {
        "passing_ids": [row["id"] for row in passing],
        "failed_ids": failed,
        "inconclusive_ids": inconclusive,
    }


def _width_case(req, comp, offset):
    widths = {key: value + offset for key, value in guides.widths(comp).items()}
    if any(w < req.min_web for w in widths.values()):
        checked = {
            "status": "failed",
            "checks": [],
            "notes": [f"Blade width below the {req.min_web:g} mm process minimum."],
        }
    else:
        checked = _verify(req.selection, guides.resized(comp, widths))
    return {"offset_mm": offset, "widths": widths, "verification": checked}


def recheck(record, mode, *, variation_mm=0.0):
    """Replay the final pool first, then rank full passes by force, breaking ties by ID."""
    if not math.isfinite(variation_mm) or variation_mm < 0:
        raise ValueError("Choose a finite, nonnegative width variation in mm.")
    data = _Experiment.model_validate(record)
    req = _control(data)
    runs = [r for r in data.runs if r.mode == mode]
    if len(runs) != 1:
        raise ValueError("Expected exactly one run for the selected strategy.")
    run = runs[0]
    ids = run.survivors[-1]
    if (
        len(ids) > 4
        or len(set(ids)) != len(ids)
        or any(i < 0 or i >= len(run.trials) or run.trials[i].id != i for i in ids)
    ):
        raise ValueError("Invalid final survivor IDs.")
    pending = []
    for i in ids:
        trial = run.trials[i]
        comp, metrics = _replay(req, trial)
        pending.append((trial, comp, metrics))
    if ids != [t.id for t, _, _ in sorted(pending, key=lambda item: (item[0].rank, item[0].id))]:
        raise ValueError("Final survivor order does not match the recorded screen ranks.")
    results = []
    for position, (trial, comp, metrics) in enumerate(pending, 1):
        checked = _verify(req.selection, comp)
        results.append(
            {
                **trial.model_dump(),
                "screen_position": position,
                "screen": metrics,
                "verification": checked,
                "verified_position": None,
            }
        )
        if variation_mm:
            results[-1]["width_cases"] = [
                _width_case(req, comp, offset) for offset in (-variation_mm, variation_mm)
            ]

    def order(row):
        return _verified_force(row), row["id"]

    passing = [r for r in results if r["verification"]["status"] == "verified"]
    passing_screen_order = [row["id"] for row in passing]
    passing.sort(key=order)
    verified_order = [row["id"] for row in passing]
    for position, row in enumerate(passing, 1):
        row["verified_position"] = position
    return {
        "example": CONTROL,
        "fewest_misses": [] if passing else _fewest_misses(results),
        "seed": data.seed,
        "locked": data.locked,
        "mode": mode,
        **_family_summary(results),
        **({"width_summary": _width_summary(results)} if variation_mm else {}),
        "generation": len(run.survivors) - 1,
        "control_selection": req.selection.model_dump(),
        "brief": req.brief.model_dump(),
        "scope": "Studio simulation only. Verified positions rank full passes by input force.",
        "ranking": {
            "screen_order": ids,
            "passing_screen_order": passing_screen_order,
            "verified_order": verified_order,
            "failed_ids": [r["id"] for r in results if r["verification"]["status"] == "failed"],
            "inconclusive_ids": [
                r["id"] for r in results if r["verification"]["status"] == "inconclusive"
            ],
            "leader_changed": verified_order[0] != ids[0] if verified_order else None,
            "reordered": verified_order != passing_screen_order if len(passing) >= 2 else None,
        },
        "finalists": results,
    }


def _case_summary(case):
    checked = case["verification"]
    summary = f"{case['offset_mm']:+g} mm: {checked['status']}"
    missed = [c["key"] for c in checked["checks"] if c.get("ok") is False]
    if missed:
        return summary + " — missed " + ", ".join(missed)
    if checked["status"] != "verified" and checked["notes"]:
        return summary + " — " + checked["notes"][0]
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument(
        "--variation-mm", type=float, default=0.0,
        help="Recheck every blade together at minus and plus this finished-width change.",
    )
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise ValueError("Choose a new report path.")
        record = json.loads(args.record.read_text(encoding="utf-8"))
        result = recheck(record, args.mode, variation_mm=args.variation_mm)
        text = json.dumps(result, indent=2, allow_nan=False)
        _print_families(result["families"])
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
        if not result["finalists"]:
            print("No finalists to verify.")
        elif result["fewest_misses"]:
            print("No full passes. Fewest missed Studio checks (see scorecard for other failures):")
            for entry in result["fewest_misses"]:
                print(f"  #{entry['id']} missed {', '.join(entry['missed'])}")
        elif not any(row["verified_position"] for row in result["finalists"]):
            print("No full passes. No comparable failures. Inspect verification notes.")
    except (ValueError, OSError, ArithmeticError, RuntimeError, GEOSException) as exc:
        parser.error(str(exc))
    ranking = result["ranking"]
    print("Screen order", ranking["screen_order"])
    print("Full passes in screen order", ranking["passing_screen_order"])
    print("Full passes by verified force", ranking["verified_order"])
    if ranking["inconclusive_ids"]:
        print("Inconclusive trials", ranking["inconclusive_ids"])
    if "width_summary" in result:
        summary = result["width_summary"]
        print("Passed nominal and both width shifts by nominal force", summary["passing_ids"])
        print("Failed at least one width", summary["failed_ids"])
        print("Inconclusive, no width case marked failed", summary["inconclusive_ids"])
    for row in result["finalists"]:
        print(row["id"], row["verification"]["status"], row["verified_position"])
        if "width_cases" in row and row["verification"]["status"] != "verified":
            checked = row["verification"]
            missed = [c["key"] for c in checked["checks"] if c.get("ok") is False]
            if missed:
                print("  Nominal width missed " + ", ".join(missed))
            elif checked["notes"]:
                print("  Nominal width — " + checked["notes"][0])
        for case in row.get("width_cases", []):
            print("  " + _case_summary(case))


if __name__ == "__main__":
    main()
