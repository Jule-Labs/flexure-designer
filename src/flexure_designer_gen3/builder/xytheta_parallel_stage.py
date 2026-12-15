"""Parallel-kinematic XYθ (3-DOF planar) flexure stage builder.

build_xytheta_parallel_stage(params) assembles a TRUE PARALLEL-KINEMATIC layout
where ALL THREE drive groups (X, Y, θ) ground INDEPENDENTLY to world-anchored
frame islands rather than riding on each other's compliance.

ARCHITECTURE (Rev B — symmetric 4+4+4 layout)
===============================================
A central rigid ROTOR island is suspended by THREE independent blade groups,
each clamped to its own world-fixed frame islands.

  1.  X-GUIDE (4 vertical blades, 2 below + 2 above):
      Two vertical fixed_guided_blades at the rotor BOTTOM edge (clamped below)
      and two at the rotor TOP edge (clamped above).  These run along ±y (rot=90°
      / rot=270°), stiff in y, compliant in x.  The symmetric top/bottom pairs
      cancel their rotational cross-reaction under θ drive.

  2.  Y-GUIDE (4 horizontal blades, 2 on left + 2 on right):
      Two horizontal blades at the rotor LEFT face (clamped further left) and two
      at the rotor RIGHT face (clamped further right).  Stiff in x, compliant in y.
      Symmetric left/right pairs cancel rotational cross-reaction under θ drive.

  3.  θ-GUIDE (4 tangential blades at rotor corners):
      Four fixed_guided_blades following the rotary_stage idiom — guided (inner)
      end at the rotor CORNER, clamped (outer) end at a world-fixed θ-frame island
      along the CCW tangent direction.  A pure couple at rim_right/rim_left drives
      rotation.

DECOUPLING BY SYMMETRY
======================
• θ couple → X-blade PAIRS: top-right sees +Δy, top-left sees -Δy (cancel).
  Bottom-right sees +Δy, bottom-left sees -Δy (cancel).  Net y-force zero.
• θ couple → Y-blade PAIRS: left-upper sees +Δx, left-lower sees -Δx (cancel).
  Right-upper sees +Δx, right-lower sees -Δx (cancel).  Net x-force zero.
• Diagonal θ-blade fixed ends fall in the corner zones, well separated from the
  cardinal-direction X/Y blade bodies (no geometric overlap).

SPATIAL INTERFERENCE AVOIDANCE
================================
Each group occupies distinct spatial zones:
  • X-blades (bottom/top): blade bodies extend ABOVE/BELOW the rotor, centred on
    the x-positions cx ± x_span/2.  No overlap with the rotor body.
  • Y-blades (left/right): blade bodies extend LEFT/RIGHT of the rotor, centred
    on y-positions cy ± y_span/2.  No overlap with the rotor body.
  • θ-blades (corners): tangential, extend diagonally outward.  Their bodies
    occupy the diagonal zones between the X and Y blade bodies.

ANCHORS
-------
  • m_xbL, m_xbR, m_xtL, m_xtR  (mount)  — X-blade frame mounts (4)
  • m_ybLu, m_ybLd, m_ybRu, m_ybRd (mount) — Y-blade frame mounts (4)
  • m_t0..m_t3                    (mount)  — θ-blade frame islands (4)
  • drive_x  (input, force_axis="x") — on the rotor right edge
  • drive_y  (input, force_axis="y") — on the rotor top edge
  • rim_right (output, motion_axis="y") — rotor right rim (+x, θ-probe right)
  • rim_left  (output, motion_axis="y") — rotor left rim (−x, θ-probe left)
  • rotor_center (output, motion_axis="x") — rotor centroid
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

_OOP_MM = 3.0   # out-of-plane sheet-stock thickness (mm)
_N_SEG = 8      # FE segments per blade


def _blade(iid: str, x: float, y: float, rot: float, L: float, t: float) -> ModuleInstance:
    """fixed_guided_blade: local origin = clamped (fixed) end; runs along local +x."""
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


def build_xytheta_parallel_stage(params: dict | None = None) -> Composition:
    """Build a symmetric parallel-kinematic XYθ flexure stage (Rev B).

    All 3 DOF (x, y, θ) ground INDEPENDENTLY to world-fixed frame islands.
    4 X-blades (top+bottom) + 4 Y-blades (left+right) + 4 θ-tangential blades.

    Params (all optional; defaults pass the manufacturability gate):
      rotor_r_mm         : rotor half-size. Default 12.0 mm.
      blade_t_mm         : in-plane thickness for ALL blades. Default 0.5 mm.
      x_blade_len_mm     : length of each X-guide blade. Default 18.0 mm.
      y_blade_len_mm     : length of each Y-guide blade. Default 18.0 mm.
      theta_blade_len_mm : length of each θ-guide tangential blade. Default 10.0 mm.
                           Must be short enough to avoid crossing X/Y blade bodies
                           in the diagonal zones (gate_manufacturability is the arbiter).
      xy_span_mm         : span between the two X-blades at each face (and the two
                           Y-blades at each face). Must be < 2*rotor_r. Default 6.0 mm.
                           Smaller span keeps the paired blades out of the diagonal θ-blade zones.

    Returns a Composition with all anchors.
    """
    params = params or {}
    rotor_r = float(params.get("rotor_r_mm", 12.0))
    t = float(params.get("blade_t_mm", 0.5))
    xL = float(params.get("x_blade_len_mm", 18.0))
    yL = float(params.get("y_blade_len_mm", 18.0))
    tL = float(params.get("theta_blade_len_mm", 10.0))
    span = float(params.get("xy_span_mm", 6.0))    # span between paired blades at each face

    # World centre of the rotor island.
    cx, cy = 60.0, 60.0

    # Rotor geometry.
    side = 2.0 * rotor_r
    corner_r = rotor_r * math.sqrt(2.0)

    # -----------------------------------------------------------------------
    # ROTOR: square rigid island, with snap points for all blade connections.
    # -----------------------------------------------------------------------
    # Edge-midpoint snap points (for rim_right/rim_left/drive/etc.):
    #   bottom face: y = cy - rotor_r
    #   top face:    y = cy + rotor_r
    #   left face:   x = cx - rotor_r
    #   right face:  x = cx + rotor_r
    # Paired blade attach points at ±span/2 from the face midpoint:
    #   Bottom X-blades at x = cx ± span/2, y = cy - rotor_r
    #   Top X-blades    at x = cx ± span/2, y = cy + rotor_r
    #   Left Y-blades   at x = cx - rotor_r, y = cy ± span/2
    #   Right Y-blades  at x = cx + rotor_r, y = cy ± span/2
    # Corner snap points (for θ-blades):
    #   at 45/135/225/315° at corner radius r*sqrt(2)

    rotor_snaps = [
        # Named output/drive ports.
        {"id": "p_center",     "local_x_mm": 0.0,       "local_y_mm": 0.0},
        {"id": "p_right",      "local_x_mm": +rotor_r,  "local_y_mm": 0.0},
        {"id": "p_left",       "local_x_mm": -rotor_r,  "local_y_mm": 0.0},
        {"id": "p_top_mid",    "local_x_mm": 0.0,       "local_y_mm": +rotor_r},
        {"id": "p_bottom_mid", "local_x_mm": 0.0,       "local_y_mm": -rotor_r},
        # Bottom face X-blade attach points.
        {"id": "xb_L", "local_x_mm": -span / 2, "local_y_mm": -rotor_r},
        {"id": "xb_R", "local_x_mm": +span / 2, "local_y_mm": -rotor_r},
        # Top face X-blade attach points.
        {"id": "xt_L", "local_x_mm": -span / 2, "local_y_mm": +rotor_r},
        {"id": "xt_R", "local_x_mm": +span / 2, "local_y_mm": +rotor_r},
        # Left face Y-blade attach points.
        {"id": "yl_U", "local_x_mm": -rotor_r, "local_y_mm": +span / 2},
        {"id": "yl_D", "local_x_mm": -rotor_r, "local_y_mm": -span / 2},
        # Right face Y-blade attach points.
        {"id": "yr_U", "local_x_mm": +rotor_r, "local_y_mm": +span / 2},
        {"id": "yr_D", "local_x_mm": +rotor_r, "local_y_mm": -span / 2},
    ]
    # Add corner snap points for θ-blades (4 corners at 45°/135°/225°/315°).
    angles_theta = [math.radians(45.0 + 90.0 * k) for k in range(4)]
    for k, phi in enumerate(angles_theta):
        px_loc = corner_r * math.cos(phi)
        py_loc = corner_r * math.sin(phi)
        rotor_snaps.append({"id": f"tc{k}", "local_x_mm": px_loc, "local_y_mm": py_loc})

    rotor = ModuleInstance(
        instance_id="rotor",
        module_id="rigid_island",
        x_mm=cx,
        y_mm=cy,
        rotation_deg=0.0,
        parameters={"width_mm": side, "height_mm": side},
        label="rotor",
        extra_snap_points=tuple(rotor_snaps),
    )

    # -----------------------------------------------------------------------
    # X-GUIDE BLADES: vertical, rot=90° (runs +y), compliant in x, stiff in y.
    # -----------------------------------------------------------------------
    # BOTTOM pair (clamped BELOW the rotor bottom face):
    #   Clamped end at (cx ± span/2, cy - rotor_r - xL).
    #   Guided end at  (cx ± span/2, cy - rotor_r).  [snap: xb_L / xb_R]
    xblade_bL = _blade("xbBL", cx - span / 2, cy - rotor_r - xL, 90.0, xL, t)
    xblade_bR = _blade("xbBR", cx + span / 2, cy - rotor_r - xL, 90.0, xL, t)

    # TOP pair (clamped ABOVE the rotor top face):
    #   Clamped end at (cx ± span/2, cy + rotor_r + xL).  rot=270° runs -y.
    #   Guided end at  (cx ± span/2, cy + rotor_r).  [snap: xt_L / xt_R]
    xblade_tL = _blade("xbTL", cx - span / 2, cy + rotor_r + xL, 270.0, xL, t)
    xblade_tR = _blade("xbTR", cx + span / 2, cy + rotor_r + xL, 270.0, xL, t)

    # -----------------------------------------------------------------------
    # Y-GUIDE BLADES: horizontal, rot=0° (runs +x), compliant in y, stiff in x.
    # -----------------------------------------------------------------------
    # LEFT pair (clamped to the LEFT of the rotor left face):
    #   Clamped end at (cx - rotor_r - yL, cy ± span/2).  rot=0° runs +x.
    #   Guided end at  (cx - rotor_r, cy ± span/2).  [snap: yl_U / yl_D]
    yblade_lU = _blade("ybLU", cx - rotor_r - yL, cy + span / 2, 0.0, yL, t)
    yblade_lD = _blade("ybLD", cx - rotor_r - yL, cy - span / 2, 0.0, yL, t)

    # RIGHT pair (clamped to the RIGHT of the rotor right face):
    #   Clamped end at (cx + rotor_r + yL, cy ± span/2).  rot=180° runs -x.
    #   Guided end at  (cx + rotor_r, cy ± span/2).  [snap: yr_U / yr_D]
    yblade_rU = _blade("ybRU", cx + rotor_r + yL, cy + span / 2, 180.0, yL, t)
    yblade_rD = _blade("ybRD", cx + rotor_r + yL, cy - span / 2, 180.0, yL, t)

    # -----------------------------------------------------------------------
    # θ-GUIDE BLADES: tangential at rotor corners (rotary_stage idiom).
    # Guided end = corner P; clamped end F = P − tL * CCW_tangent.
    # -----------------------------------------------------------------------
    theta_blades = []
    theta_mounts = []
    for k, phi in enumerate(angles_theta):
        # Corner point P (in world coordinates).
        px = cx + corner_r * math.cos(phi)
        py = cy + corner_r * math.sin(phi)
        # CCW tangent direction at P.
        tx, ty = -math.sin(phi), math.cos(phi)
        rho = math.degrees(phi) + 90.0   # blade axis = CCW tangent
        # Clamped end F = P - tL * tangent.
        fx = px - tL * tx
        fy = py - tL * ty
        theta_blades.append(_blade(f"tbl{k}", fx, fy, rho, tL, t))
        theta_mounts.append(Anchor(f"m_t{k}", "mount", fx, fy))

    # -----------------------------------------------------------------------
    # MOUNT ANCHORS for X and Y guide clamped ends.
    # -----------------------------------------------------------------------
    mounts_x = (
        Anchor("m_xbL", "mount", cx - span / 2, cy - rotor_r - xL),
        Anchor("m_xbR", "mount", cx + span / 2, cy - rotor_r - xL),
        Anchor("m_xtL", "mount", cx - span / 2, cy + rotor_r + xL),
        Anchor("m_xtR", "mount", cx + span / 2, cy + rotor_r + xL),
    )
    mounts_y = (
        Anchor("m_ybLU", "mount", cx - rotor_r - yL, cy + span / 2),
        Anchor("m_ybLD", "mount", cx - rotor_r - yL, cy - span / 2),
        Anchor("m_ybRU", "mount", cx + rotor_r + yL, cy + span / 2),
        Anchor("m_ybRD", "mount", cx + rotor_r + yL, cy - span / 2),
    )

    # -----------------------------------------------------------------------
    # DRIVE AND OUTPUT ANCHORS.
    # -----------------------------------------------------------------------
    # drive_x: +x force on the rotor right-edge midpoint.
    drive_x = Anchor(
        "drive_x", "input", cx + rotor_r, cy,
        force_axis="x", force_n=1.0, max_stroke_mm=0.05,
    )
    # drive_y: +y force on the rotor top-edge midpoint.
    drive_y = Anchor(
        "drive_y", "input", cx, cy + rotor_r,
        force_axis="y", force_n=1.0, max_stroke_mm=0.05,
    )
    # θ-probe rim anchors and center output.
    rim_right  = Anchor("rim_right",   "output", cx + rotor_r, cy, motion_axis="y")
    rim_left   = Anchor("rim_left",    "output", cx - rotor_r, cy, motion_axis="y")
    rotor_ctr  = Anchor("rotor_center","output", cx, cy, motion_axis="x")

    # -----------------------------------------------------------------------
    # ENVELOPE
    # -----------------------------------------------------------------------
    # Leftmost element: Y-left clamped ends at cx - rotor_r - yL
    # Rightmost: Y-right clamped ends at cx + rotor_r + yL
    # Bottom: X-bottom clamped ends at cy - rotor_r - xL
    # Top:    X-top clamped ends at cy + rotor_r + xL
    # θ-blades: max diagonal reach ≈ corner_r + tL (from centre)
    max_half = max(rotor_r + yL, rotor_r + xL,
                   corner_r + tL * 1.1) + 15.0
    env_w = cx + max_half
    env_h = cy + max_half

    all_mounts = mounts_x + mounts_y + tuple(theta_mounts)
    all_blades = (xblade_bL, xblade_bR, xblade_tL, xblade_tR,
                  yblade_lU, yblade_lD, yblade_rU, yblade_rD,
                  *theta_blades)

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=(
            *all_mounts,
            drive_x,
            drive_y,
            rim_right,
            rim_left,
            rotor_ctr,
        ),
        modules=(rotor, *all_blades),
        label="xytheta_parallel_stage",
    )
