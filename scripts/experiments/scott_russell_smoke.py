"""FE-smoke: Scott-Russell straight-line AMPLIFIER as a builder Composition.

Campaign Arc P. THE QUESTION (3 parts), at realized-FEA fidelity:
  (a) does the builder Scott-Russell AMPLIFY (output disp > input, gain > 1)?
  (b) does the output trace a STRAIGHT line (realized_parasitic_ratio < ~0.10)?
  (c) does it expose a STRAIGHT, ACCESSIBLE output anchor (on the realized
      boundary, able to host a guided output stage) — the Option-A
      composability unlock? (measured as output-anchor distance to the
      realized polygon boundary; small => accessible/on-boundary)

KINEMATICS (ideal Scott-Russell):
  A rigid ARM of length L_arm is PIVOTED at its MIDPOINT C.  One end (the
  GUIDED end P_g) is constrained to slide along one straight axis (here the
  input y-axis); the opposite end (the OUTPUT end P_o) then traces a straight
  line along the PERPENDICULAR axis (here x).  Classic result: P_o and P_g and
  C all lie on the arm; |C-P_g| = |C-P_o| = L_arm/2; as P_g slides in y the
  output P_o moves in x with a geometric gain set by the arm angle.

  We DRIVE the GUIDED end in y (force_axis="y") and READ the OUTPUT end in x
  (motion_axis="x").  Amplification (gain = |out_x| / |in_y|) > 1 is the win.

BUILD (bell_crank-style hand assembly, merged by coincident world coords):
  * ARM        : one rigid_island, ~40mm x ~5mm, centred at C, rotated to the
                 arm angle, with extra_snap_points welding the midpoint pivot
                 hub, the guided-end guide blade, and carrying the input/output
                 points at its two ends.
  * MIDPOINT PIVOT : bell_crank 4-blade tangential hub at C — a small
                 rigid_island hub + four tangential fixed_guided_blade (N/E/S/W)
                 at radius pivot_r, fixed_ends grounded as mount Anchors.  A
                 stiff rotary bearing letting the arm rotate about C while
                 resisting C-translation.
  * END GUIDE  : one fixed_guided_blade at the guided end P_g, oriented so its
                 guided_end (welded to the arm) is soft along the INPUT (y) axis
                 and stiff across it — a prismatic guide for P_g.
  * INPUT Anchor (role=input, at P_g, force_axis="y").
  * OUTPUT Anchor (role=output, at P_o, motion_axis="x").

Run:  PYTHONPATH=src .venv/bin/python scripts/experiments/scott_russell_smoke.py
"""
from __future__ import annotations

import math

# Importing the builder package registers fixed_guided_blade + rigid_island.
import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import (
    _DEFAULT_MATERIAL,
    _DEFAULT_MESH_SIZE,
    _acquire_manufacturable_geometry,
    _anchor_patches,
    _articulation,
    _mesh_solid,
    _solve_realized,
    verify_realized,
    ART_THRESH,
)
from shapely.geometry import Point as ShapelyPoint

# --- shared geometry constants --------------------------------------------
_OOP_MM = 3.0          # out-of-plane sheet-stock thickness
_N_SEG = 8             # FE segments per blade
_BLADE_T = 0.5         # in-plane thickness (>= 0.35 wire-EDM floor)

# Pivot (arm midpoint) world position.
_CX, _CY = 30.0, 30.0


def _blade(iid: str, x: float, y: float, rot: float, L: float, t: float) -> ModuleInstance:
    return ModuleInstance(
        instance_id=iid,
        module_id="fixed_guided_blade",
        x_mm=x,
        y_mm=y,
        rotation_deg=rot,
        parameters={
            "length_mm": L,
            "thickness_mm": t,
            "out_of_plane_thickness_mm": _OOP_MM,
            "n_seg": _N_SEG,
        },
        label=iid,
    )


def build_scott_russell(params: dict):
    """Build a Scott-Russell straight-line amplifier as a merged Composition.

    Params (all optional):
      * arm_len_mm    : full arm length (P_g to P_o through C). Default 40.0.
      * bar_w_mm      : in-plane width of the rigid arm bar. Default 5.0.
      * arm_angle_deg : arm angle off +x (the guided->output direction). The
                        recon's ~16.7 deg off +x  (= ~73.3 deg off +y). Default
                        16.7.  Smaller angle => more amplification (steeper
                        x-throw per y-slide) but a flatter/longer arm.
      * blade_t_mm    : blade in-plane thickness. Default 0.5.
      * pivot_r_mm    : radius of the 4-blade tangential pivot hub. Default 2.5.
                        NOTE: the hub (side 2*pivot_r) is welded ON TOP of the
                        through-running arm at C, so it must stay within the
                        manufacturability weld-reach (5.5 mm) of the C joint AND
                        within the arm half-width — hence a SMALL hub (the arm,
                        not the hub, is the rigid pivoting body; the hub only
                        seats the N/S tangential blades that the thin arm can't).
      * pivot_blade_len_mm : tangential pivot-blade length. Default 12.0.
      * pivot_blades  : 2 or 4 tangential pivot blades. Default 4.
      * guide_len_mm  : end-guide blade length. Default 14.0.

    Returns (comp, info) where info carries the placed coordinates for report.
    """
    arm_len = float(params.get("arm_len_mm", 40.0))
    bar_w = float(params.get("bar_w_mm", 5.0))
    alpha_deg = float(params.get("arm_angle_deg", 16.7))
    t = float(params.get("blade_t_mm", 0.5))
    pivot_r = float(params.get("pivot_r_mm", 2.5))
    pivot_blade_len = float(params.get("pivot_blade_len_mm", 12.0))
    pivot_blades = int(params.get("pivot_blades", 4))
    guide_len = float(params.get("guide_len_mm", 14.0))
    if pivot_blades not in (2, 4):
        raise ValueError(f"pivot_blades must be 2 or 4, got {pivot_blades}")

    cx, cy = _CX, _CY
    alpha = math.radians(alpha_deg)
    half = arm_len / 2.0

    # Arm direction unit vector (guided->output, off +x by alpha).
    ax, ay = math.cos(alpha), math.sin(alpha)
    # Guided end P_g (the -arm side from C), output end P_o (the +arm side).
    p_g = (cx - half * ax, cy - half * ay)
    p_o = (cx + half * ax, cy + half * ay)

    # ------------------------------------------------------------------
    # ARM rigid_island centred at C, rotated to the arm angle.
    # ------------------------------------------------------------------
    # rigid_island local frame: width along local-x, height along local-y; the
    # instance's rotation_deg rotates that rectangle about its centre. We set
    # rotation_deg = alpha_deg so local-x aligns with the arm axis; the arm spans
    # local-x in [-half, +half], local-y in [-bar_w/2, +bar_w/2].  Snap points
    # are given in LOCAL (unrotated) coords; the merge resolves them through the
    # instance rotation to world coords.  In local frame:
    #   C       -> (0, 0)
    #   P_g     -> (-half, 0)   ;   P_o -> (+half, 0)
    #   hub weld at radius pivot_r toward P_g along the arm: local (-pivot_r, 0)
    arm = ModuleInstance(
        instance_id="arm",
        module_id="rigid_island",
        x_mm=cx,
        y_mm=cy,
        rotation_deg=alpha_deg,
        parameters={"width_mm": arm_len, "height_mm": bar_w},
        label="arm",
        extra_snap_points=(
            {"id": "arm_C", "local_x_mm": 0.0, "local_y_mm": 0.0},
            {"id": "arm_pg", "local_x_mm": -half, "local_y_mm": 0.0},
            {"id": "arm_po", "local_x_mm": +half, "local_y_mm": 0.0},
            {"id": "arm_hub", "local_x_mm": -pivot_r, "local_y_mm": 0.0},
            # straddle-pivot weld points on the two long edges at C (local y=±w/2)
            {"id": "arm_strad_p", "local_x_mm": 0.0, "local_y_mm": +bar_w / 2.0},
            {"id": "arm_strad_m", "local_x_mm": 0.0, "local_y_mm": -bar_w / 2.0},
        ),
    )

    # ------------------------------------------------------------------
    # MIDPOINT PIVOT.
    # ------------------------------------------------------------------
    # pivot_style:
    #   "tangential" (bell_crank idiom) — N/E/S/W tangential blades at radius
    #       pivot_r in the WORLD frame. NOTE: for a DIAGONAL through-running arm
    #       this CROSSES the arm (every world-frame tangent direction intersects
    #       the arm body at C) — kept only to reproduce the build-bug baseline.
    #   "straddle" — two blades extending PERPENDICULAR to the arm from the arm's
    #       two long edges (at C ± n*bar_w/2, n = unit normal to the arm). They
    #       leave the arm immediately and ground out to the sides, so they never
    #       cross the arm. This is the geometrically-correct cross-pivot for a
    #       diagonal arm; it resists translation perpendicular to the arm and
    #       (as a pair offset along the arm normal) constrains rotation drift,
    #       while bending lets the arm rotate about C.
    pivot_style = str(params.get("pivot_style", "tangential"))
    nx, ny = -ay, ax            # unit normal to the arm (perp to arm axis)

    blades = []
    mounts = []
    hub_snaps = []
    pivot_placement = []

    if pivot_style == "straddle":
        # Two blades, one off each long edge, extending outward along ±normal.
        half_w = bar_w / 2.0
        for k, s in enumerate((+1.0, -1.0)):
            # weld point on the arm edge
            wx, wy = cx + s * half_w * nx, cy + s * half_w * ny
            # fixed (ground) end further out along the same normal
            fx, fy = (cx + s * (half_w + pivot_blade_len) * nx,
                      cy + s * (half_w + pivot_blade_len) * ny)
            # blade local +x runs fixed->guided = from (fx,fy) toward (wx,wy)
            rho = math.degrees(math.atan2(wy - fy, wx - fx))
            blade = _blade(f"pivot{k}", fx, fy, rho, pivot_blade_len, t)
            blades.append(blade)
            mounts.append(Anchor(f"pm{k}", "mount", fx, fy))
            hub_snaps.append({"id": f"hub_weld{k}",
                              "local_x_mm": wx - cx, "local_y_mm": wy - cy})
            pivot_placement.append({
                "blade": f"pivot{k}", "weld": (round(wx, 2), round(wy, 2)),
                "ground": (round(fx, 2), round(fy, 2))})
        # No separate hub for the straddle pivot: blades weld directly to the arm
        # edges (snap points placed on the ARM), so there is no overlapping hub.
        hub_modules: tuple = ()
    else:
        def _tangential(iid: str, phi: float):
            px = cx + pivot_r * math.cos(phi)
            py = cy + pivot_r * math.sin(phi)
            tx, ty = -math.sin(phi), math.cos(phi)   # CCW tangent at angle phi
            rho = math.degrees(phi) + 90.0           # blade points along +tangent
            fx = px - pivot_blade_len * tx
            fy = py - pivot_blade_len * ty
            blade = _blade(iid, fx, fy, rho, pivot_blade_len, t)
            return blade, (px, py), (fx, fy)

        if pivot_blades == 2:
            angles = [math.pi, math.pi / 2.0]
        else:
            angles = [math.pi / 2.0, 0.0, -math.pi / 2.0, math.pi]  # N, E, S, W

        for k, phi in enumerate(angles):
            blade, weld_xy, mount_xy = _tangential(f"pivot{k}", phi)
            blades.append(blade)
            mounts.append(Anchor(f"pm{k}", "mount", mount_xy[0], mount_xy[1]))
            hub_snaps.append({
                "id": f"hub_weld{k}",
                "local_x_mm": weld_xy[0] - cx,
                "local_y_mm": weld_xy[1] - cy,
            })
            pivot_placement.append({
                "blade": f"pivot{k}", "weld": (round(weld_xy[0], 2), round(weld_xy[1], 2)),
                "ground": (round(mount_xy[0], 2), round(mount_xy[1], 2)),
            })
        # tangential pivot welds to a small central hub (built below).
        hub_mm = 2.0 * pivot_r
        hub = ModuleInstance(
            instance_id="hub",
            module_id="rigid_island",
            x_mm=cx,
            y_mm=cy,
            rotation_deg=0.0,
            parameters={"width_mm": hub_mm, "height_mm": hub_mm},
            label="hub",
            extra_snap_points=tuple(hub_snaps) + (
                {"id": "hub_C", "local_x_mm": 0.0, "local_y_mm": 0.0},
            ),
        )
        hub_modules = (hub,)
        # The arm needs snap points matching the hub welds so they fuse cleanly.
        # (arm already carries arm_C/arm_hub; the world-coincident hub_weld pts
        #  land on the arm where it passes through C — the source of the
        #  tangential build-bug, documented in the verdict.)

    # ------------------------------------------------------------------
    # END GUIDE — one fixed_guided_blade at the guided end P_g.
    # ------------------------------------------------------------------
    # We want the guided_end (welded to the arm at P_g) to be SOFT along the
    # input y-axis and STIFF across it.  A fixed_guided_blade is soft
    # TRANSVERSE to its own axis (bending) and stiff axially.  So orient the
    # blade axis along X (horizontal): then bending lets P_g move in y, axial
    # stiffness resists x.  fixed_guided_blade local: fixed_end at (0,0), beam
    # along +x, guided_end at (L,0).  Put guided_end AT P_g, fixed_end to the
    # -x (grounded).  rotation_deg = 0 (beam along +x), fixed_end at
    # (P_g.x - guide_len, P_g.y).
    g_fix = (p_g[0] - guide_len, p_g[1])
    guide = _blade("guide", g_fix[0], g_fix[1], 0.0, guide_len, t)
    guide_mount = Anchor("gm", "mount", g_fix[0], g_fix[1])

    # ------------------------------------------------------------------
    # Named input / output anchors at the arm ends.
    # ------------------------------------------------------------------
    input_anchor = Anchor(
        "input", "input", p_g[0], p_g[1],
        force_axis="y", force_n=1.0, max_stroke_mm=0.1,
    )
    output_anchor = Anchor(
        "output", "output", p_o[0], p_o[1],
        motion_axis="x",
    )

    # Envelope generously covers the arm ends and ALL mounts (the pivot ground
    # clamps reach pivot_r+pivot_blade_len from C; the guide ground reaches to
    # negative x). Add a wide margin so the realized frame does not fall back to
    # the mechanism bbox.
    reach = pivot_r + pivot_blade_len + guide_len + 30.0
    env_w = p_o[0] + reach
    env_h = max(p_o[1], cy + pivot_r + pivot_blade_len) + reach

    comp = Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=tuple(mounts) + (guide_mount, input_anchor, output_anchor),
        modules=(arm,) + tuple(hub_modules) + (guide,) + tuple(blades),
        label="scott_russell",
    )
    info = {
        "C": (cx, cy), "P_g": (round(p_g[0], 2), round(p_g[1], 2)),
        "P_o": (round(p_o[0], 2), round(p_o[1], 2)),
        "arm_len": arm_len, "bar_w": bar_w, "arm_angle_deg": alpha_deg,
        "pivot_r": pivot_r, "pivot_blades": pivot_blades,
        "pivot_blade_len": pivot_blade_len, "guide_len": guide_len,
        "blade_t": t, "pivot_placement": pivot_placement,
        "guide_ground": (round(g_fix[0], 2), round(g_fix[1], 2)),
        "envelope": (round(env_w, 1), round(env_h, 1)),
    }
    return comp, info


def articulation_diag(comp, process="wire_edm"):
    """Raw articulation ratio (output motion under intended-axis load / under the
    orthogonal-axis load). >> 1 == a real single-DOF flexure; ~1 == rigid carry.
    dof_ok gates on articulation >= ART_THRESH (=50). Returns (value, reason)."""
    poly, reason = _acquire_manufacturable_geometry(comp, process)
    if reason or poly is None:
        return None, reason or "no_polygon"
    try:
        points, triangles = _mesh_solid(poly, _DEFAULT_MESH_SIZE)
        patches, pf = _anchor_patches(comp, points)
        if pf:
            return None, pf
        solve = _solve_realized(poly, patches, points, triangles, _DEFAULT_MATERIAL)
        return float(_articulation(solve, patches)), None
    except Exception as exc:  # noqa: BLE001
        return None, f"diag_error:{exc}"


def output_boundary_distance(comp, process="wire_edm"):
    """Distance of the OUTPUT anchor to the realized polygon boundary.

    small (~0) => the output point sits ON the realized boundary (accessible /
    on-edge, can host a guided output stage). 0 inside the solid is fine too;
    what we want to rule out is the output anchor floating far from the part.
    Returns (dist_to_boundary, contained_in_solid, reason_or_None).
    """
    poly, reason = _acquire_manufacturable_geometry(comp, process)
    if reason or poly is None:
        return None, None, reason or "no_polygon"
    out = next(a for a in comp.anchors if a.role == "output")
    p = ShapelyPoint(out.x_mm, out.y_mm)
    return float(p.distance(poly.boundary)), bool(poly.contains(p)), None


def _print_report(label, comp, info, gate, vr, bd, art):
    print("=" * 74)
    print(f"VARIANT: {label}")
    print("=" * 74)
    print("  GEOMETRY")
    print(f"    arm: len={info['arm_len']} bar_w={info['bar_w']} "
          f"angle={info['arm_angle_deg']} deg off +x   centre C={info['C']}")
    print(f"    P_g (guided, input y) = {info['P_g']}")
    print(f"    P_o (output, x)       = {info['P_o']}")
    print(f"    pivot: r={info['pivot_r']} blades={info['pivot_blades']} "
          f"blade_len={info['pivot_blade_len']}  blade_t={info['blade_t']}")
    print(f"    end guide: len={info['guide_len']} ground={info['guide_ground']}")
    print(f"    envelope = {info['envelope']}")
    for p in info["pivot_placement"]:
        print(f"      {p['blade']}: weld={p['weld']} ground={p['ground']}")
    print("  -- gate_manufacturability(wire_edm) --")
    print(f"    passed = {gate.passed}")
    for f in gate.failures:
        if f.severity in ("fail", "error"):
            print(f"    BLOCK [{f.severity}] {f.check_id}: {f.message}")
    for f in gate.failures:
        if f.severity == "warn":
            print(f"    warn  [{f.severity}] {f.check_id}: {f.message}")
    print("  -- verify_realized(wire_edm, target_ratio=None) --")
    print(f"    ok                          = {vr.ok}")
    print(f"    reason                      = {vr.reason}")
    print(f"    dof_ok                      = {vr.dof_ok}")
    g = vr.realized_gain_output_over_input
    sr = vr.realized_signed_ratio_input_over_output
    par = vr.realized_parasitic_ratio
    print(f"    gain (output/input)         = {g!r}   (AMPLIFY => want > 1)")
    print(f"    signed_ratio (input/output) = {sr!r}")
    print(f"    parasitic_ratio             = {par!r}   (STRAIGHT => want < ~0.10)")
    av, ar = art
    print(f"    articulation                = {av!r}   "
          f"(dof gate >= {ART_THRESH}; >>1 == real single-DOF, ~1 == rigid carry)"
          + (f"  [diag_reason={ar}]" if ar else ""))
    print(f"    n_nodes                     = {getattr(vr, 'n_nodes', None)}")
    print(f"    n_soft_modes                = {getattr(vr, 'n_soft_modes', None)}")
    print("  -- ACCESSIBILITY (output anchor vs realized boundary) --")
    dist, contained, reason = bd
    if reason:
        print(f"    ERROR acquiring geometry: {reason}")
    else:
        print(f"    output -> boundary distance = {dist:.4f} mm   (ACCESSIBLE => small)")
        print(f"    output contained in solid   = {contained}")
    print()
    return {
        "label": label, "gate": gate.passed, "ok": vr.ok, "reason": vr.reason,
        "dof_ok": vr.dof_ok, "gain": g, "signed_ratio": sr, "parasitic": par,
        "articulation": art[0], "bd_dist": bd[0], "bd_contained": bd[1],
        "bd_reason": bd[2],
    }


def run_variant(label, params):
    comp, info = build_scott_russell(params)
    gate = gate_manufacturability(comp, "wire_edm")
    vr = verify_realized(comp, "wire_edm", target_ratio=None)
    bd = output_boundary_distance(comp, "wire_edm")
    art = articulation_diag(comp, "wire_edm")
    return _print_report(label, comp, info, gate, vr, bd, art)


def main():
    print("\nSCOTT-RUSSELL STRAIGHT-LINE AMPLIFIER FE-SMOKE (Arc P)")
    print(f"blade_t={_BLADE_T} oop={_OOP_MM} n_seg={_N_SEG}\n")

    results = []
    # --- PASS 1: bell_crank tangential-hub idiom (the recon's literal build) --
    # Reproduces the BUILD BUG: every world-frame tangent direction at C
    # intersects the diagonal through-running arm, so the pivot blades cross /
    # fuse into the arm and the part does not articulate.
    r1 = run_variant("pass1 tangential-hub idiom (recon build)", {})
    results.append(r1)

    # --- BOUNDED ITERATION (one shot): fix the IDENTIFIED build bug with the --
    # geometrically-correct pivot topology for a diagonal through-arm — two
    # PERPENDICULAR straddle blades welded to the arm's long edges, extending
    # away from the arm so they never cross it. This is a kinematic-explanation-
    # driven assembly fix, not a geometry tweak. If THIS still collapses
    # (dof_ok False / gain<<1) the finding is real; if it articulates we get the
    # true Scott-Russell read.
    need_iter = (
        (r1["gain"] is None) or (r1["gain"] <= 2.0)
        or (r1["parasitic"] is None) or (r1["parasitic"] > 0.10)
        or (not r1["ok"])
    )
    if need_iter:
        print("[bounded iteration] pass1 = build bug (pivot crosses the arm). "
              "ONE fix: perpendicular STRADDLE pivot (correct topology for a "
              "diagonal arm).\n")
        r2 = run_variant(
            "pass2 straddle pivot (correct topology)",
            {"pivot_style": "straddle", "pivot_blade_len_mm": 12.0},
        )
        results.append(r2)

    print("=" * 74)
    print("SUMMARY (raw)")
    print("=" * 74)
    for r in results:
        print(f"  {r['label']}")
        print(f"     gate={r['gate']} ok={r['ok']} reason={r['reason']} "
              f"dof_ok={r['dof_ok']}")
        print(f"     gain={r['gain']!r} parasitic={r['parasitic']!r} "
              f"signed_ratio={r['signed_ratio']!r} articulation={r['articulation']!r}")
        print(f"     output_boundary_dist={r['bd_dist']!r} "
              f"contained={r['bd_contained']} bd_reason={r['bd_reason']}")
    print()


if __name__ == "__main__":
    main()
