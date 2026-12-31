"""Matched, seeded guide control for the Evolve experiment (#88)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from random import Random

from shapely.errors import GEOSException

from .. import __version__
from . import guide_search as guides
from .beam_brief import BeamBrief
from .fabrication import _PROCESS_FLOOR_MM
from .guide_survivors import survivors
from .library import example

MODES = ("dimensions", "structural", "protected")
POPULATION = 4


def control(seed: int, lock: bool = False) -> guides.GuideSearch:
    entry = example("guide-6061-laser")
    source = entry["brief"]
    spec = source["spec"]
    brief = BeamBrief(
        **{key: spec[key] for key in BeamBrief.model_fields if key in spec},
        input_id="in_drive",
        output_id="in_readout",
        mounts=["mA", "mB"],
        input_axis="y",
        output_axis="y",
        direction="same",
    )
    return guides.GuideSearch(
        composition=entry["data"]["composition"],
        selection={"spec": spec, **source["size"]},
        brief=brief,
        seed=seed,
        locked=["bA"] if lock else [],
        process=spec["process"],
        min_web=_PROCESS_FLOOR_MM[spec["process"]],
    )


def _trial(req, base, family, sizes, index, generation, parent):
    row = {
        "id": index,
        "generation": generation,
        "parent": parent,
        "family": family,
        "widths": sizes,
        "rank": None,
    }
    try:
        metrics = guides._check(req, guides.resized(base, sizes))
        if metrics["direction"] == "verified":
            metrics["direction"] = "matches brief"
        json.dumps(metrics, allow_nan=False)
    except (ValueError, ArithmeticError, RuntimeError, GEOSException) as exc:
        row.update(status="inconclusive", reason=str(exc))
    else:
        row.update(
            status="failed" if metrics["failed"] else "promising",
            metrics=metrics,
            rank=[len(metrics["failed"]), metrics["force"], metrics["error"]],
        )
    return row


def _mutate(req, parent, target, rng, seen):
    # Preserve shared blade widths when switching recipes. Added blades start at nominal.
    sizes = {k: parent["widths"].get(k, v) for k, v in target.items()}
    keys = [k for k in sizes if k not in req.locked]
    for _ in range(100):
        key = rng.choice(keys)
        w = sizes[key]
        changed = round(rng.uniform(max(req.min_web, w - 0.15), min(2, w + 0.15)), 4)
        child = {**sizes, key: changed}
        if changed != w and tuple(child.items()) not in seen:
            return child
    raise ValueError("No distinct width mutation found. Reduce the generation count.")


def iter_generations(req: guides.GuideSearch, mode: str, generations: int, start=None):
    """Yield new trials and survivor IDs for a validated guide run."""
    rng = Random(req.seed)
    bases = {family: guides.build(req.selection, family) for family in guides.FAMILIES}
    original = {family: guides.widths(base) for family, base in bases.items()}
    pool, next_id = [], 0
    seen = {family: set() for family in bases}
    for generation in range(generations):
        children = []
        if generation == 0 and start is not None:
            family, sizes = start["family"], start["widths"]
            children.append((family, sizes, None))
            seen[family].add(tuple(sizes.items()))
        elif generation == 0:
            for family, widths in original.items():
                for offset in (0, 0.2):
                    sizes = {k: v if k in req.locked else v + offset for k, v in widths.items()}
                    children.append((family, sizes, None))
                    seen[family].add(tuple(sizes.items()))
        else:
            switch = rng.randrange(POPULATION)
            for i in range(POPULATION):
                parent = pool[i % len(pool)]
                family = parent["family"]
                if mode != "dimensions" and i == switch:
                    target = "direct" if family == "compound" else "compound"
                    # A recipe switch must preserve every lock and allow a mutation.
                    if set(req.locked) < set(original[target]):
                        family = target
                sizes = _mutate(req, parent, original[family], rng, seen[family])
                children.append((family, sizes, parent["id"]))
                seen[family].add(tuple(sizes.items()))
        rows = []
        for family, sizes, parent_id in children:
            row = _trial(req, bases[family], family, sizes, next_id, generation, parent_id)
            rows.append(row)
            next_id += 1
        pool = survivors(pool + rows, POPULATION, mode == "protected")
        yield rows, [row["id"] for row in pool]
        if not pool:
            break


def run(req: guides.GuideSearch, mode: str, generations: int) -> dict:
    """Screen four fresh designs per generation, retaining parents as possible survivors."""
    if mode not in MODES or generations < 1:
        raise ValueError("Choose a supported strategy and at least one generation.")
    if req != control(req.seed, bool(req.locked)):
        raise ValueError("This benchmark requires the fixed parallel guide control.")
    trials, history = [], []
    for rows, ids in iter_generations(req, mode, generations):
        trials.extend(rows)
        history.append(ids)
    return {"mode": mode, "trials": trials, "survivors": history}


def run_header(req: guides.GuideSearch, generations: int) -> dict[str, object]:
    return {
        "example": "guide-6061-laser",
        "seed": req.seed,
        "locked": req.locked,
        "generations": generations,
        "budget_per_mode": POPULATION * generations,
        "brief": req.brief.model_dump(),
        "process": req.process,
        "min_web_mm": req.min_web,
        "evidence": "Linear beam and geometry screening only",
        "software_version": __version__,
    }


def main():
    from .guide_generation import gallery, generation_project

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new directory for this experiment")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--generations", type=int, default=3, help="includes the starting designs")
    parser.add_argument("--lock-ba", action="store_true", help="hold blade bA at 0.6 mm")
    args = parser.parse_args()
    if args.directory.exists():
        parser.error("Choose a new directory to preserve previous runs.")
    try:
        req = control(args.seed, args.lock_ba)
        runs = [run(req, mode, args.generations) for mode in MODES]
    except ValueError as exc:
        parser.error(str(exc))
    report = {**run_header(req, args.generations), "runs": runs}
    args.directory.mkdir(parents=True)
    (args.directory / "run.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (args.directory / "index.html").write_text(gallery(report), encoding="utf-8")
    for result in runs:
        mode = result["mode"]
        for generation, ids in enumerate(result["survivors"]):
            if ids:
                rows = [result["trials"][i] for i in ids]
                path = args.directory / f"{mode}-{generation}.flexure.json"
                path.write_text(
                    json.dumps(
                        generation_project(
                            req,
                            rows,
                            mode=mode,
                            generation=generation,
                        ),
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
        print(mode, len(result["trials"]), "screens, final survivor IDs", result["survivors"][-1])


if __name__ == "__main__":
    main()
