"""Serial-kinematic XY flexure stage builder.

build_xy_stage(params) assembles a two-axis (serial) translation stage:

  * An OUTER X-guide — a rigid platform ("x_stage") suspended on two vertical
    fixed_guided_blades clamped to ground.  The X-blades bend in x, so the
    x_stage translates in x.
  * An INNER Y-guide riding ON the x_stage — a second rigid platform
    ("y_stage") suspended on two horizontal fixed_guided_blades whose CLAMPED
    (fixed) ends attach to the x_stage (so they are carried in x) and whose
    tips carry the y_stage.  The Y-blades bend in y, so the y_stage translates
    in y *on top of* the x carry.  The y_stage therefore moves in x (carried by
    the outer guide) + y (its own inner guide): a serial XY stage.

Geometry idiom mirrors recipes.build_guide / compound.build_compound: blades
are fixed_guided_blade instances (local origin at the clamped fixed_end, beam
along +x, rotated into place), rigid platforms are rigid_island instances
(local origin at the rectangle centre, N/E/S/W edge-midpoint ports).

Connectivity is purely geometric coincidence (connectivity.py): a member joins
another where their port / snap-point world coordinates coincide.  The X-blade
tips coincide with extra snap points on the x_stage; the Y-blade fixed ends
coincide with extra snap points on the x_stage's east edge (so they ride on the
moving x_stage); the Y-blade tips coincide with the y_stage's N/S ports.

Anchors (exact, per the multi-DOF contract):
  * mA, mB  (mount)  — the two X-blade clamped ends, grounded.
  * drive_x (input, force_axis="x") — on the x_stage (port_w).
  * drive_y (input, force_axis="y") — on the y_stage (port_e).
  * xy_out  (output, motion_axis="x") — on the y_stage (same point as drive_y);
    the realized-FEA probe reads BOTH axes off this moving platform.

Two input anchors is intentional (the stage is driven on two independent axes).

The construction is validated against the manufacturability gate
(gate_manufacturability) and the realized-FEA geometry acquisition
(_acquire_manufacturable_geometry): build_xy_stage({}) passes both with no
fail/error-severity findings.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

# Out-of-plane sheet-stock thickness and FE segment count, matching the other
# builder recipes (recipes.py / compound.py).
_OOP_MM = 3.0
_N_SEG = 8

# Layout constants (mm).
_CX = 20.0          # x-centre of the X-guide / x_stage
_Y0 = 5.0           # ground (clamp) y of the X-blades
_ISLAND_W = 4.0     # thin dimension of the y_stage island
# Vertical clearance from the X-blade tips up to where the Y-guide attaches on
# the x_stage east edge — keeps the Y-blades clear of the X-blade tip zone.
_Y_GUIDE_CLEARANCE_MM = 8.0
# Extra island height above the Y-guide span (margin so the x_stage hosts the
# whole Y-guide attachment band with room to spare).
_ISLAND_HEIGHT_MARGIN_MM = 14.0
# y_stage island length wing beyond the Y-guide span.
_Y_STAGE_HEIGHT_MARGIN_MM = 0.0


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


def build_xy_stage(params: dict) -> Composition:
    """Build a serial-kinematic XY flexure stage.

    Params (all optional; defaults pass the manufacturability gate):
      * blade_len_mm : X-blade length (vertical suspension blades). Default 18.0.
      * blade_t_mm   : in-plane blade thickness, both axes. Default 0.5
                       (>= the 0.35 mm wire-EDM floor so it is realizable).
      * x_span_mm    : spacing of the two X-blades (the X-guide span). Default 30.
      * y_span_mm    : spacing of the two Y-blades (the Y-guide span). Default 12.
      * y_blade_len_mm : Y-blade length (horizontal). Default = blade_len_mm.

    Returns a single merged Composition with the X-guide, the x_stage hosting
    the Y-guide, the y_stage, and the four named anchors (mA/mB mounts, drive_x,
    drive_y, xy_out).
    """
    blade_len = float(params.get("blade_len_mm", 18.0))
    t = float(params.get("blade_t_mm", 0.5))
    x_span = float(params.get("x_span_mm", 30.0))
    y_span = float(params.get("y_span_mm", 12.0))
    y_blade_len = float(params.get("y_blade_len_mm", blade_len))

    cx = _CX
    y0 = _Y0
    xL = cx - x_span / 2.0      # left X-blade x
    xR = cx + x_span / 2.0      # right X-blade x
    xtip_y = y0 + blade_len     # X-blade tip (guided-end) y

    # x_stage: a TALL rigid island whose BOTTOM edge sits at the X-blade tips so
    # the X-blade tips meet its bottom corners (no embedding), and whose body
    # extends upward to host the Y-guide above the X-blade zone.
    island_h = y_span + _Y_GUIDE_CLEARANCE_MM + _ISLAND_HEIGHT_MARGIN_MM
    yc = xtip_y + island_h / 2.0   # x_stage centre y

    # Y-guide attachment band on the x_stage east edge, above the X-blade tips.
    east_x = xR
    y_lo = xtip_y + _Y_GUIDE_CLEARANCE_MM
    y_hi = y_lo + y_span

    # Snap points on the x_stage (module-local coords; island centre at (cx, yc)):
    #   xtipL / xtipR — coincide with the X-blade tips (carry the x_stage).
    #   yfixA / yfixB — the Y-blade clamped ends ride here (carried in x).
    snaps = (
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
        extra_snap_points=snaps,
    )

    # Y-blades: horizontal (rot 0, beam along +x), clamped ends on the x_stage
    # east edge, tips reaching the y_stage. They bend in y -> y_stage moves in y.
    yb_lo = _blade("ybA", east_x, y_lo, 0.0, y_blade_len, t)
    yb_hi = _blade("ybB", east_x, y_hi, 0.0, y_blade_len, t)

    # y_stage: a vertical rigid island catching both Y-blade tips at its N/S
    # ports (port_s at y_lo, port_n at y_hi).
    ytip_x = east_x + y_blade_len
    ys_cy = (y_lo + y_hi) / 2.0
    ys_h = y_span + _Y_STAGE_HEIGHT_MARGIN_MM
    y_stage = ModuleInstance(
        instance_id="y_stage",
        module_id="rigid_island",
        x_mm=ytip_x,
        y_mm=ys_cy,
        rotation_deg=0.0,
        parameters={"width_mm": _ISLAND_W, "height_mm": ys_h},
        label="y_stage",
    )

    # X-blades: vertical (rot 90, beam along +y), clamped at ground, tips meeting
    # the x_stage. They bend in x -> x_stage moves in x.
    xb_left = _blade("bA", xL, y0, 90.0, blade_len, t)
    xb_right = _blade("bB", xR, y0, 90.0, blade_len, t)

    # Anchors.
    mounts = (
        Anchor("mA", "mount", xL, y0),
        Anchor("mB", "mount", xR, y0),
    )
    # drive_x on the x_stage west port; drive_y + xy_out on the y_stage east
    # port (one moving platform; the probe reads both axes off xy_out).
    x_port_w = (cx - x_span / 2.0, yc)
    y_port_e = (ytip_x + _ISLAND_W / 2.0, ys_cy)
    drive_x = Anchor(
        "drive_x", "input", x_port_w[0], x_port_w[1],
        force_axis="x", force_n=1.0, max_stroke_mm=0.1,
    )
    drive_y = Anchor(
        "drive_y", "input", y_port_e[0], y_port_e[1],
        force_axis="y", force_n=1.0, max_stroke_mm=0.1,
    )
    xy_out = Anchor(
        "xy_out", "output", y_port_e[0], y_port_e[1],
        motion_axis="x",
    )

    env_w = y_port_e[0] + 15.0
    env_h = yc + island_h / 2.0 + 15.0

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=mounts + (drive_x, drive_y, xy_out),
        modules=(xb_left, xb_right, x_stage, yb_lo, yb_hi, y_stage),
        label="xy_stage",
    )
