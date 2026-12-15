"""T1 compact folded guide — the user's printed-design motif as a production template.

A mirror-symmetric, **folded** 1:1 y-guide distilled from the user's 3D-printed
part (``flexure_composition-3.json`` — 80.8×79.7 mm, gate-VALID, working). A
central output pad sits between two thin vertical "spine" islands. Horizontal
blade PAIRS (top + bottom) fold the central pad to each spine; another blade pair
grounds each spine to fixed mounts. The whole thing is mirror-symmetric about the
vertical (y) motion axis, so each side's second-order parasitic arc cancels
against its mirror → a COMPACT, FOLDED 1:1 y-guide rather than a long linear chain.

This is the parasitic-cancellation motif expressed entirely with EXISTING
primitives — NO new primitive was needed. It is distinct from the parallel-coupled
``coupled_mirror_guide`` (a double-parallelogram) and the SERIES nest
``compound_parallelogram`` in ``compound.py``: T1 *folds* the guide compactly.

Primitive port constraint honored: ``rigid_island`` exposes only 4 ports (N/E/S/W
midpoints), so a single island cannot host two side blades per row. The pad and
each spine are therefore each built from **two stacked islands joined N-to-S by a
vertical ``rigid_link_straight`` spine**, exposing upper/lower W/E ports for the
four fold blades and the mount blades. Construction idiom from
``scripts/experiments/coupled_chain_stage.py`` and ``builder/compound.py``.

Topology (motion_axis="y"; all blades horizontal; mirror-symmetric in x):

  mL_up =blade= [spineL_up] =blade= [pad_up] =blade= [spineR_up] =blade= mR_up
                    |spineL link        | pad spine    |spineR link
  mL_lo =blade= [spineL_lo] =blade= [pad_lo] =blade= [spineR_lo] =blade= mR_lo

  Drive the pad in +y (input on pad_lo S port); read out in +y (output on
  pad_up N port). 8 blades (4 fold + 4 mount), 6 islands, 3 spine links, 4 mounts.

Clean port of ``scripts/experiments/t1_printed_motif.py``
(``build_t1_folded_guide``). Source experiment + controller-verified numbers:
``docs/experiments/2026-06-15-t1-printed-motif.md``.

CAVEAT (carried from the source log): the machine-precision parasitic is for the
*exactly* mirror-symmetric idealized geometry. The topology removes the
**systematic** parasitic; it does NOT remove **tolerance-induced** parasitic — a
real fabricated asymmetry lands it back near the 1e-4 regime a symmetry break
would show. The practical win depends on build symmetry/tolerance, not topology
alone.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)

_OOP_MM = 3.0
_N_SEG = 8
DESIGN_STROKE_MM = 0.1

PARAM_KEYS = (
    "blade_len_mm",      # horizontal blade length (mount<->spine, spine<->pad)
    "blade_t_mm",        # blade in-plane thickness
    "row_span_mm",       # vertical center-to-center between the upper and lower rows
    "pad_w_mm",          # central output-pad island width
    "spine_w_mm",        # thin side-spine island width
    "island_h_mm",       # height of every island (upper/lower rows are this tall)
)

# Bounds chosen around the printed reference's feature scale, RESTRICTED to the
# COMPACT BASIN so uniform random sampling stays compact (aspect ≤ ~1.7 most of
# the time) WITHOUT needing an explicit aspect objective.
#
# The source experiment (docs/experiments/2026-06-15-t1-printed-motif.md, caveat 1)
# sampled `blade_len_mm` uniformly to a loose 20 mm upper bound and the sweep
# skewed WIDE (median aspect 2.62; only 4/50 ≤2.0) because two blade-lengths stack
# on each arm — so `blade_len_mm` is restricted here to roughly the default (9 mm)
# ±40%, i.e. ~6-14 mm.
#
# A controller-verified follow-up found that once blade_len is fixed, the central
# pad width `pad_w_mm` becomes the *co-dominant* width driver (every sample with
# pad_w ≳ 24 mm lands aspect ≳ 2), and a small `row_span_mm` (the height) makes it
# worse. So the basin restriction also pulls `pad_w_mm`, `row_span_mm`, `spine_w_mm`
# and `island_h_mm` toward the default operating point. With these bounds a seeded
# 30-sample sweep is ≥96% audit-valid and a healthy fraction (≥40%) lands aspect
# ≤ 1.7. NSGA-II with a footprint objective can still explore wider layouts.
PARAM_BOUNDS = {
    "blade_len_mm": (6.0, 14.0),     # compact basin (default 9 ±~40%); dominant width driver
    "blade_t_mm": (0.30, 0.80),
    "row_span_mm": (26.0, 34.0),     # the height; kept ≥26 so aspect stays compact
    "pad_w_mm": (14.0, 22.0),        # co-dominant width driver once blade_len is fixed
    "spine_w_mm": (5.0, 9.0),
    "island_h_mm": (8.0, 14.0),
}

# Default params near the printed reference's feature scale; the compact-basin
# operating point (bbox aspect 1.45, signed ratio 1.0000, parasitic ~-1.9e-15 mm).
DEFAULT_PARAMS = {
    "blade_len_mm": 9.0,
    "blade_t_mm": 0.5,
    "row_span_mm": 32.0,
    "pad_w_mm": 16.0,
    "spine_w_mm": 6.0,
    "island_h_mm": 12.0,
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


def build_t1_folded_guide(params: dict, motion_axis: str = "y") -> Composition:
    """Compact mirror-symmetric folded 1:1 y-guide (the printed motif).

    params (all mm):
      blade_len_mm : horizontal blade length (mount<->spine and spine<->pad).
      blade_t_mm   : blade in-plane thickness.
      row_span_mm  : vertical center-to-center between the upper and lower rows.
      pad_w_mm     : central output-pad island width.
      spine_w_mm   : thin side-spine island width.
      island_h_mm  : height of every island.

    motion_axis : only "y" is supported (the construction is intrinsically
                  y-driven — horizontal blades, vertical spines). Any other value
                  raises ValueError.

    Returns a Composition with 4 mounts + 1 input (drive +y, pad lower S) +
    1 output (pad upper N). Raises ValueError on a degenerate geometry (row span
    too small for the island height to leave a positive spine link).
    """
    if motion_axis != "y":
        raise ValueError(
            f"t1_folded_guide supports motion_axis='y' only, got {motion_axis!r}")

    L = float(params["blade_len_mm"])
    t = float(params["blade_t_mm"])
    span = float(params["row_span_mm"])
    pad_w = float(params["pad_w_mm"])
    spine_w = float(params["spine_w_mm"])
    ih = float(params["island_h_mm"])

    # Geometric sanity: the upper/lower rows must not overlap, and a spine link
    # must be a positive length between the two island inner edges.
    spine_link_len = span - ih
    if spine_link_len <= 1.0:
        raise ValueError(
            f"row_span {span} too small for island_h {ih} "
            f"(spine link would be {spine_link_len:.2f} mm <= 1)")

    # Place cx so the leftmost mount keeps a fixed positive margin from the
    # origin (the left arm reaches pad_w/2 + L + spine_w + L outward from cx).
    half_span = pad_w / 2.0 + L + spine_w + L
    margin = 20.0
    cx = half_span + margin
    y_lo = 25.0
    y_hi = y_lo + span

    # ---- central output pad: two stacked islands joined N-S ----
    pad_up = _island("pad_up", cx, y_hi, pad_w, ih)
    pad_lo = _island("pad_lo", cx, y_lo, pad_w, ih)
    pad_spine = _link("pad_spine", cx, y_lo + ih / 2.0, 90.0, spine_link_len)

    # ---- side spine islands (left/right), each two stacked islands joined N-S ----
    # A fold blade of length L spans from each spine's inner port to the pad's
    # side port, so the spine center sits one blade-length + half-widths outward.
    spineR_cx = cx + pad_w / 2.0 + L + spine_w / 2.0
    spineL_cx = cx - pad_w / 2.0 - L - spine_w / 2.0

    spineR_up = _island("spineR_up", spineR_cx, y_hi, spine_w, ih)
    spineR_lo = _island("spineR_lo", spineR_cx, y_lo, spine_w, ih)
    spineR_link = _link("spineR_link", spineR_cx, y_lo + ih / 2.0, 90.0, spine_link_len)
    spineL_up = _island("spineL_up", spineL_cx, y_hi, spine_w, ih)
    spineL_lo = _island("spineL_lo", spineL_cx, y_lo, spine_w, ih)
    spineL_link = _link("spineL_link", spineL_cx, y_lo + ih / 2.0, 90.0, spine_link_len)

    # ---- fold blades: spine inner port <-> pad side port (4 of them) ----
    spineR_inner = spineR_cx - spine_w / 2.0
    spineL_inner = spineL_cx + spine_w / 2.0

    fold_Ru = _blade("fold_Ru", spineR_inner, y_hi, 180.0, L, t)
    fold_Rl = _blade("fold_Rl", spineR_inner, y_lo, 180.0, L, t)
    fold_Lu = _blade("fold_Lu", spineL_inner, y_hi, 0.0, L, t)
    fold_Ll = _blade("fold_Ll", spineL_inner, y_lo, 0.0, L, t)

    # ---- mount blades: outer mount <-> spine outer port (4 of them) ----
    spineR_outer = spineR_cx + spine_w / 2.0
    spineL_outer = spineL_cx - spine_w / 2.0
    mR_up_x = spineR_outer + L
    mR_lo_x = spineR_outer + L
    mL_up_x = spineL_outer - L
    mL_lo_x = spineL_outer - L

    mount_Ru = _blade("mount_Ru", mR_up_x, y_hi, 180.0, L, t)
    mount_Rl = _blade("mount_Rl", mR_lo_x, y_lo, 180.0, L, t)
    mount_Lu = _blade("mount_Lu", mL_up_x, y_hi, 0.0, L, t)
    mount_Ll = _blade("mount_Ll", mL_lo_x, y_lo, 0.0, L, t)

    modules = (
        pad_up, pad_lo, pad_spine,
        spineR_up, spineR_lo, spineR_link,
        spineL_up, spineL_lo, spineL_link,
        fold_Ru, fold_Rl, fold_Lu, fold_Ll,
        mount_Ru, mount_Rl, mount_Lu, mount_Ll,
    )

    # Input on pad_lo S port, output on pad_up N port -> pure y readout of the pad.
    in_pos = (cx, y_lo - ih / 2.0)
    out_pos = (cx, y_hi + ih / 2.0)

    anchors = (
        Anchor("mTL", "mount", mL_up_x, y_hi),
        Anchor("mBL", "mount", mL_lo_x, y_lo),
        Anchor("mTR", "mount", mR_up_x, y_hi),
        Anchor("mBR", "mount", mR_lo_x, y_lo),
        Anchor("drive", "input", in_pos[0], in_pos[1],
               force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
        Anchor("readout", "output", out_pos[0], out_pos[1], motion_axis="y"),
    )

    # Envelope-placement fix (source log, "the one bug"): the EnvelopeRect is
    # origin-anchored (0..width, 0..height), so every point must stay positive AND
    # inside. cx is recentered above (cx = half_span + margin) so the leftmost
    # mount lands at mL_lo_x == margin == 20 mm > 0; here the envelope width is
    # sized to the RIGHTMOST mount plus margin so the whole off-origin mechanism
    # sits inside with clearance on both sides.
    env_w = mR_up_x + margin
    env_h = (y_hi + ih / 2.0) + 20.0
    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=anchors,
        modules=modules,
        label="T1 compact folded guide (printed motif)",
    )
