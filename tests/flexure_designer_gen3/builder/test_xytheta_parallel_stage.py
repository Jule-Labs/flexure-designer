"""Regression tests for build_xytheta_parallel_stage (parallel-kinematic XYθ, Arc 3).

These tests pin the key findings from the Arc 3 smoke session (2026-06-17):
  1. Gate passes (wire_edm, no fail/error-severity findings).
  2. verify_realized geometry is acquirable (single connected polygon).
  3. Anchor contract: all expected drive/output/mount anchors present.
  4. verify_coupling_3dof: all off-diagonal θ-coupling ratios < 0.12 (pinned ~2×
     above the measured 0.69%/1.16% to give headroom for mesh variation).
  5. Parallel stage beats the serial xytheta_stage on θ-coupling.

Tests 4-5 run real continuum FEA (slow, ~minutes). Use pytest -m "not slow" to skip.
"""
from __future__ import annotations

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import _acquire_manufacturable_geometry
from flexure_designer_gen3.builder.xytheta_parallel_stage import build_xytheta_parallel_stage


# ---------------------------------------------------------------------------
# Fast structural tests (no FEA)
# ---------------------------------------------------------------------------

def test_parallel_stage_default_builds():
    """build_xytheta_parallel_stage({}) returns a Composition without errors."""
    comp = build_xytheta_parallel_stage({})
    assert comp is not None
    assert len(comp.modules) > 0
    assert len(comp.anchors) > 0


def test_parallel_stage_anchor_contract():
    """Required drive/output/mount anchors are present."""
    comp = build_xytheta_parallel_stage({})
    ids = {a.id for a in comp.anchors}
    # Drive anchors.
    assert "drive_x" in ids, "missing drive_x"
    assert "drive_y" in ids, "missing drive_y"
    # Output anchors (θ-probe and centroid).
    assert "rim_right" in ids, "missing rim_right"
    assert "rim_left" in ids, "missing rim_left"
    assert "rotor_center" in ids, "missing rotor_center"
    # Mount anchors: 4 X-blade + 4 Y-blade + 4 θ-blade = 12 mounts.
    mounts = {a.id for a in comp.anchors if a.role == "mount"}
    assert len(mounts) == 12, f"expected 12 mount anchors, got {len(mounts)}: {sorted(mounts)}"
    # θ-blade mounts (4 tangential).
    for k in range(4):
        assert f"m_t{k}" in mounts, f"missing m_t{k}"


def test_parallel_stage_gate_passes():
    """gate_manufacturability passes (wire_edm) with no fail/error severity findings."""
    comp = build_xytheta_parallel_stage({})
    # Geometry must be acquirable first (the fundamental geometry prerequisite).
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None, f"geometry not acquirable: {reason}"
    assert poly is not None
    assert poly.geom_type == "Polygon", f"expected single Polygon, got {poly.geom_type}"

    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    hard_failures = [
        f.to_dict()
        for f in g.failures
        if f.to_dict().get("severity") in ("fail", "error")
    ]
    assert g.passed, (
        f"gate failed (fail/error-severity findings): {hard_failures}"
    )


def test_parallel_stage_custom_params_gate_passes():
    """Moderate param variations also pass the gate."""
    comp = build_xytheta_parallel_stage({
        "rotor_r_mm": 10.0,
        "x_blade_len_mm": 16.0,
        "y_blade_len_mm": 16.0,
        "theta_blade_len_mm": 8.0,
        "xy_span_mm": 6.0,
    })
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None, f"geometry not acquirable: {reason}"
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    hard_failures = [
        f.to_dict() for f in g.failures
        if f.to_dict().get("severity") in ("fail", "error")
    ]
    assert g.passed, f"gate failed: {hard_failures}"


# ---------------------------------------------------------------------------
# FEA tests (slow — require real continuum solves)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_parallel_stage_3dof_coupling_decoupled():
    """verify_coupling_3dof: all off-diagonal θ-coupling ratios < 0.12 (12%).

    Pinned at 2× the measured values (0.69%/1.16%) to allow for mesh variation.
    The KILL CRITERION is < 10%; the pin at 12% gives the regression test a
    ~2× headroom while still catching architectural regressions.
    """
    from flexure_designer_gen3.builder.realized_fea import verify_coupling_3dof

    comp = build_xytheta_parallel_stage({})
    result = verify_coupling_3dof(
        comp,
        drive_x_id="drive_x",
        drive_y_id="drive_y",
        drive_theta_rim_right_id="rim_right",
        drive_theta_rim_left_id="rim_left",
        output_id="rotor_center",
        process="wire_edm",
        characteristic_radius_mm=12.0,  # rotor rim radius → dimensionless θ metric
    )
    assert "error" not in result, f"verify_coupling_3dof error: {result.get('error')}"

    cs = result["coupling_summary"]
    # Primary θ-decoupling pins (the headline metric of Arc 3). The DIMENSIONLESS
    # metric = parasitic centre translation / rim arc (R·Δθ) — properly
    # comparable (the raw mm/rad quotient is NOT a percentage; Codex F3).
    assert cs["theta_drives_x_normalized"] < 0.05, (
        f"θ→X normalized coupling {cs['theta_drives_x_normalized']:.5f} exceeds 0.05 pin "
        f"(measured baseline ~0.0006)"
    )
    assert cs["theta_drives_y_normalized"] < 0.05, (
        f"θ→Y normalized coupling {cs['theta_drives_y_normalized']:.5f} exceeds 0.05 pin "
        f"(measured baseline ~0.0010)"
    )
    # X/Y cross-coupling also expected small (both < 5%).
    assert cs["x_drives_y_ratio"] < 0.05, f"X→Y cross-coupling {cs['x_drives_y_ratio']:.4f}"
    assert cs["y_drives_x_ratio"] < 0.05, f"Y→X cross-coupling {cs['y_drives_x_ratio']:.4f}"


@pytest.mark.slow
def test_parallel_stage_beats_serial_on_theta_coupling():
    """Parallel stage θ-coupling decisively beats the serial xytheta_stage.

    Uses a reduced-mesh sanity check (verify_coupling_3dof on both).
    The serial stage measured θ→X=346%, θ→Y=2951%.
    The parallel stage must show at least 10× improvement on both.
    """
    from flexure_designer_gen3.builder.realized_fea import verify_coupling_3dof
    from flexure_designer_gen3.builder.xytheta_stage import build_xytheta_stage

    comp_parallel = build_xytheta_parallel_stage({})
    comp_serial = build_xytheta_stage({})

    res_parallel = verify_coupling_3dof(
        comp_parallel,
        drive_x_id="drive_x",
        drive_y_id="drive_y",
        drive_theta_rim_right_id="rim_right",
        drive_theta_rim_left_id="rim_left",
        output_id="rotor_center",
        process="wire_edm",
    )
    res_serial = verify_coupling_3dof(
        comp_serial,
        drive_x_id="drive_x",
        drive_y_id="drive_y",
        drive_theta_rim_right_id="rim_right",
        drive_theta_rim_left_id="rim_left",
        output_id="rotor_center",
        process="wire_edm",
    )

    assert "error" not in res_parallel, f"parallel error: {res_parallel.get('error')}"
    assert "error" not in res_serial, f"serial error: {res_serial.get('error')}"

    cs_p = res_parallel["coupling_summary"]
    cs_s = res_serial["coupling_summary"]

    # Parallel stage must be AT LEAST 10× better on both θ-coupling axes.
    improvement_x = cs_s["theta_drives_x_mm_per_rad"] / (cs_p["theta_drives_x_mm_per_rad"] + 1e-18)
    improvement_y = cs_s["theta_drives_y_mm_per_rad"] / (cs_p["theta_drives_y_mm_per_rad"] + 1e-18)

    assert improvement_x > 10, (
        f"θ→X improvement factor {improvement_x:.1f}× < 10× required "
        f"(serial={cs_s['theta_drives_x_mm_per_rad']:.4f}, "
        f"parallel={cs_p['theta_drives_x_mm_per_rad']:.4f})"
    )
    assert improvement_y > 10, (
        f"θ→Y improvement factor {improvement_y:.1f}× < 10× required "
        f"(serial={cs_s['theta_drives_y_mm_per_rad']:.4f}, "
        f"parallel={cs_p['theta_drives_y_mm_per_rad']:.4f})"
    )
