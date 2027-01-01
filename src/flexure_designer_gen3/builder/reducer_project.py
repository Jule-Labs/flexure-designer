"""Open the S6 reference or a seeded trial population as unchecked Freeform designs."""

import argparse
import json
import math
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

from .beam_brief import BeamBrief
from .composition import Composition, composition_from_dict, composition_to_dict
from .design_bench.pilot_baselines import s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec
from .design_bench.requirements import Requirements
from .materials import MATERIALS
from .reducer_mutations import SPEC, generation


def project(depth_mm: float) -> dict[str, Any]:
    req = load_pilot_spec(SPEC)
    assert req.plate_depth_range_mm is not None
    low, high = req.plate_depth_range_mm
    if not math.isfinite(depth_mm) or not low <= depth_mm <= high:
        raise ValueError(f"Choose a plate depth from {low:g} to {high:g} mm.")
    comp = s6_reference_two_lever_guided(depth_mm)
    # The benchmark overrides the library input limit at evaluation time.
    comp = replace(
        comp,
        anchors=tuple(
            replace(a, max_stroke_mm=req.stroke_mm) if a.role == "input" else a
            for a in comp.anchors
        ),
    )
    label = f"S6 reducer · {depth_mm:g} mm · unchecked"
    return _project(label, 0, [_design(req, comp, 0, None, label)])


def trial_project(seed: int, active: str = "p0") -> dict[str, Any]:
    run = generation(seed)
    rows = run["parents"] + run["children"]
    ids = {row["id"]: index for index, row in enumerate(rows)}
    if active not in ids:
        raise ValueError(f"Unknown trial for seed {seed}. Choose from {', '.join(ids)}.")
    req = load_pilot_spec(SPEC)
    designs = []
    for row in rows:
        key = row["id"]
        label = f"S6 {key} · {row['family']} · unchecked"
        parent = ids[row["parent"]] if "parent" in row else None
        comp = composition_from_dict(row["composition"])
        design = _design(req, comp, ids[key], parent, label)
        design["data"]["source"]["s6Trial"] = {
            "seed": seed,
            "trialId": key,
            "spec_sha256": run["spec_sha256"],
        }
        designs.append(design)
    return _project(f"S6 reducer · seed {seed}", ids[active], designs)


def _design(
    req: Requirements, comp: Composition, index: int, parent: int | None, label: str
) -> dict[str, Any]:
    assert req.ratio_in_over_out is not None and req.resolved_ratio_band is not None
    assert req.stroke_mm is not None and req.stress_fraction_max is not None
    assert req.parasitic_max is not None
    assert req.axis == "y"
    stress = req.stress_fraction_max * MATERIALS[req.material_id].yield_mpa
    brief = BeamBrief(
        stroke=req.stroke_mm,
        ratio=req.ratio_in_over_out,
        tolerance=100
        * (req.resolved_ratio_band[1] - req.ratio_in_over_out)
        / req.ratio_in_over_out,
        direction="same",
        max_drift=100 * req.parasitic_max,
        max_stress=stress,
        input_id=next(a.id for a in comp.anchors if a.role == "input"),
        output_id=next(a.id for a in comp.anchors if a.role == "output"),
        input_axis="y",
        output_axis="y",
        mounts=[a.id for a in comp.anchors if a.role == "mount"],
    )
    brief.bind(comp)  # type: ignore[no-untyped-call]
    settings = {
        "tuning": {"stroke": brief.stroke, "ratio": brief.ratio, "locked": []},
        "analysis": {
            "realizedProcess": req.process,
            "fields": {
                "fab-technique": "slot_plate_edm",
                "modal-payload-kg": str(req.payload_kg),
                "rq-payload": str(req.payload_kg),
                "rq-min-hz": str(req.min_f1_hz),
                "rq-max-stress": str(stress),
            },
        },
    }
    geometry = composition_to_dict(comp)
    data = {
        "composition": geometry,
        "settings": settings,
        "source": {
            "kind": "freeform",
            "composition": deepcopy(geometry),
            "settings": deepcopy(settings),
            "beamBrief": brief.model_dump(),
        },
    }
    return {"id": index, "route": "/builder", "parentId": parent, "label": label, "data": data}


def _project(name: str, active: int, designs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "format": "flexure-designer-project",
        "version": 1,
        "units": "mm",
        "name": name,
        "active": active,
        "designs": designs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--depth-mm", type=float)
    mode.add_argument("--seed", type=int)
    parser.add_argument("--active", help="Trial to display first with --seed (default p0).")
    args = parser.parse_args()
    try:
        if args.seed is not None:
            saved = trial_project(args.seed, "p0" if args.active is None else args.active)
        else:
            if args.active is not None:
                parser.error("--active requires --seed")
            saved = project(args.depth_mm)
        text = json.dumps(saved, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
