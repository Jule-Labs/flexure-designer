"""Spec-time feasibility advisor.

Estimates whether the user's spec is physically achievable *before* they hit
Start, so they don't burn 30 s on the GA only to learn the answer.

Returns a small dict with:

  - ``estimated_max_stroke_mm``: rough upper bound on achievable stroke at the
    spec'd ``max_actuator_force_n``, computed from beam-bending of a single-
    or two-stage parallel-blade flexure.
  - ``verdict``: ``"green"`` if estimate >= 1.2 * target, ``"yellow"`` if
    0.5..1.2 * target, ``"red"`` if < 0.5 * target.
  - ``suggestions``: a few short human-readable hints to make the spec feasible
    (raise force, lower target, move AP closer to platform).

Physics model (matches the comment in the implementation plan):

  Single parallel-blade compliance per blade
      C_per_blade = L^3 / (E * t * w^3)
  Four blades in parallel (single stage with y-mirror)
      C_4 = C_per_blade / 4
      stroke = F * C_4

  When AP is mid-plate (far from platform) the achievable topology is a
  two-stage compound parallelogram: each stage ~L/2.5, stiffer ~4x, with
  series-stacked compliance. The net realised stroke comes out roughly
  ``stroke_single / 8``.

The threshold for "AP near platform" mirrors ``optimizer._ap_is_far_from_platform``:
gap between AP centroid and platform bottom > 30% of flex-zone height.
"""

from __future__ import annotations

from typing import Any

from flexure_designer.geometry import region_polygon
from flexure_designer.spec import Spec

# Verdict thresholds (relative to target_stroke).
_GREEN_RATIO = 1.2
_YELLOW_RATIO = 0.5

# Compound two-stage de-rating factor when AP is mid-plate.
_COMPOUND_DERATE = 8.0

# Same threshold as optimizer._ap_is_far_from_platform.
_AP_FAR_FRACTION = 0.30


def _ap_far_from_platform(spec: Spec) -> tuple[bool, float]:
    """Return ``(is_far, gap_mm)`` mirroring the optimizer's heuristic."""
    try:
        ap = region_polygon(spec, "actuator_pad")
        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        if ap.is_empty or anchor.is_empty or platform.is_empty:
            return False, 0.0
        flex_h = max(1.0, platform.bounds[1] - anchor.bounds[3])
        ap_y = ap.centroid.y
        platform_bottom = platform.bounds[1]
        gap = platform_bottom - ap_y
        return gap > _AP_FAR_FRACTION * flex_h, float(gap)
    except Exception:
        return False, 0.0


def _flex_zone_length(spec: Spec) -> float:
    """Effective length L between anchor top and platform bottom (mm)."""
    anchor = region_polygon(spec, "fixed_mount")
    platform = region_polygon(spec, "moving_platform")
    return max(1e-3, float(platform.bounds[1] - anchor.bounds[3]))


def estimate_feasibility(spec: Spec) -> dict[str, Any]:
    """Estimate maximum achievable stroke and produce a green/yellow/red verdict.

    Parameters
    ----------
    spec
        A validated :class:`flexure_designer.spec.Spec` instance.

    Returns
    -------
    dict
        ``{"estimated_max_stroke_mm": float, "verdict": str,
            "suggestions": list[str]}``
    """
    target = float(spec.motion.target_stroke)
    force = float(spec.motion.max_actuator_force_n)
    # Use E in MPa = N/mm^2 to keep all lengths in mm; 1 GPa = 1000 MPa.
    E_mpa = float(spec.plate.material.young_modulus_gpa) * 1000.0

    # The parallel-blade beam model that drives this advisor is *wrong* for
    # displacement-amplifier topologies (bridge, lever, Scott-Russell). Their
    # achievable stroke is governed by mechanical advantage from arm geometry,
    # not blade compliance. If the spec asks for amplification, we don't have
    # a quick analytical formula — return an explicit "unknown" verdict so the
    # user sees an honest "FEA will tell you" instead of a confidently wrong
    # red.
    if float(spec.motion.amplification_ratio) > 1.05:
        return {
            "estimated_max_stroke_mm": 0.0,
            "verdict": "unknown",
            "suggestions": [
                "amplification_ratio > 1 → bridge / lever topology — "
                "the parallel-blade advisor doesn't apply; the GA + FEA will "
                "give the real answer",
            ],
        }

    t = float(spec.plate.thickness)  # plate thickness (out-of-plane), mm
    w = float(spec.fab.min_web_thickness)  # min blade width / web thickness, mm
    L = _flex_zone_length(spec)  # mm

    # Compliance of a single parallel-blade flexure (4 blades in parallel
    # under a y-mirror): two anchored leaves on each side, each leaf is a
    # cantilever beam of length L, rectangular cross-section (depth t,
    # blade thickness w).
    #
    # End-deflection compliance of a guided cantilever (clamped-guided):
    #   delta / F = L^3 / (12 * E * I)   with  I = t * w^3 / 12
    #          => delta / F = L^3 / (E * t * w^3)
    # Four blades in parallel divide the load:
    #   C_4 = L^3 / (4 * E * t * w^3)
    if E_mpa <= 0 or t <= 0 or w <= 0:
        return {
            "estimated_max_stroke_mm": 0.0,
            "verdict": "red",
            "suggestions": ["check material/fab parameters (zero stiffness)"],
        }

    c_single_4 = (L ** 3) / (4.0 * E_mpa * t * (w ** 3))  # mm/N
    stroke_single = force * c_single_4

    is_far, gap = _ap_far_from_platform(spec)
    if is_far:
        estimated_stroke = stroke_single / _COMPOUND_DERATE
    else:
        estimated_stroke = stroke_single

    # Verdict ----------------------------------------------------------------
    if target <= 0:
        verdict = "red"
    elif estimated_stroke >= _GREEN_RATIO * target:
        verdict = "green"
    elif estimated_stroke >= _YELLOW_RATIO * target:
        verdict = "yellow"
    else:
        verdict = "red"

    # Suggestions ------------------------------------------------------------
    suggestions: list[str] = []
    if verdict == "green":
        # Nothing to do; keep the list empty (or a short confirmation).
        pass
    else:
        # Required force at current target (single-stage equivalent).
        eff_compliance = c_single_4 / (_COMPOUND_DERATE if is_far else 1.0)
        if eff_compliance > 0:
            req_force = target / eff_compliance  # N
            if req_force > force:
                suggestions.append(
                    f"increase max_actuator_force_n to ~{req_force:.1f} N"
                )
        # Achievable stroke at current force.
        if estimated_stroke > 0 and estimated_stroke < target:
            suggestions.append(
                f"lower target_stroke to ~{estimated_stroke:.2f} mm"
            )
        if is_far:
            suggestions.append(
                f"move AP closer to platform (gap {gap:.1f} mm forces a "
                "compound two-stage flexure ~8x stiffer)"
            )

    return {
        "estimated_max_stroke_mm": float(estimated_stroke),
        "verdict": verdict,
        "suggestions": suggestions,
    }
