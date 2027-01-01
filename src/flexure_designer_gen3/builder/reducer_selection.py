"""Compare first-generation survivor selection across the matched S6 searches."""

import argparse
import json
import math
from typing import Any

from ..design_agent.bounded import bounded_evaluate
from .composition import composition_from_dict
from .design_bench.pilot_specs import load_pilot_spec
from .design_bench.requirements import Requirements
from .guide_survivors import survivors
from .reducer_mutations import SPEC, generation


def _rank(card: dict[str, Any], req: Requirements) -> dict[str, Any]:
    """Rank fast evidence only. A single plate mesh cannot verify a pass."""
    band, target, floor = req.resolved_ratio_band, req.ratio_in_over_out, req.min_f1_hz
    if band is None or target is None or floor is None:
        raise ValueError("S6 requires a signed ratio, ratio band and payload frequency floor.")
    if card["tier"] != "fast" or card["verdict"] != "unjudgeable":
        return {"rank": None, "missed": [], "excluded": ["unusable scorecard"]}
    excluded = []
    missed = set()
    for diagnostic in card["diagnostics"]:
        metric = diagnostic["metric"]
        if metric == "realized_readout_flags":
            excluded.append(metric)
        margin = diagnostic["margin_frac"]
        if margin is not None and margin < 0:
            missed.add(metric)

    inputs = card["gate_inputs"]
    for key in ("G2.realized_ratio_in_over_out", "G5.payload_f1_hz", "G5.oop_f1_hz"):
        value = inputs.get(key, {}).get("value")
        if value is None or not math.isfinite(value):
            excluded.append(key)
        elif key == "G2.realized_ratio_in_over_out":
            # The fast evaluator reports the signed ratio without checking the band.
            if not band[0] <= value <= band[1]:
                missed.add("realized_ratio_in_over_out")
        elif value < floor:
            missed.add(key.removeprefix("G5."))
    rank = None
    if not excluded:
        ratio = inputs["G2.realized_ratio_in_over_out"]["value"]
        rank = [len(missed), abs(ratio - target)]
    return {"rank": rank, "missed": sorted(missed), "excluded": excluded}


def select(seed: int) -> dict[str, Any]:
    report = generation(seed)
    req = load_pilot_spec(SPEC)
    parents = report["parents"]
    pool = {}
    for trial in parents + report["children"]:
        comp = composition_from_dict(trial["composition"])
        card = bounded_evaluate(comp, req, tier="fast", timeout_s=300).to_dict()
        trial.update(scorecard=card, **_rank(card, req))
        pool[trial["id"]] = trial

    report["requirements"] = req.to_dict()
    report["scope"] = "One generation of fast S6 screens only. No verified passes."
    report["attempts_per_strategy"] = {}
    report["survivors"] = {}
    for mode, ids in report["strategies"].items():
        candidates = parents + [pool[key] for key in ids]
        report["attempts_per_strategy"][mode] = len(candidates)
        selected = survivors(candidates, len(parents), protect=mode == "protected")
        report["survivors"][mode] = [row["id"] for row in selected]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    print(json.dumps(select(parser.parse_args().seed), indent=2, allow_nan=False))
