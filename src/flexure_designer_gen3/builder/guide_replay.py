"""Reproduce the fixed Evolve guide control without modifying the saved experiment."""

import argparse
import json
from pathlib import Path
from typing import Any

from . import guide_evolution as evolution


def _fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Repeated field {key!r} in saved run.")
        result[key] = value
    return result


def _compare(saved: object, actual: object, location: str) -> None:
    # Preserve JSON types (True == 1 in Python) and list order, ignoring object order.
    def canonical(value: object) -> str:
        return json.dumps(value, sort_keys=True, allow_nan=False)

    if canonical(saved) != canonical(actual):
        raise ValueError(f"Replay differs at {location}.")


def reproduce(path: Path):
    """Regenerate every trial from the fixed control, never from saved parent geometry."""
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_fields)
    if not isinstance(data, dict):
        raise ValueError("Expected a saved guide experiment.")
    seed, count = data.get("seed"), data.get("generations")
    if type(seed) is not int or type(count) is not int or count < 1:
        raise ValueError("Expected an integer seed and a positive generation count.")
    req = evolution.control(seed, data.get("locked") == ["bA"])
    expected = evolution.run_header(req, count)
    runs = data.pop("runs", None)
    if "software_version" not in data:
        # Original run files predate version recording.
        expected.pop("software_version")
    _compare(data, expected, "control, version or budget")
    if not isinstance(runs, list) or len(runs) != len(evolution.MODES):
        raise ValueError("Expected all three guide strategies.")

    reproduced = {}
    for mode, saved in zip(evolution.MODES, runs, strict=True):
        if not isinstance(saved, dict) or set(saved) != {"mode", "trials", "survivors"}:
            raise ValueError(f"Invalid record for {mode}.")
        _compare(saved["mode"], mode, "strategy order")
        trials, history = saved["trials"], saved["survivors"]
        if (
            not isinstance(history, list)
            or not 1 <= len(history) <= count
            or (len(history) < count and history[-1] != [])
            or not isinstance(trials, list)
            or len(trials) != len(history) * evolution.POPULATION
        ):
            raise ValueError(f"Inconsistent trial or generation count for {mode}.")

        # An early stop must reproduce an empty pool. Never expand a short
        # record to an arbitrary planned budget supplied by the file.
        fresh = evolution.run(req, mode, len(history))
        for index, trial in enumerate(trials):
            if index >= len(fresh["trials"]):
                raise ValueError(f"{mode} stopped before trial {index}.")
            _compare(trial, fresh["trials"][index], f"{mode} trial {index}")
        for generation, ids in enumerate(history):
            _compare(ids, fresh["survivors"][generation], f"{mode} generation {generation} ranking")
        reproduced[mode] = fresh
    return req, expected, reproduced


def replay(path: Path) -> dict[str, Any]:
    req, header, runs = reproduce(path)
    return {
        "seed": req.seed,
        "recorded_version": header.get("software_version"),
        "evidence": header["evidence"],
        "runs": [
            {
                "mode": mode,
                "screens": len(run["trials"]),
                "final_survivors": run["survivors"][-1],
            }
            for mode, run in runs.items()
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="run.json from guide_evolution")
    args = parser.parse_args()
    try:
        summary = replay(args.record)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
