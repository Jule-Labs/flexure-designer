"""Compact folded two-stage lever reducer — EXPERIMENTAL parametric template.

Status (reviewer-flagged): artifact-backed seed, promotion PENDING — owes
fixed-frame / process-frame-fallback evidence, a fatigue check at the cyclic
stroke, and a Pareto (not greedy-min-aspect) selection before production-facing.

A motion *reducer* (drive travel : readout travel = target_ratio : 1) built as a
two-lever CHAINED cascade, split across two stages so neither lever needs the
long arm a single-stage reducer would. Folding the cascade (fold_deg=180) tucks
the downstream stage back over the upstream one, halving the footprint — a
100:1 reduction lands at ~12×14 mm, aspect ~1.15, instead of the ~88 mm bar a
single straight lever needs (which can't fold without collision).

Topology (each stage is a `lever`; coupled output→input via a thin compliant
`fixed_guided_blade` coupler injected by ``nest(mode="chained")``):

    drive ──> [stage-1 lever  r1:1] ──coupler──> [stage-2 lever  r2:1] ──> readout
                  (long input arm,                  (long input arm,
                   short output arm)                 short output arm)
              ─────────────────── fold_deg=180 folds stage-2 back over stage-1 ────

Total reduction = r1 * r2 = target_ratio. The log-split ``split_frac`` divides
the ratio between the stages: ``r1 = target_ratio ** split_frac`` and
``r2 = target_ratio / r1`` (0.5 → equal split). Each stage's input arm is
``stage_ratio * output_arm_mm``; the shared ``output_arm_mm`` is the compactness
lever (shorter output arm → shorter input arm for a given ratio → smaller bbox).

Clean port of ``scripts/experiments/compact_reducer_explore.py``
(``two_stage_cascade`` + its ``_stage_lever`` helper). The controller-verified
100:1 build is ``two_stage_cascade(9.0, 1.0, 11.111, 1.0, fold_deg=180.0)`` →
audit-valid, ratio 100.79, 12.2×14.0 mm, aspect 1.15, wire-EDM + FDM
manufacturable. Source experiment + numbers:
``docs/experiments/2026-06-15-compact-reducer-frontier.md``.

CAVEAT (carried from the source log): compactness costs hinge stress. Driving
the same ratio through shorter arms raises the bending stress at the notch
hinges. The verified 100:1 build is comfortably sub-yield (~116 MPa vs the
spring-steel ceiling) but this pick is NOT Pareto-optimal — a less compact
build trades aspect for lower stress, and high-cycle fatigue at the hinges is
TBD (the audit reports static-yield margin only).
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.nest import nest

# Hinge + stock defaults (identical to the source script's _lever_mi / _stage_lever).
_OOP_MM = 3.0
_N_SEG = 8
_HINGE_LEN_MM = 4.0
_HINGE_T_MM = 0.5
_STAGE_MARGIN_MM = 12.0          # _stage_lever's M
_STAGE_PY_MM = 15.0              # _stage_lever's py
_STAGE_ENV_H_MM = 80.0
DESIGN_STROKE_MM = 0.05          # STROKE_MM in the source; reducer operating point
_FOLD_THRESHOLD = 0.5            # fold>=0.5 -> fold_deg=180, else 0

# target_ratio is INJECTED by the engine (the reduction it wants); it is NOT a
# search param, so it is absent from PARAM_BOUNDS.
PARAM_KEYS = ("split_frac", "output_arm_mm", "fold")
PARAM_BOUNDS = {
    "split_frac": (0.35, 0.65),
    "output_arm_mm": (0.8, 2.0),
    "fold": (0.0, 1.0),
}

# Default = the controller-verified 100:1 folded build. split_frac=0.5 +
# output_arm_mm=1.0 + fold=1.0 reproduces two_stage_cascade(10, 1, 10, 1,
# fold_deg=180) → audit-valid, ratio ~100, aspect ~1.15.
DEFAULT_PARAMS = {
    "target_ratio": 100.0,
    "split_frac": 0.5,
    "output_arm_mm": 1.0,
    # UNFOLDED: with printable (>= floor) flexure thicknesses the 180-deg fold
    # collides/breaks the audit; unfolded is bigger (aspect ~1.8) but audit-valid
    # AND printable. Folding was only viable with the old sub-printable 0.2mm coupler.
    "fold": 0.0,
    "min_feature_mm": 0.4,   # wire-EDM-safe printable floor; engine overrides per process
}


def _lever_mi(iid, x, y, input_arm, output_arm, hinge_len, hinge_t, rot=0.0):
    return ModuleInstance(
        instance_id=iid, module_id="lever", x_mm=x, y_mm=y, rotation_deg=rot,
        parameters={
            "input_arm_mm": float(input_arm), "output_arm_mm": float(output_arm),
            "hinge_length_mm": float(hinge_len), "hinge_thickness_mm": float(hinge_t),
            "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG,
        }, label=iid)


def _stage_lever(input_arm, output_arm, hinge_len=_HINGE_LEN_MM, hinge_t=_HINGE_T_MM):
    """One lever stage as a standalone Composition (chained via nest).

    Drive the long input arm, read the short output arm; the reduction ratio is
    input_arm/output_arm. Port of the source script's ``_stage_lever``.
    """
    M = _STAGE_MARGIN_MM
    LX = input_arm + M
    py = _STAGE_PY_MM
    W = input_arm + output_arm + 2 * M
    return Composition(
        envelope=EnvelopeRect(width_mm=W, height_mm=_STAGE_ENV_H_MM),
        anchors=(
            Anchor("base", "mount", LX, py - hinge_len),
            Anchor("sin", "input", LX - input_arm, py, force_n=1.0,
                   max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
            Anchor("sout", "output", LX + output_arm, py, motion_axis="y"),
        ),
        modules=(_lever_mi("s", LX, py - hinge_len, input_arm, output_arm,
                           hinge_len, hinge_t),),
    )


def _two_stage_cascade(r1_in, r1_out, r2_in, r2_out, fold_deg=0.0,
                       hinge_t=_HINGE_T_MM, coupler_t=0.2):
    """Outer lever -> (chained coupler) -> inner lever; total reduction r1*r2.

    Port of the source script's ``two_stage_cascade``. hinge_t/coupler_t are held
    >= the process floor by the caller so the flexures are printable.
    """
    outer = _stage_lever(r1_in, r1_out, hinge_t=hinge_t)
    inner = _stage_lever(r2_in, r2_out, hinge_t=hinge_t)
    return nest(outer, inner, mode="chained", input_from="outer", output_from="inner",
                coupler_t_mm=coupler_t, fold_deg=fold_deg)


def build_compact_reducer(params: dict) -> Composition:
    """Compact folded two-stage lever reducer.

    params:
      target_ratio   : total reduction (drive travel / readout travel) the engine
                       wants. Injected by the engine; defaults to 100.0 here so the
                       template builds standalone.
      split_frac     : log-split between the two stages in [0, 1].
                       r1 = target_ratio ** split_frac; r2 = target_ratio / r1.
                       0.5 → equal split (the verified default).
      output_arm_mm  : each stage's output arm (the compactness lever — shorter
                       arm → shorter input arm for a given ratio → smaller bbox).
      fold           : in [0, 1]. fold >= 0.5 folds the cascade (fold_deg=180);
                       otherwise the cascade stays straight (fold_deg=0).

    Each stage's input arm is stage_ratio * output_arm_mm
    (ia1 = r1*output_arm_mm, ia2 = r2*output_arm_mm).

    Returns a Composition: 2 mounts (one per stage) + 1 input (drive +y,
    stage-1) + 1 output (readout, stage-2).
    """
    target_ratio = float(params.get("target_ratio", DEFAULT_PARAMS["target_ratio"]))
    split_frac = float(params["split_frac"])
    output_arm_mm = float(params["output_arm_mm"])
    fold = float(params["fold"])

    if target_ratio <= 1.0:
        raise ValueError(
            f"target_ratio must be > 1 for a reducer, got {target_ratio}")
    if output_arm_mm <= 0.0:
        raise ValueError(f"output_arm_mm must be > 0, got {output_arm_mm}")

    r1 = target_ratio ** split_frac
    r2 = target_ratio / r1

    ia1 = r1 * output_arm_mm
    ia2 = r2 * output_arm_mm

    fold_deg = 180.0 if fold >= _FOLD_THRESHOLD else 0.0
    min_feat = float(params.get("min_feature_mm", 0.4))
    ht = max(_HINGE_T_MM, min_feat)
    ct = max(0.2, min_feat)

    return _two_stage_cascade(ia1, output_arm_mm, ia2, output_arm_mm, fold_deg=fold_deg,
                              hinge_t=ht, coupler_t=ct)


# --------------------------------------------------------------------------- #
# Guided reducer: the cascade with a 1:1 parallel-guide OUTPUT stage that cancels
# the lever cascade's output parasitic (controller-measured ~350x lower parasitic:
# ~5e-4 mm bare -> ~1e-6 mm guided, still audit-valid + compact). This is the
# "add a guide on top to reduce parasitic motion" nesting.
# --------------------------------------------------------------------------- #

def _guide(L=14.0, t=0.4, span=16.0):
    """A 1:1 parallel guide (y-motion): two blades hold a stage on straight-line
    motion. Used as the reducer's OUTPUT stage to cancel parasitic shift."""
    cx, y0 = 10.0, 5.0
    blade = {"length_mm": L, "thickness_mm": t, "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG}
    return Composition(
        envelope=EnvelopeRect(2 * (cx + L) + 10, 2 * y0 + span + 20),
        anchors=(
            Anchor("mA", "mount", cx + L, y0 + span / 2),
            Anchor("mB", "mount", cx + L, y0 - span / 2),
            Anchor("gin", "input", cx - 2, y0, force_n=1.0, max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
            Anchor("gout", "output", cx + 2, y0, motion_axis="y"),
        ),
        modules=(
            ModuleInstance("gA", "fixed_guided_blade", cx + L, y0 + span / 2, 180.0, dict(blade)),
            ModuleInstance("gB", "fixed_guided_blade", cx + L, y0 - span / 2, 180.0, dict(blade)),
            ModuleInstance("gstg", "rigid_island", cx, y0, 0.0, {"width_mm": 4.0, "height_mm": span}),
        ),
    )


GUIDED_PARAM_KEYS = ("split_frac", "output_arm_mm", "guide_len_mm", "guide_span_mm", "fold")
GUIDED_PARAM_BOUNDS = {
    "split_frac": (0.35, 0.65),
    "output_arm_mm": (0.8, 2.0),
    "guide_len_mm": (10.0, 18.0),
    "guide_span_mm": (12.0, 20.0),
    "fold": (0.0, 1.0),
}
# Default is UNFOLDED (fold<0.5): folding a 3-stage cascade+guide collides at
# these scales; unfolded gives audit-valid 100:1 at parasitic ~1.1e-6 mm,
# aspect ~1.49 (controller-verified).
GUIDED_DEFAULT_PARAMS = {
    "target_ratio": 100.0,
    "split_frac": 0.5,
    "output_arm_mm": 1.0,
    "guide_len_mm": 12.0,
    "guide_span_mm": 16.0,
    "fold": 0.0,
    "min_feature_mm": 0.4,   # wire-EDM-safe printable floor; engine overrides per process
}


def build_guided_reducer(params: dict) -> Composition:
    """A two-stage lever reducer with a 1:1 parallel-guide OUTPUT stage, nested as
    lever1 -> (lever2 -> guide). The guide constrains the readout to straight-line
    motion, cancelling the bare cascade's output parasitic (~350x lower). Params:
    target_ratio (injected), split_frac, output_arm_mm, guide_len_mm, guide_span_mm,
    fold. Same ratio math as build_compact_reducer.

    NOTE the nesting order: nest(lever1, nest(lever2, guide)) connects + audits;
    nest(two_stage_cascade, guide) does NOT (it stays placement-only — a 3rd stage
    won't couple onto an already-nested output).
    """
    target_ratio = float(params.get("target_ratio", GUIDED_DEFAULT_PARAMS["target_ratio"]))
    split_frac = float(params["split_frac"])
    output_arm_mm = float(params["output_arm_mm"])
    guide_len = float(params.get("guide_len_mm", 14.0))
    guide_span = float(params.get("guide_span_mm", 16.0))
    fold = float(params["fold"])
    # min_feature_mm: every flexure (coupler, hinge, guide blade) is held >= this so
    # the part is PRINTABLE (else it fuses -> rigid). Injected by the engine from the
    # target process floor (wire-EDM 0.35, FDM 0.8). Default 0.4 = wire-EDM-safe.
    min_feat = float(params.get("min_feature_mm", 0.4))
    if target_ratio <= 1.0:
        raise ValueError(f"target_ratio must be > 1 for a reducer, got {target_ratio}")
    if output_arm_mm <= 0.0:
        raise ValueError(f"output_arm_mm must be > 0, got {output_arm_mm}")

    r1 = target_ratio ** split_frac
    r2 = target_ratio / r1
    fold_deg = 180.0 if fold >= _FOLD_THRESHOLD else 0.0
    ht = max(_HINGE_T_MM, min_feat)     # hinge thickness >= floor
    bt = max(0.4, min_feat)             # guide blade thickness >= floor
    ct = max(0.2, min_feat)             # coupler thickness >= floor (was 0.2 default)

    l1 = _stage_lever(r1 * output_arm_mm, output_arm_mm, hinge_t=ht)
    l2 = _stage_lever(r2 * output_arm_mm, output_arm_mm, hinge_t=ht)
    g = _guide(L=guide_len, t=bt, span=guide_span)
    # inner = lever2 -> guide ; result = lever1 -> (lever2 -> guide)
    inner = nest(l2, g, mode="chained", input_from="outer", output_from="inner",
                 coupler_t_mm=ct, fold_deg=0.0)
    return nest(l1, inner, mode="chained", input_from="outer", output_from="inner",
                coupler_t_mm=ct, fold_deg=fold_deg)


def stage_ratios(target_ratio: float, split_frac: float) -> tuple[float, float]:
    """Return (r1, r2) for a target ratio + log split — exposed for tests/search."""
    r1 = float(target_ratio) ** float(split_frac)
    return r1, float(target_ratio) / r1
