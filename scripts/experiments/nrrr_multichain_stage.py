"""Coupled N-chain (TRIO / QUADRI) rectilinear stage — experiment scratch.

Pushes the controller-verified 2-chain mirror double-parallelogram stage
(`scripts/experiments/coupled_chain_stage.py`, parasitic ~5e-16 by mirror
cancellation) toward MORE coupled parallelogram chains, in the spirit of the
coupled n-RRR rectilinear-stage family (TRIOSTAGE / QUADRISTAGE) described in
`references/NRRR_RECTILINEAR_STAGE_ARCHITECTURE_NOTES.md`.

Goal: keep the machine-precision parasitic of the mirror motif while raising
SUPPORT (lateral / tilt) stiffness by stacking more mirrored parallelogram rows
that all share one rigid platform.

Topology (motion_axis = y, blades horizontal). With N rows the platform is N
stacked `rigid_island`s joined by ONE vertical `rigid_link_straight` spine (each
island exposes only N/E/S/W midpoint ports, so one island cannot host >1 blade
per side — the 2-chain build discovered this; we generalise its two-island idiom
to N islands). Each row carries a mirrored LEFT + RIGHT horizontal
`fixed_guided_blade` pair. The N left blades are mutually parallel and arc the
platform +x; the N right blades mirror them and arc −x; the arcs cancel ->
1:1 guide with near-zero systematic parasitic, and the extra rows add lateral /
tilt restraint (support stiffness).

    mount_L4 ==bL4== [island row 4] ==bR4== mount_R4
                           | spine
    mount_L3 ==bL3== [island row 3] ==bR3== mount_R3
                           | spine
    mount_L2 ==bL2== [island row 2] ==bR2== mount_R2
                           | spine
    mount_L1 ==bL1== [island row 1] ==bR1== mount_R1

    input  = bottom-row S port (drive +y)
    output = top-row    N port (read  +y)

"N-chain" here counts the mirrored parallelogram ROWS (each row = one L + one R
blade). N=2 reproduces the baseline; N=3 = TRIO-like; N=4 = QUADRI-like. This is
the cheapest parasitic-cancellation embodiment available with current primitives
(MIRROR symmetry about the motion axis); we do NOT encode RCC / Watt coupler
primitives (none exist).
"""
from __future__ import annotations

from dataclasses import replace

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)

_OOP_MM = 3.0
_N_SEG = 8
DESIGN_STROKE_MM = 0.1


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


def build_nrrr_stage(params: dict) -> Composition:
    """Mirror-symmetric N-row coupled parallelogram stage, motion in y.

    params:
      n_chains       : number of mirrored rows (>=2). 2 reproduces baseline.
      blade_len_mm   : horizontal blade length (mount -> platform side).
      blade_t_mm     : blade thickness.
      row_pitch_mm   : center-to-center vertical distance between adjacent rows.
      plate_w_mm     : platform island width.
      plate_h_mm     : each platform island height (< row_pitch_mm so rows don't overlap).
    """
    n = int(params["n_chains"])
    assert n >= 2, "need at least 2 rows"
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
        label=f"coupled {n}-row parallelogram stage (mirror)",
    )


# Best build — see docs/experiments/2026-06-15-nrrr-multichain.md for the sweep.
DEFAULT_PARAMS = {
    "n_chains": 4,
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "row_pitch_mm": 18.0,
    "plate_w_mm": 20.0,
    "plate_h_mm": 7.0,
}


# ---------------------------------------------------------------------------
# Stiffness proxy (linear small-displacement probe).
# ---------------------------------------------------------------------------

def stiffness_proxies(comp: Composition) -> dict:
    """Linear-frame stiffness probe at the neutral configuration.

    Returns primary-axis (drive y), support (lateral x at the platform), and
    their ratio. Support/primary ratio is the literature support-stiffness
    figure of merit (higher = stiffer guide for the same compliance).
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    lo = lower_composition_to_model(comp)
    m = lo.model
    in_node, _ = lo.input_dof
    out_node, _ = lo.output_dof
    ms = list(getattr(m, "pivot_moment_springs", ()) or ())
    fixed = list(lo.fixed_dofs)

    rp = solve_linear_frame(m, loads={in_node: (0.0, 1.0, 0.0)},
                            fixed_dofs=fixed, moment_springs=ms)
    uy = rp.displacements_mm[rp.dof_map[in_node][1]]
    k_primary = 1.0 / uy if uy else float("inf")

    rs = solve_linear_frame(m, loads={out_node: (1.0, 0.0, 0.0)},
                            fixed_dofs=fixed, moment_springs=ms)
    ux = rs.displacements_mm[rs.dof_map[out_node][0]]
    k_support = 1.0 / ux if ux else float("inf")

    return {
        "k_primary_n_per_mm": k_primary,
        "k_support_n_per_mm": k_support,
        "support_over_primary": (k_support / k_primary) if k_primary else float("inf"),
    }


def _audit_one(comp):
    from flexure_designer_gen3.builder.manufacturability_gate import gate_cheap_geometry
    from flexure_designer_gen3.builder.audit import audit_composition
    from flexure_designer_gen3.builder.reference_likeness import reference_likeness

    fails = [f for f in gate_cheap_geometry(comp) if f.severity in ("fail", "error")]
    r = audit_composition(comp)
    rl = reference_likeness(comp)
    try:
        st = stiffness_proxies(comp)
    except Exception as e:  # pragma: no cover - diagnostic path
        st = {"error": repr(e)}
    return fails, r, rl, st


if __name__ == "__main__":
    for n in (2, 3, 4):
        p = dict(DEFAULT_PARAMS, n_chains=n)
        comp = build_nrrr_stage(p)
        fails, r, rl, st = _audit_one(comp)
        print(f"=== N={n} ===")
        print("  gate fail/error:", [(f.check_id, f.message) for f in fails])
        print("  badge:", r.badge, "converged:", r.coupled_converged)
        print("  signed_ratio:", r.coupled_signed_ratio)
        print("  parasitic_mm:", r.coupled_parasitic_mm)
        print("  bending_mpa:", r.max_bending_stress_mpa)
        print("  aspect:", rl["bbox_aspect"], "wraps:", rl["wraps_output"])
        print("  stiffness:", st)
