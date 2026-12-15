"""Rotary (theta) flexure stage builder — tangential-blade rotary bearing.

build_rotary_stage(params) assembles an in-plane rotary stage: a central rigid
platform that ROTATES about its own centre (about z) while being constrained
against x/y translation.  The platform is a square ``rigid_island`` suspended by
N (3 or 4) thin ``fixed_guided_blade``s arranged like TANGENTIAL spokes around
the rim.  Each blade is clamped to ground at its OUTER (fixed) end and joins the
platform rim at its INNER (guided) end, oriented TANGENT to the rim at that
point.  A tangential blade bends circumferentially (allowing the platform to
rotate) while staying stiff radially (resisting x/y translation): a classic
3- or 4-fold-symmetric tangential-blade rotary flexure bearing.

Geometry idiom mirrors recipes.build_guide / xy_stage / coupled_mirror_guide:
blades are ``fixed_guided_blade`` instances (local origin at the clamped
fixed_end, beam along +x, rotated into place); the platform is a ``rigid_island``
with ``extra_snap_points`` placed on the rim so each blade's guided_end coincides
with a snap point (geometric-coincidence connectivity).

A blade placed at fixed point F with rotation rho has guided_end at
F + L*(cos rho, sin rho).  For a rim point P at angle phi from centre the
TANGENT direction (CCW) is (-sin phi, cos phi); we run the blade along that
tangent so rho = phi + 90 deg and F = P - L*(cos rho, sin rho) = P - L*tangent.
The blade therefore lies tangent to the rim, clamped at the outer end F (a ground
mount) and welded at P (the inner end on the platform).

Anchors (exact ids per the rotary probe contract):
  * m0..m{N-1} (mount) — the N blade clamped (outer) ends, grounded.
  * drive (input, force_axis="x") — top-of-rim point; a +x force there is a
    tangential drive (approximate torque about the centre).
  * rim_right (output, motion_axis="y") — platform rim point at +x (east).
  * rim_left  (output, motion_axis="y") — platform rim point at -x (west).
  * center    (output, motion_axis="x") — platform centroid (parasitic probe).

The controller's probe computes theta ~ (uy(rim_right) - uy(rim_left)) /
(x_right - x_left) and reads parasitic translation off ``center``; rim_right /
rim_left / center are placed on the platform at known +-x / centroid positions.

Validated against the manufacturability gate (gate_manufacturability) and the
realized-FEA geometry acquisition (_acquire_manufacturable_geometry):
build_rotary_stage({}) passes both with no fail/error-severity findings.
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
# builder recipes (recipes.py / xy_stage.py / coupled_mirror_guide.py).
_OOP_MM = 3.0
_N_SEG = 8

# World centre of the platform.  Offset comfortably from the origin so every
# tangential mount lands at a positive coordinate inside the envelope.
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


def build_rotary_stage(params: dict) -> Composition:
    """Build a tangential-blade rotary (theta) flexure stage.

    Params (all optional; defaults pass the manufacturability gate):
      * platform_r_mm : platform half-size / rim radius. Default 12.0.
      * blade_len_mm  : tangential blade length. Default 14.0.
      * blade_t_mm    : in-plane blade thickness. Default 0.5
                        (>= the wire-EDM floor so it is realizable).
      * n_blades      : number of tangential blades, 3 or 4. Default 4.

    Returns a single merged Composition with the platform, N tangential blades,
    the N ground mounts (m0..), and the named drive / rim_right / rim_left /
    center anchors.
    """
    r = float(params.get("platform_r_mm", 12.0))
    L = float(params.get("blade_len_mm", 14.0))
    t = float(params.get("blade_t_mm", 0.5))
    n = int(params.get("n_blades", 4))
    if n not in (3, 4):
        raise ValueError(f"n_blades must be 3 or 4, got {n}")

    cx, cy = _CX, _CY

    # Platform: a square rigid island, half-size r (so its edge midpoints sit at
    # radius r along the axes; its CORNERS sit at radius r*sqrt(2) along the
    # diagonals).  We attach the tangential blades at the CORNERS: the tangent to
    # the rim at a corner points cleanly AWAY from both adjacent edges, so a
    # tangential blade leaves the square body immediately and never lies along an
    # edge (an edge-midpoint attach would run the blade flat against the edge and
    # overlap it for its whole length).
    side = 2.0 * r
    corner_r = r * math.sqrt(2.0)

    # Blade attach angles: the N corner directions, offset by 45 deg for n=4 so
    # they land on the actual square corners (45/135/225/315).  For n=3 three
    # tangential blades at 120 deg spacing (also corner-radius seated) suffice.
    if n == 4:
        angles = [math.radians(45.0 + 90.0 * k) for k in range(4)]
    else:  # n == 3
        angles = [math.radians(90.0 + 120.0 * k) for k in range(3)]

    snaps = []
    blades = []
    mounts = []
    for k, phi in enumerate(angles):
        # Rim attach point P on the platform corner.
        px = cx + corner_r * math.cos(phi)
        py = cy + corner_r * math.sin(phi)
        # Tangent (CCW) direction at P.
        tx, ty = -math.sin(phi), math.cos(phi)
        rho = math.degrees(phi) + 90.0  # blade points along +tangent
        # Mount (clamped fixed_end) is L back along the tangent from P.
        fx = px - L * tx
        fy = py - L * ty
        snaps.append({
            "id": f"rim{k}",
            "local_x_mm": px - cx,
            "local_y_mm": py - cy,
        })
        blades.append(_blade(f"blade{k}", fx, fy, rho, L, t))
        mounts.append(Anchor(f"m{k}", "mount", fx, fy))

    # Named-anchor snap points on the platform body so the drive / rim / center
    # output anchors are each coincident with a real platform port (required by
    # the audit's deformation solve — an output anchor must read a port).
    snaps.extend([
        {"id": "p_center", "local_x_mm": 0.0, "local_y_mm": 0.0},
        {"id": "p_right", "local_x_mm": r, "local_y_mm": 0.0},
        {"id": "p_left", "local_x_mm": -r, "local_y_mm": 0.0},
        {"id": "p_top", "local_x_mm": 0.0, "local_y_mm": r},
    ])

    platform = ModuleInstance(
        instance_id="platform",
        module_id="rigid_island",
        x_mm=cx,
        y_mm=cy,
        rotation_deg=0.0,
        parameters={"width_mm": side, "height_mm": side},
        label="platform",
        extra_snap_points=tuple(snaps),
    )

    # Named anchors on the platform (each on a platform snap point above).
    # drive: top of the rim, +x force == tangential torque about the centre.
    drive = Anchor(
        "drive", "input", cx, cy + r,
        force_axis="x", force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM,
    )
    rim_right = Anchor("rim_right", "output", cx + r, cy, motion_axis="y")
    rim_left = Anchor("rim_left", "output", cx - r, cy, motion_axis="y")
    center = Anchor("center", "output", cx, cy, motion_axis="x")

    # Envelope generously covers the tangential mounts (which reach ~corner_r + L
    # from the centre along the tangents).
    reach = corner_r + L + 15.0
    env_w = cx + reach
    env_h = cy + reach

    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=tuple(mounts) + (drive, rim_right, rim_left, center),
        modules=tuple(blades) + (platform,),
        label="rotary_stage",
    )
