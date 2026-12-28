"""Interpret full S6 simulations without changing the evaluator's scorecard."""

SPEC = "S6_reducer_100x_edm"
_MESH_LIMITS = {"realized_not_mesh_converged", "realized_parasitic_not_mesh_converged"}


def simulation_status(card: dict) -> str:
    """A mesh spread across a limit alone cannot establish a design failure."""
    if card["tier"] != "full" or card["spec_id"] != SPEC:
        return "inconclusive"
    if card["verdict"] == "pass":
        return "pass"
    if card["verdict"] != "fail":
        return "inconclusive"
    misses = {
        d["metric"]
        for d in card.get("diagnostics", [])
        if d["margin_frac"] is not None and d["margin_frac"] < 0
    }
    return "inconclusive" if misses and misses <= _MESH_LIMITS else "fail"
