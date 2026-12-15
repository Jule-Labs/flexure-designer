"""Stacked mirror-row rectilinear 1-DOF guide (n-RRR-INSPIRED) — parametric template.

NAMING (reviewer F6): this is a stacked MIRROR-ROW double-parallelogram guide built
from mirrored fixed_guided_blades + rigid_link spine segments — it is INSPIRED BY
the coupled n-RRR / QUADRISTAGE family but is NOT that architecture (which needs
RCC/Watt coupler primitives, not yet implemented). "N-row / 4-row" below means row
count, not the paper's stage class; "QUADRI" is used loosely for the 4-row build.


A mirror-symmetric, **parallel-coupled** 1-DOF rectilinear translation stage built
from N stacked mirrored parallelogram rows sharing ONE rigid platform. This is the
n-row generalisation of ``coupled_mirror_guide.py`` (which is the N=2 case): each
extra row adds a mirrored LEFT + RIGHT horizontal ``fixed_guided_blade`` pair whose
second-order parasitic arcs cancel against each other, so the systematic parasitic
stays at machine precision while ABSOLUTE support (lateral / tilt) stiffness rises.
The motif is the cheapest parasitic-cancellation embodiment available with current
primitives (MIRROR symmetry about the motion axis) — no Watt / RCC coupler
primitive exists, so we stack mirrored parallelograms.

Topology (motion_axis="y", blades horizontal), N=4 shown:

    mount_L3 ==bL3== [island row 3] ==bR3== mount_R3
                          | spine3
    mount_L2 ==bL2== [island row 2] ==bR2== mount_R2
                          | spine2
    mount_L1 ==bL1== [island row 1] ==bR1== mount_R1
                          | spine1
    mount_L0 ==bL0== [island row 0] ==bR0== mount_R0

    input  = bottom-row S port (drive +y)
    output = top-row    N port (read  +y)

The platform is N stacked ``rigid_island``s joined by ONE ``rigid_link_straight``
spine segment **per adjacent-island gap** — ``rigid_island`` exposes only 4 ports
(N/E/S/W midpoints), so one island cannot host two side blades per row, and a
single long spine passing THROUGH the intermediate islands would orphan the
interior rows (the connectivity graph snaps joints only at segment endpoints).
Per-gap segments place both endpoints exactly on an island port.

Clean port of ``scripts/experiments/nrrr_multichain_stage.py``
(``build_nrrr_stage``). Source experiment + controller-verified numbers:
``docs/experiments/2026-06-15-nrrr-multichain.md``. N=4 (QUADRI) is the recommended
build: near-square aspect (1.02), +68% absolute support stiffness over the 2-chain
baseline, audit-valid at coupled-FE, parasitic at machine precision.

CAVEAT (carried from the source log): the machine-precision parasitic is for the
*exactly* mirror-symmetric idealized geometry. The topology removes the
**systematic** parasitic; it does NOT remove **tolerance-induced** parasitic — a
real fabricated asymmetry lands it back near the 1e-4 regime the symmetry-break
control shows. The practical win is absolute support stiffness + compactness, not
tolerance immunity.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)

_OOP_MM = 3.0
_N_SEG = 8
DESIGN_STROKE_MM = 0.1

PARAM_KEYS = ("blade_len_mm", "blade_t_mm", "row_pitch_mm", "plate_w_mm", "plate_h_mm")
PARAM_BOUNDS = {
    "blade_len_mm": (14.0, 26.0),
    "blade_t_mm": (0.30, 0.80),
    "row_pitch_mm": (14.0, 24.0),
    "plate_w_mm": (14.0, 26.0),
    "plate_h_mm": (4.0, 10.0),
}

# Best build (2026-06-15): N=4 (QUADRI). Audit-valid at coupled-FE, signed ratio
# 1.0000014 (clean 1:1 guide), parasitic +6.8e-16 mm (machine-precision zero;
# mirror cancellation confirmed by the symmetry-break control, ~2.6e11x jump),
# bending 73.4 MPa. Near-square aspect 1.02 and +68% absolute support stiffness
# over the 2-chain baseline. ``n_chains`` counts the mirrored parallelogram ROWS
# (>=2; 2 reproduces the coupled_mirror_guide baseline).
DEFAULT_PARAMS = {
    "n_chains": 4,
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "row_pitch_mm": 18.0,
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


def build_nrrr_guide(params: dict, motion_axis: str = "y") -> Composition:
    """Mirror-symmetric N-row coupled parallelogram 1-DOF guide, motion in y.

    params (all mm except n_chains):
      n_chains     : number of mirrored parallelogram rows (>=2). Defaults to 4
                     (the recommended QUADRI build) when absent. 2 reproduces the
                     coupled_mirror_guide baseline.
      blade_len_mm : horizontal blade length (mount -> platform side).
      blade_t_mm   : blade thickness.
      row_pitch_mm : center-to-center vertical distance between adjacent rows.
      plate_w_mm   : platform island width.
      plate_h_mm   : each platform island height (< row_pitch_mm so rows don't
                     overlap).

    motion_axis : only "y" is supported (the construction is intrinsically
                  y-driven — horizontal blades, vertical spine). Passing any
                  other value raises ValueError.

    Returns a Composition with 2N mounts + 1 input (drive +y, bottom-island S) +
    1 output (top-island N).
    """
    if motion_axis != "y":
        raise ValueError(
            f"nrrr_guide supports motion_axis='y' only, got {motion_axis!r}")

    n = int(params.get("n_chains", DEFAULT_PARAMS["n_chains"]))
    if n < 2:
        raise ValueError(f"n_chains must be >= 2, got {n}")
    L = float(params["blade_len_mm"])
    t = float(params["blade_t_mm"])
    pitch = float(params["row_pitch_mm"])
    pw = float(params["plate_w_mm"])
    ph = float(params["plate_h_mm"])

    cx = 50.0                 # platform center x
    y0 = 25.0                 # bottom row center y
    row_y = [y0 + i * pitch for i in range(n)]

    # Platform side-port world x positions (island W/E midpoints).
    x_w = cx - pw / 2.0
    x_e = cx + pw / 2.0

    modules: list[ModuleInstance] = []
    anchors: list[Anchor] = []

    # Island rows.
    for i, yc in enumerate(row_y):
        modules.append(_island(f"plate_{i}", cx, yc, pw, ph))

    # Spine: ONE rigid_link_straight per adjacent-island gap. Each segment runs
    # from island_i N port (yc_i + ph/2) up to island_{i+1} S port
    # (yc_{i+1} - ph/2), so BOTH segment endpoints coincide exactly with an
    # island port and the connectivity graph snaps a real joint there. A single
    # long spine passing THROUGH the intermediate islands does NOT create those
    # interior joints (graph snaps only at endpoints) and also reports a
    # body/spine crossing — hence per-gap segments.
    for i in range(n - 1):
        seg_y0 = row_y[i] + ph / 2.0
        seg_len = (row_y[i + 1] - ph / 2.0) - seg_y0
        modules.append(_link(f"spine{i}", cx, seg_y0, 90.0, seg_len))

    # Mirrored blade pairs per row.
    # Left blade runs +x from mount (x_w - L, yc) to platform W port: rot 0.
    # Right blade runs -x from mount (x_e + L, yc) to platform E port: rot 180.
    for i, yc in enumerate(row_y):
        mL = (x_w - L, yc)
        mR = (x_e + L, yc)
        modules.append(_blade(f"bL{i}", mL[0], mL[1], 0.0, L, t))
        modules.append(_blade(f"bR{i}", mR[0], mR[1], 180.0, L, t))
        anchors.append(Anchor(f"mL{i}", "mount", mL[0], mL[1]))
        anchors.append(Anchor(f"mR{i}", "mount", mR[0], mR[1]))

    # Input / output couple to the platform free faces.
    in_pos = (cx, row_y[0] - ph / 2.0)    # bottom island S midpoint
    out_pos = (cx, row_y[-1] + ph / 2.0)  # top island N midpoint
    anchors.append(Anchor("drive", "input", in_pos[0], in_pos[1],
                          force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"))
    anchors.append(Anchor("readout", "output", out_pos[0], out_pos[1], motion_axis="y"))

    env_w = 2 * (L + pw) + 60.0
    env_h = (n - 1) * pitch + 2 * ph + 60.0
    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=tuple(anchors),
        modules=tuple(modules),
        label=f"coupled {n}-row parallelogram guide (mirror)",
    )
