"""Open the S6 reference at its rated stroke as an unchecked Freeform design."""

import argparse
import json
import math
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from .beam_brief import BeamBrief
from .composition import composition_to_dict
from .design_bench.pilot_baselines import s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec
from .materials import MATERIALS


def project(depth_mm):
    req = load_pilot_spec("S6_reducer_100x_edm")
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
        input_axis=req.axis,
        output_axis=req.axis,
        mounts=[a.id for a in comp.anchors if a.role == "mount"],
    )
    brief.bind(comp)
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
    label = f"S6 reducer · {depth_mm:g} mm · unchecked"
    return {
        "format": "flexure-designer-project",
        "version": 1,
        "units": "mm",
        "name": label,
        "active": 0,
        "designs": [{"id": 0, "route": "/builder", "parentId": None, "label": label, "data": data}],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--depth-mm", type=float, required=True)
    args = parser.parse_args()
    try:
        text = json.dumps(project(args.depth_mm), indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
