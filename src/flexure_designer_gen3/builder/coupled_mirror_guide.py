"""Coupled mirror double-parallelogram 1-DOF guide — production parametric template.

A mirror-symmetric, **parallel-coupled** 1-DOF rectilinear translation stage. Two
parallelogram chains (left + right) share ONE platform; each chain's second-order
parasitic arc cancels against its mirror. This is the parasitic-cancellation motif
of the coupled n-RRR / WATT family expressed entirely with EXISTING primitives —
NO new primitive was needed. It is the first *parallel-coupled* template (distinct
from the SERIES nest `compound_parallelogram` in compound.py).

Topology (motion_axis="y", blades horizontal):

   mount_TL ==bTL== [upper island] ==bTR== mount_TR
                         | (rigid spine, N-S)
   mount_BL ==bBL== [lower island] ==bBR== mount_BR
   input = lower-island S port (drive +y) ; output = upper-island N port

The platform is TWO stacked ``rigid_island``s joined N-to-S by a
``rigid_link_straight`` spine — the workaround for the constraint that
``rigid_island`` exposes only 4 ports (N/E/S/W midpoints), so one island cannot
host two side blades per row. Four horizontal ``fixed_guided_blade``s form the two
mirrored parallelograms.

Clean port of ``scripts/experiments/coupled_chain_stage.py``
(``build_coupled_chain_stage``). Source experiment + controller-verified numbers:
``docs/experiments/2026-06-15-coupled-mirror-parallelogram-stage.md``.

CAVEAT (carried from the source log): the machine-precision parasitic is for the
*exactly* mirror-symmetric idealized geometry. The topology removes the
**systematic** parasitic; it does NOT remove **tolerance-induced** parasitic — a
real fabricated asymmetry lands it back near the 1e-4 regime the symmetry-break
control shows. The practical win over ``compound_parallelogram`` therefore depends
on build symmetry/tolerance, not on topology alone.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)

_OOP_MM = 3.0
_N_SEG = 8
DESIGN_STROKE_MM = 0.1

PARAM_KEYS = ("blade_len_mm", "blade_t_mm", "span_mm", "plate_w_mm", "plate_h_mm")
PARAM_BOUNDS = {
    "blade_len_mm": (12.0, 30.0),
    "blade_t_mm": (0.30, 1.00),
    "span_mm": (14.0, 34.0),
    "plate_w_mm": (14.0, 28.0),
    "plate_h_mm": (4.0, 10.0),
}

# Best build (2026-06-15): all swept variants are audit-valid, but this one has
# the best aspect (1.94) at low stress (73 MPa). Parasitic ~5e-16 mm
# (machine-precision zero; mirror cancellation confirmed by the symmetry-break
# control). Coupled signed ratio 1.0000004 (clean 1:1 guide).
DEFAULT_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 24.0,
    "plate_w_mm": 20.0,
    "plate_h_mm": 7.0,
}


def _blade(iid, x, y, rot, L, t):
    return ModuleInstance(
        instance_id=iid, module_id="fixed_guided_blade", x_mm=x, y_mm=y,
        rotation_deg=rot,
        parameters={"length_mm": L, "thickness_mm": t,
                    "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG},
        label=iid)


def _island(iid, x, y, w, h):
    return ModuleInstance(
        instance_id=iid, module_id="rigid_island", x_mm=x, y_mm=y,
        rotation_deg=0.0, parameters={"width_mm": w, "height_mm": h}, label=iid)


def _link(iid, x, y, rot, L, w=4.0):
    return ModuleInstance(
        instance_id=iid, module_id="rigid_link_straight", x_mm=x, y_mm=y,
        rotation_deg=rot, parameters={"length_mm": L, "link_width_mm": w}, label=iid)


def build_coupled_mirror_guide(params: dict, motion_axis: str = "y") -> Composition:
    """Mirror-symmetric double-parallelogram 1-DOF guide.

    params (all mm):
      blade_len_mm : horizontal blade length (mount -> platform side).
      blade_t_mm   : blade thickness.
      span_mm      : center-to-center vertical distance between the two
                     parallelogram rows (between the upper and lower islands).
      plate_w_mm   : platform island width.
      plate_h_mm   : each platform island height.

    motion_axis : only "y" is supported (the construction is intrinsically
                  y-driven — horizontal blades, vertical spine). Passing any
                  other value raises ValueError.

    Returns a Composition with 4 mounts + 1 input (drive +y, lower-island S) +
    1 output (upper-island N).
    """
    if motion_axis != "y":
        raise ValueError(
            f"coupled_mirror_guide supports motion_axis='y' only, got {motion_axis!r}")

    L = float(params["blade_len_mm"])
    t = float(params["blade_t_mm"])
    span = float(params["span_mm"])
    pw = float(params["plate_w_mm"])
    ph = float(params["plate_h_mm"])

    cx = 40.0                       # platform center x
    y_lo = 20.0                     # lower island center y
    y_hi = y_lo + span              # upper island center y

    # Platform side-port world x positions (island W/E midpoints).
    x_w = cx - pw / 2.0
    x_e = cx + pw / 2.0

    # Mounts sit at the OUTER end of each horizontal blade.
    # Left blades run +x from mount to platform W port: mount at (x_w - L, y), rot 0.
    # Right blades run -x from mount to platform E port: mount at (x_e + L, y), rot 180.
    mTL = (x_w - L, y_hi)
    mBL = (x_w - L, y_lo)
    mTR = (x_e + L, y_hi)
    mBR = (x_e + L, y_lo)

    # Vertical rigid spine joins the two islands (lower-N <-> upper-S) so the
    # whole platform is ONE rigid body. Spine length = gap between the ports.
    spine_y0 = y_lo + ph / 2.0                 # lower island N port
    spine_len = (y_hi - ph / 2.0) - spine_y0   # to upper island S port

    # Input/output couple to the platform. Upper island N port = output, lower
    # island S port = input (both on the free side of the platform body).
    out_pos = (cx, y_hi + ph / 2.0)   # upper island N midpoint
    in_pos = (cx, y_lo - ph / 2.0)    # lower island S midpoint

    modules = (
        _island("plate_lo", cx, y_lo, pw, ph),
        _island("plate_hi", cx, y_hi, pw, ph),
        _link("spine", cx, spine_y0, 90.0, spine_len),
        _blade("bTL", mTL[0], mTL[1], 0.0, L, t),
        _blade("bBL", mBL[0], mBL[1], 0.0, L, t),
        _blade("bTR", mTR[0], mTR[1], 180.0, L, t),
        _blade("bBR", mBR[0], mBR[1], 180.0, L, t),
    )

    anchors = (
        Anchor("mTL", "mount", mTL[0], mTL[1]),
        Anchor("mBL", "mount", mBL[0], mBL[1]),
        Anchor("mTR", "mount", mTR[0], mTR[1]),
        Anchor("mBR", "mount", mBR[0], mBR[1]),
        Anchor("drive", "input", in_pos[0], in_pos[1],
               force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
        Anchor("readout", "output", out_pos[0], out_pos[1], motion_axis="y"),
    )

    env_w = 2 * (L + pw) + 40.0
    env_h = span + 2 * ph + 40.0
    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=anchors,
        modules=modules,
        label="coupled mirror double-parallelogram guide",
    )
