"""Lever 1: metric-specific actionable proposer feedback.

The champion feedback (`proposer._build_feedback`) gives the LLM only kill-reason
COUNTS plus generic examples. The 2026-06-13 baseline diagnostics showed that at
the hard rungs the proposer's near-misses fail on SPECIFIC gates with the ratio
already on target — T2 on `parasitic_frac` (0.06-0.08 vs 0.05), T3 on the F1
resonance floor (235-270 Hz vs 300). Count-only feedback never surfaces those
values or a corrective direction.

`build_metric_feedback` ranks the killed proposals by closeness-to-passing, and
for the closest ones lists the EXACT measured value, the limit, and the margin on
each failed gate, then emits a targeted design hint for whichever wall dominates.

This is an LLM-side lever (prompt/feedback only). It is opt-in: callers pass it as
`feedback_builder` to `propose_and_screen`; the default remains the count-only
champion, so champion runs stay bit-reproducible.

Spec: docs/superpowers/specs/2026-06-13-proposer-gym-iterative-improvement-design.md
Evidence: docs/experiments/2026-06-13-proposer-gym-baseline.md
"""
from __future__ import annotations

from collections import Counter

from flexure_designer_gen3.builder.proposer_score import record_partial_credit
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec


def build_metric_feedback(
    records: list[ScreenRecord],
    screen_spec: ScreenSpec,
    top_k: int = 6,
) -> str:
    """Metric-specific feedback for the next proposer round.

    Lists the `top_k` killed proposals closest to passing with the exact failed
    gate values + limits, then a targeted hint for the dominant failure mode.
    Returns "" when there are no killed records (nothing to learn from).
    """
    killed = [r for r in records if r.verdict == "kill"]
    if not killed:
        return ""

    target = getattr(screen_spec, "target_ratio", None)
    rel_tol = getattr(screen_spec, "ratio_rel_tol", 0.5) or 0.5
    max_par = getattr(screen_spec, "max_parasitic_frac", None)
    max_tilt = getattr(screen_spec, "max_tilt_rad_per_mm", None)
    min_f1 = getattr(screen_spec, "min_first_mode_clamped_hz", None)

    ranked = sorted(killed, key=lambda r: record_partial_credit(r, target), reverse=True)

    dim: Counter[str] = Counter()
    lines = [
        "Your CLOSEST proposals so far and EXACTLY which gate each one missed "
        "(fix these specific numbers, do not change what already passes):",
    ]
    for r in ranked[:top_k]:
        parts: list[str] = []

        if target and r.ratio is not None:
            rel = abs(r.ratio - target) / abs(target)
            if rel <= rel_tol:
                parts.append(f"ratio={r.ratio:.1f} ON TARGET ({target:.0f}:1) — keep this")
            else:
                parts.append(f"ratio={r.ratio:.1f} vs target {target:.0f} (off {rel * 100:.0f}%)")
                dim["ratio"] += 1

        if max_par is not None and r.parasitic_frac is not None and r.parasitic_frac > max_par:
            over = (r.parasitic_frac / max_par - 1.0) * 100.0
            parts.append(
                f"parasitic_frac={r.parasitic_frac:.3f} EXCEEDS limit {max_par:.3f} "
                f"(+{over:.0f}%)"
            )
            dim["parasitic"] += 1

        if max_tilt is not None and r.tilt_rad_per_mm is not None and r.tilt_rad_per_mm > max_tilt:
            parts.append(
                f"tilt={r.tilt_rad_per_mm:.4f} EXCEEDS limit {max_tilt:.4f} rad/mm"
            )
            dim["tilt"] += 1

        for reason in r.kill_reasons:
            if reason.startswith("first_mode_clamped_below_floor"):
                detail = reason.split(":", 1)[1].strip() if ":" in reason else reason
                parts.append(f"first mode {detail}")
                dim["f1"] += 1
            elif reason.startswith("interference_kill"):
                dim["interference"] += 1
            elif reason.startswith("envelope_violation"):
                detail = reason.split(":", 1)[1].strip() if ":" in reason else reason
                parts.append(f"ENVELOPE {detail}")
                dim["envelope"] += 1
            elif reason.startswith("mfg_geometry_kill"):
                # "mfg_geometry_kill: <check_id> <ids>" from the screen's
                # cheap manufacturability-geometry gate (Gate K).
                detail = reason.split(":", 1)[1].strip() if ":" in reason else reason
                cid = detail.split(" ", 1)[0]
                parts.append(f"NOT MANUFACTURABLE ({detail})")
                dim[f"mfg_{cid}"] += 1

        if parts:
            lines.append("  - " + "; ".join(parts))

    hints: list[str] = []
    if dim["parasitic"] or dim["tilt"]:
        hints.append(
            "PARASITIC/TILT is your dominant wall: the reduction ratio is on target "
            "but the output is not a clean straight line. Make the FINAL stage a "
            "dedicated parallel-guide or compound_parallelogram whose motion_axis "
            "matches the output direction, attach the output at the stage CENTER, and "
            "keep the final guide blades symmetric so off-axis motion and tilt cancel."
        )
    if dim["f1"]:
        floor = f">= {min_f1:.0f} Hz" if min_f1 else "the floor"
        hints.append(
            f"FIRST-MODE RESONANCE is your dominant wall (need {floor}). Your "
            "mechanisms are too compliant: prefer a STIFFER single-stage topology, use "
            "SHORTER and THICKER final-stage blades, avoid deep "
            "lever->...->guide cascades, and minimize long slender couplers."
        )
    if dim["envelope"]:
        hints.append(
            "ENVELOPE: members extend OUTSIDE the width/height budget. If this is a "
            "MIRRORED goal, the mirror op ~DOUBLES the width — so shorten each "
            "lever's input_arm and shrink lateral_offset_mm so the MIRRORED arm "
            "stays inside the budget. Check the full footprint, not just origins."
        )
    if dim["interference"] and not (dim["parasitic"] or dim["f1"]):
        hints.append(
            "INTERFERENCE: members overlap. Increase lateral_offset_mm and coupler "
            "lengths so lever arms clear guide blades and stages; keep >= 1.5 mm "
            "clearance between all non-attached members."
        )
    if dim["mfg_overlap"]:
        hints.append(
            "FUSED/EMBEDDED BLADE (most common failure): a connecting blade — "
            "usually the COUPLER — is rendered INSIDE or flush-along the rigid body "
            "(the stage/island) it connects to. In the monolithic part that blade "
            "is fused solid and CANNOT FLEX, so the mechanism does not work. A "
            "flexure blade must touch the bodies it links ONLY AT ITS END PORTS, "
            "with clear empty space along its whole length. Place the coupler so it "
            "SPANS THE GAP between the driving member and the stage (perpendicular "
            "to the stage edge it attaches to), never running along or overlapping "
            "the stage body."
        )
    if dim["mfg_crossing"]:
        hints.append(
            "CROSSING ARMS: two non-connected members' centerlines cross — in the "
            "rendered part they intersect in solid material. Reroute (offset/angle) "
            "so non-connected members never pass over each other."
        )
    if dim["mfg_grounding_topo"]:
        hints.append(
            "FLOATING SUBASSEMBLY: a member has no connectivity path to any mount "
            "anchor. Every functional member must reach ground — directly or through "
            "the chain. Add the missing connection (coincident ports) or a mount."
        )
    if dim["mfg_mount_tab_blocked"]:
        hints.append(
            "NO ROOM TO GROUND: a mount anchor has no clear route to the outer "
            "frame (the mechanism blocks every direction). Reposition the mount to "
            "an edge, or open space around it, so its blade root can be anchored in "
            "solid frame material."
        )
    if dim["ratio"] and not dim["parasitic"] and not dim["f1"]:
        hints.append(
            f"RATIO: some proposals miss the {target:.0f}:1 target — adjust lever "
            "input_arm/output_arm so |input/output| approaches the target."
        )

    if hints:
        lines.append("")
        lines.append("FOCUS FOR YOUR NEXT PROPOSALS (in priority order):")
        lines.extend("  * " + h for h in hints)

    return "\n".join(lines)
