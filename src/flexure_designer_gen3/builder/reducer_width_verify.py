"""Check one nominal S6 guide width at 8 mm plate depth against the full brief."""

import argparse
import json
import math
from dataclasses import replace
from typing import Any

from ..design_agent.bounded import bounded_evaluate
from .design_bench.pilot_baselines import s6_reference_two_lever_guided
from .design_bench.pilot_specs import load_pilot_spec, spec_sha256

SPEC = "S6_reducer_100x_edm"
GUIDES = {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}


def verify(width_mm: float) -> dict[str, Any]:
    if not math.isfinite(width_mm) or width_mm <= 0:
        raise ValueError("Choose a finite positive guide width in mm.")
    req = load_pilot_spec(SPEC)
    base = s6_reference_two_lever_guided(8.0)
    blades = {m.instance_id for m in base.modules if m.module_id == "fixed_guided_blade"}
    if not GUIDES.issubset(blades):
        raise ValueError("S6 reference is missing guide blades.")
    modules = tuple(
        replace(m, parameters={**m.parameters, "thickness_mm": width_mm})
        if m.instance_id in GUIDES
        else m
        for m in base.modules
    )
    comp = replace(base, modules=modules)
    card = bounded_evaluate(comp, req, tier="full", timeout_s=300).to_dict()
    status = "inconclusive"
    if card["tier"] == "full" and card["spec_id"] == SPEC and card["verdict"] in ("pass", "fail"):
        status = card["verdict"]
        misses = [
            d["metric"]
            for d in card.get("diagnostics", [])
            if d["margin_frac"] is not None and d["margin_frac"] < 0
        ]
        if status == "fail" and misses and all(m.endswith("_not_mesh_converged") for m in misses):
            status = "inconclusive"
    return {
        "guide_width_mm": width_mm,
        "depth_mm": 8.0,
        "spec_sha256": spec_sha256(SPEC),
        "status": status,
        "scorecard": card,
        "scope": "Nominal simulation only. Manufacturing yield and physical behavior unverified.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("width_mm", type=float)
    args = parser.parse_args()
    try:
        report = verify(args.width_mm)
        print(json.dumps(report, indent=2, allow_nan=False))
    except ValueError as exc:
        parser.error(str(exc))
    return {"pass": 0, "fail": 1, "inconclusive": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
