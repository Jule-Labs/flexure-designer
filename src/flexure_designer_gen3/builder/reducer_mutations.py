"""Generate matched first-generation S6 reducer candidates without scoring them."""

import argparse
import json
from dataclasses import replace
from random import Random
from typing import Any

from .composition import Composition, composition_to_dict
from .design_bench.oop_payload import with_plate_depth
from .design_bench.pilot_baselines import (
    s6_floating_stage_negative_example,
    s6_reference_two_lever_guided,
)
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"
PAIRS = (("in_bA", "in_bB"), ("in_in_cA", "in_in_cB"))


def _resize(base: Composition, widths: dict[str, float], stroke: float) -> Composition:
    blades = {m.instance_id for m in base.modules if m.module_id == "fixed_guided_blade"}
    if not widths.keys() <= blades:
        raise ValueError("Missing S6 guide blades.")
    return replace(
        base,
        modules=tuple(
            replace(m, parameters={**m.parameters, "thickness_mm": widths[m.instance_id]})
            if m.instance_id in widths
            else m
            for m in base.modules
        ),
        anchors=tuple(
            replace(a, max_stroke_mm=stroke) if a.role == "input" else a for a in base.anchors
        ),
    )


def generation(seed: int) -> dict[str, Any]:
    """Draw edits once so changing strategy cannot move the random stream."""
    stroke = load_pilot_spec(SPEC).stroke_mm
    if stroke is None:
        raise ValueError("S6 requires a linear stroke.")
    floating = s6_floating_stage_negative_example()  # type: ignore[no-untyped-call]
    layouts = {
        "platform": s6_reference_two_lever_guided(8.0),
        "intermediate": with_plate_depth(floating, 8.0),
    }
    rng = Random(seed)
    switch = rng.randrange(4)
    # Distinct new widths prevent duplicate siblings even after the family switch.
    draws = rng.sample([i / 100 for i in range(36, 51) if i != 38], 4)
    parents: list[dict[str, Any]] = []
    children = []
    dimensions = [f"c{i}" for i in range(4)]
    structural = dimensions.copy()
    structural[switch] += "-switch"
    for family, base in layouts.items():
        for width in (0.35, 0.38):
            i = len(parents)
            widths = {name: width for pair in PAIRS for name in pair}
            parents.append(
                {
                    "id": f"p{i}",
                    "family": family,
                    "composition": composition_to_dict(_resize(base, widths, stroke)),
                }
            )
            pair = rng.choice(PAIRS)
            widths.update(dict.fromkeys(pair, draws[i]))
            for target, layout in layouts.items():
                changed = target != family
                if changed and i != switch:
                    continue
                child_id = f"c{i}" + ("-switch" if changed else "")
                children.append(
                    {
                        "id": child_id,
                        "parent": f"p{i}",
                        "family": target,
                        "changed_blades": list(pair),
                        "from_mm": width,
                        "to_mm": draws[i],
                        "composition": composition_to_dict(_resize(layout, widths, stroke)),
                    }
                )
    return {
        "seed": seed,
        "spec_sha256": spec_sha256(SPEC),
        "parents": parents,
        "children": children,
        "strategies": {
            "dimensions": dimensions,
            "structural": structural,
            "protected": structural.copy(),
        },
        "scope": "Unevaluated first generation. No selection or verification.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    print(json.dumps(generation(parser.parse_args().seed), indent=2, allow_nan=False))
