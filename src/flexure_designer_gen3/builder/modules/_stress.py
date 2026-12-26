"""Static strength check shared by the live, isolated module audits."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from flexure_designer_gen3.builder.materials import material_props
from flexure_designer_gen3.builder.user_materials import find_user_material

if TYPE_CHECKING:
    from flexure_designer_gen3.nonlinear_finite_stroke import FiniteStrokeResult


def strength_verdict(
    params: dict[str, Any], result: FiniteStrokeResult, target: float,
) -> dict[str, Any]:
    """Require the requested magnitude within 5%, including for rotary outputs."""
    material = params.get("material", "spring_steel")
    user = find_user_material(material)
    # An isolated module has no sheet frame to check grain alignment.
    plywood = user is not None and user.is_plywood
    ceiling = None if plywood else material_props(material).yield_mpa
    total = result.max_sum_stress_mpa
    reasons = [result.failure_reason] if result.failure_reason else []
    if ceiling is None:
        reasons.append(f"strength unavailable for {material}")
    elif total is None or not math.isfinite(total):
        reasons.append("combined bending and axial stress unavailable")
    elif total >= ceiling:
        reasons.append(f"bending + axial stress must be below {material} yield ({ceiling:g} MPa)")
    reached = abs(result.final_output_stroke_mm)
    if not abs(reached - abs(target)) <= 0.05 * abs(target):
        unit = "rad" if result.output_dof[1] == 2 else "mm"
        reasons.append(f"stroke reached {reached:g} of {abs(target):g} {unit} (±5% required)")
    return {
        "ok": bool(result.converged and not reasons),
        "max_sum_stress_mpa": total,
        "stress_ceiling_mpa": ceiling,
        "failure_reason": "; ".join(reasons) or None,
    }
