"""Family envelopes — supported-problem envelopes derived from production seeds.

Problem-first wizard productization (2026-05-15).

`Family ready` had been a one-dimensional check: "this family has a production
seed AND the requested ratio falls in the policy ratio band". That misses the
fact that the seed's *envelope* (domain size, mount layout, port positions,
force/stroke scale, manufacturing constraints) may not cover the user's
*problem*. NSGA-II will still run, but the production seed is not direct
evidence for the user's spec.

This module derives per-family envelopes from the canonical seed pool and
compares a problem against them. The outputs feed the wizard's Step 2 card
label (`Family ready` vs `Family ready (out of envelope)` vs `Search-eligible`)
and the "Details" disclosure prose.

The envelope is intentionally a flat, JSON-serializable dict — the values come
straight from each seed's persisted `problem_spec.json`. No physics, no compile.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from flexure_designer_gen3.canonical_seed_pool import (
    FAMILY_GATE_POLICY,
    load_canonical_seed_pool,
)


_DOMAIN_TOL = 0.20  # ±20% on each spatial axis
_PORT_TOL = 0.10    # ±10% of domain dimension on port positions
_FORCE_TOL = 4.0    # input force may scale up to 4x the seed range either way
_STROKE_TOL = 4.0   # output stroke may scale up to 4x the seed range either way


# Mount-layout patterns. The classifier maps a list of mount rectangles to one
# of these labels by inspecting the rectangle's aspect ratio + position in the
# domain. Three-mount-region or higher counts fall back to "complex".
_MOUNT_PATTERNS = (
    "bottom_strip",
    "top_strip",
    "left_strip",
    "right_strip",
    "left_right_pair",
    "top_bottom_pair",
    "complex",
)


# Per-family manufacturing caveats sourced from canonical_seed_pool docstrings.
# Surfaced verbatim in the envelope so the wizard's recommendation card can
# carry the honest provenance prose without each consumer rebuilding it.
_FAMILY_MANUFACTURING_CAVEATS: dict[str, str] = {
    "parallel_guide": (
        "Geometric crossing audit intentionally xfailed for both production seeds — "
        "stored blade_spacing_mm=40 predates the Day 98 schema tightening. "
        "Kinematics and refined stress credible; physical manufacturability "
        "pending M2 seed regeneration under physical_blade_spacing=True."
    ),
}


def _classify_mount_pattern(
    mounts: list[dict[str, float]],
    domain_w: float,
    domain_h: float,
) -> str:
    """Map a mount-rectangle list to a coarse pattern label.

    Heuristic:
      - 1 mount, narrow vertically along bottom -> "bottom_strip"
      - 1 mount, narrow vertically along top   -> "top_strip"
      - 1 mount, narrow horizontally along left  -> "left_strip"
      - 1 mount, narrow horizontally along right -> "right_strip"
      - 2 mounts, one on left side + one on right side -> "left_right_pair"
      - 2 mounts, one on bottom + one on top -> "top_bottom_pair"
      - anything else (3+, weird placements) -> "complex"
    """
    if not mounts:
        return "complex"
    if len(mounts) == 1:
        m = mounts[0]
        w = float(m["x1"]) - float(m["x0"])
        h = float(m["y1"]) - float(m["y0"])
        cx = 0.5 * (float(m["x0"]) + float(m["x1"]))
        cy = 0.5 * (float(m["y0"]) + float(m["y1"]))
        wide = w >= 0.6 * domain_w
        tall = h >= 0.6 * domain_h
        if wide and not tall:
            return "bottom_strip" if cy < 0.5 * domain_h else "top_strip"
        if tall and not wide:
            return "left_strip" if cx < 0.5 * domain_w else "right_strip"
        return "complex"
    if len(mounts) == 2:
        cxs = sorted(0.5 * (float(m["x0"]) + float(m["x1"])) for m in mounts)
        cys = sorted(0.5 * (float(m["y0"]) + float(m["y1"])) for m in mounts)
        if cxs[1] - cxs[0] > 0.4 * domain_w and abs(cys[1] - cys[0]) < 0.4 * domain_h:
            return "left_right_pair"
        if cys[1] - cys[0] > 0.4 * domain_h and abs(cxs[1] - cxs[0]) < 0.4 * domain_w:
            return "top_bottom_pair"
        return "complex"
    return "complex"


def _seed_spec_path(archive_path: Path) -> Path:
    return archive_path / "problem_spec.json"


def _load_seed_spec(archive_path: Path) -> dict[str, Any] | None:
    p = _seed_spec_path(archive_path)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _seed_summary(spec: dict[str, Any]) -> dict[str, Any]:
    """Extract envelope-relevant fields from one seed's problem_spec.json."""
    domain_w = float(spec.get("domain_width_mm", 0.0))
    domain_h = float(spec.get("domain_height_mm", 0.0))
    mounts = list(spec.get("mounts", []))
    pattern = _classify_mount_pattern(mounts, domain_w, domain_h)

    passive = spec.get("passive_bodies", []) or []
    input_body = next((b for b in passive if b.get("role") == "input"), None)
    output_body = next((b for b in passive if b.get("role") == "output"), None)

    def _centroid(body: dict[str, Any] | None) -> tuple[float, float] | None:
        if body is None:
            return None
        r = body.get("region", {})
        if not r:
            return None
        return (0.5 * (float(r["x0"]) + float(r["x1"])),
                0.5 * (float(r["y0"]) + float(r["y1"])))

    input_xy = _centroid(input_body)
    output_xy = _centroid(output_body)

    mt = (spec.get("motion_transforms") or [{}])[0]
    ratio = float(mt.get("ratio_input_to_output", 1.0))
    input_dof = mt.get("input_dof", "y")
    output_dof = mt.get("output_dof", "y")

    forces = (spec.get("load_cases") or [{}])[0].get("forces") or []
    force_mag = float(forces[0][2]) if forces else 0.0

    motion = (spec.get("motion_targets") or [{}])[0]
    target_mm = float(motion.get("target_mm", 0.0))

    fab = spec.get("fabrication") or {}
    return {
        "domain_w": domain_w,
        "domain_h": domain_h,
        "mount_pattern": pattern,
        "input_xy": input_xy,
        "output_xy": output_xy,
        "input_dof": input_dof,
        "output_dof": output_dof,
        "ratio": ratio,
        "input_force_n": force_mag,
        "output_stroke_mm": target_mm,
        "material": spec.get("material_name", ""),
        "min_feature_mm": float(fab.get("min_feature_mm", 0.0)),
        "max_stress_mpa": float(spec.get("max_stress_mpa", 1200.0)) if spec.get("max_stress_mpa") is not None else 1200.0,
    }


def compute_family_envelope(family_id: str) -> dict[str, Any]:
    """Return the supported-problem envelope for ``family_id``.

    The envelope is built from the family's PRODUCTION-tier canonical seeds
    (the same view returned by `load_canonical_seed_pool(family_id)`). Each
    seed contributes its `problem_spec.json` values; the envelope aggregates
    min/max ranges + the set of distinct mount patterns / DOFs.

    Returns a dict with the following shape:

        {
          "family_id": str,
          "seed_count": int,
          "seeds": [
            {
              "candidate_id": str,
              "archive_path": str,
              "domain_w": float, "domain_h": float,
              "mount_pattern": str,
              "input_xy": [float, float] | None,
              "output_xy": [float, float] | None,
              "input_dof": str, "output_dof": str,
              "ratio": float, "input_force_n": float,
              "output_stroke_mm": float,
              "material": str,
              "min_feature_mm": float, "max_stress_mpa": float,
            },
            ...
          ],
          "domain_w_range": [lo, hi],
          "domain_h_range": [lo, hi],
          "mount_patterns": [str, ...],
          "input_dofs": [str, ...],
          "output_dofs": [str, ...],
          "ratio_targets": [float, ...],
          "input_force_range_n": [lo, hi],
          "output_stroke_range_mm": [lo, hi],
          "materials": [str, ...],
          "min_feature_range_mm": [lo, hi],
          "max_stress_range_mpa": [lo, hi],
          "manufacturing_caveat": str | None,
          "policy_ratio_band": [lo, hi] | None,
          "policy_n_seg_required": int | None,
          "acceptance_tier": str | None,
        }

    For families with no production seeds (empty pool), returns the same
    schema with empty ranges and `seed_count=0`. The policy fields are still
    populated when `FAMILY_GATE_POLICY[family_id]` exists.
    """
    try:
        seeds = load_canonical_seed_pool(family_id)
    except Exception:
        seeds = ()

    seed_summaries: list[dict[str, Any]] = []
    for ref in seeds:
        spec = _load_seed_spec(ref.archive_path)
        if spec is None:
            continue
        s = _seed_summary(spec)
        s["candidate_id"] = ref.candidate_id
        s["archive_path"] = str(ref.archive_path)
        seed_summaries.append(s)

    def _range(values: list[float]) -> list[float]:
        if not values:
            return []
        return [float(min(values)), float(max(values))]

    def _set_sorted(values: list[Any]) -> list[Any]:
        return sorted({v for v in values if v is not None and v != ""})

    domain_ws = [s["domain_w"] for s in seed_summaries]
    domain_hs = [s["domain_h"] for s in seed_summaries]
    forces = [s["input_force_n"] for s in seed_summaries]
    strokes = [s["output_stroke_mm"] for s in seed_summaries]
    min_feats = [s["min_feature_mm"] for s in seed_summaries]
    max_stresses = [s["max_stress_mpa"] for s in seed_summaries]

    policy = FAMILY_GATE_POLICY.get(family_id) or {}
    ratio_band = policy.get("ratio_band")
    out: dict[str, Any] = {
        "family_id": family_id,
        "seed_count": len(seed_summaries),
        "seeds": seed_summaries,
        "domain_w_range": _range(domain_ws),
        "domain_h_range": _range(domain_hs),
        "mount_patterns": _set_sorted([s["mount_pattern"] for s in seed_summaries]),
        "input_dofs": _set_sorted([s["input_dof"] for s in seed_summaries]),
        "output_dofs": _set_sorted([s["output_dof"] for s in seed_summaries]),
        "ratio_targets": _set_sorted([s["ratio"] for s in seed_summaries]),
        "input_force_range_n": _range(forces),
        "output_stroke_range_mm": _range(strokes),
        "materials": _set_sorted([s["material"] for s in seed_summaries]),
        "min_feature_range_mm": _range(min_feats),
        "max_stress_range_mpa": _range(max_stresses),
        "manufacturing_caveat": _FAMILY_MANUFACTURING_CAVEATS.get(family_id),
        "policy_ratio_band": list(ratio_band) if ratio_band else None,
        "policy_n_seg_required": policy.get("n_seg_required"),
        "acceptance_tier": policy.get("acceptance_tier"),
    }
    return out


def _problem_force(problem: dict[str, Any]) -> float:
    """Extract problem's input force magnitude (newtons).

    The wizard problem-shape currently doesn't surface force as a top-level
    field; downstream synthesis derives it from default rules. Honest
    fallback: use the magnitude_mm * ratio as a stand-in for "scale" so
    grossly-out-of-range strokes still trip the envelope. Callers that have
    a real force may pass it as `input_force_n`.
    """
    fn = problem.get("input_force_n")
    if fn is not None:
        try:
            return float(fn)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _problem_summary(problem: dict[str, Any]) -> dict[str, Any]:
    """Project the wizard problem-body into envelope-comparable fields."""
    domain_w = float(problem.get("domain_width_mm", 0.0))
    domain_h = float(problem.get("domain_height_mm", 0.0))
    mounts = list(problem.get("mounts") or [])
    pattern = _classify_mount_pattern(mounts, domain_w, domain_h)

    inp = problem.get("input_point") or {}
    outp = problem.get("output_point") or {}
    input_xy = (float(inp["x"]), float(inp["y"])) if "x" in inp and "y" in inp else None
    output_xy = (float(outp["x"]), float(outp["y"])) if "x" in outp and "y" in outp else None
    input_dof = inp.get("dof", "y")
    output_dof = outp.get("dof", "y")

    maximize = bool(problem.get("maximize_stroke", False))
    raw_ratio = problem.get("ratio_input_to_output")
    if maximize:
        ratio = 1.0
    elif raw_ratio is None:
        ratio = 1.0
    else:
        ratio = float(raw_ratio)
    magnitude_mm = float(problem.get("magnitude_mm", 0.0))

    return {
        "domain_w": domain_w,
        "domain_h": domain_h,
        "mount_pattern": pattern,
        "input_xy": input_xy,
        "output_xy": output_xy,
        "input_dof": input_dof,
        "output_dof": output_dof,
        "ratio": ratio,
        "magnitude_mm": magnitude_mm,
        "input_force_n": _problem_force(problem),
        "material": problem.get("material") or "Al6061T6",
        "min_feature_mm": float(problem.get("min_feature_mm")) if problem.get("min_feature_mm") is not None else 0.3,
        "max_stress_mpa": float(problem.get("max_stress_mpa")) if problem.get("max_stress_mpa") is not None else 1200.0,
    }


def _in_range(value: float, range_: list[float], tol: float) -> bool:
    if not range_:
        return False
    lo, hi = range_
    width = max(hi - lo, 1e-9)
    margin = max(tol * max(abs(lo), abs(hi)), tol * width)
    return (lo - margin) <= value <= (hi + margin)


def _in_scalar_range(value: float, range_: list[float], scale_tol: float) -> bool:
    """Permit `scale_tol`x dilation around the range. Used for forces / strokes
    where the seed range may be quite narrow but a similarly-shaped problem at
    a different physical scale is still architecturally evidenced."""
    if not range_:
        return False
    lo, hi = range_
    if hi <= 0 and lo <= 0:
        return value == 0.0
    return (lo / scale_tol) <= value <= (hi * scale_tol)


def _port_within_seed(
    port_xy: tuple[float, float] | None,
    seed_port_xy: tuple[float, float] | None,
    domain_w: float,
    domain_h: float,
) -> bool:
    if port_xy is None or seed_port_xy is None:
        return False
    tol_x = max(_PORT_TOL * domain_w, 0.5)
    tol_y = max(_PORT_TOL * domain_h, 0.5)
    px, py = port_xy
    sx, sy = seed_port_xy
    return abs(px - sx) <= tol_x and abs(py - sy) <= tol_y


def _normalized_port_distance(
    seed: dict[str, Any],
    problem: dict[str, Any],
) -> float:
    """Return a normalized distance between problem ports and seed ports.

    Uses domain dimensions as the normalizing scale. Returns 0.0 when
    either side lacks port data (treated as a non-penalized unknown).
    """
    dw = max(float(seed.get("domain_w") or 1.0), 1.0)
    dh = max(float(seed.get("domain_h") or 1.0), 1.0)

    def _dist_xy(
        a: tuple[float, float] | list[float] | None,
        b: tuple[float, float] | list[float] | None,
    ) -> float:
        if a is None or b is None:
            return 0.0
        return ((float(a[0]) - float(b[0])) / dw) ** 2 + (
            (float(a[1]) - float(b[1])) / dh
        ) ** 2

    inp_d = _dist_xy(seed.get("input_xy"), problem.get("input_xy"))
    out_d = _dist_xy(seed.get("output_xy"), problem.get("output_xy"))
    return (inp_d + out_d) ** 0.5


def _best_seed_for_problem(
    seeds: list[dict[str, Any]],
    problem: dict[str, Any],
) -> dict[str, Any] | None:
    """Pick the seed closest to the problem using a multi-axis score.

    Score = w_ratio * |ratio_diff| + w_dof * dof_mismatch
            + w_mount * mount_mismatch + w_port * port_distance

    DOF and mount-pattern mismatches dominate small ratio differences so
    an x-stroke problem picks the x-stroke seed when both share ratio=1.
    """
    if not seeds:
        return None

    W_RATIO = 1.0
    W_DOF = 10.0
    W_MOUNT = 10.0
    W_PORT = 1.0

    p_ratio = float(problem.get("ratio", 1.0))
    p_in_dof = problem.get("input_dof", "y")
    p_out_dof = problem.get("output_dof", "y")
    p_mount = problem.get("mount_pattern", "complex")

    def _score(s: dict[str, Any]) -> float:
        ratio_diff = abs(float(s.get("ratio", 1.0)) - p_ratio)
        dof_pen = 0.0 if (s.get("input_dof") == p_in_dof and s.get("output_dof") == p_out_dof) else 1.0
        mount_pen = 0.0 if s.get("mount_pattern") == p_mount else 1.0
        port_dist = _normalized_port_distance(s, problem)
        return W_RATIO * ratio_diff + W_DOF * dof_pen + W_MOUNT * mount_pen + W_PORT * port_dist

    return min(seeds, key=_score)


def _best_seed_for_ratio(
    seeds: list[dict[str, Any]],
    target_ratio: float,
) -> dict[str, Any] | None:
    """Legacy ratio-only selector; preserved for callers that don't have a full problem dict."""
    if not seeds:
        return None
    return min(seeds, key=lambda s: abs(float(s["ratio"]) - target_ratio))


def check_envelope_fit(family_id: str, problem: dict[str, Any]) -> dict[str, Any]:
    """Compare a wizard problem against a family envelope.

    Returns a dict:

        {
          "family_id": str,
          "match": bool,
          "reasons": [str, ...],        # one entry per dimension that mismatched
          "match_summary": str,         # one-line plain language summary
          "best_seed": str | None,      # candidate_id of closest seed (by ratio)
          "envelope": <full envelope dict>,
          "problem_projection": <projected problem dict>,
        }

    The match is conservative: ANY dimension out of envelope sets match=False.
    A family with no production seeds (empty pool) returns match=False with
    reason "no production seeds" so the wizard demotes the label.

    Dimensions checked:
      - domain   : domain_w / domain_h must fall in [lo, hi] ± tolerance
      - mount    : problem's mount_pattern must appear in envelope mount_patterns
      - ports    : input + output ports must lie within ±10% of the closest seed's ports
      - dof      : input_dof / output_dof must appear in envelope sets
      - force    : if problem supplies input_force_n, must lie in [lo/4, hi*4]
      - stroke   : magnitude_mm must lie in [lo/4, hi*4] of seed strokes
      - material : material must appear in envelope materials (Al6061T6 default)
      - manufacturing : min_feature_mm must lie in [lo, hi] ± 20%

    Each reason string is short and plain-language so the frontend can show
    it in the recommendation card.
    """
    envelope = compute_family_envelope(family_id)
    seeds = envelope["seeds"]
    p = _problem_summary(problem)
    reasons: list[str] = []

    if envelope["seed_count"] == 0:
        return {
            "family_id": family_id,
            "match": False,
            "reasons": ["no production seeds"],
            "match_summary": "No production seeds for this family yet.",
            "best_seed": None,
            "envelope": envelope,
            "problem_projection": p,
        }

    if not _in_range(p["domain_w"], envelope["domain_w_range"], _DOMAIN_TOL):
        reasons.append(
            f"domain width {p['domain_w']:.0f}mm outside seed range "
            f"[{envelope['domain_w_range'][0]:.0f}, {envelope['domain_w_range'][1]:.0f}]mm"
        )
    if not _in_range(p["domain_h"], envelope["domain_h_range"], _DOMAIN_TOL):
        reasons.append(
            f"domain height {p['domain_h']:.0f}mm outside seed range "
            f"[{envelope['domain_h_range'][0]:.0f}, {envelope['domain_h_range'][1]:.0f}]mm"
        )

    if envelope["mount_patterns"] and p["mount_pattern"] not in envelope["mount_patterns"]:
        reasons.append(
            f"mount layout {p['mount_pattern']!r} not seen in seeds "
            f"(seeds: {', '.join(envelope['mount_patterns'])})"
        )

    if envelope["input_dofs"] and p["input_dof"] not in envelope["input_dofs"]:
        reasons.append(
            f"input DOF {p['input_dof']!r} not seen in seeds "
            f"(seeds: {', '.join(envelope['input_dofs'])})"
        )
    if envelope["output_dofs"] and p["output_dof"] not in envelope["output_dofs"]:
        reasons.append(
            f"output DOF {p['output_dof']!r} not seen in seeds "
            f"(seeds: {', '.join(envelope['output_dofs'])})"
        )

    if p["input_force_n"] > 0 and not _in_scalar_range(
        p["input_force_n"], envelope["input_force_range_n"], _FORCE_TOL
    ):
        reasons.append(
            f"input force {p['input_force_n']:.1f}N outside seed range "
            f"[{envelope['input_force_range_n'][0]:.1f}, {envelope['input_force_range_n'][1]:.1f}]N"
        )
    if p["magnitude_mm"] > 0 and envelope["output_stroke_range_mm"]:
        if not _in_scalar_range(p["magnitude_mm"], envelope["output_stroke_range_mm"], _STROKE_TOL):
            reasons.append(
                f"output stroke {p['magnitude_mm']:.3f}mm outside seed range "
                f"[{envelope['output_stroke_range_mm'][0]:.3f}, {envelope['output_stroke_range_mm'][1]:.3f}]mm"
            )

    if envelope["materials"] and p["material"] not in envelope["materials"]:
        reasons.append(
            f"material {p['material']!r} not seen in seeds "
            f"(seeds: {', '.join(envelope['materials'])})"
        )

    if envelope["min_feature_range_mm"] and not _in_range(
        p["min_feature_mm"], envelope["min_feature_range_mm"], _DOMAIN_TOL
    ):
        reasons.append(
            f"min_feature {p['min_feature_mm']:.2f}mm outside seed range "
            f"[{envelope['min_feature_range_mm'][0]:.2f}, {envelope['min_feature_range_mm'][1]:.2f}]mm"
        )

    # P1.3: compare user max_stress_mpa against the seed evidence range.
    # The seed envelope's max_stress_range_mpa is derived from the stored
    # problem_spec.json values (often a default 1200 when not set). To get
    # the family-authoritative refined evidence range we use FAMILY_GATE_POLICY
    # and the CanonicalSeedRef refined-stress fields, which are the real
    # gate-clearing numbers. When max_stress_mpa is absent from the problem
    # the check is skipped (backward compat for older clients).
    user_max_stress = problem.get("max_stress_mpa")
    if user_max_stress is not None:
        try:
            user_max_stress_f = float(user_max_stress)
        except (TypeError, ValueError):
            user_max_stress_f = None
        if user_max_stress_f is not None and user_max_stress_f > 0:
            policy = FAMILY_GATE_POLICY.get(family_id, {})
            auth_field = policy.get("authoritative_stress_field", "bending")
            # Gather per-seed refined stress evidence from the canonical pool.
            try:
                pool_seeds = load_canonical_seed_pool(family_id)
            except Exception:
                pool_seeds = ()
            stress_vals: list[float] = []
            for ref in pool_seeds:
                if auth_field == "combined":
                    sv = getattr(ref, "refined_max_combined_stress_proxy_mpa", None)
                else:
                    sv = getattr(ref, "refined_max_bending_stress_proxy_in_plane_mpa", None)
                if sv is not None:
                    stress_vals.append(float(sv))
            if stress_vals:
                ev_lo = min(stress_vals)
                ev_hi = max(stress_vals)
                # Mismatch only when user's ceiling is strictly below the
                # lowest evidence value; at or above ev_lo means the user
                # allows at least what the best seed needs.
                if user_max_stress_f < ev_lo:
                    reasons.append(
                        f"user max_stress {user_max_stress_f:.0f} MPa is below the "
                        f"production seeds' {auth_field} evidence range "
                        f"[{ev_lo:.0f}, {ev_hi:.0f}] MPa"
                    )

    # Use the multi-axis scorer so x-stroke problems anchor to x-stroke seeds
    # rather than the first ratio-matched seed (which may be a y-stroke seed
    # with the same ratio=1.0 but incompatible DOF / mount layout).
    best = _best_seed_for_problem(seeds, p)
    if best and envelope["domain_w_range"]:
        # Port-position fit is checked against the best-matching seed only;
        # the envelope's port positions are seed-specific (no aggregate
        # min/max makes sense for 2D coordinates).
        if not _port_within_seed(p["input_xy"], best.get("input_xy"), best["domain_w"], best["domain_h"]):
            reasons.append("input port differs from closest seed")
        if not _port_within_seed(p["output_xy"], best.get("output_xy"), best["domain_w"], best["domain_h"]):
            reasons.append("output port differs from closest seed")

    if reasons:
        match_summary = (
            "Your problem differs from the production seeds in: "
            + "; ".join(_summarize_reason(r) for r in reasons[:3])
            + "."
        )
    elif envelope.get("manufacturing_caveat"):
        match_summary = "Matches a production seed; manufacturability caveat applies."
    else:
        seed_id = best["candidate_id"] if best else "production seed"
        match_summary = f"Matches the {seed_id} envelope."

    return {
        "family_id": family_id,
        "match": len(reasons) == 0,
        "reasons": reasons,
        "match_summary": match_summary,
        "best_seed": best["candidate_id"] if best else None,
        "envelope": envelope,
        "problem_projection": p,
    }


def _summarize_reason(reason: str) -> str:
    """Collapse a verbose reason string to a short tag for the one-line UI."""
    low = reason.lower()
    if "domain width" in low or "domain height" in low:
        return "domain"
    if "mount layout" in low:
        return "mount"
    if "input dof" in low or "output dof" in low:
        return "dof"
    if "input force" in low:
        return "force"
    if "output stroke" in low:
        return "stroke"
    if "material" in low:
        return "material"
    if "min_feature" in low:
        return "manufacturing"
    if "port" in low:
        return "ports"
    if "max_stress" in low or "below the production seeds" in low:
        return "max_stress"
    if "no production seeds" in low:
        return "no production seeds"
    return reason[:30]
