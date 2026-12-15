"""T1 — Compact folded guide, the user's printed-design motif as a parametric constructor.

Spec: docs/superpowers/specs/2026-06-15-template-driven-flexure-generation-design.md (§T1).
Reference: flexure_composition-3.json (the user's 80.8x79.7 mm printed, gate-VALID, working part).

WHY a constructor, not JSON mutation: the method-proof
(docs/experiments/2026-06-15-template-mutation-methodproof.md) showed flat-JSON
mutation forces a choice between validity (uniform scale -> no diversity) and
diversity (independent perturb -> broken connectivity). A parametric constructor
decouples the two: an independent param drives a *consistent rebuild* of every
dependent coordinate and keeps gaps as explicit constructed quantities.

MOTIF distilled from the printed part (study of flexure_composition-3.json):
A central output pad sits between two thin vertical "spine" islands. Horizontal
blade PAIRS (top + bottom) fold the central pad to each spine; another blade pair
grounds each spine to fixed mounts. The whole thing is mirror-symmetric about the
vertical motion axis, so the second-order parasitic arc of each side cancels
against its mirror -> a ~1:1 y-guide that is COMPACT and FOLDED rather than a long
linear chain.

Primitive port constraint (already discovered): rigid_island has only 4 ports
(N/E/S/W midpoints), so a single island cannot host two blades on one side. The
central pad is therefore built from TWO stacked islands joined N-to-S by a rigid
spine link, exposing upper-W/E and lower-W/E (4 side ports) for the four fold
blades. Each spine island likewise carries a fold blade on its inner side and a
mount blade on its outer side, at the upper and lower rows. Construction idiom
copied from scripts/experiments/coupled_chain_stage.py and
src/flexure_designer_gen3/builder/compound.py.

Topology (motion_axis = y; all blades horizontal; mirror-symmetric in x):

  mL_up =blade= [spineL_up] =blade= [pad_up] =blade= [spineR_up] =blade= mR_up
                    |spineL link        | pad spine     |spineR link
  mL_lo =blade= [spineL_lo] =blade= [pad_lo] =blade= [spineR_lo] =blade= mR_lo

  Drive the pad in +y (input on pad_lo S port); read out the pad in +y
  (output on pad_up N port). 8 blades (4 fold + 4 mount), 6 islands, 3 spine links.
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

# Bounds chosen around the printed reference's feature scale (blades ~12 mm,
# islands 5..30 mm, fold spacing ~40 mm) but widened so the sweep spans diverse
# compact layouts without obviously colliding.
PARAM_BOUNDS = {
    "blade_len_mm": (8.0, 20.0),
    "blade_t_mm": (0.30, 0.80),
    "row_span_mm": (18.0, 34.0),
    "pad_w_mm": (14.0, 30.0),
    "spine_w_mm": (5.0, 12.0),
    "island_h_mm": (6.0, 14.0),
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


def build_t1_folded_guide(params: dict) -> Composition:
    """Compact mirror-symmetric folded 1:1 y-guide (the printed motif). ValueError on collision.

    See module docstring for the topology. The four "rows x sides" islands
    (pad_up/pad_lo, spineL_up/lo, spineR_up/lo) are stacked into upper/lower
    pairs; each pair is joined N-to-S by a vertical rigid spine link so the pad
    is ONE rigid body and each side spine is ONE rigid body. Twelve horizontal
    blades carry the kinematics: mount->spine (4) and spine->pad (4) on each of
    the upper and lower rows... actually 4 fold + 4 mount per concept; counted
    explicitly below (8 fold, 4 mount = 12 total? no): 4 mount blades + 4 fold
    blades per row pair is wrong -- see explicit placement.
    """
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
    # Inner edge of pad side ports is at cx +/- pad_w/2. A fold blade of length L
    # spans from the spine's inner port to the pad's side port, so the spine
    # center sits one blade-length + half-widths outward.
    # Place spine so: spine_inner_edge - pad_outer_edge == L (blade between them).
    #   pad side port world x  = cx +/- pad_w/2
    #   spine inner port world x = (spine_center) -/+ spine_w/2  (toward pad)
    # We want |spine_inner_port - pad_side_port| == L.
    spineR_cx = cx + pad_w / 2.0 + L + spine_w / 2.0
    spineL_cx = cx - pad_w / 2.0 - L - spine_w / 2.0

    spineR_up = _island("spineR_up", spineR_cx, y_hi, spine_w, ih)
    spineR_lo = _island("spineR_lo", spineR_cx, y_lo, spine_w, ih)
    spineR_link = _link("spineR_link", spineR_cx, y_lo + ih / 2.0, 90.0, spine_link_len)
    spineL_up = _island("spineL_up", spineL_cx, y_hi, spine_w, ih)
    spineL_lo = _island("spineL_lo", spineL_cx, y_lo, spine_w, ih)
    spineL_link = _link("spineL_link", spineL_cx, y_lo + ih / 2.0, 90.0, spine_link_len)

    # ---- fold blades: spine inner port <-> pad side port (4 of them) ----
    # Right side, upper row: blade runs -x from spineR_up W port to pad_up E port.
    #   fixed_end at spineR_up W port = (spineR_cx - spine_w/2, y_hi), rot 180 (points -x),
    #   guided_end lands at pad_up E port = (cx + pad_w/2, y_hi).
    pad_e = cx + pad_w / 2.0
    pad_w_x = cx - pad_w / 2.0
    spineR_inner = spineR_cx - spine_w / 2.0
    spineL_inner = spineL_cx + spine_w / 2.0

    fold_Ru = _blade("fold_Ru", spineR_inner, y_hi, 180.0, L, t)
    fold_Rl = _blade("fold_Rl", spineR_inner, y_lo, 180.0, L, t)
    fold_Lu = _blade("fold_Lu", spineL_inner, y_hi, 0.0, L, t)
    fold_Ll = _blade("fold_Ll", spineL_inner, y_lo, 0.0, L, t)

    # ---- mount blades: outer mount <-> spine outer port (4 of them) ----
    # Right side: blade runs +x from spineR outer port to the mount.
    #   fixed_end at mount, rot 180 -> guided_end snaps to spineR outer E port.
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

    # Envelope spans origin..(rightmost mount + margin) in x and origin..(top + margin)
    # in y, so the off-origin mechanism always sits inside with clearance.
    env_w = mR_up_x + margin
    env_h = (y_hi + ih / 2.0) + 20.0
    return Composition(
        envelope=EnvelopeRect(env_w, env_h),
        anchors=anchors,
        modules=modules,
        label="T1 compact folded guide (printed motif)",
    )


# Default params near the printed reference's feature scale. Tuned/validated
# by the sweep (see docs/experiments/2026-06-15-t1-printed-motif.md).
DEFAULT_PARAMS = {
    "blade_len_mm": 9.0,
    "blade_t_mm": 0.5,
    "row_span_mm": 32.0,
    "pad_w_mm": 16.0,
    "spine_w_mm": 6.0,
    "island_h_mm": 12.0,
}


def _sample_params(rng):
    """Uniform sample within PARAM_BOUNDS."""
    return {k: rng.uniform(lo, hi) for k, (lo, hi) in PARAM_BOUNDS.items()}


def run_sweep(n: int = 50, seed: int = 1234) -> dict:
    """Seeded uniform param sweep: build -> cheap gate -> mfg gate -> likeness -> coupled audit.

    Returns a strict-JSON-serializable dict with per-candidate records and a
    summary (validity %, aspect distribution, best by aspect among audit-valid).
    """
    import random

    from flexure_designer_gen3.builder.manufacturability_gate import (
        gate_cheap_geometry, gate_manufacturability,
    )
    from flexure_designer_gen3.builder.audit import audit_composition
    from flexure_designer_gen3.builder.reference_likeness import reference_likeness

    rng = random.Random(seed)
    records = []
    for i in range(n):
        p = _sample_params(rng)
        rec = {"i": i, "params": {k: round(v, 4) for k, v in p.items()}}
        try:
            comp = build_t1_folded_guide(p)
        except ValueError as e:
            rec.update(built=False, reason=str(e))
            records.append(rec)
            continue
        rec["built"] = True
        cheap = gate_cheap_geometry(comp)
        cheap_bad = [f for f in cheap if f.severity in ("fail", "error")]
        rec["cheap_gate_clean"] = not cheap_bad
        rec["cheap_gate_fails"] = [f.check_id for f in cheap_bad]
        if cheap_bad:
            records.append(rec)
            continue
        mfg = gate_manufacturability(comp, "wire_edm", make_overlay=False)
        rec["mfg_passed"] = bool(mfg.passed)
        rl = reference_likeness(comp)
        rec["reference_likeness"] = {
            "bbox_w_mm": _r(rl["bbox_w_mm"]), "bbox_h_mm": _r(rl["bbox_h_mm"]),
            "bbox_aspect": _r(rl["bbox_aspect"]), "material_fill": _r(rl["material_fill"]),
            "longest_straight_span_mm": _r(rl["longest_straight_span_mm"]),
            "n_orientation_buckets": rl["n_orientation_buckets"],
            "wraps_output": rl["wraps_output"],
        }
        res = audit_composition(comp)
        rec["audit"] = {
            "badge": res.badge,
            "converged": res.coupled_converged,
            "signed_ratio": _r(res.coupled_signed_ratio),
            "parasitic_mm": _r(res.coupled_parasitic_mm, 18),
            "max_bending_mpa": _r(res.max_bending_stress_mpa),
            "failure_reason": res.coupled_failure_reason,
        }
        records.append(rec)

    valid = [r for r in records
             if r.get("audit", {}).get("badge") == "audit-valid"]
    cheap_clean = [r for r in records if r.get("cheap_gate_clean")]
    near_unity = [r for r in valid
                  if r["audit"]["signed_ratio"] is not None
                  and abs(abs(r["audit"]["signed_ratio"]) - 1.0) < 0.05]
    best = min(valid, key=lambda r: r["reference_likeness"]["bbox_aspect"]) if valid else None
    summary = {
        "n": n, "seed": seed,
        "built": sum(1 for r in records if r.get("built")),
        "cheap_gate_clean": len(cheap_clean),
        "mfg_passed": sum(1 for r in records if r.get("mfg_passed")),
        "audit_valid": len(valid),
        "audit_valid_frac": _r(len(valid) / n),
        "near_unity_ratio_among_valid": len(near_unity),
        "aspect_min": _r(min((r["reference_likeness"]["bbox_aspect"] for r in valid), default=None)),
        "aspect_max": _r(max((r["reference_likeness"]["bbox_aspect"] for r in valid), default=None)),
        "best_by_aspect": ({"i": best["i"], "params": best["params"],
                            "aspect": best["reference_likeness"]["bbox_aspect"],
                            "audit": best["audit"]} if best else None),
    }
    return {"summary": summary, "records": records}


def _r(v, ndig: int = 6):
    if v is None:
        return None
    return round(float(v), ndig)


if __name__ == "__main__":
    import argparse
    import json
    import pathlib

    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", type=int, default=0, help="run an N-sample sweep")
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--out", type=str, default="")
    args = ap.parse_args()

    if args.sweep:
        result = run_sweep(args.sweep, args.seed)
        print(json.dumps(result["summary"], indent=2))
        out = args.out or "docs/experiments/artifacts/2026-06-15-t1-printed-motif-sweep.json"
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_text(json.dumps(result, indent=2, sort_keys=True))
        print("artifact:", out)
        raise SystemExit(0)

    from flexure_designer_gen3.builder.manufacturability_gate import gate_cheap_geometry
    from flexure_designer_gen3.builder.audit import audit_composition
    from flexure_designer_gen3.builder.reference_likeness import reference_likeness

    comp = build_t1_folded_guide(DEFAULT_PARAMS)
    fails = gate_cheap_geometry(comp)
    bad = [f for f in fails if f.severity in ("fail", "error")]
    print("GATE failures:")
    for f in fails:
        print(f"  [{f.severity}] {f.check_id}: {f.message}  ids={f.offending_ids}")
    if not bad:
        r = audit_composition(comp)
        print("AUDIT badge:", r.badge)
        print("  converged:", r.coupled_converged)
        print("  signed_ratio:", r.coupled_signed_ratio)
        print("  parasitic_mm:", r.coupled_parasitic_mm)
        print("  max_bending_mpa:", r.max_bending_stress_mpa)
        print("  failure_reason:", r.coupled_failure_reason)
        rl = reference_likeness(comp)
        print("  bbox_aspect:", rl["bbox_aspect"], "wraps_output:", rl["wraps_output"])
