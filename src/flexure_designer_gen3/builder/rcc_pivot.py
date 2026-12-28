"""Remote-Center-of-Compliance (RCC) converging-leaf pivot — parametric template.

build_rcc_pivot(params) assembles a converging double-leaf flexure that rotates a
rigid platform about a chosen REMOTE point (a virtual pivot some distance below the
platform body), NOT about the flexures themselves. N thin ``fixed_guided_blade``s
are welded to a central ``rigid_island`` platform with their centrelines all aimed
at the remote centre C — i.e. each blade's ground-end G, its platform-attach point
P, and the remote centre C are COLINEAR (G, P, C). A blade attached at P with its
axis aimed at C bends about the virtual pivot at C (the intersection of all blade
axes), giving a remote centre of rotation.

Geometry idiom mirrors ``builder/rotary_stage.py`` and
``builder/coupled_mirror_guide.py`` exactly: ``fixed_guided_blade`` instances
(local origin at the clamped fixed_end, beam along +x, rotated into place); the
platform is a ``rigid_island`` with ``extra_snap_points`` placed so each blade's
guided_end coincides with a platform port and so the ``center`` measurement anchor
lands on real material AT the remote centre.

Anchors:
  * m_leaf0..m_leaf{N-1} (mount) — the N blade clamped (ground) ends.
  * rim_right (output, motion_axis="y") — platform rim point at +x.
  * rim_left  (output, motion_axis="y") — platform rim point at -x.
  * center    (output, motion_axis="x") — placed AT the remote centre C (the RCC
    test point; a clean RCC barely moves this point under a pure couple).

EVIDENCE (FE-smoke ``scripts/experiments/rcc_pivot_smoke.py``, 2026-06-17):
the converging double-leaf flexure REALLY rotates the platform about the remote
point in realized continuum FEA: gate_manufacturability(wire_edm)=pass, clean
rigid rotation (common_to_rotational_ratio ~= 0.002), the rim R/L instantaneous-
centre estimates agree to ~0.009 mm, and the realized centre lands ~1.5 mm
(~5% on a 30 mm arm) INBOARD of the intended remote centre.

CAVEAT — the realized centre is a FIXED PRBM offset, NOT wander. The
pseudo-rigid-body pivot of a leaf sits slightly inboard of the geometric
convergence point, so the realized RCC lands ~5% closer to the platform than
``remote_center_offset_mm``. This is a systematic, repeatable offset (the rim
estimates agree to ~0.01 mm), not centre wander. Do NOT claim the realized centre
sits exactly at the target; account for the ~5% inboard offset, or pass
``aim_compensation=True`` (see below) to push the GEOMETRIC convergence point
outward so the realized centre lands closer to ``remote_center_offset_mm``.

aim_compensation MEASURED effect (default params, 2026-06-17): aiming the leaves
at offset*1.05 collapses |realized_pivot - C| from 1.493 mm -> 0.014 mm (realized
centre (59.99, 29.99) vs the true C (60, 30)) while keeping the rotation clean
(common_to_rotational_ratio 0.0021 -> 0.0007). The 5% factor is empirical, not
analytic — it was tuned to / verified at the default geometry and may need
re-tuning for very different blade_len/offset ratios.
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

# Out-of-plane sheet-stock thickness and FE segment count, matching the other
# builder recipes (rotary_stage.py / coupled_mirror_guide.py / nrrr_guide.py).
_OOP_MM = 3.0
_N_SEG = 8

# World placement of the platform attach band.  Offset from the origin so every
# ground mount and the remote centre below land at positive coordinates.
_CX = 60.0   # platform centre x (== remote centre x; the RCC is on the y axis)
_CY = 60.0   # platform attach-band centre y

DESIGN_STROKE_MM = 0.1

# Searchable params + bounds (mirrors coupled_mirror_guide.py / nrrr_guide.py).
PARAM_KEYS = (
    "remote_center_offset_mm",
    "convergence_half_angle_deg",
    "blade_len_mm",
    "blade_t_mm",
    "attach_half_width_mm",
)
PARAM_BOUNDS = {
    "remote_center_offset_mm": (15.0, 60.0),
    "convergence_half_angle_deg": (5.0, 30.0),
    "blade_len_mm": (12.0, 30.0),
    "blade_t_mm": (0.30, 1.00),
    "attach_half_width_mm": (4.0, 18.0),
}

# Default params reproduce the validated FE-smoke geometry: 30 mm remote offset,
# +-9 mm attach band over that offset -> convergence half-angle atan2(9, 30) deg,
# 20 mm blades 0.5 mm thick, 2 leaves.  See module docstring for measured metrics.
DEFAULT_PARAMS = {
    "remote_center_offset_mm": 30.0,
    "convergence_half_angle_deg": math.degrees(math.atan2(9.0, 30.0)),  # ~16.699 deg
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "out_of_plane_thickness_mm": _OOP_MM,
    "n_seg": _N_SEG,
    "n_leaves": 2,
    "attach_half_width_mm": 9.0,
    "aim_compensation": False,
}


def _blade(iid: str, x: float, y: float, rot: float, L: float, t: float,
           oop: float, n_seg: int) -> ModuleInstance:
    return ModuleInstance(
        instance_id=iid,
        module_id="fixed_guided_blade",
        x_mm=x,
        y_mm=y,
        rotation_deg=rot,
        parameters={
            "length_mm": L,
            "thickness_mm": t,
            "out_of_plane_thickness_mm": oop,
            "n_seg": n_seg,
        },
        label=iid,
    )


def build_rcc_pivot(params: dict) -> Composition:
    """Build a converging-leaf RCC pivot about a remote centre.

    params (all optional; defaults reproduce the validated FE-smoke geometry):
      remote_center_offset_mm    : distance from the platform attach band DOWN to
                                   the remote centre C (the virtual pivot).
                                   Default 30.0.
      convergence_half_angle_deg : half-angle (about the vertical) between the two
                                   outermost converging leaves; the attach band
                                   half-width is offset * tan(half_angle). Default
                                   atan2(9, 30) deg (~16.70) — reproduces the
                                   smoke's +-9 mm band over a 30 mm offset.
      blade_len_mm               : leaf length (mount -> platform). Default 20.0.
      blade_t_mm                 : in-plane leaf thickness. Default 0.5
                                   (>= the wire-EDM floor so it is realizable).
      out_of_plane_thickness_mm  : sheet-stock thickness. Default 3.0.
      n_seg                      : FE segments per leaf. Default 8.
      n_leaves                   : number of converging leaves, 2 or 3. Default 2.
                                   The 3rd leaf is added at the top-centre of the
                                   platform, also aimed at C (extra symmetry).
      attach_half_width_mm       : platform half-width that hosts the outer attach
                                   points. If convergence_half_angle_deg is given
                                   explicitly this is informational only — the
                                   attach x is derived from offset*tan(half_angle);
                                   it sizes the platform island so attach points
                                   sit on real material. Default 9.0.
      aim_compensation           : if True, place the GEOMETRIC convergence point
                                   ~5% further out so the realized PRBM centre
                                   lands closer to remote_center_offset_mm (the
                                   leaves aim at C' = offset*1.05 below the band).
                                   Default False. See module docstring + the
                                   measured effect in the artifact.

    Returns a single merged Composition with the platform, N converging leaves,
    the N ground mounts (m_leaf0..), and the named rim_right / rim_left / center
    anchors (center placed AT the remote centre).
    """
    offset = float(params.get("remote_center_offset_mm",
                              DEFAULT_PARAMS["remote_center_offset_mm"]))
    half_angle_deg = float(params.get(
        "convergence_half_angle_deg",
        DEFAULT_PARAMS["convergence_half_angle_deg"]))
    L = float(params.get("blade_len_mm", DEFAULT_PARAMS["blade_len_mm"]))
    t = float(params.get("blade_t_mm", DEFAULT_PARAMS["blade_t_mm"]))
    oop = float(params.get("out_of_plane_thickness_mm", _OOP_MM))
    n_seg = int(params.get("n_seg", _N_SEG))
    n_leaves = int(params.get("n_leaves", DEFAULT_PARAMS["n_leaves"]))
    attach_half = float(params.get("attach_half_width_mm",
                                   DEFAULT_PARAMS["attach_half_width_mm"]))
    aim_comp = bool(params.get("aim_compensation",
                               DEFAULT_PARAMS["aim_compensation"]))
    if n_leaves not in (2, 3):
        raise ValueError(f"n_leaves must be 2 or 3, got {n_leaves}")

    # World coordinates.
    cxp, cyp = _CX, _CY                # platform attach-band centre C_p
    cxr, cyr = _CX, _CY - offset       # REMOTE centre C (offset mm below the band)

    # Aim target: where the blade centrelines converge. The TRUE remote centre is
    # C; the PRBM realized pivot sits ~5% inboard of C. With aim_compensation, aim
    # the geometry at C' (5% further out) so the realized pivot lands nearer C.
    # The `center` output anchor + the platform material always sit at the TRUE C.
    # CALIBRATION CONSTANT (empirical, NOT validated at this fidelity). Reverted to 0.05 on
    # 2026-11-10 after review: the aim-compensated pivot location read by ``_measure_default`` moves
    # by ~0.9 mm with mesh size ALONE (|pivot - C| = 0.197 / 0.014 / 0.680 mm at mesh 0.20 / 0.30 /
    # 0.45 for 0.041), so no value of this constant is validated by the realized-FEA readout at this
    # fidelity. 0.041 was a single-mesh (0.30 mm) fit and was reverted. Since commit 3cc6c490 stopped
    # the mount pad burying blade roots, 0.05 lands 0.320 mm off C at mesh 0.30 (the aim test is
    # xfail for that reason). See docs/reviewer/2026-11-10-oracle-fixes-adversarial-review.md
    # (finding 2) and Q-REALIZED-MESH-CONVERGENCE.
    _PRBM_INBOARD_FRAC = 0.05
    aim_offset = offset * (1.0 + _PRBM_INBOARD_FRAC) if aim_comp else offset
    cxr_aim = cxr                      # RCC is on the y axis: aim x == remote x
    cyr_aim = _CY - aim_offset

    # Attach-band half-width derived from the convergence half-angle over the AIM
    # offset: the outermost leaves attach at +-(aim_offset * tan(half_angle)).
    attach_x = aim_offset * math.tan(math.radians(half_angle_deg))

    # The two outermost converging leaves attach at +-attach_x on the band.
    attach_points = [
        (cxp + attach_x, cyp),
        (cxp - attach_x, cyp),
    ]
    if n_leaves == 3:
        # 3rd leaf at the platform top-centre, also aimed at the aim point (it is
        # already colinear with C on the y axis, so it adds vertical symmetry).
        attach_points.append((cxp, cyp + 6.0))

    blades = []
    mounts = []
    snaps = []
    for k, (px, py) in enumerate(attach_points):
        iid = f"leaf{k}"
        # Colinearity G, P, C_aim: u = unit(C_aim -> P); G = P + L*u (ground is L
        # beyond P, away from the aim point); beam dir (fixed->guided) = P - G = -u.
        dx, dy = px - cxr_aim, py - cyr_aim
        norm = math.hypot(dx, dy)
        ux, uy = dx / norm, dy / norm
        gx, gy = px + L * ux, py + L * uy
        rot = math.degrees(math.atan2(-uy, -ux))
        blades.append(_blade(iid, gx, gy, rot, L, t, oop, n_seg))
        mounts.append(Anchor(f"m_{iid}", "mount", gx, gy))
        snaps.append({"id": f"attach_{iid}",
                      "local_x_mm": px - cxp, "local_y_mm": py - cyp})

    # Measurement snaps on the platform body (relative to the platform attach-band
    # centre for now; re-based onto the island centre below). rim_right/rim_left
    # are the couple probe points; p_rc sits at the remote centre so `center`
    # lands on real material.
    rim = attach_half
    snaps.extend([
        {"id": "rim_right", "local_x_mm": rim, "local_y_mm": 0.0},
        {"id": "rim_left", "local_x_mm": -rim, "local_y_mm": 0.0},
        {"id": "p_rc", "local_x_mm": cxr - cxp, "local_y_mm": cyr - cyp},
    ])

    # Platform rigid island. It must physically contain the remote centre so the
    # `center` measurement point sits on real material: span from a bit above the
    # attach band down past the remote centre. Wide enough to cover the attach
    # points + margin.
    top_y = cyp + 6.0
    bot_y = cyr - 6.0
    island_h = top_y - bot_y
    island_cy = 0.5 * (top_y + bot_y)
    island_w = 2.0 * (max(attach_half, attach_x) + 6.0)

    # Re-base platform-local snaps (defined vs the attach band centre) onto the
    # island's actual centre by shifting local_y by (band_y - island_cy).
    dy_shift = cyp - island_cy
    snaps = [{**s, "local_y_mm": s["local_y_mm"] + dy_shift} for s in snaps]

    platform = ModuleInstance(
        instance_id="platform",
        module_id="rigid_island",
        x_mm=cxp,
        y_mm=island_cy,
        rotation_deg=0.0,
        parameters={"width_mm": island_w, "height_mm": island_h},
        label="platform",
        extra_snap_points=tuple(snaps),
    )

    rim_right = Anchor("rim_right", "output", cxp + rim, cyp, motion_axis="y")
    rim_left = Anchor("rim_left", "output", cxp - rim, cyp, motion_axis="y")
    # `center` is the RCC test point, placed AT the TRUE remote centre C.
    center = Anchor("center", "output", cxr, cyr, motion_axis="x")

    # Envelope covers the ground mounts (which reach ~L beyond the attach band).
    reach = L + 20.0
    env_w = cxp + max(attach_half, attach_x) + reach
    env_h = cyp + reach

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=tuple(mounts) + (rim_right, rim_left, center),
        modules=tuple(blades) + (platform,),
        label="rcc_pivot",
    )


def _measure_default(aim_compensation: bool = False) -> dict:
    """Build the default RCC and return real measured metrics (gate +
    verify_rotary + realized instantaneous centre). Used by the artifact writer
    and as a controller diagnostic. Imports the FEA stack lazily so importing
    this module stays cheap.
    """
    import numpy as np

    import flexure_designer_gen3.builder  # noqa: F401 — registers modules
    from flexure_designer_gen3.builder.manufacturability_gate import (
        gate_manufacturability,
    )
    from flexure_designer_gen3.builder.realized_fea import (
        _DEFAULT_MATERIAL,
        _DEFAULT_MESH_SIZE,
        _acquire_manufacturable_geometry,
        _mesh_solid,
        _resolve_patch,
        _solve_plane_stress_full,
        verify_rotary,
    )

    params = {**DEFAULT_PARAMS, "aim_compensation": aim_compensation}
    comp = build_rcc_pivot(params)
    gate = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    rot = verify_rotary(comp, rim_right_id="rim_right", rim_left_id="rim_left",
                        center_id="center")

    # Recover the realized instantaneous centre of rotation (same math as the
    # smoke's locate_realized_centre): u(r) = T + theta*zhat x (r - O); the centre
    # is where u = 0, so Pc_x = r_x - u_y/theta, Pc_y = r_y + u_x/theta.
    by_id = {a.id: a for a in comp.anchors}
    located: dict = {}
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    if reason:
        located = {"error": f"acquire_fail:{reason}"}
    else:
        points, triangles = _mesh_solid(poly, _DEFAULT_MESH_SIZE)
        mounts = [a for a in comp.anchors if a.role == "mount"]
        mount_idx = np.unique(np.concatenate(
            [_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))

        def _solve_fy(aid):
            a = by_id[aid]
            idx = _resolve_patch(points, a.x_mm, a.y_mm)
            res = _solve_plane_stress_full(
                poly, _DEFAULT_MATERIAL, fixed_indices=mount_idx,
                loaded_indices=idx, load_direction=(0.0, 1.0),
                load_total_n=1.0, points=points, triangles=triangles)
            return res["u"]

        u = _solve_fy("rim_right") - _solve_fy("rim_left")

        def _disp(aid):
            a = by_id[aid]
            idx = _resolve_patch(points, a.x_mm, a.y_mm)
            return (float(np.mean(u[2 * idx])), float(np.mean(u[2 * idx + 1])),
                    a.x_mm, a.y_mm)

        rr_ux, rr_uy, rr_x, rr_y = _disp("rim_right")
        rl_ux, rl_uy, rl_x, rl_y = _disp("rim_left")
        c_ux, c_uy, c_x, c_y = _disp("center")
        cxr, cyr = c_x, c_y  # `center` anchor is AT the true remote centre

        sep = rr_x - rl_x
        theta = (rr_uy - rl_uy) / sep if sep else float("nan")

        def _centre_from(px, py, ux, uy):
            if theta == 0:
                return (float("nan"), float("nan"))
            return (px - uy / theta, py + ux / theta)

        pc_R = _centre_from(rr_x, rr_y, rr_ux, rr_uy)
        pc_L = _centre_from(rl_x, rl_y, rl_ux, rl_uy)
        pc = (0.5 * (pc_R[0] + pc_L[0]), 0.5 * (pc_R[1] + pc_L[1]))
        located = {
            "theta": theta,
            "u_center": (c_ux, c_uy),
            "centre_from_R": pc_R,
            "centre_from_L": pc_L,
            "centre_estimate": pc,
            "remote_C": (cxr, cyr),
            "centre_offset_from_remote_mm": math.hypot(pc[0] - cxr, pc[1] - cyr),
            "rim_estimate_spread_mm": math.hypot(pc_R[0] - pc_L[0],
                                                 pc_R[1] - pc_L[1]),
            "centre_is_remote_distance_mm": math.hypot(pc[0] - _CX, pc[1] - _CY),
        }

    return {"params": params, "gate_passed": bool(gate.passed),
            "rotary": rot, "located": located}


def _write_artifact(path: str, aim_compensation: bool = False) -> dict:
    """Run the default build once and emit a durable JSON artifact with the REAL
    measured numbers. Returns the measured dict.

    ``aim_compensation`` selects the uncompensated (default) build or the
    aim-compensated build (geometric convergence point pushed ~5% out so the
    realized PRBM centre lands on the true remote centre). Both share the same
    artifact schema.
    """
    from flexure_designer._json_strict import dump_strict

    m = _measure_default(aim_compensation=aim_compensation)
    with open(path, "w") as f:
        dump_strict(m, f, indent=2, sort_keys=True, default=float)
    return m


def _print_artifact_summary(out: str, m: dict) -> None:
    ro = m["rotary"]
    loc = m["located"]
    print(f"wrote {out}")
    print(f"  gate_passed = {m['gate_passed']}")
    if "error" in ro:
        print(f"  rotary ERROR: {ro['error']}")
    else:
        print(f"  rotational_amplitude   = {ro['rotational_amplitude']:.6e}")
        print(f"  common_to_rotational   = {ro['common_to_rotational_ratio']:.4f}")
        print(f"  center_translation     = {ro['center_translation']:.6e}")
    if "error" not in loc:
        print(f"  centre_estimate        = "
              f"({loc['centre_estimate'][0]:.3f}, {loc['centre_estimate'][1]:.3f})")
        print(f"  |pivot - C|            = {loc['centre_offset_from_remote_mm']:.3f} mm")
        print(f"  rim R/L spread         = {loc['rim_estimate_spread_mm']:.4f} mm")


if __name__ == "__main__":
    import sys

    # No args: emit BOTH durable artifacts (uncompensated default + aim-compensated).
    # With an explicit path arg, emit only the uncompensated default to that path
    # (backward-compatible). With "--compensated <path>", emit only the compensated.
    _ART_DIR = "docs/experiments/artifacts"
    _DEFAULT_OUT = f"{_ART_DIR}/2026-06-17-rcc-pivot-default.json"
    _COMPENSATED_OUT = f"{_ART_DIR}/2026-06-17-rcc-pivot-compensated.json"

    args = sys.argv[1:]
    if args and args[0] == "--compensated":
        out = args[1] if len(args) > 1 else _COMPENSATED_OUT
        m = _write_artifact(out, aim_compensation=True)
        _print_artifact_summary(out, m)
    elif args:
        out = args[0]
        m = _write_artifact(out, aim_compensation=False)
        _print_artifact_summary(out, m)
    else:
        m_def = _write_artifact(_DEFAULT_OUT, aim_compensation=False)
        _print_artifact_summary(_DEFAULT_OUT, m_def)
        m_comp = _write_artifact(_COMPENSATED_OUT, aim_compensation=True)
        _print_artifact_summary(_COMPENSATED_OUT, m_comp)
