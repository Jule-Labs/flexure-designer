"""Engineering-friendly metrics for the result panel.

Translates raw FEA numbers into the quantities a mechanical engineer expects to
see when looking at a flexure design: stroke, stiffness ratio, stress safety
factor, mass, and — when an analytical formula is available for the topology
class — a side-by-side analytical-vs-FEA comparison.

The web UI surfaces this via ``/api/runs/<id>``'s ``engineering_metrics`` field
on completion. Each metric is a self-describing dict so the frontend doesn't
need to know unit conventions.
"""

from __future__ import annotations

import math
from typing import Any

from flexure_designer.analysis import AnalysisResult
from flexure_designer.encoding import Candidate
from flexure_designer.spec import Spec


def _status(passed: bool, info_only: bool = False) -> str:
    if info_only:
        return "info"
    return "pass" if passed else "fail"


def _stroke_metric(ar: AnalysisResult, spec: Spec) -> dict[str, Any]:
    target = spec.motion.target_stroke
    force = spec.motion.max_actuator_force_n
    if not math.isfinite(ar.intended_compliance) or ar.intended_compliance <= 0:
        return {
            "label": "Stroke",
            "value": None, "unit": "mm", "target": target,
            "status": "fail",
            "detail": "compliance is degenerate — design does not move",
        }
    realised = ar.intended_compliance * force
    err_pct = 100.0 * (realised - target) / target if target > 0 else 0.0
    in_band = abs(err_pct) <= 30.0
    return {
        "label": "Stroke",
        "value": round(realised, 3), "unit": "mm",
        "target": target, "force_n": force,
        "error_pct": round(err_pct, 1),
        "status": _status(in_band),
        "detail": f"{realised:.3f} mm at {force} N — target {target} mm ({err_pct:+.1f}%)",
    }


def _stiffness_ratio_metric(ar: AnalysisResult, spec: Spec) -> dict[str, Any]:
    floor = spec.fitness.parasitic_ratio_min
    passed = ar.parasitic_ratio >= floor
    return {
        "label": "Stiffness ratio (intended ÷ parasitic)",
        "value": round(ar.parasitic_ratio, 1), "unit": "×",
        "floor": floor,
        "status": _status(passed),
        "detail": f"{ar.parasitic_ratio:.0f}× (floor {floor:.0f}×)",
    }


def _stress_safety_metric(ar: AnalysisResult, spec: Spec) -> dict[str, Any]:
    yield_mpa = spec.plate.material.yield_mpa
    sf = spec.fitness.yield_safety_factor
    allowable = yield_mpa / sf
    if not math.isfinite(ar.peak_stress_mpa) or ar.peak_stress_mpa <= 0:
        return {
            "label": "Stress safety",
            "value": None, "unit": "×",
            "allowable_mpa": allowable, "yield_mpa": yield_mpa,
            "status": "info",
            "detail": "stress not measured (PRBM result or degenerate FEA)",
        }
    margin = allowable / ar.peak_stress_mpa if ar.peak_stress_mpa > 0 else float("inf")
    return {
        "label": "Stress safety margin",
        "value": round(margin, 2), "unit": "×",
        "peak_mpa": round(ar.peak_stress_mpa, 1),
        "allowable_mpa": round(allowable, 1),
        "yield_mpa": yield_mpa,
        "status": _status(ar.peak_stress_mpa <= allowable),
        "detail": f"peak {ar.peak_stress_mpa:.1f} MPa, allowable {allowable:.1f} MPa "
                  f"(yield {yield_mpa:.0f}, SF {sf})",
    }


_TOPOLOGY_LABELS = {
    "ParallelBladeParams": "Parallel double blade",
    "CompoundParallelogramParams": "Compound parallelogram (Roberts)",
    "BridgeAmplifierParams": "Bridge amplifier",
    "LeverArmParams": "Scott-Russell lever arm",
    "CrossPivotParams": "Cross-axis flexure pivot",
}


def _topology_metric(candidate: Candidate) -> dict[str, Any]:
    if candidate.topology is None:
        return {
            "label": "Topology family",
            "value": "untagged",
            "status": "info",
            "detail": "GA evolved cuts directly without preserving a parametric class",
        }
    cls = candidate.topology.__class__.__name__
    return {
        "label": "Topology family",
        "value": _TOPOLOGY_LABELS.get(cls, cls),
        "raw_class": cls,
        "status": "info",
        "detail": cls,
    }


def _mass_metric(candidate: Candidate, spec: Spec) -> dict[str, Any]:
    """Plate-only mass (g) — out-of-plane thickness × material area × density.

    Excludes mounting bolts, payload, etc. Useful for comparing two GA winners.
    """
    try:
        from flexure_designer.geometry import realize_candidate
        poly = realize_candidate(candidate, spec)
        area_mm2 = poly.area
    except Exception:
        return {
            "label": "Mass (plate only)",
            "value": None, "unit": "g",
            "status": "info",
            "detail": "geometry unavailable",
        }
    thickness_mm = spec.plate.thickness
    density_kg_m3 = getattr(spec.plate.material, "density_kg_m3", 1000.0) or 1000.0
    # area mm² × thickness mm = mm³; × 1e-9 → m³; × density kg/m³ → kg; × 1000 → g
    mass_g = area_mm2 * thickness_mm * 1e-9 * density_kg_m3 * 1000.0
    return {
        "label": "Mass (plate only)",
        "value": round(mass_g, 1), "unit": "g",
        "status": "info",
        "detail": f"{area_mm2:.0f} mm² × {thickness_mm} mm × {density_kg_m3:.0f} kg/m³",
    }


def _analytical_compliance_mm_per_n(candidate: Candidate, spec: Spec) -> float | None:
    """Analytical X-direction compliance for known parametric topology classes.

    For a parallel double-blade flexure with mirror symmetry (4 blades effective),
    each blade fixed-guided of length L and width w out-of-plane thickness t:

        C_per_blade = L³ / (12·E·I)
        I            = t · w³ / 12
        C_4_parallel = C_per_blade / 4 = L³ / (E · t · w³)

    For a compound parallelogram, two such stages in series with each L ≈ flex_h/2:
        C_compound = 2 × (L/2)³ / (E·t·w³) = L³ / (4·E·t·w³)

    Return None for topologies without an in-house formula.
    """
    if candidate.topology is None:
        return None
    cls = candidate.topology.__class__.__name__
    try:
        from flexure_designer.geometry import region_polygon
        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        L = float(platform.bounds[1] - anchor.bounds[3])
        E = float(spec.plate.material.young_modulus_gpa) * 1000.0  # MPa
        t = float(spec.plate.thickness)
    except Exception:
        return None
    if L <= 0 or E <= 0 or t <= 0:
        return None
    if cls == "ParallelBladeParams":
        w = max(float(candidate.topology.blade_width_mm), spec.fab.min_web_thickness)
        # Per-blade fixed-guided: C = L³/(12·E·I); I = t·w³/12 → C = L³/(E·t·w³).
        # 4 blades in parallel (2 on the right half × y-symmetry mirror): /4.
        return (L ** 3) / (4.0 * E * t * (w ** 3))
    if cls == "CompoundParallelogramParams":
        w = max(float(candidate.topology.blade_width_mm), spec.fab.min_web_thickness)
        # Two stages in series, each stage has 4 parallel blades of length ~L/2.
        # C_stage = (L/2)³/(4·E·t·w³); C_total = 2·C_stage = L³/(16·E·t·w³).
        return (L ** 3) / (16.0 * E * t * (w ** 3))
    return None


def _analytical_metric(candidate: Candidate, ar: AnalysisResult, spec: Spec) -> dict[str, Any] | None:
    C_analytical = _analytical_compliance_mm_per_n(candidate, spec)
    if C_analytical is None or not math.isfinite(ar.intended_compliance) or ar.intended_compliance <= 0:
        return None
    err_pct = 100.0 * (ar.intended_compliance - C_analytical) / C_analytical
    return {
        "label": "Analytical vs FEA compliance",
        "analytical_mm_per_n": round(C_analytical, 4),
        "fea_mm_per_n": round(ar.intended_compliance, 4),
        "error_pct": round(err_pct, 1),
        "status": "pass" if abs(err_pct) <= 50.0 else "info",
        "detail": (
            f"analytical {C_analytical:.4f} mm/N vs FEA {ar.intended_compliance:.4f} mm/N "
            f"({err_pct:+.1f}%)"
        ),
    }


def compute_engineering_metrics(
    candidate: Candidate, ar: AnalysisResult, spec: Spec
) -> dict[str, Any]:
    """Build the engineering-metrics dict for a single GA result.

    Keys are stable; the UI iterates them. Each value is a self-describing dict
    with at least ``label``, ``status`` ("pass"/"fail"/"info"), and ``detail``.
    """
    out: dict[str, Any] = {
        "stroke": _stroke_metric(ar, spec),
        "stiffness_ratio": _stiffness_ratio_metric(ar, spec),
        "stress_safety": _stress_safety_metric(ar, spec),
        "topology_family": _topology_metric(candidate),
        "mass": _mass_metric(candidate, spec),
    }
    analytical = _analytical_metric(candidate, ar, spec)
    if analytical is not None:
        out["analytical_check"] = analytical
    return out
