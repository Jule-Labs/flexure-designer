"""Proposer benchmark ladder ("the gym").

A versioned suite of design goals on a difficulty ladder, each with a known
target. Pure data + builders: no scoring, no I/O, no proposer logic. The scorer
lives in proposer_score.py; the runner in scripts/run_proposer_bench.py.

Spec: docs/superpowers/specs/2026-06-13-proposer-gym-iterative-improvement-design.md
"""
from __future__ import annotations

from dataclasses import dataclass

from flexure_designer_gen3.builder.tree_screen import ScreenSpec

BENCH_VERSION = "v1"


@dataclass(frozen=True)
class BenchGoal:
    """One benchmark goal.

    id              stable identifier (used as the leaderboard/scoreboard key).
    tier            difficulty tier "T0".."T4".
    goal_text       the natural-language goal fed verbatim to the proposer.
    target_ratio    |input/output| target for the cheap screen.
    expected_sign   "same" | "opposite" | None (None = no sign gate).
    envelope_wh_mm  (width, height) envelope budget in mm, or None.
    dual_z_gain     target_z_per_input_mm for a 2-DOF mirrored goal, or None.
    min_f1_hz       clamped-F1 floor (Hz) for the screen, or None.
    known_winner    path to a saved winning composition (calibration / optional
                    few-shot), or None if none exists yet.
    notes           free-text provenance.
    """

    id: str
    tier: str
    goal_text: str
    target_ratio: float
    expected_sign: str | None = None
    envelope_wh_mm: tuple[float, float] | None = None
    dual_z_gain: float | None = None
    min_f1_hz: float | None = None
    known_winner: str | None = None
    notes: str = ""


# Goal strings are the exact strings used in the real runs that established the
# ladder (runs_gen3/.compositions/<run>/run_report.json["goal"]).
_T0_GUIDE = (
    "A 1:1 motion guide: a single rigid stage that translates along one axis "
    "with zero amplification, held to the frame by parallel blade flexures so it "
    "moves in a clean straight line. Output displacement equals input "
    "displacement (ratio 1:1)."
)

_T1_REDUCER_10X = (
    "High-precision 10:1 motion REDUCER: input stroke is 10x larger than output "
    "stroke (use levers with input_arm larger than output_arm); final stage "
    "should be a clean straight-line guide output"
)

_T1_REDUCER_15X = (
    "a 15:1 motion reducer, driving a rigid island that is connected to the "
    "envelope via flexure linkages on two sides."
)

_T2_PRINTABLE_100X = (
    "WLI Z-stage 100:1 high-precision motion REDUCER: input stroke 100x larger "
    "than output stroke. This part will be FDM-printed THEN wire-EDM cut: EVERY "
    "compliant member (hinges, blades, couplers) must be >= 0.85 mm thick — "
    "design AT that thickness and recover compliance with LONGER members, never "
    "thinner ones. Maximize the operating first structural resonance (input held "
    "by a motorized screw, 0.5 kg payload on output): prefer single-stage lever "
    "-> compound_parallelogram(motion_axis y) with thick SHORT final-stage "
    "blades. COMPACT layouts strongly preferred: fold the chain back along the "
    "long input arm with fold_deg=180 where clearance allows, and keep >= 1.5 mm "
    "clearance between ALL non-attached members (the screen kills interference "
    "and fold collisions). Final stage must be the cleanest straight-line guide."
)

_T3_MIRRORED_2DOF = (
    "2-DOF WLI Z-stage: MIRRORED twin 100:1 reduction trains driving one shared "
    "output stage; two motorized screw actuators (one per input); piston Z "
    "motion via common-mode drive, tilt via differential drive. Reduction 100:1 "
    "(input/output), NEVER amplification. The composition root MUST be a mirror "
    "op. The shared final stage is automatic (members straddling the mirror axis "
    "dedupe); ROUTE THE LEVER ARMS CLEAR of guide blades and stages: use "
    "lateral_offset_mm (e.g. -8 to -15) and generous coupler lengths so members "
    "do not cross at the same height. The mechanism must fit within a "
    "220.0 mm x 120.0 mm envelope."
)

_BENCH_V1: tuple[BenchGoal, ...] = (
    BenchGoal(
        id="T0_guide_1to1",
        tier="T0",
        goal_text=_T0_GUIDE,
        target_ratio=1.0,
        notes="Sanity rung — proposer already solves this. Regression guard.",
    ),
    BenchGoal(
        id="T1_reducer_10x",
        tier="T1",
        goal_text=_T1_REDUCER_10X,
        target_ratio=10.0,
        notes="Solved (p4_reducer_10x had 15 candidates). Baseline + guard.",
    ),
    BenchGoal(
        id="T1_reducer_15x",
        tier="T1",
        goal_text=_T1_REDUCER_15X,
        target_ratio=15.0,
        notes="Solved (ui_20260612T091107 had 12 candidates). Baseline + guard.",
    ),
    BenchGoal(
        id="T2_printable_100x",
        tier="T2",
        goal_text=_T2_PRINTABLE_100X,
        target_ratio=100.0,
        known_winner="docs/experiments/artifacts/proposer-gym-fixtures/p9_100x_printable_winner.json",
        notes="0/48 today. First real climb. Winner controller-derived.",
    ),
    BenchGoal(
        id="T3_mirrored_2dof_100x",
        tier="T3",
        goal_text=_T3_MIRRORED_2DOF,
        target_ratio=100.0,
        envelope_wh_mm=(220.0, 120.0),
        dual_z_gain=0.01,
        min_f1_hz=300.0,
        known_winner="docs/experiments/artifacts/proposer-gym-fixtures/p11_2dof_mirrored_winner.json",
        notes="0/48 today. Second climb. Winner controller-derived (p11).",
    ),
)

_REGISTRY: dict[str, tuple[BenchGoal, ...]] = {"v1": _BENCH_V1}


def load_bench(version: str = BENCH_VERSION) -> tuple[BenchGoal, ...]:
    """Return the goal tuple for *version*. Raises ValueError on unknown version."""
    if version not in _REGISTRY:
        raise ValueError(
            f"unknown bench version {version!r}; known: {sorted(_REGISTRY)}"
        )
    return _REGISTRY[version]


def bench_goal_to_screen_spec(goal: BenchGoal) -> ScreenSpec:
    """Build the cheap-screen ScreenSpec for a goal (mirrors run_tree_proposer)."""
    envelope_budget = None
    if goal.envelope_wh_mm is not None:
        from flexure_designer_gen3.builder.composition import EnvelopeRect  # noqa: PLC0415
        w, h = goal.envelope_wh_mm
        envelope_budget = EnvelopeRect(width_mm=w, height_mm=h)

    dual_spec = None
    if goal.dual_z_gain is not None:
        from flexure_designer_gen3.builder.dual_drive import DualDriveSpec  # noqa: PLC0415
        dual_spec = DualDriveSpec(target_z_per_input_mm=goal.dual_z_gain)

    return ScreenSpec(
        target_ratio=goal.target_ratio,
        ratio_rel_tol=0.5,
        expected_sign=goal.expected_sign,
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
        envelope_budget=envelope_budget,
        dual_spec=dual_spec,
        min_first_mode_clamped_hz=goal.min_f1_hz,
    )


def bench_goal_extra_guidance(goal: BenchGoal) -> str | None:
    """Return the dual-drive guidance block for a 2-DOF goal, else None."""
    if goal.dual_z_gain is None:
        return None
    from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance  # noqa: PLC0415
    return build_multi_dof_guidance(min_first_mode_clamped_hz=goal.min_f1_hz)


# For the HELD-OUT (non-leaked) few-shot test: show each goal a VERIFIED winner
# from a DIFFERENT but related reduction-train goal — never its own answer. This
# measures whether a related example helps the proposer GENERALISE, vs. the
# leaked own-winner few-shot which only measures replication.
_HOLDOUT_WINNER: dict[str, str] = {
    "T2_printable_100x": "docs/experiments/artifacts/proposer-gym-fixtures/p11_2dof_mirrored_winner.json",
    "T3_mirrored_2dof_100x": "docs/experiments/artifacts/proposer-gym-fixtures/p9_100x_printable_winner.json",
}


def bench_goal_fewshot(
    goal: BenchGoal, repo_root: "str | None" = None, holdout: bool = False,
) -> str:
    """Lever 2: a worked-example block built from a known winner.

    holdout=False (default): the goal's OWN known winner — measures replication
    (leaked for the same rung). holdout=True: a related winner from a DIFFERENT
    rung (see ``_HOLDOUT_WINNER``) framed as "adapt the principles, do not copy" —
    measures generalisation. Returns "" when no winner is available/readable.
    """
    winner = _HOLDOUT_WINNER.get(goal.id) if holdout else goal.known_winner
    if not winner:
        return ""
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    packaged = Path(__file__).with_name("_fixtures")
    default_root = packaged if packaged.is_dir() else Path(__file__).resolve().parents[3]
    root = Path(repo_root) if repo_root else default_root
    try:
        data = json.loads((root / winner).read_text())
    except Exception:
        return ""
    compact = json.dumps(data.get("tree", data), separators=(",", ":"))

    if holdout:
        return (
            "\n=== RELATED WORKED EXAMPLE — adapt the PRINCIPLES (do NOT copy) ===\n"
            "A VERIFIED winner from a DIFFERENT but related reduction-train goal "
            "(NOT this exact spec). Do not reproduce it; ADAPT its principles to "
            "THIS goal: a lever provides the reduction (input_arm >> output_arm); a "
            "compound_parallelogram precision stage + a final guide give clean, "
            "low-parasitic output; keep the train SHALLOW with SHORT THICK final "
            "blades for stiffness. Shown as a nested tree for clarity:\n"
            f"{compact}\n"
        )

    if goal.dual_z_gain is not None:
        lesson = (
            "This is a VERIFIED MIRRORED 2-DOF winner whose clamped first mode is "
            "~918 Hz (well above the 300 Hz floor that kills most proposals). The "
            "stiffness comes from ONE shallow reduction train per side "
            "(lever -> compound_parallelogram -> guide, NOT deep cascades) and "
            "SHORT, THICK final-stage blades. Replicate this mirror(...) topology "
            "and keep the train shallow + the final blades stiff."
        )
    else:
        lesson = (
            f"This is a VERIFIED, FDM+EDM-MANUFACTURABLE {goal.target_ratio:.0f}:1 "
            "single-train winner with LOW parasitic, clean straight-line output. The "
            "reduction comes from the lever (input_arm >> output_arm); the CLEAN "
            "output comes from a compound_parallelogram(motion_axis y) precision "
            "stage feeding a final guide that cancels off-axis motion and tilt. "
            "Replicate this lever -> compound_parallelogram -> guide chain to keep "
            "parasitic_frac under the limit."
        )

    return (
        "\n=== WORKED EXAMPLE — replicate this PROVEN topology ===\n"
        "A real composition that passes ALL gates for a goal of this class (shown "
        "as a nested tree for clarity; translate the SAME topology into your flat "
        "node-list output format, tuning params as needed):\n"
        f"{compact}\n"
        f"WHY IT CLEARS THE GATES: {lesson}\n"
    )


def bench_goal_reflection(goal: BenchGoal) -> str:
    """Lever 3: a self-check block asking the model to filter its OWN proposals
    against the gates that kill most attempts (ratio, parasitic, and — for 2-DOF
    goals — the F1 floor) before emitting them.
    """
    floor = goal.min_f1_hz
    lines = [
        "\n=== SELF-CHECK BEFORE EMITTING (apply to EVERY proposal) ===",
        "Most proposals die on a SPECIFIC gate. Before you output a proposal, "
        "verify it passes ALL of these; discard and redesign any that would fail — "
        "only emit proposals that pass your own check:",
        f"1. RATIO: |input/output| within +/-50% of {goal.target_ratio:.0f} "
        "(set lever input_arm/output_arm accordingly).",
        "2. OUTPUT CLEANLINESS (parasitic_frac < 0.05): the FINAL stage must cancel "
        "off-axis motion — end on a compound_parallelogram(motion_axis y) or a "
        "parallel guide, NEVER a bare lever or single blade.",
    ]
    if goal.dual_z_gain is not None:
        lines.append(
            f"3. STIFFNESS (clamped first mode >= {floor:.0f} Hz): keep the train "
            "SHALLOW (few stages) with SHORT, THICK final-stage blades; deep "
            "lever->...->guide cascades and long slender couplers fail this gate."
        )
        if goal.envelope_wh_mm is not None:
            w = goal.envelope_wh_mm[0]
            lines.append(
                f"4. MIRROR ENVELOPE (width <= {w:.0f} mm): the mirror op ~DOUBLES "
                "the assembly width, and the TOP verify failure for this goal is the "
                "twin lever arm ('mir_lever') sticking OUT past the envelope. Keep "
                "each lever's input_arm SHORT and lateral_offset_mm SMALL so the "
                f"MIRRORED arm stays within {w:.0f} mm — budget for the doubling."
            )
    return "\n".join(lines) + "\n"
