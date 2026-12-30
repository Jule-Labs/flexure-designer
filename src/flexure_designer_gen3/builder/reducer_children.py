"""Screen one matched generation of S6 children without selecting survivors."""

import argparse
import json
from typing import Any

from ..design_agent.bounded import bounded_evaluate
from .composition import composition_from_dict
from .design_bench.pilot_specs import load_pilot_spec
from .reducer_mutations import SPEC, generation


def screen(seed: int) -> dict[str, Any]:
    """Evaluate shared children once, counting every strategy's proposed trials."""
    report = generation(seed)
    req = load_pilot_spec(SPEC)
    for child in report["children"]:
        comp = composition_from_dict(child["composition"])
        child["scorecard"] = bounded_evaluate(comp, req, tier="fast", timeout_s=300).to_dict()
    report["requirements"] = req.to_dict()
    report["attempts_per_strategy"] = {mode: len(ids) for mode, ids in report["strategies"].items()}
    report["scope"] = "Fast child screens only. No selection or verification."
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    print(json.dumps(screen(parser.parse_args().seed), indent=2, allow_nan=False))
