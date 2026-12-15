"""Arc 2 Step B — RRR-chain machinery FE-smoke (de-risk assembly + RCC inlining).

Run:  PYTHONPATH=src python scripts/experiments/watt_rrr_chain_smoke.py

B1 (primary): build ONE RRR chain as a merged Composition:
    main leaf (fixed_guided_blade, grounded at far end)
      -> guided end coincident with the far end of a main rigid link
      -> main link's near end attaches to an INLINED RCC base pivot's platform
      -> the RCC's converging leaves are grounded.
The point of B1 is to prove the chain-assembly + RCC-inlining MECHANICS:
    * it builds,
    * gate_manufacturability(wire_edm) passes,
    * the RCC base behaves (under a load on the main link, the RCC platform
      rotates about its remote centre — measured with the rcc_pivot couple /
      instantaneous-centre math, reused here).

B2 (only if B1 is clean): build the minimal COUPLED unit — 2 mirrored RRR
chains sharing a central rigid_island platform, with PARALLELOGRAM coupling
(rigid links coupling the secondary/RCC bodies), one drive input + one output.
FE-smoke with verify_realized(target_ratio=1.0): does it translate straight
(dof_ok True, n_soft_modes ~ 1), and what is realized_parasitic_ratio vs the
PARA baseline 5.59e-6?

This script ONLY adds an experiment file. It does not edit builder source.
"""
from __future__ import annotations

import math

import numpy as np

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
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
    _mesh_solid,
    _resolve_patch,
    _solve_plane_stress_full,
    verify_realized,
)

_OOP_MM = 3.0
_N_SEG = 8
PARA_BASELINE_PARASITIC = 5.59e-6


# ---------------------------------------------------------------------------
# Builder helpers (reuse the rcc_pivot / nrrr_guide idioms; world coords).
# ---------------------------------------------------------------------------
def _blade(iid, x, y, rot, L, t):
    return ModuleInstance(
        instance_id=iid, module_id="fixed_guided_blade", x_mm=x, y_mm=y,
        rotation_deg=rot,
        parameters={"length_mm": L, "thickness_mm": t,
                    "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG},
        label=iid)


def _island(iid, x, y, w, h, snaps=()):
    return ModuleInstance(
        instance_id=iid, module_id="rigid_island", x_mm=x, y_mm=y,
        rotation_deg=0.0, parameters={"width_mm": w, "height_mm": h},
        label=iid, extra_snap_points=tuple(snaps))


def _link(iid, x, y, rot, L, w=4.0):
    return ModuleInstance(
        instance_id=iid, module_id="rigid_link_straight", x_mm=x, y_mm=y,
        rotation_deg=rot, parameters={"length_mm": L, "link_width_mm": w},
        label=iid)


def _rcc_leaf_pieces(prefix, cxp, cyp, remote_x, remote_y, L, t, attach_x):
    """Two converging leaves aimed at (remote_x, remote_y), attaching to a
    platform band at (cxp +/- attach_x, cyp). Returns (blades, mounts, snaps)
    where snaps are platform-local attach ports (relative to (cxp,cyp))."""
    blades, mounts, snaps = [], [], []
    for k, sgn in enumerate((+1.0, -1.0)):
        px, py = cxp + sgn * attach_x, cyp
        dx, dy = px - remote_x, py - remote_y
        norm = math.hypot(dx, dy)
        ux, uy = dx / norm, dy / norm
        gx, gy = px + L * ux, py + L * uy          # ground end L beyond P (away from C)
        rot = math.degrees(math.atan2(-uy, -ux))   # beam dir = P - G = -u
        iid = f"{prefix}_leaf{k}"
        blades.append(_blade(iid, gx, gy, rot, L, t))
        mounts.append(Anchor(f"m_{iid}", "mount", gx, gy))
        snaps.append({"id": f"attach_{iid}",
                      "local_x_mm": px - cxp, "local_y_mm": py - cyp})
    return blades, mounts, snaps


# ---------------------------------------------------------------------------
# B1: single RRR chain with an inlined RCC base pivot.
# ---------------------------------------------------------------------------
def build_single_rrr_chain():
    """ONE RRR chain, merged Composition, vertical layout.

    Geometry (world mm):
      * RCC remote centre C at (60, 10).
      * RCC platform attach band at (60, 40): offset 30 below -> remote.
      * Two converging leaves aimed at C, grounded at their far ends.
      * Main rigid link runs UP from the RCC platform top (60, 46) to (60, 96):
        near end on the platform, far end at the main leaf guided end.
      * Main leaf (fixed_guided_blade) horizontal, grounded at its left far
        end, guided end coincident with the main link far end (60, 96).
    """
    cxp, cyp = 60.0, 40.0
    remote_x, remote_y = 60.0, 10.0
    L_leaf = 20.0
    t_leaf = 0.5
    attach_x = (cyp - remote_y) * math.tan(math.radians(16.699))  # ~9 mm band

    blades, mounts, snaps = _rcc_leaf_pieces(
        "rcc", cxp, cyp, remote_x, remote_y, L_leaf, t_leaf, attach_x)

    # RCC rim + remote-centre probe ports on the platform (platform-local).
    rim = 9.0
    snaps += [
        {"id": "rim_right", "local_x_mm": rim, "local_y_mm": 0.0},
        {"id": "rim_left", "local_x_mm": -rim, "local_y_mm": 0.0},
        {"id": "p_rc", "local_x_mm": remote_x - cxp, "local_y_mm": remote_y - cyp},
        # port where the main link's near end attaches (top of platform).
        {"id": "main_link_base", "local_x_mm": 0.0, "local_y_mm": 6.0},
    ]

    # Platform island spans from above the band down past the remote centre so
    # the remote-centre probe lands on material (same idiom as rcc_pivot).
    top_y = cyp + 6.0
    bot_y = remote_y - 6.0
    island_cy = 0.5 * (top_y + bot_y)
    island_h = top_y - bot_y
    island_w = 2.0 * (max(rim, attach_x) + 6.0)
    dy_shift = cyp - island_cy
    snaps = [{**s, "local_y_mm": s["local_y_mm"] + dy_shift} for s in snaps]
    platform = _island("rcc_platform", cxp, island_cy, island_w, island_h, snaps)

    # Main rigid link: near end at (60, 46) (platform top), runs +y (rot 90) to
    # (60, 96). length 50.
    link_base = (cxp, top_y)              # (60, 46)
    link_len = 50.0
    main_link = _link("main_link", link_base[0], link_base[1], 90.0, link_len, w=4.0)
    link_top = (link_base[0], link_base[1] + link_len)   # (60, 96)

    # Main leaf: horizontal, guided end coincident with link_top, grounded far
    # left. Leaf runs +x from fixed_end (ground) to guided_end. Place fixed_end
    # at (link_top.x - L, link_top.y); guided_end lands at link_top.
    L_main = 10.0
    t_main = 0.5
    leaf_fixed = (link_top[0] - L_main, link_top[1])
    main_leaf = _blade("main_leaf", leaf_fixed[0], leaf_fixed[1], 0.0, L_main, t_main)
    mounts.append(Anchor("m_main_leaf", "mount", leaf_fixed[0], leaf_fixed[1]))

    # Anchors: rim_right/rim_left/center for the RCC rotary probe; an input on
    # the main link far end so we can drive the chain.
    rim_right = Anchor("rim_right", "output", cxp + rim, cyp, motion_axis="y")
    rim_left = Anchor("rim_left", "output", cxp - rim, cyp, motion_axis="y")
    center = Anchor("center", "output", remote_x, remote_y, motion_axis="x")
    drive = Anchor("drive", "input", link_top[0], link_top[1],
                   force_n=1.0, max_stroke_mm=0.1, force_axis="x")

    comp = Composition(
        envelope=EnvelopeRect(160.0, 140.0),
        anchors=tuple(mounts) + (rim_right, rim_left, center, drive),
        modules=tuple(blades) + (platform, main_link, main_leaf),
        label="single RRR chain (RCC base inlined)",
    )
    info = {
        "remote_C": (remote_x, remote_y),
        "platform_band": (cxp, cyp),
        "link_top": link_top,
        "leaf_fixed": leaf_fixed,
        "n_modules": len(comp.modules),
        "n_mounts": sum(1 for a in comp.anchors if a.role == "mount"),
    }
    return comp, info


def _rcc_centre_under_main_link_load(comp, drive_x, drive_y):
    """Load the chain at the drive point (main-link far end) along +x and
    recover the RCC platform's instantaneous centre of rotation, comparing it
    to the intended remote centre. Reuses rcc_pivot's locate-centre math, but
    drives at the MAIN LINK rather than a pure platform couple — this is the
    real chain load path."""
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, _DEFAULT_MESH_SIZE)
    by_id = {a.id: a for a in comp.anchors}
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate(
        [_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))
    drive_idx = _resolve_patch(points, drive_x, drive_y)

    res = _solve_plane_stress_full(
        poly, _DEFAULT_MATERIAL, fixed_indices=mount_idx,
        loaded_indices=drive_idx, load_direction=(1.0, 0.0),
        load_total_n=1.0, points=points, triangles=triangles)
    u = res["u"]

    def _disp(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        return (float(np.mean(u[2 * idx])), float(np.mean(u[2 * idx + 1])),
                a.x_mm, a.y_mm)

    rr_ux, rr_uy, rr_x, rr_y = _disp("rim_right")
    rl_ux, rl_uy, rl_x, rl_y = _disp("rim_left")
    c_ux, c_uy, c_x, c_y = _disp("center")

    sep = rr_x - rl_x
    theta = (rr_uy - rl_uy) / sep if sep else float("nan")

    def _centre_from(px, py, ux, uy):
        if theta == 0 or not math.isfinite(theta):
            return (float("nan"), float("nan"))
        return (px - uy / theta, py + ux / theta)

    pc_R = _centre_from(rr_x, rr_y, rr_ux, rr_uy)
    pc_L = _centre_from(rl_x, rl_y, rl_ux, rl_uy)
    pc = (0.5 * (pc_R[0] + pc_L[0]), 0.5 * (pc_R[1] + pc_L[1]))
    # magnitudes for context
    rim_motion = 0.5 * abs(rr_uy - rl_uy)        # ~ theta * rim
    center_motion = math.hypot(c_ux, c_uy)
    return {
        "theta_rad": theta,
        "rim_rotational_amplitude": rim_motion,
        "center_translation": center_motion,
        "center_to_rim_ratio": (center_motion / rim_motion) if rim_motion else float("nan"),
        "centre_estimate": pc,
        "remote_C": (c_x, c_y),
        "centre_offset_from_remote_mm": math.hypot(pc[0] - c_x, pc[1] - c_y),
        "rim_estimate_spread_mm": math.hypot(pc_R[0] - pc_L[0], pc_R[1] - pc_L[1]),
    }


def run_b1():
    print("=" * 72)
    print("B1: single RRR chain (inlined RCC base pivot)")
    print("=" * 72)
    comp, info = build_single_rrr_chain()
    print(f"  built: {info['n_modules']} modules, {info['n_mounts']} mounts")
    print(f"  remote_C={info['remote_C']}  platform_band={info['platform_band']}")
    print(f"  main link top / leaf coincident at {info['link_top']}")

    gate = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    print(f"  gate_manufacturability(wire_edm).passed = {gate.passed}")
    if not gate.passed:
        for f in gate.failures[:8]:
            print(f"    FAIL: {f}")

    drive = next(a for a in comp.anchors if a.role == "input")
    rot = _rcc_centre_under_main_link_load(comp, drive.x_mm, drive.y_mm)
    if "error" in rot:
        print(f"  RCC rotary probe ERROR: {rot['error']}")
        return comp, gate, rot
    print("  --- RCC base behaviour under main-link load (+x at chain tip) ---")
    print(f"  theta_rad/unit_load        = {rot['theta_rad']:.4e}")
    print(f"  rim rotational amplitude   = {rot['rim_rotational_amplitude']:.4e}")
    print(f"  center translation         = {rot['center_translation']:.4e}")
    print(f"  center/rim ratio (~0 good) = {rot['center_to_rim_ratio']:.4f}")
    print(f"  realized centre estimate   = "
          f"({rot['centre_estimate'][0]:.3f}, {rot['centre_estimate'][1]:.3f})")
    print(f"  intended remote C          = "
          f"({rot['remote_C'][0]:.3f}, {rot['remote_C'][1]:.3f})")
    print(f"  |pivot - C|                = {rot['centre_offset_from_remote_mm']:.3f} mm")
    print(f"  rim R/L estimate spread    = {rot['rim_estimate_spread_mm']:.4f} mm")
    return comp, gate, rot


# ---------------------------------------------------------------------------
# B2: minimal coupled unit — 2 mirrored RRR chains, central platform,
#     parallelogram coupling of the secondary (RCC) bodies.
# ---------------------------------------------------------------------------
# Shared chain geometry constants.
_PLAT_CX, _PLAT_CY = 90.0, 90.0
_PLAT_W, _PLAT_H = 24.0, 16.0
_L_LEAF, _T_LEAF = 20.0, 0.5
_L_MAIN, _T_MAIN = 10.0, 0.5
_RCC_OFFSET = 30.0
_ATTACH_X = _RCC_OFFSET * math.tan(math.radians(16.699))   # ~9 mm
_LINK_LEN = 50.0


def _emit_chain(tag, sgn, ydir, plat_face_y, modules, anchors, plat_snaps):
    """Emit ONE RRR chain attaching to the central platform.

    sgn  : -1 (left) / +1 (right) — which platform side face.
    ydir : -1 (chain reaches DOWN from below) / +1 (reaches UP from above).
           The RCC base sits |link_len| away in the ydir direction.
    Returns the RCC inner-top coupler-attach world point for parallelogram
    coupling (one per side, per row).
    """
    face_x = _PLAT_CX + sgn * (_PLAT_W / 2.0)
    leaf_fixed = (face_x, plat_face_y)
    link_top = (face_x + sgn * _L_MAIN, plat_face_y)     # guided_end = main link end
    rot_leaf = 0.0 if sgn > 0 else 180.0
    modules.append(_blade(f"{tag}_main_leaf", leaf_fixed[0], leaf_fixed[1],
                          rot_leaf, _L_MAIN, _T_MAIN))
    plat_snaps.append({"id": f"{tag}_leaf_attach",
                       "local_x_mm": leaf_fixed[0] - _PLAT_CX,
                       "local_y_mm": leaf_fixed[1] - _PLAT_CY})

    # Main link runs in the ydir direction from the RCC platform to link_top.
    # rot 90 => beam +y; rot -90 => beam -y. The link's local origin (in port)
    # is the RCC-platform-side end; out port is link_top.
    link_base = (link_top[0], link_top[1] - ydir * _LINK_LEN)
    link_rot = 90.0 if ydir > 0 else -90.0
    modules.append(_link(f"{tag}_main_link", link_base[0], link_base[1],
                         link_rot, _LINK_LEN, w=4.0))

    # RCC base pivot is on the FAR side of the main link from the platform: the
    # link reaches toward the platform in +ydir, so the RCC body extends in
    # -ydir (away from the platform), remote centre _RCC_OFFSET further out.
    rdir = -ydir
    cxp = link_base[0]
    plat_attach_y = link_base[1]                 # RCC platform face that meets the link
    cyp = plat_attach_y + rdir * 6.0
    remote_x, remote_y = cxp, cyp + rdir * _RCC_OFFSET
    # leaves aim at remote (ydir flips the aim direction); _rcc_leaf_pieces aims
    # leaves from band toward remote regardless of sign, so pass remote as given.
    blades, mounts, snaps = _rcc_leaf_pieces(
        f"{tag}_rcc", cxp, cyp, remote_x, remote_y, _L_LEAF, _T_LEAF, _ATTACH_X)
    modules += blades
    anchors += mounts

    far_y = remote_y + rdir * 6.0
    lo_y, hi_y = sorted((plat_attach_y, far_y))
    island_cy = 0.5 * (lo_y + hi_y)
    island_h = hi_y - lo_y
    island_w = 2.0 * (max(9.0, _ATTACH_X) + 6.0)
    dy_shift = cyp - island_cy
    main_link_base_local_y = plat_attach_y - cyp
    inner_edge_x = -sgn * (island_w / 2.0)
    # coupler port on the RCC platform face nearest the central platform (the
    # plat_attach side), just inside it.
    couple_local_y = (plat_attach_y + rdir * 0.5) - cyp
    couple_world = (cxp + inner_edge_x, cyp + couple_local_y)
    snaps += [
        {"id": f"{tag}_main_link_base",
         "local_x_mm": 0.0, "local_y_mm": main_link_base_local_y},
        {"id": f"{tag}_couple_port",
         "local_x_mm": inner_edge_x, "local_y_mm": couple_local_y},
    ]
    snaps = [{**s, "local_y_mm": s["local_y_mm"] + dy_shift} for s in snaps]
    modules.append(_island(f"{tag}_rcc_platform", cxp, island_cy,
                           island_w, island_h, snaps))
    return couple_world, (cxp, cyp)


def _finish_coupled(modules, anchors, plat_snaps, label, coupler_pairs):
    """Add the central platform, parallelogram coupler(s), drive/output, and
    pack the Composition. coupler_pairs: list of (worldL, worldR) to tie."""
    plat_snaps += [
        {"id": "out_port", "local_x_mm": 0.0, "local_y_mm": _PLAT_H / 2.0},
        {"id": "in_port", "local_x_mm": 0.0, "local_y_mm": -_PLAT_H / 2.0},
    ]
    modules.append(_island("platform", _PLAT_CX, _PLAT_CY, _PLAT_W, _PLAT_H, plat_snaps))

    for i, ((lx, ly), (rx, ry)) in enumerate(coupler_pairs):
        # Horizontal rigid coupler from L couple port to R couple port.
        modules.append(_link(f"rcc_coupler{i}", lx, ly, 0.0, rx - lx, w=4.0))

    in_pos = (_PLAT_CX, _PLAT_CY - _PLAT_H / 2.0)
    out_pos = (_PLAT_CX, _PLAT_CY + _PLAT_H / 2.0)
    anchors.append(Anchor("drive", "input", in_pos[0], in_pos[1],
                          force_n=1.0, max_stroke_mm=0.1, force_axis="x"))
    anchors.append(Anchor("readout", "output", out_pos[0], out_pos[1],
                          motion_axis="x"))
    comp = Composition(
        envelope=EnvelopeRect(220.0, 200.0),
        anchors=tuple(anchors),
        modules=tuple(modules),
        label=label,
    )
    info = {
        "n_modules": len(comp.modules),
        "n_mounts": sum(1 for a in comp.anchors if a.role == "mount"),
        "platform": (_PLAT_CX, _PLAT_CY),
    }
    return comp, info


def build_coupled_pair():
    """Two mirrored RRR chains (both reaching UP from below) driving a central
    platform, tied by one horizontal parallelogram coupler. Platform translates
    in x; the two RCC secondaries' rotations are tied by the coupler.
    """
    modules, anchors, plat_snaps = [], [], []
    couple = {}
    rcc_world = {}
    for side, sgn in (("L", -1.0), ("R", +1.0)):
        cw, rw = _emit_chain(side, sgn, +1.0, _PLAT_CY, modules, anchors, plat_snaps)
        couple[side] = cw
        rcc_world[side] = rw
    comp, info = _finish_coupled(
        modules, anchors, plat_snaps,
        "coupled RRR pair (parallelogram, x)",
        [(couple["L"], couple["R"])])
    info["rcc_L"], info["rcc_R"] = rcc_world["L"], rcc_world["R"]
    return comp, info


def build_coupled_quad():
    """Four RRR chains, central-symmetric: a bottom mirrored pair (reaching UP)
    + a top mirrored pair (reaching DOWN), attaching to the platform's left/right
    faces at two heights. Two parallelogram couplers (bottom pair, top pair).
    Central symmetry is the paper's parasitic-cancellation condition for QUADRI.
    """
    modules, anchors, plat_snaps = [], [], []
    couple = {}
    # Bottom pair attaches just below platform mid; top pair just above, so the
    # four leaves don't share a node. Offset the platform face heights by +/-4.
    rows = [("b", +1.0, _PLAT_CY - 4.0), ("t", -1.0, _PLAT_CY + 4.0)]
    for row, ydir, face_y in rows:
        for side, sgn in (("L", -1.0), ("R", +1.0)):
            tag = f"{row}{side}"
            cw, _ = _emit_chain(tag, sgn, ydir, face_y, modules, anchors, plat_snaps)
            couple[tag] = cw
    comp, info = _finish_coupled(
        modules, anchors, plat_snaps,
        "coupled RRR quad (central-symmetric, 2 parallelogram couplers, x)",
        [(couple["bL"], couple["bR"]), (couple["tL"], couple["tR"])])
    return comp, info


def _probe_platform_motion(comp):
    """Drive the input patch along +x and read the central platform's actual
    motion at the output patch: primary (x) vs parasitic (y) vs differential
    (leaf-attach L vs R y-shear → in-plane rotation proxy)."""
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, _DEFAULT_MESH_SIZE)
    by_id = {a.id: a for a in comp.anchors}
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate(
        [_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))
    drive = next(a for a in comp.anchors if a.role == "input")
    out = next(a for a in comp.anchors if a.role == "output")
    drive_idx = _resolve_patch(points, drive.x_mm, drive.y_mm)
    res = _solve_plane_stress_full(
        poly, _DEFAULT_MATERIAL, fixed_indices=mount_idx,
        loaded_indices=drive_idx, load_direction=(1.0, 0.0),
        load_total_n=1.0, points=points, triangles=triangles)
    u = res["u"]

    def _d(x, y):
        idx = _resolve_patch(points, x, y)
        return (float(np.mean(u[2 * idx])), float(np.mean(u[2 * idx + 1])))

    in_ux, in_uy = _d(drive.x_mm, drive.y_mm)
    out_ux, out_uy = _d(out.x_mm, out.y_mm)
    return {
        "input_disp": (in_ux, in_uy),
        "output_disp": (out_ux, out_uy),
        "output_primary_x": out_ux,
        "output_parasitic_y": out_uy,
        "parasitic_over_primary": (abs(out_uy) / abs(out_ux)) if out_ux else float("nan"),
    }


def _report_verify(comp, label):
    gate = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    print(f"  [{label}] gate.passed = {gate.passed}")
    if not gate.passed:
        for f in gate.failures[:6]:
            print(f"      FAIL: {f.message}")
    v = verify_realized(comp, "wire_edm", target_ratio=1.0)
    print(f"  [{label}] ok={v.ok} reason={v.reason} dof_ok={v.dof_ok} "
          f"n_soft_modes={v.n_soft_modes}")
    print(f"  [{label}] signed_ratio i/o = {v.realized_signed_ratio_input_over_output}")
    print(f"  [{label}] parasitic_ratio  = {v.realized_parasitic_ratio} "
          f"(PARA baseline {PARA_BASELINE_PARASITIC:.2e})")
    pm = _probe_platform_motion(comp)
    if "error" not in pm:
        print(f"  [{label}] platform output disp (ux,uy) = "
              f"({pm['output_disp'][0]:.4e}, {pm['output_disp'][1]:.4e})")
        print(f"  [{label}] parasitic_y/primary_x = {pm['parasitic_over_primary']:.4e}")
    return gate, v, pm


def run_b2():
    print()
    print("=" * 72)
    print("B2: minimal coupled unit (RRR chains, parallelogram coupling)")
    print("=" * 72)

    print("-- B2a: 2 mirrored chains (1 parallelogram coupler) --")
    comp2, info2 = build_coupled_pair()
    print(f"  built: {info2['n_modules']} modules, {info2['n_mounts']} mounts; "
          f"platform={info2['platform']} rcc_L={info2['rcc_L']} rcc_R={info2['rcc_R']}")
    g2, v2, pm2 = _report_verify(comp2, "2-chain")

    print()
    print("-- B2b: 4 chains, central-symmetric (2 mirrored pairs, top+bottom) --")
    comp4, info4 = build_coupled_quad()
    print(f"  built: {info4['n_modules']} modules, {info4['n_mounts']} mounts; "
          f"platform={info4['platform']}")
    g4, v4, pm4 = _report_verify(comp4, "4-chain")

    return {"2chain": (comp2, g2, v2, pm2), "4chain": (comp4, g4, v4, pm4)}


if __name__ == "__main__":
    comp1, gate1, rot1 = run_b1()
    b1_clean = bool(gate1.passed) and ("error" not in rot1)
    print()
    print(f"B1 clean (gate pass + RCC probe solved): {b1_clean}")
    if b1_clean:
        run_b2()
    else:
        print("B1 not clean — STOPPING before B2 (per brief).")
