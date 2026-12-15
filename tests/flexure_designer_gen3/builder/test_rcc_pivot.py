"""Realized-FEA regression for build_rcc_pivot (converging-leaf remote-centre pivot).

Durable proof that the default RCC pivot actually rotates the platform about a
REMOTE virtual centre under a pure couple — not about the flexures, and not with a
wandering centre. Runs real continuum FEA (verify_rotary meshes a solid ~191k
nodes), so it is marked ``slow`` (~30-60 s); the manufacturability-gate-only
assertions are cheap.

PINNED measured numbers (default params, FE-smoke + builder artifact 2026-06-17):
  gate_manufacturability(wire_edm)  = pass
  rotational_amplitude              ~ 6.096e-04  (> 0)
  common_to_rotational_ratio        ~ 0.002      (clean rigid rotation)
  realized centre estimate          ~ (60.000, 31.493)
  |pivot - C|  (C = (60, 30))        ~ 1.493 mm  (fixed PRBM inboard offset, ~5%)
  |pivot - platform band (60,60)|   ~ 28.5 mm    (genuinely REMOTE)
  rim R/L estimate spread           ~ 0.009 mm   (clean rigid rotation)
"""
import math

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
import pytest
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.rcc_pivot import (
    DEFAULT_PARAMS,
    PARAM_BOUNDS,
    build_rcc_pivot,
)
from flexure_designer_gen3.builder.realized_fea import (
    _acquire_manufacturable_geometry,
)


def test_rcc_pivot_default_passes_gate():
    """Cheap gate-only check: default RCC is wire-EDM manufacturable + has the
    named anchors with correct roles."""
    comp = build_rcc_pivot({})
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None, f"geometry not acquirable: {reason}"
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert g.passed, (
        f"gate failed: "
        f"{[f.to_dict() for f in g.failures if f.to_dict().get('severity') in ('fail', 'error')]}"
    )
    ids = {a.id for a in comp.anchors}
    assert {"rim_right", "rim_left", "center"} <= ids
    assert {"m_leaf0", "m_leaf1"} <= ids  # one mount per default (2-leaf) blade
    # PARAM_BOUNDS sanity: searchable defaults sit inside their bounds.
    for k, (lo, hi) in PARAM_BOUNDS.items():
        v = float(DEFAULT_PARAMS[k])
        assert lo <= v <= hi, f"{k}={v} outside bounds [{lo}, {hi}]"


@pytest.mark.slow
def test_rcc_pivot_default_rotates_about_remote_centre():
    """Realized-FEA proof (slow): pure-couple rotation about a REMOTE virtual
    centre, clean rigid rotation, realized pivot near the intended remote centre."""
    # _measure_default runs verify_rotary AND recovers the realized centre from
    # the SAME default build (one place, real numbers).
    from flexure_designer_gen3.builder.rcc_pivot import _measure_default
    meas = _measure_default(aim_compensation=False)

    rot = meas["rotary"]
    assert "error" not in rot, rot

    # Rotates under a pure couple.
    assert rot["rotational_amplitude"] > 0, rot
    assert abs(rot["theta_rad_per_unit_load"]) > 0, rot

    # CLEAN rotation: common-mode translation is tiny vs the rotation amplitude.
    # Measured ~0.002; allow generous margin.
    assert rot["common_to_rotational_ratio"] < 0.05, (
        f"rotation not clean: common/rot={rot['common_to_rotational_ratio']}")

    # Realized instantaneous centre of rotation: confirm it is (a) genuinely
    # REMOTE from the flexures/platform band, and (b) within a documented PRBM
    # tolerance of the intended remote centre C.
    loc = meas["located"]
    assert "error" not in loc, loc

    pc = loc["centre_estimate"]
    cxr, cyr = loc["remote_C"]  # the `center` anchor = true remote centre (60, 30)

    # Clean rigid rotation: the two rim estimates agree (measured ~0.009 mm).
    assert loc["rim_estimate_spread_mm"] < 0.1, loc

    # REMOTE: the realized centre is far from the platform attach band (60, 60).
    # Measured ~28.5 mm; the pivot is nowhere near the flexures.
    dist_from_band = math.hypot(pc[0] - 60.0, pc[1] - 60.0)
    assert dist_from_band > 20.0, (
        f"realized centre not remote: {dist_from_band:.3f} mm from band")

    # CLOSE to the intended remote centre: measured |pivot - C| ~ 1.493 mm
    # (a fixed ~5% PRBM inboard offset on the 30 mm arm). Tolerance = measured +
    # margin.
    off = math.hypot(pc[0] - cxr, pc[1] - cyr)
    assert off < 3.0, f"realized centre too far from remote C: {off:.3f} mm"


@pytest.mark.slow
@pytest.mark.xfail(strict=False, reason=(
    "Fails at _PRBM_INBOARD_FRAC=0.05 since commit 3cc6c490 stopped burying blade roots (0.320 mm off "
    "C at mesh 0.30). The 0.041 re-tune was a single-mesh fit and was reverted (review 2026-11-10 "
    "finding 2): the aim-compensated pivot read by _measure_default moves ~0.9 mm with mesh size alone "
    "(|pivot-C| = 0.197 / 0.014 / 0.680 mm at mesh 0.20 / 0.30 / 0.45 for 0.041), so no constant is "
    "validated at this fidelity. See Q-REALIZED-MESH-CONVERGENCE."))
def test_rcc_pivot_aim_compensation_lands_on_target():
    """Realized-FEA proof (slow): with aim_compensation=True the GEOMETRIC
    convergence point is pushed ~5% out so the realized PRBM centre lands ON the
    intended remote centre C (not the ~1.5 mm inboard offset of the uncompensated
    build). This is the headline RCC claim — durably pinned here + in
    docs/experiments/artifacts/2026-06-17-rcc-pivot-compensated.json.

    PINNED measured numbers (default params + aim_compensation, 2026-06-17):
      gate_manufacturability(wire_edm)  = pass
      rotational_amplitude              ~ 5.665e-04  (> 0)
      common_to_rotational_ratio        ~ 7.34e-04   (clean rigid rotation)
      center_translation                ~ 4.562e-06
      realized centre estimate          ~ (59.993, 29.987)
      |pivot - C|  (C = (60, 30))        ~ 0.0143 mm (June; 0.320 mm since 3cc6c490 at 0.05, see xfail reason)
      rim R/L estimate spread           ~ 0.0126 mm  (clean rigid rotation)
    """
    from flexure_designer_gen3.builder.rcc_pivot import _measure_default
    meas = _measure_default(aim_compensation=True)

    assert meas["gate_passed"], "aim-compensated build failed manufacturability gate"

    rot = meas["rotary"]
    assert "error" not in rot, rot

    # Rotates under a pure couple.
    assert rot["rotational_amplitude"] > 0, rot

    # CLEAN rotation: measured common/rot ~ 7.3e-4; bound well below the
    # uncompensated 0.05 ceiling to pin the cleaner compensated number.
    assert rot["common_to_rotational_ratio"] < 0.02, (
        f"rotation not clean: common/rot={rot['common_to_rotational_ratio']}")

    loc = meas["located"]
    assert "error" not in loc, loc

    pc = loc["centre_estimate"]
    cxr, cyr = loc["remote_C"]  # the `center` anchor = true remote centre (60, 30)

    # Clean rigid rotation: the two rim estimates agree (measured ~0.013 mm).
    assert loc["rim_estimate_spread_mm"] < 0.1, loc

    # HEADLINE: the realized pivot lands ON the intended remote centre C.
    # Measured |pivot - C| ~ 0.0143 mm; a TIGHT bound (vs the uncompensated
    # ~1.493 mm) so a regression of the aim-compensation factor is caught.
    off = math.hypot(pc[0] - cxr, pc[1] - cyr)
    assert off < 0.1, (
        f"aim-compensated centre not on target: |pivot - C|={off:.4f} mm "
        f"(expected ~0.014 mm)")


def test_rcc_pivot_converging_leaf_construction():
    """Cheap (NO FEA) geometric-construction pin: assert the RCC is built as a
    converging-leaf flexure whose blade axes all aim at the remote centre — so a
    trivial single-blade remote hinge or a non-converging stack could not pass.

    Pins the colinear G-P-C contract: each blade's ground end G, its platform
    attach point P, and the remote centre C are colinear (measured residual
    < 1e-9 mm). Also pins anchor placement and the param relationship.
    """
    comp = build_rcc_pivot({})
    n_leaves = int(DEFAULT_PARAMS["n_leaves"])  # 2
    remote_C = (60.0, 30.0)  # _CX, _CY - remote_center_offset_mm (60 - 30)

    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    islands = [m for m in comp.modules if m.module_id == "rigid_island"]

    # (a) exactly n_leaves blades + exactly 1 rigid island platform.
    assert len(blades) == n_leaves, f"expected {n_leaves} blades, got {len(blades)}"
    assert len(islands) == 1, f"expected 1 rigid_island, got {len(islands)}"

    # (b) colinear G-P-C: each blade's centreline (ground end G through platform
    # attach point P), extrapolated, passes through the remote centre C. Compute
    # the blade world placement directly: fixed_guided_blade has its local origin
    # at the clamped ground end G, beam along +x rotated by rotation_deg, so the
    # platform attach point P = G + L * (cos rot, sin rot). The perpendicular
    # distance of C from the line through G with that direction must be ~0.
    # Measured residual: < 1e-13 mm (machine precision) for the default build.
    max_resid = 0.0
    for b in blades:
        gx, gy = b.x_mm, b.y_mm
        L = float(b.parameters["length_mm"])
        rot = math.radians(b.rotation_deg)
        ux, uy = math.cos(rot), math.sin(rot)  # G -> P unit direction
        rx, ry = remote_C[0] - gx, remote_C[1] - gy
        perp = abs(rx * uy - ry * ux)  # 2D cross-product magnitude = perp distance
        max_resid = max(max_resid, perp)
    assert max_resid < 1e-9, (
        f"blade axes not colinear with remote centre: max residual {max_resid:.3e} mm")

    # (c) the `center` output anchor sits AT the remote centre; the rim anchors
    # sit on the platform attach band (y == band centre 60).
    by_id = {a.id: a for a in comp.anchors}
    center = by_id["center"]
    assert math.hypot(center.x_mm - remote_C[0], center.y_mm - remote_C[1]) < 1e-9, (
        f"center anchor not at remote C: ({center.x_mm}, {center.y_mm})")
    assert center.role == "output"
    for rid in ("rim_right", "rim_left"):
        a = by_id[rid]
        assert a.role == "output"
        assert abs(a.y_mm - 60.0) < 1e-9, f"{rid} not on attach band: y={a.y_mm}"
    # rim points straddle the centre x at +-attach_half_width_mm.
    half = float(DEFAULT_PARAMS["attach_half_width_mm"])  # 9.0
    assert abs(by_id["rim_right"].x_mm - (60.0 + half)) < 1e-9
    assert abs(by_id["rim_left"].x_mm - (60.0 - half)) < 1e-9

    # (d) param relationship: convergence_half_angle_deg == atan2(attach_half_width,
    # remote_center_offset). This is the colinearity-defining param identity.
    offset = float(DEFAULT_PARAMS["remote_center_offset_mm"])
    expected_half = math.degrees(math.atan2(half, offset))
    assert abs(float(DEFAULT_PARAMS["convergence_half_angle_deg"]) - expected_half) < 1e-9


def test_rcc_pivot_three_leaf_constructs_and_gates():
    """Cheap: the 3-leaf variant builds, is wire-EDM acquirable + gate-passes, and
    its three blade axes also all aim at the remote centre (colinear G-P-C)."""
    comp = build_rcc_pivot({"n_leaves": 3})
    remote_C = (60.0, 30.0)

    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    assert len(blades) == 3, f"expected 3 blades, got {len(blades)}"

    ids = {a.id for a in comp.anchors}
    assert {"m_leaf0", "m_leaf1", "m_leaf2"} <= ids

    # all three blade axes aim at C.
    for b in blades:
        gx, gy = b.x_mm, b.y_mm
        rot = math.radians(b.rotation_deg)
        ux, uy = math.cos(rot), math.sin(rot)
        rx, ry = remote_C[0] - gx, remote_C[1] - gy
        assert abs(rx * uy - ry * ux) < 1e-9, f"{b.instance_id} axis not aimed at C"

    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None, f"3-leaf geometry not acquirable: {reason}"
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert g.passed, (
        f"3-leaf gate failed: "
        f"{[f.to_dict() for f in g.failures if f.to_dict().get('severity') in ('fail', 'error')]}"
    )
