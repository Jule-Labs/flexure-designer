"""Coupled multi-chain rectilinear stage — experiment scratch.

Novelty target (vs compound_parallelogram, which is a SERIES nest): PARALLEL
coupling of two mirrored parallelogram chains that share ONE platform, so the
second-order parasitic arc of each chain cancels against its mirror.

Inspired by the coupled n-RRR / WATT-QUADRISTAGE family
(references/NRRR_RECTILINEAR_STAGE_ARCHITECTURE_NOTES.md). We do NOT encode the
RCC/Watt coupler primitives (no such primitives exist); we exploit the cheapest
parasitic-cancellation motif available with current primitives: MIRROR SYMMETRY
of left/right parallelogram chains about the motion axis.

Platform port constraint: rigid_island has only 4 ports (N/E/S/W midpoints), so a
single island cannot host two blades per side. The platform is therefore built
from TWO stacked islands joined N-to-S, exposing upper-W/E and lower-W/E for the
four side blades.

Topology (motion_axis = y, blades horizontal):

         mount_TL ===blade=== [upper island] ===blade=== mount_TR
                                    | (N-S join)
         mount_BL ===blade=== [lower island] ===blade=== mount_BR

  Left chain (TL+BL blades) is a parallelogram: its arc pulls the platform +x.
  Right chain (TR+BR blades) is the mirror: its arc pulls -x. They cancel.
  Push the platform in +y (input on the lower island N port region) -> 1:1 guide.
"""
from __future__ import annotations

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


def build_coupled_chain_stage(params: dict) -> Composition:
    """Mirror-symmetric double-parallelogram, motion in y.

    params:
      blade_len_mm   : horizontal blade length (mount -> platform side).
      blade_t_mm     : blade thickness.
      span_mm        : center-to-center vertical distance between the two
                       parallelogram rows (i.e. between upper and lower islands).
      plate_w_mm     : platform island width.
      plate_h_mm     : each platform island height.
    """
    L = float(params["blade_len_mm"])
    t = float(params["blade_t_mm"])
    span = float(params["span_mm"])
    pw = float(params["plate_w_mm"])
    ph = float(params["plate_h_mm"])

    cx = 40.0                       # platform center x
    y_lo = 20.0                     # lower island center y
    y_hi = y_lo + span              # upper island center y (islands joined N-S only if span == (ph_lo/2+ph_hi/2); else gap)

    # Platform side-port world x positions (island W/E midpoints).
    x_w = cx - pw / 2.0
    x_e = cx + pw / 2.0

    # Mounts sit at the OUTER end of each horizontal blade.
    # Left blades run +x from mount to platform W port: mount at (x_w - L, y), blade rot 0.
    # Right blades run -x from mount to platform E port: mount at (x_e + L, y), blade rot 180.
    mTL = (x_w - L, y_hi)
    mBL = (x_w - L, y_lo)
    mTR = (x_e + L, y_hi)
    mBR = (x_e + L, y_lo)

    # Vertical rigid spine joins the two islands (lower-N <-> upper-S) so the
    # whole platform is ONE rigid body. Spine length = gap between the ports.
    spine_y0 = y_lo + ph / 2.0          # lower island N port
    spine_len = (y_hi - ph / 2.0) - spine_y0  # to upper island S port

    # Input/output couple to the platform. Use upper island N port for output
    # and lower island S port for input (both free side of the platform body).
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
        label="coupled double-parallelogram (mirror)",
    )


# Best build (2026-06-15): all variants are audit-valid, but this one has the
# best aspect (1.94) at low stress (73 MPa). Parasitic ~5e-16 mm (machine zero;
# mirror-cancellation confirmed by the symmetry-break control — see report).
DEFAULT_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 24.0,
    "plate_w_mm": 20.0,
    "plate_h_mm": 7.0,
}


if __name__ == "__main__":
    from flexure_designer_gen3.builder.manufacturability_gate import gate_cheap_geometry
    from flexure_designer_gen3.builder.audit import audit_composition
    from flexure_designer_gen3.builder.reference_likeness import reference_likeness

    comp = build_coupled_chain_stage(DEFAULT_PARAMS)
    fails = gate_cheap_geometry(comp)
    bad = [f for f in fails if f.severity in ("fail", "error")]
    print("GATE failures (fail/error):")
    for f in fails:
        print(f"  [{f.severity}] {f.check_id}: {f.message}  ids={f.offending_ids}")
    if not bad:
        r = audit_composition(comp)
        print("AUDIT badge:", r.badge)
        print("  converged:", r.coupled_converged)
        print("  signed_ratio:", r.coupled_signed_ratio)
        print("  parasitic_mm:", r.coupled_parasitic_mm)
        print("  failure_reason:", r.coupled_failure_reason)
        print("  max_bending_mpa:", r.max_bending_stress_mpa)
        rl = reference_likeness(comp)
        print("  bbox_aspect:", rl["bbox_aspect"], "wraps_output:", rl["wraps_output"])
