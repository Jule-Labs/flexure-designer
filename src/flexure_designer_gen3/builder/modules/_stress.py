"""Static strength check shared by the live, isolated module audits."""

from flexure_designer_gen3.builder.materials import material_props


def strength_verdict(params, result) -> dict:
    """Keep solver convergence observable even when strength cannot be verified."""
    material = params.get("material", "spring_steel")
    ceiling = material_props(material).yield_mpa
    reason = result.failure_reason
    if ceiling is None:
        reason = reason or f"strength unavailable for {material}"
    elif not result.bending_stress_proxy_in_plane_mpa < ceiling:
        reason = reason or f"bending stress must be below {material} yield ({ceiling:g} MPa)"
    return {
        "ok": bool(result.converged and reason is None),
        "stress_ceiling_mpa": ceiling,
        "failure_reason": reason,
    }
