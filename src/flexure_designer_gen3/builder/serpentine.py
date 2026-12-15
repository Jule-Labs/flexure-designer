"""Serpentine folded-beam flexure builder.

A symmetric folded-beam meander pair: two mirror-symmetric meander strands
sharing a central shuttle.  Each strand is a series of N horizontal
``fixed_guided_blade`` beams joined at alternating ends by short vertical
``rigid_link_straight`` links.  Symmetry about the vertical mid-plane cancels
the parasitic x-displacement and rotation that make a lone strand floppy,
yielding clean straight-line (y-axis) travel: the canonical folded flexure.

Design / connectivity contract
-------------------------------
The central shuttle is a ``rigid_island`` whose W and E edge-midpoint ports
land EXACTLY on the two strand tips (guided_ends of the final blade in each
strand), creating the weld via exact port coincidence (snap_tol 0.05 mm).
This is the same weld mechanism used in ``build_guide`` and ``build_compound``
(blade guided_ends coincide with island edge-midpoint ports).

Shuttle width is chosen to be exactly |x_tipB - x_tipA| so the port_w / port_e
land on the strand tips without any interior body overlap.

Grounding
---------
Both strand bases are connected to mount anchors at (0, 0) and (ref(0), 0).
The shuttle is grounded transitively: mount → strand fixed_ends → internal
blade chain → strand tips → shuttle ports → shuttle hub (via rigid_island
internal clique).

Input / output anchors
-----------------------
Drive (input) and readout (output) are placed at port_n of the shuttle,
so they are coincident with a module port (required by the connectivity audit)
and represent the natural y-direction push point on the shuttle body.

Arc evidence
------------
FE-smoke (``scripts/experiments/serpentine_smoke.py``) confirmed:
- symmetric pair: gate passes, verify_realized ok=True, dof_ok=True,
  straightness uy/ux ~346 (vs lone strand ~2.6).
- The only gate failure in the smoke was the CONNECTIVITY gap — the shuttle
  ports did not coincide with the strand tips.  This builder fixes that by
  sizing the shuttle width = |x_tipB - x_tipA| exactly.

References
----------
Lobontiu, «Compliant Mechanisms», §3.2.3 — folded-beam meander spring.
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

_OOP_DEFAULT = 3.0
_N_SEG_DEFAULT = 16


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _blade(
    iid: str, x: float, y: float, rot: float,
    L: float, t: float, oop: float, n_seg: int,
) -> ModuleInstance:
    return ModuleInstance(
        instance_id=iid,
        module_id="fixed_guided_blade",
        x_mm=x,
        y_mm=y,
        rotation_deg=rot,
        parameters={
            "length_mm": L,
            "thickness_mm": t,
            "out_of_plane_thickness_mm": oop,
            "n_seg": n_seg,
        },
        label=iid,
    )


def _vlink(
    iid: str, x: float, y: float, length: float,
    w: float = 4.0, oop: float = _OOP_DEFAULT,
) -> ModuleInstance:
    """Vertical rigid link rising from (x, y) by ``length`` mm (rotation=90°)."""
    return ModuleInstance(
        instance_id=iid,
        module_id="rigid_link_straight",
        x_mm=x,
        y_mm=y,
        rotation_deg=90.0,
        parameters={
            "length_mm": length,
            "link_width_mm": w,
            "out_of_plane_thickness_mm": oop,
        },
        label=iid,
    )


def _strand_modules(
    prefix: str,
    n_folds: int,
    x0: float,
    y0: float,
    L: float,
    t: float,
    pitch: float,
    rot0: float,
    rot1: float,
    oop: float,
    n_seg: int,
) -> list[ModuleInstance]:
    """Build one meander strand.

    ``rot0`` is the rotation for even-indexed blades (which originate at x0)
    and ``rot1`` for odd-indexed blades (which originate at x0 + L or the
    reflected equivalent, depending on the caller's framing).

    The blade at index i sits at y = y0 + i * pitch.
    Even blades: origin (x0, y), rotation rot0 — extend in the rot0 direction.
    Odd blades:  origin (x0+L, y) for rot0=0° or (x0, y) for rot0=180°, etc.

    For the standard right strand (rot0=0°):
      b0: (x0, y0+0*p) rot=0  → tip at (x0+L, y0)
      b1: (x0+L, y0+p) rot=180 → tip at (x0, y0+p)
      link L0 at (x0+L, y0) joins b0 tip to b1 base.
      link L1 at (x0, y0+p) joins b1 tip to b2 base.

    For the mirrored left strand (rot0=180°, x0 = x_far_end):
      b0: (x0, y0) rot=180 → fixed_end at (x0,y0), tip at (x0-L, y0)
      b1: (x0-L, y0+p) rot=0 → tip at (x0, y0+p)
    """
    mods: list[ModuleInstance] = []
    # Blade origins and directions.
    # Use the same logic as the smoke's build_serpentine_pair strands.
    # We parameterise by rot0 (even blades) and rot1 (odd blades).
    # Origin of even blades is at x=x0; odd blades at x0 + L (if rot0=0) or
    # x0 - L would be wrong -- we use the alternating-end join logic instead.
    # Simpler: just hard-code the two cases via rot0 flag.
    if abs(rot0 % 360.0) < 1.0:
        # Right-facing strand: even blades go +x from x0.
        for i in range(n_folds):
            y = y0 + i * pitch
            if i % 2 == 0:
                mods.append(_blade(f"{prefix}b{i}", x0, y, 0.0, L, t, oop, n_seg))
            else:
                mods.append(_blade(f"{prefix}b{i}", x0 + L, y, 180.0, L, t, oop, n_seg))
        for i in range(n_folds - 1):
            y = y0 + i * pitch
            x_join = (x0 + L) if i % 2 == 0 else x0
            mods.append(_vlink(f"{prefix}L{i}", x_join, y, pitch, oop=oop))
    else:
        # Left-facing strand (rot0 ~ 180°): even blades go -x from x0.
        # Origin of even blade is x0 (far right), extends LEFT (rot 180).
        # Tip of even blade is at x0 - L.
        for i in range(n_folds):
            y = y0 + i * pitch
            if i % 2 == 0:
                mods.append(_blade(f"{prefix}b{i}", x0, y, 180.0, L, t, oop, n_seg))
            else:
                mods.append(_blade(f"{prefix}b{i}", x0 - L, y, 0.0, L, t, oop, n_seg))
        for i in range(n_folds - 1):
            y = y0 + i * pitch
            # Join point is the far end of blade i.
            # Even blade: tip at x0-L.  Odd blade: tip at x0-L+L = x0.
            x_join = (x0 - L) if i % 2 == 0 else x0
            mods.append(_vlink(f"{prefix}L{i}", x_join, y, pitch, oop=oop))
    return mods


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_serpentine(
    params: dict | None = None,
    *,
    n_folds: int = 3,
    blade_len_mm: float = 24.0,
    blade_t_mm: float = 0.6,
    pitch_mm: float = 10.0,
    strand_sep_mm: float = 18.0,
    out_of_plane_mm: float = _OOP_DEFAULT,
    n_seg: int = _N_SEG_DEFAULT,
) -> Composition:
    """Build a symmetric folded-beam serpentine flexure pair.

    Two meander strands, mirror-symmetric about a central vertical axis, share
    a rigid shuttle at the top.  Each strand is ``n_folds`` horizontal
    ``fixed_guided_blade`` beams joined at alternating ends by short vertical
    rigid links.  The shuttle is a ``rigid_island`` whose W/E edge-midpoint
    ports land exactly on the strand tips, declaring the weld via coincident
    port positions.

    Parameters
    ----------
    n_folds : int
        Number of folded beams per strand. MUST BE ODD (a structural requirement
        of the inward-tip shuttle: for even n_folds the two strand tips point
        OUTWARD, 2L+sep apart, and the bridging shuttle would span the whole width
        and bury the strands — even n_folds raises ValueError). The VALIDATED
        gate-clean + articulating seed is n_folds=3 (n_folds=1 is the degenerate
        single-beam-per-strand parallel-guide limit; it also gates clean). Odd
        n_folds ≥ 5 build a taller stack that loses the articulation/clearance
        margin at compact pitch — the CALLER must re-verify those via the gate.
    blade_len_mm : float
        In-plane length of each blade.
    blade_t_mm : float
        In-plane blade thickness.
    pitch_mm : float
        Vertical spacing between adjacent blade rows (= link length).
    strand_sep_mm : float
        Gap between the two strands (between their nearest edges).
    out_of_plane_mm : float
        Sheet-stock out-of-plane thickness.
    n_seg : int
        FE discretization segments per blade.

    Returns
    -------
    Composition
        A symmetric flexure pair. For the VALIDATED parameters (default n_folds=3,
        pitch_mm=10, strand_sep_mm=18) the result is gate-clean
        (``gate_manufacturability(comp, "wire_edm")`` passes), articulating
        (``verify_realized`` ok=True, dof_ok=True), AND inverts to ONE connected
        wire-EDM part. Off-default geometry is NOT promised gate-clean — verify it.

    Raises
    ------
    ValueError
        If n_folds is even (structurally unsupported, see above) or < 1.
    """
    if params is not None:
        n_folds = int(params.get("n_folds", n_folds))
        blade_len_mm = float(params.get("blade_len_mm", blade_len_mm))
        blade_t_mm = float(params.get("blade_t_mm", blade_t_mm))
        pitch_mm = float(params.get("pitch_mm", pitch_mm))
        strand_sep_mm = float(params.get("strand_sep_mm", strand_sep_mm))
        out_of_plane_mm = float(params.get("out_of_plane_mm", out_of_plane_mm))
        n_seg = int(params.get("n_seg", n_seg))

    # Structural contract: the inward-tip shuttle only bridges cleanly for ODD
    # n_folds (even folds put the strand tips on the OUTER sides, 2L+sep apart,
    # and the shuttle would span the whole width and bury the strands -> 33 gate
    # overlap failures). Fail fast rather than return an un-gate-able composition.
    if n_folds < 1:
        raise ValueError(f"n_folds must be >= 1, got {n_folds}")
    if n_folds % 2 == 0:
        raise ValueError(
            f"n_folds must be ODD (even folds put the strand tips on the outer "
            f"sides and the bridging shuttle would bury the strands); got {n_folds}. "
            f"Use n_folds=3 (the validated seed) or 1/5/7..."
        )

    L = blade_len_mm
    t = blade_t_mm
    p = pitch_mm
    sep = strand_sep_mm
    oop = out_of_plane_mm

    # ------------------------------------------------------------------
    # World-origin offsets so no module geometry falls outside the envelope.
    # Blade half-thickness extends ±t/2 below/above the blade's local x-axis.
    # Rigid links (width=4mm) at x=0 or x=2L+sep extend ±2mm in x.
    # We add a 3mm left margin and ceil(t/2)+2mm bottom margin.
    # ------------------------------------------------------------------
    link_w = 4.0   # rigid_link_straight link_width_mm default
    x_origin = link_w / 2.0 + 2.0   # 4mm margin from left (clears ±2mm link half-width)
    y_origin = t / 2.0 + 2.0        # blade half-thickness + 2mm safety margin

    # ------------------------------------------------------------------
    # Strand A: right-facing, left-originating blades.
    # Local coordinates: x in [0, L], base at x=0, y=0.
    # World coordinates shifted by (x_origin, y_origin).
    # ------------------------------------------------------------------
    a_mods = _strand_modules("a", n_folds, x_origin, y_origin, L, t, p, 0.0, 180.0, oop, n_seg)

    # ------------------------------------------------------------------
    # Strand B: left-facing, right-originating blades.
    # Strand A occupies [x_origin, x_origin+L]; gap = sep;
    # Strand B occupies [x_origin+L+sep, x_origin+2L+sep].
    # Origin for B's even blades (rot180) is at x = x_origin + 2L + sep.
    # ------------------------------------------------------------------
    b_x0 = x_origin + 2.0 * L + sep   # right-most anchor of strand B
    b_mods = _strand_modules("b", n_folds, b_x0, y_origin, L, t, p, 180.0, 0.0, oop, n_seg)

    # ------------------------------------------------------------------
    # Strand tip world coordinates (where each strand's final blade ends).
    # ------------------------------------------------------------------
    last = n_folds - 1
    tip_y = y_origin + last * p

    # Strand A tip (guided_end of blade a{last}):
    if last % 2 == 0:
        # Even blade: origin (x_origin, tip_y), rot=0, guided_end at (x_origin+L, tip_y).
        x_tipA = x_origin + L
    else:
        # Odd blade: origin (x_origin+L, tip_y), rot=180, guided_end at (x_origin, tip_y).
        x_tipA = x_origin

    # Strand B tip (guided_end of blade b{last}):
    if last % 2 == 0:
        x_tipB = b_x0 - L   # = x_origin + 2L + sep - L = x_origin + L + sep
    else:
        x_tipB = b_x0        # = x_origin + 2L + sep

    # Symmetry check: x_tipA + x_tipB should equal 2*(x_origin + L) + sep.
    expected_sum = 2.0 * x_origin + 2.0 * L + sep
    assert abs((x_tipA + x_tipB) - expected_sum) < 1e-9, (
        f"Tip symmetry violated: x_tipA={x_tipA}, x_tipB={x_tipB}, expected sum={expected_sum}"
    )

    cx = (x_tipA + x_tipB) / 2.0        # shuttle centre x
    shuttle_w = abs(x_tipB - x_tipA)    # port_w at x_tipA, port_e at x_tipB exactly

    # Shuttle must be at least 5mm wide (rigid_island min), width = |tipB - tipA| = sep.
    # For n_folds with even last: shuttle_w = sep.  Callers should keep sep >= 5 mm.
    shuttle_h = max(5.0, pitch_mm * 0.6)  # aesthetic: ~60% of pitch, at least 5mm

    # ------------------------------------------------------------------
    # Shuttle: rigid_island centred at (cx, tip_y).
    # port_w = (cx - shuttle_w/2, tip_y) = (x_tipA, tip_y)  ← strand A tip
    # port_e = (cx + shuttle_w/2, tip_y) = (x_tipB, tip_y)  ← strand B tip
    # port_n = (cx, tip_y + shuttle_h/2)                     ← drive/readout
    # port_s = (cx, tip_y - shuttle_h/2)
    # ------------------------------------------------------------------
    shuttle = ModuleInstance(
        instance_id="shuttle",
        module_id="rigid_island",
        x_mm=cx,
        y_mm=tip_y,
        rotation_deg=0.0,
        parameters={"width_mm": shuttle_w, "height_mm": shuttle_h},
        label="shuttle",
    )

    # ------------------------------------------------------------------
    # Mount anchors at strand bases.
    # Strand A base: blade a0 fixed_end at (x_origin, y_origin).
    # Strand B base: blade b0, rot=180, fixed_end at (b_x0, y_origin).
    # ------------------------------------------------------------------
    base_a_x = x_origin
    base_b_x = b_x0

    # Drive and readout at port_n of the shuttle (top edge midpoint).
    # This is a registered port on the rigid_island, so the output anchor
    # is coincident with a module port as required by the connectivity audit.
    drive_x = cx
    drive_y = tip_y + shuttle_h / 2.0   # port_n world y

    all_mods = tuple(a_mods) + tuple(b_mods) + (shuttle,)
    anchors = (
        Anchor("baseA", "mount", base_a_x, y_origin),
        Anchor("baseB", "mount", base_b_x, y_origin),
        Anchor(
            "drive", "input",
            drive_x, drive_y,
            force_n=1.0, max_stroke_mm=2.0, force_axis="y",
        ),
        Anchor("tip", "output", drive_x, drive_y, motion_axis="y"),
    )

    total_w = x_origin + 2.0 * L + sep + x_origin + 8.0   # symmetric left+right margins
    total_h = drive_y + 8.0   # margin above port_n
    return Composition(
        envelope=EnvelopeRect(total_w, total_h),
        anchors=anchors,
        modules=all_mods,
        label=f"serpentine_pair_{n_folds}fold",
    )


# ---------------------------------------------------------------------------
# Lone-strand build (for the symmetry comparison in tests).
# ---------------------------------------------------------------------------

def build_serpentine_lone_strand(
    n_folds: int = 3,
    blade_len_mm: float = 24.0,
    blade_t_mm: float = 0.6,
    pitch_mm: float = 10.0,
    out_of_plane_mm: float = _OOP_DEFAULT,
    n_seg: int = _N_SEG_DEFAULT,
) -> Composition:
    """A single meander strand (NOT symmetric).  Used for the symmetry comparison
    test: the pair should be far straighter than the lone strand.

    The strand's guided tip is directly used as the drive/output anchor (same as
    the smoke's ``build_serpentine``).  The lone strand fails dof_ok (floppy in x)
    — that is the expected finding (dof_ok=False).
    """
    L = blade_len_mm
    t = blade_t_mm
    p = pitch_mm
    oop = out_of_plane_mm
    n = n_folds

    link_w = 4.0
    x0 = link_w / 2.0 + 2.0   # 4mm left margin (clears ±2mm link half-width at x=0)
    y0 = t / 2.0 + 2.0         # blade half-thickness + safety margin

    mods: list[ModuleInstance] = []
    for i in range(n):
        y = y0 + i * p
        if i % 2 == 0:
            mods.append(_blade(f"b{i}", x0, y, 0.0, L, t, oop, n_seg))
        else:
            mods.append(_blade(f"b{i}", x0 + L, y, 180.0, L, t, oop, n_seg))
    for i in range(n - 1):
        y = y0 + i * p
        x_join = (x0 + L) if i % 2 == 0 else x0
        mods.append(_vlink(f"L{i}", x_join, y, p, oop=oop))

    last = n - 1
    tip_x = (x0 + L) if last % 2 == 0 else x0
    tip_y = y0 + last * p

    return Composition(
        envelope=EnvelopeRect(x0 + L + x0 + 4.0, tip_y + 8.0),
        anchors=(
            Anchor("base", "mount", x0, y0),
            Anchor("drive", "input", tip_x, tip_y,
                   force_n=1.0, max_stroke_mm=2.0, force_axis="y"),
            Anchor("tip", "output", tip_x, tip_y, motion_axis="y"),
        ),
        modules=tuple(mods),
        label=f"serpentine_lone_{n}fold",
    )
