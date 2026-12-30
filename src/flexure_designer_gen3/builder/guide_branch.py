"""Reproduce a saved guide search and open one survivor in a new Freeform project."""

import argparse
import json
from pathlib import Path

from .guide_checks import missed_checks
from .guide_evolution import MODES
from .guide_generation import generation_project
from .guide_replay import reproduce


def branch(record: Path, mode: str, generation: int, trial: int, locks=()) -> dict:
    """Build the project without adding screen results to its editable geometry."""
    project, _ = _branch_with_trial(record, mode, generation, trial, locks)
    return project


def _branch_with_trial(record, mode, generation, trial, locks):
    req, _, runs = reproduce(record)
    if mode not in runs:
        raise ValueError("Choose a recorded strategy.")
    run = runs[mode]
    if not 0 <= generation < len(run["survivors"]):
        raise ValueError("Choose a completed generation.")
    if trial not in run["survivors"][generation]:
        raise ValueError("Choose a surviving trial in this strategy and generation.")
    row = run["trials"][trial]
    locked = list(dict.fromkeys([*req.locked, *locks]))
    missing = set(locked) - row["widths"].keys()
    if missing:
        raise ValueError("Unknown blade on this survivor: " + ", ".join(sorted(missing)))
    project = generation_project(
        req.model_copy(update={"locked": locked}), [row], mode=mode, generation=generation
    )
    project["name"] += f" · trial #{trial}"
    return project, row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path, help="new .flexure.json project")
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--generation", type=int, required=True)
    parser.add_argument("--trial", type=int, required=True, help="survivor ID in the gallery")
    parser.add_argument(
        "--lock", action="append", default=[], help="additional blade ID, repeatable"
    )
    args = parser.parse_args()
    try:
        if args.output.exists() or not args.output.parent.is_dir():
            raise ValueError("Choose a new project path in an existing directory.")
        project, row = _branch_with_trial(
            args.record, args.mode, args.generation, args.trial, args.lock
        )
        text = json.dumps(project, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{project['name']} — beam screen: {row['status']}")
    if row["metrics"]["failed"]:
        print("Checks missed:", missed_checks(row["metrics"]["failed"]))
    print("Validate the design in Freeform.")


if __name__ == "__main__":
    main()
