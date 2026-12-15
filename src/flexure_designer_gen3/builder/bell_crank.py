"""Bell-crank flexure builder — a 90-degree MOTION-REDIRECTION mechanism.

A bell crank is an L-shaped rigid body that pivots on a flexure hinge at the
corner.  Push the far end of the VERTICAL arm in x and the far end of the
HORIZONTAL arm outputs in y: a 90-degree redirection of motion.  This is the
portfolio's first force/motion-REDIRECTION architecture (amplifiers and guides
keep the input and output collinear; the bell crank turns the motion 90 deg).

KINEMATICS NOTE (realized-FEA-corrected — see
docs/experiments/2026-06-16-bell-crank-redirection.md): the X-force must create
TORQUE about the corner, so the INPUT sits on the VERTICAL arm (where x is
tangential), and the Y-output sits on the HORIZONTAL arm (where rotation gives
y-motion). The reverse placement (input on the horizontal arm) gates fine but does
NOT redirect — the realized-FEA verify_coupling caught this (uy/ux 0.56 on the old
2-blade build). The realized redirect is Y-DOMINANT: the DEFAULT 4-blade hub pivot
gives uy/ux ~4.05 (parasitic output-x ~25% of output-y); the legacy `pivot_blades=2`
pair gives ~1.8. Still PARTIAL vs the ~28x rigid-corner ceiling (the 4-blade hub is
stiffer but compliant) — see Q-BELLCRANK-PIVOT (the corner-translation cause + the
4-blade fix).

Architecture
------------
* A rigid L-body built from TWO ``rigid_island`` bars that abut at the corner:
    - ``arm_h`` — a horizontal bar (wide, short) whose EAST edge sits at the
      corner; its far (WEST) end carries the OUTPUT (rotation → y-motion).
    - ``arm_v`` — a vertical bar (short, tall) whose SOUTH edge sits at the
      corner; its far (NORTH) end carries the INPUT (x-force → torque).
  The two bars meet at the single corner point C (arm_h.port_e coincident with
  arm_v.port_s) so the connectivity graph joins them into one L-body, with only
  a hair of solid overlap at the corner (inside the licensed weld region).

* A flexure PIVOT at the corner grounding the L to the base.  Following
  ``build_rotary_stage``, the pivot is a set of TANGENTIAL ``fixed_guided_blade``
  flexures: each is clamped to ground at its outer (fixed) end and welds to the
  L-body at a point a small radius ``pivot_r_mm`` from the corner, oriented
  TANGENT to the circle about the corner.  A tangential blade bends
  circumferentially (letting the L rotate about the corner) while staying stiff
  radially (resisting x/y translation of the corner) — a compact rotary bearing.

  STIFFNESS (Q-BELLCRANK-PIVOT): a pair of tangential blades ~90° apart (the
  legacy ``pivot_blades=2`` path) leaves ONE soft translational direction — the
  corner can drift, so the X→Y redirect is only partial (uy/ux ~1.8).  The
  default is now a 4-FOLD-SYMMETRIC pivot (``pivot_blades=4``): four tangential
  blades at N/E/S/W (90° apart) resist corner translation in EVERY in-plane
  direction, making the corner a stiff rotary pivot (cf. ``build_rotary_stage``
  with ``n_blades=4``).  All four blades weld to a small central ``rigid_island``
  HUB centred on the corner C, and the BLADES WELD TO THE HUB ONLY (2026-06-17):
  each tangential blade runs ALONG a hub edge, so the arms are pulled back to abut
  the hub edge just past the blade rather than reaching the corner — otherwise an
  arm would cover the start of the adjacent blade and weld to it a second time (the
  "half the blades fused to the rigid island" FDM symptom).  Both arms still weld
  to the hub (their inner-edge ports coincide with hub edge-midpoint snap points),
  so the L-body, the hub, and all four blades share one rigid corner body.

Connectivity is purely geometric coincidence (connectivity.py): the blade
guided-ends coincide with extra snap points placed on the hub (and L bars); the
blade fixed-ends coincide with the ground mount anchors.

Anchors (exact ids required by the redirection contract):
  * pm0..pm{N-1} (mount) — the N pivot-blade clamped (outer) ends, grounded.
  * input  (input,  force_axis="x") — far (NORTH) end of the VERTICAL arm.
  * output (output, motion_axis="y") — far (WEST) end of the HORIZONTAL arm.

Validated against the manufacturability gate (gate_manufacturability) and the
realized-FEA geometry acquisition (_acquire_manufacturable_geometry):
build_bell_crank({}) passes both with no fail/error-severity findings.
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

# Out-of-plane sheet-stock thickness and FE segment count (matches the other
# builder recipes: rotary_stage.py / xy_stage.py).
_OOP_MM = 3.0
_N_SEG = 8

# Corner (pivot) world position.  Offset from the origin so every member and
# mount lands at a positive coordinate inside the envelope.
_CX = 45.0
_CY = 45.0

DESIGN_STROKE_MM = 0.1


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


def build_bell_crank(params: dict) -> Composition:
    """Build an L-shaped bell-crank flexure (90-degree motion redirection).

    Params (all optional; defaults pass the manufacturability gate):
      * arm_len_mm  : length of EACH arm (corner to arm tip). Default 20.0.
      * bar_w_mm    : in-plane width of each rigid arm bar. Default 6.0.
      * blade_t_mm  : pivot-blade in-plane thickness. Default 0.5
                      (>= the wire-EDM 0.35 mm floor so it is realizable).
      * pivot_r_mm  : radius from the corner at which the tangential pivot
                      blades weld to the hub / L-body. Default 7.0.
      * blade_len_mm: tangential pivot-blade length. Default 12.0.
      * pivot_blades: number of tangential pivot blades, 2 or 4. Default 4
                      (4-fold-symmetric stiff pivot — see module docstring).
                      ``2`` selects the legacy soft-revolute pair (N+W).
      * hub_mm      : side of the central rigid hub the arms + blades weld to,
                      used only for the 4-blade pivot. Default ``2*pivot_r``
                      (so the N/E/S/W weld points land on the hub edge midpoints).

    Returns a single merged Composition with the L-body (arm_h + arm_v), the
    central hub (4-blade pivot only), the N tangential pivot blades, the N ground
    mounts (pm0..), and the named input / output anchors.
    """
    arm_len = float(params.get("arm_len_mm", 20.0))
    bar_w = float(params.get("bar_w_mm", 6.0))
    t = float(params.get("blade_t_mm", 0.5))
    pivot_r = float(params.get("pivot_r_mm", 7.0))
    blade_len = float(params.get("blade_len_mm", 12.0))
    pivot_blades = int(params.get("pivot_blades", 4))
    hub_mm = float(params.get("hub_mm", 2.0 * pivot_r))
    if pivot_blades not in (2, 4):
        raise ValueError(f"pivot_blades must be 2 or 4, got {pivot_blades}")

    cx, cy = _CX, _CY

    # ------------------------------------------------------------------
    # L-body: two rigid_island bars meeting at the corner C=(cx, cy).
    # ------------------------------------------------------------------
    # HUB-ONLY WELD CONTRACT (2026-06-17): in the default 4-blade build every
    # tangential pivot blade welds to the central hub ONLY.  Each blade runs
    # tangentially ALONG a hub edge (the N/E/S/W edge midpoints), so an arm whose
    # inner end reaches the corner would cover the start of the adjacent blade and
    # weld to it a second time -- the "half the blades fused to the rigid island"
    # FDM symptom (pivot0 fused into arm_v, pivot3 into arm_h).  To keep the blades
    # hub-only the arms are PULLED BACK so their inner edge abuts the hub edge just
    # PAST the blade's outer surface (radius hub_mm/2 + blade_t/2): the arm welds to
    # the hub (its inner-edge midpoint port coincides with a hub edge-midpoint snap
    # point) and never reaches the blade-attach radius.  The legacy 2-blade path has
    # NO hub -- there the blades weld DIRECTLY to the arms by design, so the arms
    # keep reaching the corner and retain their v_pivot / h_pivot blade-weld snaps.
    has_hub = pivot_blades == 4
    if has_hub:
        # Inner edge sits at the hub edge + half the blade thickness, clearing the
        # tangential blade that runs along that hub edge.
        arm_inner_off = hub_mm / 2.0 + t / 2.0
    else:
        arm_inner_off = 0.0  # arm reaches the corner; blades weld to the arms

    # Horizontal bar: spans x in [cx-arm_len, cx-arm_inner_off], height=bar_w.
    # Its EAST edge midpoint (port_e) abuts the hub west edge (4-blade) or sits at
    # the corner C (2-blade).  Centre at the span midpoint.
    h_outer_x = cx - arm_len            # WEST end (carries the output)
    h_inner_x = cx - arm_inner_off      # EAST end (abuts hub / corner)
    h_len = h_inner_x - h_outer_x
    h_cx = (h_outer_x + h_inner_x) / 2.0
    h_cy = cy
    h_pivot_world = (cx - pivot_r, cy)
    h_snaps = [
        {"id": "h_corner", "local_x_mm": h_inner_x - h_cx, "local_y_mm": cy - h_cy},
    ]
    if not has_hub:
        # 2-blade legacy: the W tangential blade welds directly to this arm.
        h_snaps.append({"id": "h_pivot",
                        "local_x_mm": h_pivot_world[0] - h_cx,
                        "local_y_mm": h_pivot_world[1] - h_cy})
    arm_h = ModuleInstance(
        instance_id="arm_h",
        module_id="rigid_island",
        x_mm=h_cx,
        y_mm=h_cy,
        rotation_deg=0.0,
        parameters={"width_mm": h_len, "height_mm": bar_w},
        label="arm_h",
        extra_snap_points=tuple(h_snaps),
    )

    # Vertical bar: width=bar_w, spans y in [cy+arm_inner_off, cy+arm_len].  Its
    # SOUTH edge midpoint (port_s) abuts the hub north edge (4-blade) or sits at the
    # corner C (2-blade).  Centre at the span midpoint.
    v_outer_y = cy + arm_len            # NORTH end (carries the input)
    v_inner_y = cy + arm_inner_off      # SOUTH end (abuts hub / corner)
    v_len = v_outer_y - v_inner_y
    v_cx = cx
    v_cy = (v_outer_y + v_inner_y) / 2.0
    v_pivot_world = (cx, cy + pivot_r)
    v_snaps = [
        {"id": "v_corner", "local_x_mm": cx - v_cx, "local_y_mm": v_inner_y - v_cy},
    ]
    if not has_hub:
        # 2-blade legacy: the N tangential blade welds directly to this arm.
        v_snaps.append({"id": "v_pivot",
                        "local_x_mm": v_pivot_world[0] - v_cx,
                        "local_y_mm": v_pivot_world[1] - v_cy})
    arm_v = ModuleInstance(
        instance_id="arm_v",
        module_id="rigid_island",
        x_mm=v_cx,
        y_mm=v_cy,
        rotation_deg=0.0,
        parameters={"width_mm": bar_w, "height_mm": v_len},
        label="arm_v",
        extra_snap_points=tuple(v_snaps),
    )

    # ------------------------------------------------------------------
    # Tangential pivot blades grounding the corner.
    # ------------------------------------------------------------------
    # Each blade welds at a point P a radius pivot_r from the corner at angle phi.
    # Tangent (CCW) direction there is (-sin phi, cos phi); the blade runs along
    # the tangent with its clamped fixed end blade_len back along that tangent.
    def _tangential(iid: str, phi: float):
        px = cx + pivot_r * math.cos(phi)
        py = cy + pivot_r * math.sin(phi)
        tx, ty = -math.sin(phi), math.cos(phi)   # CCW tangent at angle phi
        rho = math.degrees(phi) + 90.0           # blade points along +tangent
        fx = px - blade_len * tx
        fy = py - blade_len * ty
        blade = _blade(iid, fx, fy, rho, blade_len, t)
        return blade, (px, py), (fx, fy)

    if pivot_blades == 2:
        # Legacy soft-revolute pair: tangential blades on the W (180 deg) and N
        # (90 deg) sides, welded directly to the arms (no hub).
        angles = [math.pi, math.pi / 2.0]
    else:  # 4: N/E/S/W tangents, 90 deg apart — full 4-fold-symmetric pivot.
        angles = [math.pi / 2.0, 0.0, -math.pi / 2.0, math.pi]  # N, E, S, W

    blades = []
    mounts = []
    hub_snaps = []
    for k, phi in enumerate(angles):
        blade, weld_xy, mount_xy = _tangential(f"pivot{k}", phi)
        blades.append(blade)
        mounts.append(Anchor(f"pm{k}", "mount", mount_xy[0], mount_xy[1]))
        hub_snaps.append({
            "id": f"hub_weld{k}",
            "local_x_mm": weld_xy[0] - cx,
            "local_y_mm": weld_xy[1] - cy,
        })
    mounts = tuple(mounts)

    # ------------------------------------------------------------------
    # Central rigid hub (4-blade pivot only).
    # ------------------------------------------------------------------
    # The thin arms alone don't carry enough material at the corner to seat the
    # free-side (S/E) blades, so a small square rigid_island centred on the corner
    # C joins both arms AND all four tangential blades into one rigid corner body.
    # With hub_mm = 2*pivot_r the N/E/S/W blade weld points land exactly on the hub
    # edge midpoints (a clean material weld).  The arms abut the hub from just past
    # the blade (radius hub_mm/2 + t/2); each arm's inner-edge midpoint port (port_s
    # for arm_v, port_e for arm_h) coincides with a hub edge-midpoint snap point
    # (hub_arm_v / hub_arm_h) so the arm welds to the hub WITHOUT covering the blade.
    hub_modules: tuple[ModuleInstance, ...] = ()
    if pivot_blades == 4:
        hub = ModuleInstance(
            instance_id="hub",
            module_id="rigid_island",
            x_mm=cx,
            y_mm=cy,
            rotation_deg=0.0,
            parameters={"width_mm": hub_mm, "height_mm": hub_mm},
            label="hub",
            extra_snap_points=tuple(hub_snaps) + (
                {"id": "hub_corner", "local_x_mm": 0.0, "local_y_mm": 0.0},
                # Arm weld points (coincide with arm_v.port_s / arm_h.port_e).
                {"id": "hub_arm_v", "local_x_mm": 0.0, "local_y_mm": arm_inner_off},
                {"id": "hub_arm_h", "local_x_mm": -arm_inner_off, "local_y_mm": 0.0},
            ),
        )
        hub_modules = (hub,)

    # ------------------------------------------------------------------
    # Named input / output anchors on the arm tips.
    # ------------------------------------------------------------------
    # KINEMATICS (realized-FEA-corrected): for a clean X->Y redirect the X-force
    # must create TORQUE about the corner (so it acts on the VERTICAL arm, where x
    # is tangential), and the Y-output must sit where rotation gives y-motion (the
    # HORIZONTAL arm, where the tip is tangentially vertical). The reverse placement
    # gates fine but does NOT redirect (X-force on the horizontal arm is radial → no
    # torque; the vertical-arm tip moves in x under rotation, not y).
    # Input: far (north) end of the VERTICAL arm — push in x (tangential → torque).
    input_xy = (cx, cy + arm_len)
    # Output: far (west) end of the HORIZONTAL arm — rotation moves it in y.
    output_xy = (cx - arm_len, cy)
    input_anchor = Anchor(
        "input", "input", input_xy[0], input_xy[1],
        force_axis="x", force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM,
    )
    output_anchor = Anchor(
        "output", "output", output_xy[0], output_xy[1],
        motion_axis="y",
    )

    # Envelope generously covers the arm tips and the tangential mounts.
    reach = arm_len + blade_len + 15.0
    env_w = cx + reach
    env_h = cy + reach

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=mounts + (input_anchor, output_anchor),
        modules=(arm_h, arm_v) + hub_modules + tuple(blades),
        label="bell_crank",
    )
