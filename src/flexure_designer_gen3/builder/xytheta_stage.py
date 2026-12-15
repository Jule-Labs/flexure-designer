"""Serial XYθ (3-DOF planar) flexure stage builder.

build_xytheta_stage(params) assembles a SERIAL STACK of two existing,
gate-passing patterns:

  1. An XY substage exactly like ``build_xy_stage`` — an OUTER X-guide (two
     vertical fixed_guided_blades clamped to ground, carrying a tall ``x_stage``
     island) carrying an INNER Y-guide (two horizontal blades on the x_stage
     carrying a ``y_stage`` platform).  The y_stage therefore translates in
     x (outer carry) + y (its own inner guide): a serial XY stage.

  2. A rotary (θ) substage like ``build_rotary_stage`` mounted ON the y_stage:
     four TANGENTIAL fixed_guided_blades whose OUTER (clamped) ends seat on the
     LARGE y_stage island (they ride on it, NOT on ground) and whose inner ends
     carry a small ``rotor`` island.  The rotor rotates about z RELATIVE to the
     y_stage, while the y_stage carries it in x and y.

So the top ``rotor`` platform has 3 DOF: x and y (carried by the XY substage)
plus θ (its own tangential-blade rotary bearing).

Load path: ground → X-blades → x_stage → Y-blades → y_stage (the rotary base)
→ tangential blades → rotor.

The whole thing is ONE flat Composition (no nesting): every blade is a
``fixed_guided_blade`` instance, every platform a ``rigid_island`` instance, and
all joins are pure geometric coincidence (connectivity.py) — the X-blade tips
meet x_stage snap points, the Y-blade clamped ends ride on x_stage east-edge
snap points, the Y-blade tips meet the y_stage, the rotary blade OUTER ends seat
on y_stage snap points, and the rotary blade inner ends meet the rotor.

Anchors (exact ids per the multi-DOF contract):
  * mA, mB  (mount)              — the two X-blade clamped ends (only ground touch).
  * drive_x (input, force_axis="x") — on the x_stage.
  * drive_y (input, force_axis="y") — on the y_stage.
  * rim_right (output, motion_axis="y") — rotor rim at +x.
  * rim_left  (output, motion_axis="y") — rotor rim at -x.
  * rotor_center (output, motion_axis="x") — rotor centroid.

The controller's probe drives x via drive_x, y via drive_y, and θ via a couple
at rim_right/rim_left, reading the rotor.

Validated against the manufacturability gate (gate_manufacturability) and the
realized-FEA geometry acquisition (_acquire_manufacturable_geometry):
build_xytheta_stage({}) passes both with no fail/error-severity findings.
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

_OOP_MM = 3.0
_N_SEG = 8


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


def build_xytheta_stage(params: dict) -> Composition:
    """Build a serial XYθ (3-DOF) flexure stage.

    Params (all optional; defaults pass the manufacturability gate):
      * blade_t_mm     : in-plane blade thickness, all blades. Default 0.5
                         (>= the 0.4 mm floor; >= the wire-EDM realizability floor).
      * x_blade_len_mm : X-blade length (vertical). Default 18.0.
      * y_blade_len_mm : Y-blade length (horizontal). Default 18.0.
      * x_span_mm      : spacing of the two X-blades. Default 30.0.
      * y_span_mm      : spacing of the two Y-blades. Default 14.0.
      * rotor_r_mm     : rotor half-size / rim radius. Default 7.0.
      * rot_blade_len_mm : tangential rotary-blade length. Default 11.0.

    Returns a single merged Composition: X-guide + x_stage + Y-guide + LARGE
    y_stage (the rotary base) + four tangential blades + rotor, with the six
    named anchors.
    """
    t = float(params.get("blade_t_mm", 0.5))
    x_blade_len = float(params.get("x_blade_len_mm", 18.0))
    y_blade_len = float(params.get("y_blade_len_mm", 18.0))
    x_span = float(params.get("x_span_mm", 30.0))
    y_span = float(params.get("y_span_mm", 14.0))
    rotor_r = float(params.get("rotor_r_mm", 7.0))
    rot_L = float(params.get("rot_blade_len_mm", 11.0))

    # ---- XY substage geometry (mirrors xy_stage.py) ----
    cx = 24.0           # x-centre of the X-guide / x_stage
    y0 = 6.0            # ground (clamp) y of the X-blades
    xL = cx - x_span / 2.0
    xR = cx + x_span / 2.0
    xtip_y = y0 + x_blade_len   # X-blade tip (guided-end) y

    # x_stage: a tall rigid island; bottom edge at the X-blade tips, body extends
    # up to host the Y-guide above the X-blade zone.
    y_guide_clearance = 8.0
    island_height_margin = 14.0
    island_h = y_span + y_guide_clearance + island_height_margin
    yc = xtip_y + island_h / 2.0

    east_x = xR
    y_lo = xtip_y + y_guide_clearance
    y_hi = y_lo + y_span

    snaps_x = (
        {"id": "xtipL", "local_x_mm": xL - cx, "local_y_mm": xtip_y - yc},
        {"id": "xtipR", "local_x_mm": xR - cx, "local_y_mm": xtip_y - yc},
        {"id": "yfixA", "local_x_mm": east_x - cx, "local_y_mm": y_lo - yc},
        {"id": "yfixB", "local_x_mm": east_x - cx, "local_y_mm": y_hi - yc},
    )
    x_stage = ModuleInstance(
        instance_id="x_stage",
        module_id="rigid_island",
        x_mm=cx,
        y_mm=yc,
        rotation_deg=0.0,
        parameters={"width_mm": x_span, "height_mm": island_h},
        label="x_stage",
        extra_snap_points=snaps_x,
    )

    # Y-blades: horizontal (rot 0), clamped on the x_stage east edge, tips reach
    # the LARGE y_stage. They bend in y -> y_stage moves in y.
    yb_lo = _blade("ybA", east_x, y_lo, 0.0, y_blade_len, t)
    yb_hi = _blade("ybB", east_x, y_hi, 0.0, y_blade_len, t)
    yfix_x = east_x          # Y-blade clamped-end x (on x_stage east edge)
    ytip_x = east_x + y_blade_len   # Y-blade guided-end x (on y_stage west edge)

    # ---- y_stage: the rotary base, built as a SQUARE FRAME (4 thin bars) ----
    # The rotor + its 4 tangential blades need OPEN SPACE around the rotor; a
    # solid block would overlap them.  So the rotary base is a square RING: four
    # thin rigid_island bars (yfL/yfR/yfB/yfT) forming a frame whose INNER opening
    # hosts the rotor, and on whose bars the rotary-blade OUTER ends seat.  The
    # four bars are mutually welded at their overlapping corners (geometric
    # coincidence), so the frame is one rigid body, and the LEFT bar catches the
    # two Y-blade tips (the y_stage = this frame translates in y).
    rotor_corner_r = rotor_r * math.sqrt(2.0)
    # The tangential blade OUTER end F = P - L*tangent sits at radius
    # sqrt(corner_r^2 + L^2) from the rotor centre (tangent ⟂ radius), aligned
    # almost on the +x/+y/-x/-y axis of its bar.  We size the frame opening so
    # each F embeds ~EMBED mm INTO its bar (real overlap, so the union is one
    # connected solid — the standalone rotary mounts F in open space, but here it
    # must weld to the frame).
    f_radius = math.hypot(rotor_corner_r, rot_L)   # ~14.8 for defaults
    _EMBED = 2.0                      # how deep F sits inside its bar
    bar_t = 8.0                       # frame-bar thickness (along its short axis)
    inner_half = f_radius - _EMBED    # half-width of the open square the rotor lives in
    frame_half = inner_half + bar_t   # half-width to the OUTER frame edge

    # Rotor centre, placed east of the Y-blade tips with clearance.
    rcy = (y_lo + y_hi) / 2.0
    # All four bars are symmetric: inner faces at ±inner_half from centre, outer
    # faces at ±frame_half.  The Y-blade tips land on the LEFT bar's OUTER (west)
    # face, so set the frame centre frame_half east of the Y-blade tips.
    rcx = ytip_x + frame_half         # rotor / frame centre x
    fcx, fcy = rcx, rcy               # frame centre
    # Vertical bars span the FULL outer height so they overlap the horizontal
    # top/bottom bars at the four corners (a real area overlap, welded below) —
    # making the four bars one rigid frame body.
    inner_y = frame_half              # vertical bars' half-height (to outer edge)

    # Four frame bars (each a thin rigid_island).  Horizontal top/bottom bars span
    # the full outer width; vertical left/right bars span the inner height (so the
    # four overlap-weld at the corners — corner welds added below).
    outer_w = 2.0 * frame_half
    # Left bar: vertical, centre at fcx - (inner_half + bar_t/2); inner face fcx-inner_half,
    # outer (west) face fcx - frame_half == ytip_x (the Y-blade tips land here).
    yfL = ModuleInstance(
        instance_id="yfL", module_id="rigid_island",
        x_mm=fcx - inner_half - bar_t / 2.0, y_mm=fcy, rotation_deg=0.0,
        parameters={"width_mm": bar_t, "height_mm": 2.0 * inner_y},
        label="yfL",
        extra_snap_points=(
            {"id": "ytipA", "local_x_mm": -bar_t / 2.0, "local_y_mm": y_lo - fcy},
            {"id": "ytipB", "local_x_mm": -bar_t / 2.0, "local_y_mm": y_hi - fcy},
        ),
    )
    # Right bar: vertical, inner face at fcx+inner_half.
    yfR = ModuleInstance(
        instance_id="yfR", module_id="rigid_island",
        x_mm=fcx + inner_half + bar_t / 2.0, y_mm=fcy, rotation_deg=0.0,
        parameters={"width_mm": bar_t, "height_mm": 2.0 * inner_y},
        label="yfR",
        extra_snap_points=(
            {"id": "ys_east", "local_x_mm": bar_t / 2.0, "local_y_mm": 0.0},
        ),
    )
    # Bottom bar: horizontal, spans the full outer width, inner face at fcy-inner_half.
    yfB = ModuleInstance(
        instance_id="yfB", module_id="rigid_island",
        x_mm=fcx, y_mm=fcy - inner_half - bar_t / 2.0, rotation_deg=0.0,
        parameters={"width_mm": outer_w, "height_mm": bar_t},
        label="yfB",
    )
    # Top bar: horizontal, inner face at fcy+inner_half.
    yfT = ModuleInstance(
        instance_id="yfT", module_id="rigid_island",
        x_mm=fcx, y_mm=fcy + inner_half + bar_t / 2.0, rotation_deg=0.0,
        parameters={"width_mm": outer_w, "height_mm": bar_t},
        label="yfT",
    )
    frame_bars = (yfL, yfR, yfB, yfT)

    # ---- rotary blades (tangential): OUTER ends seat on the frame bars ----
    # Four corners of the (square) rotor rim; tangential blade runs along the CCW
    # tangent, clamped (outer) at F = P - L*tangent, inner at the rim P.  Each
    # outer end F lands inside one of the four frame bars (corner region) and is
    # registered as a snap point ON that bar.
    angles = [math.radians(45.0 + 90.0 * k) for k in range(4)]
    rot_blades = []
    rotor_snaps = []
    # which bar each blade root seats on (corner order 45,135,225,315):
    #  k=0 (45)  -> right bar ; k=1 (135) -> top bar
    #  k=2 (225) -> left bar  ; k=3 (315) -> bottom bar
    bar_for_k = {0: yfR, 1: yfT, 2: yfL, 3: yfB}
    bar_extra: dict[str, list] = {b.instance_id: list(b.extra_snap_points) for b in frame_bars}

    # Corner welds: a shared snap point in each vertical/horizontal bar overlap so
    # connectivity licenses the corner overlap (and the four bars are one rigid
    # frame). Corner = (fcx ± inner_half+bar_t/2, fcy ± inner_half+bar_t/2).
    _by_id = {b.instance_id: b for b in frame_bars}
    _off = inner_half + bar_t / 2.0
    _corners = [
        ("yfL", "yfT", fcx - _off, fcy + _off),
        ("yfR", "yfT", fcx + _off, fcy + _off),
        ("yfL", "yfB", fcx - _off, fcy - _off),
        ("yfR", "yfB", fcx + _off, fcy - _off),
    ]
    for ci, (va, hb, wx, wy) in enumerate(_corners):
        for bid in (va, hb):
            b = _by_id[bid]
            bar_extra[bid].append({
                "id": f"corner{ci}",
                "local_x_mm": wx - b.x_mm,
                "local_y_mm": wy - b.y_mm,
            })
    for k, phi in enumerate(angles):
        px = rcx + rotor_corner_r * math.cos(phi)
        py = rcy + rotor_corner_r * math.sin(phi)
        tx, ty = -math.sin(phi), math.cos(phi)   # CCW tangent
        rho = math.degrees(phi) + 90.0
        fx = px - rot_L * tx
        fy = py - rot_L * ty
        rot_blades.append(_blade(f"rblade{k}", fx, fy, rho, rot_L, t))
        bar = bar_for_k[k]
        bar_extra[bar.instance_id].append({
            "id": f"rfix{k}",
            "local_x_mm": fx - bar.x_mm,
            "local_y_mm": fy - bar.y_mm,
        })
        rotor_snaps.append({
            "id": f"rrim{k}",
            "local_x_mm": px - rcx,
            "local_y_mm": py - rcy,
        })

    # rebuild the frame bars with the rotary-root snap points appended
    frame_bars = tuple(
        ModuleInstance(
            instance_id=b.instance_id, module_id=b.module_id,
            x_mm=b.x_mm, y_mm=b.y_mm, rotation_deg=b.rotation_deg,
            parameters=dict(b.parameters), label=b.label,
            extra_snap_points=tuple(bar_extra[b.instance_id]),
        )
        for b in frame_bars
    )
    ys_half = frame_half

    # rotor: small square island, half-size rotor_r, with named output ports.
    rotor_snaps = rotor_snaps + [
        {"id": "p_center", "local_x_mm": 0.0, "local_y_mm": 0.0},
        {"id": "p_right", "local_x_mm": rotor_r, "local_y_mm": 0.0},
        {"id": "p_left", "local_x_mm": -rotor_r, "local_y_mm": 0.0},
    ]
    rotor = ModuleInstance(
        instance_id="rotor",
        module_id="rigid_island",
        x_mm=rcx,
        y_mm=rcy,
        rotation_deg=0.0,
        parameters={"width_mm": 2.0 * rotor_r, "height_mm": 2.0 * rotor_r},
        label="rotor",
        extra_snap_points=tuple(rotor_snaps),
    )
    ys_cx, ys_cy = fcx, fcy

    # ---- X-blades: vertical (rot 90), clamped at ground, tips meet x_stage ----
    xb_left = _blade("bA", xL, y0, 90.0, x_blade_len, t)
    xb_right = _blade("bB", xR, y0, 90.0, x_blade_len, t)

    # ---- anchors ----
    mounts = (
        Anchor("mA", "mount", xL, y0),
        Anchor("mB", "mount", xR, y0),
    )
    drive_x = Anchor(
        "drive_x", "input", cx - x_span / 2.0, yc,
        force_axis="x", force_n=1.0, max_stroke_mm=0.1,
    )
    drive_y = Anchor(
        "drive_y", "input", ys_cx + ys_half, ys_cy,
        force_axis="y", force_n=1.0, max_stroke_mm=0.1,
    )
    rim_right = Anchor("rim_right", "output", rcx + rotor_r, rcy, motion_axis="y")
    rim_left = Anchor("rim_left", "output", rcx - rotor_r, rcy, motion_axis="y")
    rotor_center = Anchor("rotor_center", "output", rcx, rcy, motion_axis="x")

    env_w = ys_cx + ys_half + 15.0
    env_h = max(yc + island_h / 2.0, ys_cy + ys_half) + 15.0

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=mounts + (drive_x, drive_y, rim_right, rim_left, rotor_center),
        modules=(
            xb_left, xb_right, x_stage,
            yb_lo, yb_hi, *frame_bars,
            *rot_blades, rotor,
        ),
        label="xytheta_stage",
    )
