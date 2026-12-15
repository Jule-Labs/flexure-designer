"""Gate-only fail-closed deformation (contract C3).

fe_preview() falls back to PRBM/placement-only kinematics for UI display; this
wrapper refuses that fallback and returns a GateFailure instead, so the gate
never certifies a motion path that was not really solved.

Spec: docs/superpowers/specs/2026-06-14-manufacturability-gate-design.md (C3)
"""
from __future__ import annotations

from dataclasses import dataclass

from flexure_designer_gen3.builder.manufacturability_gate import GateFailure


@dataclass(frozen=True)
class SolvedDeformation:
    input_stroke_mm: float
    member_polys: dict           # instance_id -> shapely Polygon (deformed, world)
    achieved_stroke_mm: float


def deform_members_for_gate(comp, input_stroke_mm: float):
    """Real solved deformation, or a GateFailure. Never a preview/PRBM fallback."""
    from shapely.geometry import Polygon  # noqa: PLC0415
    from shapely.ops import unary_union  # noqa: PLC0415
    from flexure_designer_gen3.builder.fe_preview import fe_preview  # noqa: PLC0415

    try:
        res = fe_preview(comp, input_stroke_mm)
    except Exception as exc:
        return GateFailure(check_id="deformation", severity="error",
                           message=f"deformation solve raised: {exc}",
                           offending_ids=(), bbox_mm=None)
    if res.get("preview_model") != "linear_fe" or res.get("audit_badge") == "placement-only":
        return GateFailure(
            check_id="deformation", severity="error",
            message=(f"deformation not solved (preview_model="
                     f"{res.get('preview_model')!r}, reason={res.get('failure_reason')!r}) "
                     f"— cannot certify motion"),
            offending_ids=(), bbox_mm=None)
    member_polys: dict = {}
    for pm in res.get("per_module", []):
        iid = pm.get("instance_id") or pm.get("module") or pm.get("id")
        rings = pm.get("deformed_outline_world") or []
        polys = [Polygon(r) for r in rings if len(r) >= 3]
        polys = [p for p in polys if p.is_valid and not p.is_empty]
        if iid and polys:
            member_polys[iid] = unary_union(polys)
    if not member_polys:
        return GateFailure(check_id="deformation", severity="error",
                           message="solve produced no deformed member geometry",
                           offending_ids=(), bbox_mm=None)
    return SolvedDeformation(
        input_stroke_mm=float(input_stroke_mm),
        member_polys=member_polys,
        achieved_stroke_mm=float(res.get("achieved_input_stroke_mm", input_stroke_mm)))
