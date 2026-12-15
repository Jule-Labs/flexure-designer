"""Regression for the monolithic slot-cut cross_spring_pivot primitive (Arc CS).

Durable proof that a cross-spring authored as ONE solid plate minus slot voids
(the crossing = intended fused material) (a) is a SINGLE connected polygon that
PASSES the manufacturability gate with zero fusing gaps, and (b) rotates cleanly
about the crossing under a pure couple in realized continuum FEA.

PINNED measured numbers (FE-smoke + artifact 2026-06-17, blade_width=0.5,
crossing=45, plate_span=24):
  gate_manufacturability(wire_edm)  = pass, 1 connected polygon, 0 fusing_gaps
  common_to_rotational_ratio        ~ 0.004   (clean rigid rotation)
  realized centre estimate          ~ (59.97, 60.06)  (≈ the crossing (60,60))
  |centre - crossing|               ~ 0.07 mm
  matched-stress range win vs notch ~ 1.59×  (rot-per-MPa cross / notch)
"""
import math

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
import numpy as np
import pytest
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.modules import cross_spring_pivot as csp
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY

_CX, _CY = 60.0, 60.0


def build_cross_spring(params: dict) -> Composition:
    """Self-contained copy of the smoke-script builder (kept here so the test has
    no dependency on the non-package scripts/ tree)."""
    hs = csp._half_span(params)
    inst = ModuleInstance(
        instance_id="xspring", module_id="cross_spring_pivot",
        x_mm=_CX, y_mm=_CY, rotation_deg=0.0, parameters=dict(params), label="xspring")
    mount = Anchor("m_ground", "mount", _CX, _CY - hs)
    rim = hs * 0.75
    rim_y = _CY + hs * 0.85
    rim_right = Anchor("rim_right", "output", _CX + rim, rim_y, motion_axis="y")
    rim_left = Anchor("rim_left", "output", _CX - rim, rim_y, motion_axis="y")
    center = Anchor("center", "output", _CX, _CY, motion_axis="x")
    return Composition(
        envelope=EnvelopeRect(_CX + hs + 20.0, _CY + hs + 20.0),
        anchors=(mount, rim_right, rim_left, center),
        modules=(inst,), label="cross_spring_pivot")


def locate_realized_centre(comp: Composition) -> dict:
    from flexure_designer_gen3.builder.realized_fea import (
        _DEFAULT_MATERIAL, _DEFAULT_MESH_SIZE, _acquire_manufacturable_geometry,
        _mesh_solid, _resolve_patch, _solve_plane_stress_full,
    )
    by_id = {a.id: a for a in comp.anchors}
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, _DEFAULT_MESH_SIZE)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate(
        [_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))

    def _solve_fy(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        res = _solve_plane_stress_full(
            poly, _DEFAULT_MATERIAL, fixed_indices=mount_idx, loaded_indices=idx,
            load_direction=(0.0, 1.0), load_total_n=1.0, points=points, triangles=triangles)
        return res["u"]

    u = _solve_fy("rim_right") - _solve_fy("rim_left")

    def _disp(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        return (float(np.mean(u[2 * idx])), float(np.mean(u[2 * idx + 1])), a.x_mm, a.y_mm)

    rr_ux, rr_uy, rr_x, rr_y = _disp("rim_right")
    rl_ux, rl_uy, rl_x, rl_y = _disp("rim_left")
    sep = rr_x - rl_x
    theta = (rr_uy - rl_uy) / sep if sep else float("nan")

    def _centre_from(px, py, ux, uy):
        return (float("nan"), float("nan")) if theta == 0 else (px - uy / theta, py + ux / theta)

    pc_R = _centre_from(rr_x, rr_y, rr_ux, rr_uy)
    pc_L = _centre_from(rl_x, rl_y, rl_ux, rl_uy)
    pc = (0.5 * (pc_R[0] + pc_L[0]), 0.5 * (pc_R[1] + pc_L[1]))
    return {
        "centre_estimate": pc,
        "centre_offset_from_crossing_mm": math.hypot(pc[0] - _CX, pc[1] - _CY),
        "rim_estimate_spread_mm": math.hypot(pc_R[0] - pc_L[0], pc_R[1] - pc_L[1]),
    }


_PARAMS = {
    "crossing_angle_deg": 45.0,
    "blade_width_mm": 0.5,
    "plate_span_mm": 24.0,
    "slot_width_mm": 1.5,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 6,
}


def test_cross_spring_pivot_registered():
    assert "cross_spring_pivot" in MODULE_REGISTRY
    entry = MODULE_REGISTRY["cross_spring_pivot"]
    port_ids = {p.id for p in entry.ports}
    assert {"port_ground", "port_body"} <= port_ids


def test_cross_spring_pivot_is_one_connected_solid_and_passes_gate():
    """Cheap check: the slot-cut cross-spring is ONE connected polygon (plate
    minus interior slot voids) that passes the wire-EDM gate with no fusing gaps."""
    comp = build_cross_spring(_PARAMS)

    outline = composition_outline(comp)
    # Single connected polygon (no MultiPolygon) with interior holes = the slots.
    assert outline.geom_type == "Polygon", (
        f"expected one connected Polygon, got {outline.geom_type}")
    assert len(outline.interiors) >= 2, (
        f"expected ≥2 interior slot rings, got {len(outline.interiors)}")

    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert g.passed, (
        "gate failed: "
        f"{[f.to_dict() for f in g.failures if f.severity in ('fail', 'error')]}")
    fusing = [f for f in g.failures if f.check_id == "min_gap"]
    assert not fusing, f"unexpected fusing gaps: {[f.to_dict() for f in fusing]}"


@pytest.mark.slow
def test_cross_spring_pivot_rotates_cleanly_about_crossing():
    """Realized-FEA proof (slow): pure-couple rotation about the crossing centre,
    clean rigid rotation, realized instantaneous centre near the crossing."""
    from flexure_designer_gen3.builder.realized_fea import verify_rotary

    comp = build_cross_spring(_PARAMS)
    rot = verify_rotary(comp, rim_right_id="rim_right", rim_left_id="rim_left",
                        center_id="center")
    assert "error" not in rot, rot
    assert rot["rotational_amplitude"] > 0, rot
    # CLEAN rotation: common-mode translation tiny vs rotation (measured ~0.004).
    assert rot["common_to_rotational_ratio"] < 0.05, (
        f"rotation not clean: common/rot={rot['common_to_rotational_ratio']}")

    located = locate_realized_centre(comp)
    assert "error" not in located, located
    # Realized instantaneous centre lands at the crossing (60, 60) within ~1 mm.
    assert located["centre_offset_from_crossing_mm"] < 1.0, located
    # Rim R/L estimates agree (clean rigid rotation, not centre wander).
    assert located["rim_estimate_spread_mm"] < 0.5, located


def test_cross_spring_waste_slugs_are_not_reported_as_dropped_mechanism():
    """The plate drops 2 enclosed waste slugs between the crossing blades; they carry no
    mechanism material, so the fail-closed acquisition must not fire (false positive)."""
    from flexure_designer_gen3.builder.fabrication import refine_slot_plate
    from flexure_designer_gen3.builder.realized_fea import _acquire_manufacturable_geometry

    comp = build_cross_spring(_PARAMS)
    _geom, report = refine_slot_plate(comp, process="wire_edm")
    assert report["components_dropped"] == 2
    assert report["dropped_mechanism_area_mm2"] == pytest.approx(0.0, abs=1e-9)
    assert report["dropped_mechanism_ids"] == []
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert poly is not None and reason is None
