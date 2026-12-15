"""Reproduce the two slotted searches on identical beams and record every plate solve."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from flexure_designer_gen3.builder.stage_check import check
from flexure_designer_gen3.builder.stage_competition import compete, rivals
from flexure_designer_gen3.builder.stage_layout import StageSpec
from flexure_designer_gen3.builder.stage_search import identifier, search

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "docs/experiments/artifacts/2026-12-14-layout-competition"


def brief(name):
    if name == "20to1":
        return StageSpec(height=80, depth=12, ratio=20), "force"
    project = json.loads((FIXTURES / f"{name}-folded.project.json").read_text())
    return StageSpec.model_validate(project["spec"]), "force" if name == "2x" else "rotation"


def summary(check):
    plate = check["plate"]
    result = {
        "converged": check["converged"],
        "failed": check["failed"],
        "unresolved": check.get("unresolved", []),
        "meshes": 1
        + int(bool(plate.get("convergence")))
        + int("initial_comparison" in plate.get("convergence", {})),
        **{
            k: plate[k]
            for k in (
                "travel_mm",
                "rotation",
                "force",
                "spread",
                "neck_stress",
                "reverse_compression",
            )
            if k in plate
        },
    }
    if "motion" in plate:
        motion = plate["motion"].copy()
        motion["sample_count"] = len(motion.pop("samples", ()))
        motion.pop("assumptions", None)
        result["motion"] = motion
    return result


def run(name, method):
    spec, objective = brief(name)
    _, patterns = search(spec)
    source = next(iter(patterns.values()))
    log = []

    def solve(s, pattern, profile, screen_only):
        row = {
            "id": identifier(s, pattern),
            "pattern": asdict(pattern),
            "profile": profile.model_dump(),
            "screen": screen_only,
        }
        log.append(row)
        start = perf_counter()
        try:
            result = check(s, pattern, stock=True, profile=profile, screen_only=screen_only)
            row.update(summary(result))
            return result
        except Exception as exc:
            row["error"] = str(exc)
            raise
        finally:
            row["seconds"] = round(perf_counter() - start, 3)

    start = perf_counter()
    if method == "explore":
        from flexure_designer_gen3.builder.stage_explore import explore, explore_rivals

        algorithm, recipes = explore, explore_rivals
    else:
        algorithm, recipes = compete, rivals
    variants = recipes(spec, source, patterns.values())
    for event in algorithm(spec, source, 0.25, objective, variants, solve=solve):
        if "result" in event:
            result = event["result"]
        else:
            print(name, method, event["done"], event["progress"], flush=True)
    for option in result["options"]:
        if option.get("check"):
            option["check"] = summary(option["check"])
    return {
        "name": name,
        "seed": 87,
        "spec": spec.model_dump(),
        "kerf": 0.25,
        "method": method,
        "seconds": round(perf_counter() - start, 2),
        "calls": log,
        "result": result,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--cases", nargs="+", default=["2x", "3x", "20to1"], choices=["2x", "3x", "20to1"]
    )
    parser.add_argument(
        "--methods", nargs="+", default=["layouts", "explore"], choices=["layouts", "explore"]
    )
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    for case in args.cases:
        for mode in args.methods:
            record = run(case, mode)
            path = args.destination / f"{case}-{mode}.json"
            path.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")
            print(path, record["seconds"], record["result"]["recommended"], flush=True)
