"""Build and screen the common starting population for the S6 search comparison."""

import json
from dataclasses import replace
from typing import Any

from ..design_agent.bounded import bounded_evaluate
from .composition import Composition, composition_to_dict
from .design_bench.oop_payload import with_plate_depth
from .design_bench.pilot_baselines import (
    s6_floating_stage_negative_example,
    s6_reference_two_lever_guided,
)
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"
GUIDES = {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}


def starts() -> list[tuple[str, float, Composition]]:
    floating = s6_floating_stage_negative_example()  # type: ignore[no-untyped-call]
    layouts = [
        ("platform", s6_reference_two_lever_guided(8.0)),
        ("intermediate", with_plate_depth(floating, 8.0)),
    ]
    stroke = load_pilot_spec(SPEC).stroke_mm
    if stroke is None:
        raise ValueError("S6 requires a linear stroke.")
    cases = []
    for family, base in layouts:
        blades = {m.instance_id for m in base.modules if m.module_id == "fixed_guided_blade"}
        if not GUIDES.issubset(blades):
            raise ValueError(f"Missing guide blades in {family} layout.")
        anchors = tuple(
            replace(a, max_stroke_mm=stroke) if a.role == "input" else a for a in base.anchors
        )
        for width in (0.35, 0.38):
            modules = tuple(
                replace(m, parameters={**m.parameters, "thickness_mm": width})
                if m.instance_id in GUIDES
                else m
                for m in base.modules
            )
            cases.append((family, width, replace(base, modules=modules, anchors=anchors)))
    return cases


def screen() -> dict[str, Any]:
    req = load_pilot_spec(SPEC)
    rows = []
    for family, width, comp in starts():
        card = bounded_evaluate(comp, req, tier="fast", timeout_s=300).to_dict()
        rows.append(
            {
                "family": family,
                "guide_width_mm": width,
                "composition": composition_to_dict(comp),
                "scorecard": card,
            }
        )
    return {
        "spec_sha256": spec_sha256(SPEC),
        "requirements": req.to_dict(),
        "depth_mm": 8.0,
        "scope": "Fast simulation of starting designs only. No verified passes.",
        "starts": rows,
    }


if __name__ == "__main__":
    print(json.dumps(screen(), indent=2, allow_nan=False))
