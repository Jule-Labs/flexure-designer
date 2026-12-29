"""Interpret S6 simulations without changing the evaluator's scorecard."""

SPEC = "S6_reducer_100x_edm"
_UNRESOLVED_READINGS = {
    "realized_not_mesh_converged",
    "realized_parasitic_not_mesh_converged",
    "realized_readout_untrusted",
}


def simulation_status(card: dict) -> str:
    """Unreliable plate readings alone cannot establish a design failure."""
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
    return "inconclusive" if misses and misses <= _UNRESOLVED_READINGS else "fail"


def screen_ratio_label(row: dict) -> str:
    """Keep warnings visible even when a fast screen records no negative margins."""
    ratio = row["ratio_in_over_out"]
    label = "ratio unavailable"
    if ratio is not None:
        band = "inside band" if row["ratio_in_band"] else "outside band"
        label = f"ratio {ratio:.6g} ({band})"
    if any(d["metric"] == "realized_readout_flags" for d in row["scorecard"]["diagnostics"]):
        label += " (readout flagged)"
    return label
