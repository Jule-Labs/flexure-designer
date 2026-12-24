"""Static strength check shared by the live, isolated module audits."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from flexure_designer_gen3.builder.materials import material_props

if TYPE_CHECKING:
    from flexure_designer_gen3.nonlinear_finite_stroke import FiniteStrokeResult


def strength_verdict(params: dict[str, Any], result: FiniteStrokeResult) -> dict[str, Any]:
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
