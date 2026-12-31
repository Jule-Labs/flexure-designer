"""CLI driver for the LLM-based composition-tree proposer (P3) + verify tier (P4).

Usage example:

    uv run python scripts/run_tree_proposer.py \\
        --goal "Clean 3x amplifier that routes a horizontal input to a vertical output" \\
        --target-ratio 0.333 --expected-sign opposite \\
        --n 16 --rounds 3 \\
        --artifacts-dir runs_gen3/.compositions/proposer_demo

    # Disable verify tier (screen-only, faster):
    uv run python scripts/run_tree_proposer.py \\
        --goal "..." --no-verify

    # Verify all screen survivors:
    uv run python scripts/run_tree_proposer.py \\
        --goal "..." --verify-top-k 0

Requires the proposer optional dependency:
    pip install "flexure-designer[proposer]"
or:
    pip install anthropic>=0.40

Exit codes:
  --verify (default): 0 iff ≥1 candidate reaches tier "verified" with badge "audit-valid"
                      3 if the search completed without a verified candidate
  --no-verify:        0 iff ≥1 screen survivor (old behaviour)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

# Allow running from the repo root without an editable install
_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO / "src"))


def _build_screen_spec(args: "argparse.Namespace", envelope_budget: "Any | None") -> "Any":
    """Construct a ScreenSpec from parsed CLI args.

    Extracted from main() so it can be exercised in unit tests without
    subprocess overhead.

    Parameters
    ----------
    args:
        Parsed argparse.Namespace — must have the fields set by the argument
        parser in main().
    envelope_budget:
        EnvelopeRect or None (already constructed from --envelope-width/height-mm
        by the caller).

    Returns
    -------
    ScreenSpec
    """
    sys.path.insert(0, str(_REPO / "src"))
    from flexure_designer_gen3.builder.tree_screen import ScreenSpec  # noqa: PLC0415

    dual_spec = None
    if getattr(args, "dual_z_gain", None) is not None:
        from flexure_designer_gen3.builder.dual_drive import DualDriveSpec  # noqa: PLC0415
        dual_spec = DualDriveSpec(target_z_per_input_mm=args.dual_z_gain)

    min_f1 = getattr(args, "min_f1_clamped_hz", None)

    return ScreenSpec(
        target_ratio=args.target_ratio,
        ratio_rel_tol=0.5,           # generous at screen tier
        expected_sign=args.expected_sign,
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=1e-3,
        min_buckling_load_factor=4.0,
        envelope_budget=envelope_budget,
        dual_spec=dual_spec,
        min_first_mode_clamped_hz=min_f1,
    )


def main() -> int:
    from flexure_designer_gen3.generation_status import NO_VERIFIED_CANDIDATE

    parser = argparse.ArgumentParser(
        description="Propose, screen, and verify flexure composition trees using an LLM.",
    )
    parser.add_argument(
        "--goal",
        required=True,
        help="Human-readable design goal (e.g. '3x amplifier with clean output').",
    )
    parser.add_argument(
        "--target-ratio",
        type=float,
        default=None,
        metavar="RATIO",
        help=(
            "Target |input/output| ratio for the cheap screen (the DSL-pinned "
            "screen convention: amplifiers are < 1). 1.0 = 1:1 guide, "
            "0.333 = 3x amplifier, 0.111 = 9x amplifier. Default: no ratio gate."
        ),
    )
    parser.add_argument(
        "--expected-sign",
        choices=["same", "opposite"],
        default=None,
        help=(
            "'same' = output moves in same direction as input; "
            "'opposite' = output inverted. Default: no sign gate."
        ),
    )
    parser.add_argument(
        "--n",
        type=int,
        default=16,
        metavar="N_PER_ROUND",
        help="Trees to request per round (default: 16).",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=3,
        metavar="MAX_ROUNDS",
        help="Maximum proposer rounds (default: 3).",
    )
    parser.add_argument(
        "--artifacts-dir",
        default=None,
        metavar="DIR",
        help="Directory for per-round artifacts (created if absent).",
    )
    parser.add_argument(
        "--model",
        default="claude-opus-4-8",
        help="Model ID (default: claude-opus-4-8).",
    )
    parser.add_argument(
        "--proposer",
        choices=["claudecli", "anthropic"],
        default="claudecli",
        help="Proposer backend. 'claudecli' routes through the local Claude Code "
             "CLI (your subscription — no API credits); 'anthropic' uses the paid "
             "Anthropic API (needs ANTHROPIC_API_KEY). Default: claudecli.",
    )
    parser.add_argument(
        "--envelope-width-mm",
        type=float,
        default=None,
        metavar="W_MM",
        help=(
            "Available plate/stage width in mm.  When both --envelope-width-mm and "
            "--envelope-height-mm are given, the cheap screen kills any tree whose "
            "module origins or anchor coordinates fall outside [0, W] × [0, H].  "
            "When omitted the screen is topology/kinematics-only, not envelope-authoritative."
        ),
    )
    parser.add_argument(
        "--envelope-height-mm",
        type=float,
        default=None,
        metavar="H_MM",
        help=(
            "Available plate/stage height in mm.  Must be paired with --envelope-width-mm "
            "to activate the envelope gate."
        ),
    )
    # P4 verify flags
    parser.add_argument(
        "--verify",
        dest="verify",
        action="store_true",
        default=True,
        help=(
            "Run the coupled-FE verify tier on screen survivors (default ON). "
            "Exit code 0 iff ≥1 candidate reaches tier 'verified' with badge 'audit-valid'."
        ),
    )
    parser.add_argument(
        "--no-verify",
        dest="verify",
        action="store_false",
        help=(
            "Skip the verify tier; exit code 0 iff ≥1 screen survivor "
            "(original P3 behaviour)."
        ),
    )
    parser.add_argument(
        "--footprint-weight",
        type=float,
        default=0.6,
        metavar="W",
        help=(
            "Compactness pressure: weight on the footprint term in the polish "
            "objective (base + W * footprint_mm2/10000), so polish tightens/folds "
            "the layout instead of leaving stretched long-arm levers. On-target "
            "survivors are also ranked compact-first. 0 = no compactness pressure. "
            "Default: 0.6."
        ),
    )
    parser.add_argument(
        "--verify-top-k",
        type=int,
        default=8,
        metavar="K",
        help=(
            "Number of top screen survivors to verify at coupled-FE fidelity "
            "(sorted by screen quality: ratio error then parasitic_frac). "
            "0 = verify all survivors.  Default: 8."
        ),
    )
    # Polish flags (spec §3)
    parser.add_argument(
        "--polish",
        dest="polish",
        action="store_true",
        default=True,
        help=(
            "Polish each screen survivor's numeric params at screen fidelity "
            "(Nelder-Mead, ~10 ms/solve) before the verify tier (default ON). "
            "Polish improves ratio accuracy and parasitic reduction without moving "
            "survivors outside the feasible region."
        ),
    )
    parser.add_argument(
        "--no-polish",
        dest="polish",
        action="store_false",
        help="Skip the parameter polish step (faster but less accurate screen metrics).",
    )
    parser.add_argument(
        "--polish-evals",
        type=int,
        default=60,
        metavar="N",
        help=(
            "Maximum function evaluations per tree for the Nelder-Mead polish step. "
            "Default: 60."
        ),
    )
    # Scorecard flags
    parser.add_argument(
        "--scorecard",
        dest="scorecard",
        action="store_true",
        default=True,
        help=(
            "Compute a multi-metric scorecard (robustness, thermal, modal, out-of-plane) "
            "for each verified candidate (default ON when --verify is ON).  "
            "Adds ~0.8 s per candidate (2 regimes × 30 MC samples at screen fidelity)."
        ),
    )
    parser.add_argument(
        "--no-scorecard",
        dest="scorecard",
        action="store_false",
        help="Skip scorecard computation (faster; no secondary metrics in run_report).",
    )
    parser.add_argument(
        "--payload-kg",
        type=float,
        default=0.5,
        metavar="KG",
        help=(
            "Payload mass in kg for modal and out-of-plane analyses. "
            "Default: 0.5 kg (WLI head)."
        ),
    )
    # 2-DOF / dual-drive flags (Phase 3, 2026-06-12)
    parser.add_argument(
        "--dual-z-gain",
        type=float,
        default=None,
        metavar="G",
        help=(
            "Enable dual-drive 2-DOF verify.  Constructs a DualDriveSpec with "
            "target_z_per_input_mm=G and wires it into ScreenSpec.dual_spec.  "
            "Also passes multi-DOF proposer guidance (mirror-topology mandatory).  "
            "Example: --dual-z-gain 0.01 for a 100:1 reducer.  "
            "Default: off (None) = current single-drive behavior."
        ),
    )
    parser.add_argument(
        "--min-f1-clamped-hz",
        type=float,
        default=None,
        metavar="F",
        help=(
            "Clamped-input first-mode floor for the cheap screen (Hz).  "
            "When set, trees whose first clamped mode (with payload attached) "
            "is below this value are killed by the screen.  "
            "Example: --min-f1-clamped-hz 80 (WLI p10 preregistered floor).  "
            "Default: off (None) = no modal gate."
        ),
    )
    args = parser.parse_args()

    # Anchor the run to a ratio: when --target-ratio is omitted (e.g. the UI's
    # ratio field was left blank), recover it from the goal text ("100:1 motion
    # reducer" → 100). Without an anchor the footprint-weighted polish collapses
    # lever arms to shrink footprint and the surviving ratio drifts off-goal.
    if args.target_ratio is None:
        from flexure_designer_gen3.builder.goal_parse import parse_target_ratio
        inferred = parse_target_ratio(args.goal)
        if inferred is not None:
            args.target_ratio = inferred
            print(
                f"[goal-parse] inferred target_ratio={inferred:.4g} from goal "
                f"text (--target-ratio was not given)",
                file=sys.stderr,
            )

    from flexure_designer_gen3.builder.composition import EnvelopeRect
    from flexure_designer_gen3.builder.tree_screen import ScreenSpec

    # F5: build envelope_budget when both dimensions are provided.
    envelope_budget = None
    if args.envelope_width_mm is not None and args.envelope_height_mm is not None:
        envelope_budget = EnvelopeRect(
            width_mm=args.envelope_width_mm,
            height_mm=args.envelope_height_mm,
        )

    screen_spec = _build_screen_spec(args, envelope_budget)

    # Incorporate envelope constraint into the goal text when active (F5).
    goal = args.goal
    if envelope_budget is not None:
        goal = (
            f"{goal.rstrip('.')}. "
            f"The mechanism must fit within a {envelope_budget.width_mm:.1f} mm × "
            f"{envelope_budget.height_mm:.1f} mm envelope."
        )

    # Build multi-DOF proposer guidance when dual-drive is active.
    extra_guidance: str | None = None
    if screen_spec.dual_spec is not None:
        from flexure_designer_gen3.builder.proposer import build_multi_dof_guidance  # noqa: PLC0415
        extra_guidance = build_multi_dof_guidance(
            min_first_mode_clamped_hz=screen_spec.min_first_mode_clamped_hz,
        )

    # Default to the Claude Code CLI backend (subscription — no API credits);
    # the paid Anthropic API is opt-in via --proposer anthropic.
    if args.proposer == "claudecli":
        from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer
        proposer = ClaudeCodeProposer(model=args.model)
    else:
        from flexure_designer_gen3.builder.proposer import AnthropicProposer
        proposer = AnthropicProposer(model=args.model)
    artifacts_dir = Path(args.artifacts_dir) if args.artifacts_dir else None

    # Resolve verify_top_k: 0 → None (verify all)
    verify_top_k: int | None = args.verify_top_k if args.verify_top_k > 0 else None

    print(f"Goal:          {goal}")
    print(f"Target ratio:  {args.target_ratio}")
    print(f"Expected sign: {args.expected_sign}")
    print(f"N/round:       {args.n}   Max rounds: {args.rounds}")
    print(f"Model:         {args.model}")
    print(f"Verify:        {'ON' if args.verify else 'OFF'}", end="")
    if args.verify:
        print(f"  (top {verify_top_k if verify_top_k is not None else 'all'} survivors)")
    else:
        print()
    if envelope_budget is not None:
        print(f"Envelope:      {envelope_budget.width_mm:.1f} mm × {envelope_budget.height_mm:.1f} mm")
    else:
        print("Envelope:      NONE — screen is topology/kinematics-only")
    if screen_spec.dual_spec is not None:
        print(
            f"Dual-drive:    ON  (target_z_per_input_mm="
            f"{screen_spec.dual_spec.target_z_per_input_mm})"
        )
    if screen_spec.min_first_mode_clamped_hz is not None:
        print(f"F1 clamped ≥:  {screen_spec.min_first_mode_clamped_hz:.4g} Hz")
    if artifacts_dir:
        print(f"Artifacts:     {artifacts_dir}")
    print()

    # ------------------------------------------------------------------
    # Run pipeline
    # ------------------------------------------------------------------

    if args.verify:
        from flexure_designer_gen3.builder.proposer import propose_screen_verify
        from flexure_designer_gen3.builder.proposer_feedback import build_metric_feedback
        from flexure_designer_gen3.builder.tree_scorecard import ScorecardConfig

        print(f"Polish:        {'ON' if args.polish else 'OFF'}", end="")
        if args.polish:
            print(f"  (max {args.polish_evals} evals/tree)")
        else:
            print()

        # Build scorecard config when enabled AND verify is on.
        scorecard_cfg = None
        if args.scorecard:
            scorecard_cfg = ScorecardConfig(payload_kg=args.payload_kg)
            print(
                f"Scorecard:     ON  (payload_kg={args.payload_kg}, "
                f"robustness 2 regimes × 30 samples)"
            )
        else:
            print("Scorecard:     OFF")

        verify_recs, screen_survivors, all_screen_records = propose_screen_verify(
            goal=goal,
            screen_spec=screen_spec,
            proposer=proposer,
            n_per_round=args.n,
            max_rounds=args.rounds,
            artifacts_dir=artifacts_dir,
            verify_top_k=verify_top_k,
            polish=args.polish,
            polish_evals=args.polish_evals,
            footprint_weight=args.footprint_weight,
            scorecard=scorecard_cfg,
            extra_guidance=extra_guidance,
            # Metric feedback (Lever 1): on round 2+ tell the proposer the EXACT
            # gates each near-miss missed — incl. the manufacturability-geometry
            # (embed/crossing/grounding) hints — so it learns across rounds
            # instead of only seeing kill-reason counts.
            feedback_builder=build_metric_feedback,
        )
    else:
        from flexure_designer_gen3.builder.proposer import propose_and_screen

        screen_survivors, all_screen_records = propose_and_screen(
            goal=goal,
            screen_spec=screen_spec,
            proposer=proposer,
            n_per_round=args.n,
            max_rounds=args.rounds,
            artifacts_dir=artifacts_dir,
            extra_guidance=extra_guidance,
        )
        verify_recs = []

    # ------------------------------------------------------------------
    # Screen summary
    # ------------------------------------------------------------------
    from collections import Counter

    total = len(all_screen_records)
    n_pass = sum(1 for r in all_screen_records if r.verdict == "pass")
    n_kill = total - n_pass
    reason_counts: Counter[str] = Counter()
    for rec in all_screen_records:
        for reason in rec.kill_reasons:
            key = reason.split(":")[0].strip()
            reason_counts[key] += 1

    print("=== SCREEN SUMMARY ===")
    print(f"Total screened: {total}  Passed: {n_pass}  Killed: {n_kill}")
    if reason_counts:
        print("Kill reason counts:")
        for key, count in reason_counts.most_common():
            print(f"  {key}: {count}")

    if not screen_survivors:
        print("\nNo screen survivors.")
        if artifacts_dir:
            print(f"Artifacts: {artifacts_dir}")
        return NO_VERIFIED_CANDIDATE if args.verify else 1

    # ------------------------------------------------------------------
    # Screen survivors (screen-fidelity numbers; show polish before→after)
    # ------------------------------------------------------------------
    # Load run_report.json to extract polish blocks if available
    _run_report_candidates: list[dict] = []
    if args.verify and artifacts_dir and (artifacts_dir / "run_report.json").exists():
        import json as _json  # noqa: PLC0415
        try:
            _rr = _json.loads((artifacts_dir / "run_report.json").read_text())
            _run_report_candidates = _rr.get("candidates", [])
        except Exception:
            pass

    print(f"\n=== SCREEN SURVIVORS ({len(screen_survivors)}) — screen fidelity ===")
    for i, rec in enumerate(screen_survivors):
        print(f"\n--- Screen survivor {i + 1} ---")
        # Look for matching polish block in run_report candidates
        _pol = None
        if i < len(_run_report_candidates):
            _pol = _run_report_candidates[i].get("polish")

        if _pol:
            _before = _pol.get("screen_before", {})
            _after  = _pol.get("screen_after", {})
            _imp    = _pol.get("improved", False)
            _nevals = _pol.get("n_evals", 0)
            _mark = " (improved)" if _imp else " (no improvement)"
            print(f"  ratio (screen fidelity, before polish):      {_before.get('ratio')}")
            print(f"  ratio (screen_polished fidelity, after):     {_after.get('ratio')}{_mark}")
            print(f"  parasitic_frac (screen_polished fidelity):   {_after.get('parasitic_frac')}")
            print(f"  tilt_rad_per_mm (screen_polished fidelity):  {_after.get('tilt_rad_per_mm')}")
            print(f"  polish n_evals:                              {_nevals}")
        else:
            print(f"  ratio (screen fidelity):           {rec.ratio}")
            print(f"  signed_output (screen fidelity):   {rec.signed_output}")
            print(f"  parasitic_frac (screen fidelity):  {rec.parasitic_frac}")
            print(f"  tilt_rad_per_mm (screen fidelity): {rec.tilt_rad_per_mm}")
            print(f"  buckling_lf (screen fidelity):     {rec.buckling_load_factor}")

    # ------------------------------------------------------------------
    # Verify results (verified-tier numbers)
    # ------------------------------------------------------------------
    if args.verify and verify_recs:
        print(f"\n=== VERIFY RESULTS ({len(verify_recs)}) — coupled-FE fidelity ===")
        for i, vr in enumerate(verify_recs):
            print(f"\n--- Verify candidate {i + 1} ---")
            print(f"  tier:                                         {vr.tier}")
            print(f"  badge:                                        {vr.badge}")
            wall = f"{vr.verify_wall_time_s:.1f}s" if vr.verify_wall_time_s is not None else "?"
            print(f"  verify wall time:                             {wall}")
            if vr.verify_error:
                print(f"  verify_error:                                 {vr.verify_error}")
            else:
                print(f"  verified_signed_ratio (verify fidelity):      {vr.verified_signed_ratio}")
                print(f"  verified_amplification (verify fidelity):     {vr.verified_amplification}")
                print(f"  verified_parasitic_mm (verify fidelity):      {vr.verified_parasitic_mm}")
                print(f"  verified_max_combined_stress_mpa (verify):    {vr.verified_max_combined_stress_mpa}")
                print(f"  verified_converged:                           {vr.verified_converged}")
                print(f"  verified_sign_ok:                             {vr.verified_sign_ok}")
                print(f"  verified_input_stroke_ok:                     {vr.verified_input_stroke_ok}")
                # Also show screen numbers for easy comparison
                print(f"  screen_ratio (screen fidelity):               {vr.screen_ratio}")
                print(f"  screen_parasitic_frac (screen fidelity):      {vr.screen_parasitic_frac}")
            if vr.warnings:
                print(f"  warnings ({len(vr.warnings)}):")
                for w in vr.warnings:
                    print(f"    - {w}")

    elif args.verify:
        print("\nVerify tier ran but produced no records (no screen survivors to verify).")

    # ------------------------------------------------------------------
    # Scorecard table (compact secondary metrics for verified candidates)
    # ------------------------------------------------------------------
    if args.verify and args.scorecard and _run_report_candidates:
        try:
            from flexure_designer_gen3.builder.tree_scorecard import (  # noqa: PLC0415
                build_scorecard_table_md,
                _extract_scorecard_summary,
            )
            scored_cands = [c for c in _run_report_candidates if c.get("scorecard")]
            if scored_cands:
                print("\n=== SCORECARD (secondary metrics — verified candidates) ===")
                print(
                    f"{'#':<4} "
                    f"{'first_mode_hz':>14} [linear-fe-lm]  "
                    f"{'sag_mm':>10} [cf-proxy]  "
                    f"{'drift_nm/K':>12} [lin-fe]  "
                    f"{'EDM surv':>10} [mc]  "
                    f"{'EDM p95':>10} [mc]  "
                    f"{'oop_ratio':>10} [cf-proxy]"
                )
                for i, cand in enumerate(_run_report_candidates):
                    sc = cand.get("scorecard")
                    if sc is None:
                        continue
                    s = _extract_scorecard_summary(sc)

                    def _f(v, p=3):
                        if v is None:
                            return "—"
                        if isinstance(v, float):
                            return f"{v:.{p}g}"
                        return str(v)

                    print(
                        f"{i + 1:<4} "
                        f"{_f(s['first_mode_hz'], 4):>14}  "
                        f"{'':>15}  "
                        f"{_f(s['gravity_sag_mm'], 3):>10}  "
                        f"{'':>12}  "
                        f"{_f(s['drift_nm_per_k'], 3):>12}  "
                        f"{'':>10}  "
                        f"{_f(s['edm_survival_frac'], 3):>10}  "
                        f"{'':>5}  "
                        f"{_f(s['edm_ratio_p95'], 3):>10}  "
                        f"{'':>5}  "
                        f"{_f(s['weakest_oop_ratio'], 3):>10}"
                    )
        except Exception as _sc_exc:
            print(f"\n(Scorecard table unavailable: {_sc_exc})")

    if artifacts_dir:
        print(f"\nArtifacts: {artifacts_dir}")
        if args.verify and (artifacts_dir / "run_report.json").exists():
            print(f"  run_report.json: {artifacts_dir / 'run_report.json'}")
            print(f"  run_report.md:   {artifacts_dir / 'run_report.md'}")

    # ------------------------------------------------------------------
    # Exit code
    # ------------------------------------------------------------------
    if args.verify:
        verified_pass = [vr for vr in verify_recs if vr.tier == "verified"]
        if verified_pass:
            return 0
        print("\nNo candidates reached tier 'verified' with badge 'audit-valid'.")
        return NO_VERIFIED_CANDIDATE
    # Screen-only runs with no survivors already returned above.
    return 0


if __name__ == "__main__":
    sys.exit(main())
