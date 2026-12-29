"""Display beam check codes without changing saved Evolve results."""

_LABELS = {
    "ratio": "ratio (input travel divided by output travel)",
    "tilt": "tilt (output rotation)",
    "cross": "cross (cross-axis stiffness ratio)",
    "z": "z (out-of-plane stiffness ratio)",
    "k_cross": "k_cross (cross-axis stiffness in N/mm)",
    "k_z": "k_z (out-of-plane stiffness in N/mm)",
    "k_travel": "k_travel (travel-axis stiffness in N/mm)",
}


def missed_checks(codes: list[str]) -> str:
    """Keep unknown checks, including manufacturing gate IDs, in their original order."""
    return ", ".join(_LABELS.get(code, code) for code in codes)
