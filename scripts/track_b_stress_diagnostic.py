#!/usr/bin/env python3
"""CLI: Track B stress diagnostic orchestration.

Per-candidate JSONs always reflect the full per-level sweep. The cross-candidate
``summary.json`` is keyed by ``(archive_ts, candidate_id)`` (per Day 41 reviewer
F2) and uses each candidate's CONVERGED refinement level for the pairwise
hotspot verdict (per Day 41 reviewer F3, with a fall-back to the terminal level
for ``non_converged`` candidates). The pairwise verdict's
``shared_fiber`` flag is preserved as a diagnostic field but is NOT used in the
verdict decision (per Day 41 reviewer F4 — ``fiber_extreme_at_peak`` is
currently always ``"top"`` due to the symmetric beam-section sign convention,
so fiber matching would be a convention artifact, not a real
top-vs-bottom localization).
"""
import argparse
import json
import sys
import time
from pathlib import Path

from flexure_designer_gen3.spec import spec_from_json
from flexure_designer_gen3.search import _load_architecture_candidate
from flexure_designer_gen3.track_b_stress_diagnostic import run_stress_diagnostic


# Reviewer F3 (Day 41): summary now uses converged level when available, falls
# back to terminal level for non_converged. Document the policy in summary.json
# so downstream tools can interpret correctly.
_SUMMARY_LEVEL_POLICY = (
    "uses converged level (parsed from convergence_verdict='converged_at_N') "
    "when available; falls back to terminal level for non_converged candidates"
)


def find_archive_root(candidate_dir: Path) -> Path:
    """Walk up to find archive_root (parent of 'candidates' dir)."""
    current = candidate_dir.resolve()
    while current != current.parent:
        if (current / "candidates").is_dir():
            return current
        current = current.parent
    raise ValueError(
        f"Could not find archive root by walking up from {candidate_dir}. "
        "Expected structure: <archive_root>/candidates/<candidate_id>/"
    )


def load_metadata_for_candidate(archive_root: Path, candidate_id: str) -> dict:
    """Load metadata from archive.json, config.json, finite_stroke_rerank.json."""
    m = {"candidate_id": candidate_id, "source_archive_path": str(archive_root), "family": None,
         "seed": None, "track_a_closeness": None, "track_a_signed_ratio": None,
         "track_a_stress_proxy_mpa": None, "parameter_values": None}
    try:
        if (archive_root / "config.json").exists():
            m["seed"] = json.loads((archive_root / "config.json").read_text()).get("seed")
    except Exception as e:
        print(f"[track_b_diagnostic] Warning: config.json: {e}", file=sys.stderr)
    try:
        if (archive_root / "archive.json").exists():
            for e in json.loads((archive_root / "archive.json").read_text()).get("entries", []):
                if e.get("candidate_id") == candidate_id:
                    m["family"] = e.get("family_id")
                    break
    except Exception as e:
        print(f"[track_b_diagnostic] Warning: archive.json: {e}", file=sys.stderr)
    try:
        if (archive_root / "finite_stroke_rerank.json").exists():
            for e in json.loads((archive_root / "finite_stroke_rerank.json").read_text()).get("ranked", []):
                if e.get("candidate_id") == candidate_id:
                    m["track_a_closeness"], m["track_a_signed_ratio"], m["track_a_stress_proxy_mpa"] = \
                        e.get("closeness_to_target"), e.get("finite_transform_signed_ratio"), e.get("stress_proxy_mpa")
                    break
    except Exception as e:
        print(f"[track_b_diagnostic] Warning: finite_stroke_rerank.json: {e}", file=sys.stderr)
    return m


def extract_parameter_values(arch_json_path: Path) -> dict:
    """Extract param dict from architecture.json."""
    try:
        candidate = _load_architecture_candidate(arch_json_path)
        return {f"{e.name}__{k}": v for e in candidate.flexures for k, v in e.params.items()}
    except Exception as e:
        print(f"[track_b_diagnostic] Warning: could not extract parameters: {e}", file=sys.stderr)
        return {}


def parse_converged_n_seg(convergence_verdict: str) -> int | None:
    """Reviewer F3 — parse the converged-level n_seg from the verdict string.

    "converged_at_2" / "converged_at_4" / "converged_at_8" → 2 / 4 / 8.
    "non_converged" → None.
    """
    if convergence_verdict and convergence_verdict.startswith("converged_at_"):
        try:
            return int(convergence_verdict.split("_")[-1])
        except (ValueError, IndexError):
            return None
    return None


def find_level_blob(per_level_results: list, target_n_seg: int) -> dict | None:
    """Return the per-level dict matching the requested n_seg, or None."""
    for lvl in per_level_results:
        if lvl.get("n_seg") == target_n_seg:
            return lvl
    return None


def _recompute_verdict_from_per_level(per_level_results: list) -> str:
    """Re-derive the convergence verdict from the per_level_results dicts.

    Used by build_candidate_summary_entry to handle per-candidate JSONs that
    were written with an older _compute_convergence_verdict (e.g. the
    hardcoded {2,4,8} version from pre-Day 51). Iterates over levels after
    the first and returns "converged_at_{n_seg}" for the first level with
    converged_relative_to_previous == True, or "non_converged".

    Day 51 F1 fix: this recomputation makes --rebuild-summary-only correctly
    surface n_seg=16 convergence from pre-fix per-candidate JSONs.
    """
    for lvl in per_level_results:
        if lvl.get("converged_relative_to_previous") is True:
            return f"converged_at_{lvl['n_seg']}"
    return "non_converged"


def build_candidate_summary_entry(result_dict: dict, archive_ts: str) -> dict:
    """Reviewer F3 — build a candidate summary entry that uses the CONVERGED
    refinement level for hotspot/stress fields, with terminal_level / converged_level
    / summary_level_policy fields explicit. Falls back to terminal level when
    convergence_verdict == "non_converged".

    Reviewer F5 — vol_frac_above_270 now reads the correct nested key
    (``final_step.vol_frac_above["270"]``).

    Day 51 F1 — convergence_verdict is re-derived from per_level_results so
    that --rebuild-summary-only correctly reflects n_seg=16 convergence even
    for per-candidate JSONs written by an older version.
    """
    cm = result_dict.get("candidate_metadata", {})
    candidate_id = cm.get("candidate_id")
    per_level = result_dict.get("per_level_results", [])

    # Day 51 F1: re-derive verdict from per_level_results rather than reading
    # the stored string, so --rebuild-summary-only reflects generic-iterator
    # logic even for JSONs produced by the pre-Day 51 hardcoded checker.
    convergence_verdict = _recompute_verdict_from_per_level(per_level)

    terminal_level = per_level[-1] if per_level else {}
    terminal_n_seg = terminal_level.get("n_seg")

    converged_n_seg = parse_converged_n_seg(convergence_verdict)
    if converged_n_seg is not None:
        chosen = find_level_blob(per_level, converged_n_seg) or terminal_level
        chosen_basis = "converged_level"
    else:
        chosen = terminal_level
        chosen_basis = "terminal_level_fallback_for_non_converged"

    fs = chosen.get("final_step", {})
    loc = chosen.get("localization", {})
    vol_frac = fs.get("vol_frac_above", {}) or {}

    return {
        "candidate_id": candidate_id,
        "archive_ts": archive_ts,
        "convergence_verdict": convergence_verdict,
        "terminal_level_n_seg": terminal_n_seg,
        "converged_level_n_seg": converged_n_seg,
        "summary_basis": chosen_basis,
        "localization": loc,
        "max_bending_stress_proxy_mpa": fs.get("max_bending_stress_proxy_mpa"),
        "p99_bending_stress_proxy_mpa": fs.get("bending_stress_proxy_percentiles", {}).get("p99"),
        "strain_energy_nmm_total": fs.get("strain_energy_nmm_total"),
        "vol_frac_above_270": vol_frac.get("270"),
        "vol_frac_above_1200": vol_frac.get("1200"),
        "vol_frac_above_5000": vol_frac.get("5000"),
        # Day 56: per-level finite-stroke ratio fields surfaced through the
        # summary so leaderboards / pool-policy code can read refined-fidelity
        # kinematics without a companion script.
        "finite_transform_signed_ratio": chosen.get("finite_transform_signed_ratio"),
        "finite_transform_ratio": chosen.get("finite_transform_ratio"),
        "finite_transform_sign_ok": chosen.get("finite_transform_sign_ok"),
    }


def compute_pairwise_verdict(loc_a: dict, loc_b: dict) -> dict:
    """Compare localization tuples; return verdict + match flags.

    Reviewer F4 — verdict is determined by body + element ONLY. ``shared_fiber``
    is recorded as a diagnostic flag but does NOT contribute to the verdict
    string, because ``fiber_extreme_at_peak`` is currently always ``"top"`` per
    the symmetric beam-section sign convention. Until Phase 0.2 is enhanced to
    record the actual tension side (signed end moment + endpoint id), fiber
    matching would be a convention artifact, not a real localization.
    """
    body_m = loc_a.get("peak_body") == loc_b.get("peak_body")
    elem_m = loc_a.get("peak_element_id") == loc_b.get("peak_element_id")
    fiber_m = loc_a.get("peak_fiber") == loc_b.get("peak_fiber")
    if not body_m:
        verdict = "different_body"
    elif not elem_m:
        verdict = "same_body_different_element"
    else:
        verdict = "same_body_same_element"
    return {
        "verdict": verdict,
        "shared_body": body_m,
        "shared_element_id": elem_m,
        "shared_fiber_diagnostic_only": fiber_m,
    }


def compute_summary(candidate_summary_entries: list) -> dict:
    """Compute pairwise hotspot verdicts and rollup over the candidate list.

    Reviewer F2 — recomputes from scratch over ALL provided entries; no
    preservation of stale pairs. Caller is responsible for assembling the full
    list (existing + new) before calling.
    Reviewer F4 — rollup uses body + element only; "all_same" requires every
    pair to share body AND element.
    """
    pairwise = []
    if len(candidate_summary_entries) <= 1:
        return {
            "pairwise_hotspot_verdicts": pairwise,
            "rollup_verdict": "single_candidate" if candidate_summary_entries else "empty",
            "conditional_secondary_reference_should_run": False,
            "summary_level_policy": _SUMMARY_LEVEL_POLICY,
        }

    all_same_body_and_elem = True
    all_different_body = True
    for i in range(len(candidate_summary_entries)):
        for j in range(i + 1, len(candidate_summary_entries)):
            a = candidate_summary_entries[i]
            b = candidate_summary_entries[j]
            r = compute_pairwise_verdict(a["localization"], b["localization"])
            r["a_archive_ts"] = a["archive_ts"]
            r["a_candidate_id"] = a["candidate_id"]
            r["b_archive_ts"] = b["archive_ts"]
            r["b_candidate_id"] = b["candidate_id"]
            pairwise.append(r)
            if r["verdict"] != "same_body_same_element":
                all_same_body_and_elem = False
            if r["verdict"] != "different_body":
                all_different_body = False

    if all_same_body_and_elem:
        rollup = "all_same"
    elif all_different_body:
        rollup = "all_different"
    else:
        rollup = "mixed"

    return {
        "pairwise_hotspot_verdicts": pairwise,
        "rollup_verdict": rollup,
        "conditional_secondary_reference_should_run": (rollup == "all_same"),
        "summary_level_policy": _SUMMARY_LEVEL_POLICY,
    }


def candidate_key(entry: dict) -> tuple:
    """Reviewer F2 — dedupe key for candidate identity."""
    return (entry.get("archive_ts"), entry.get("candidate_id"))


def rebuild_summary_from_files(output_dir: Path) -> dict:
    """Reviewer F2/F3 — re-derive summary.json from per-candidate JSONs in
    output_dir. Used to apply summary-side fixes without re-running physics."""
    candidate_entries = []
    for json_path in sorted(output_dir.glob("*.json")):
        if json_path.name == "summary.json":
            continue
        try:
            d = json.loads(json_path.read_text())
        except Exception as e:
            print(f"[track_b_diagnostic] rebuild: skipping {json_path.name}: {e}",
                  file=sys.stderr)
            continue
        cm = d.get("candidate_metadata", {})
        archive_ts = Path(cm.get("source_archive_path", "")).name
        if not archive_ts:
            archive_ts = "unknown"
        candidate_entries.append(build_candidate_summary_entry(d, archive_ts))

    summary = compute_summary(candidate_entries)
    summary["candidates"] = candidate_entries
    return summary


def main():
    p = argparse.ArgumentParser(description="Track B stress diagnostic orchestration.")
    p.add_argument("candidate_dirs", nargs="*", help="Candidate directory paths")
    p.add_argument("--output-dir", required=True, help="Output directory")
    p.add_argument("--n-seg", default="1,2,4", help="Refinement levels (default: 1,2,4)")
    p.add_argument("--n-seg-conditional", type=int, default=8, help="Conditional level (default: 8)")
    p.add_argument("--n-steps", type=int, default=20, help="CR steps (default: 20)")
    p.add_argument("--convergence-threshold", type=float, default=0.10, help="Threshold (default: 0.10)")
    p.add_argument(
        "--target-yield-mpa",
        type=float,
        default=1200.0,
        dest="target_yield_mpa",
        help=(
            "Material yield threshold (MPa) to include in vol_frac_above output "
            "(Day 50 reviewer F3). Added to the fixed historical threshold list "
            "so artifacts always contain vol_frac_above[str(int(yield))]. "
            "Default 1200.0 (spring steel / 17-7 PH Track B default)."
        ),
    )
    p.add_argument("--append-to-summary", action="store_true", help="Append to existing summary")
    p.add_argument("--rebuild-summary-only", action="store_true",
                   help="Regenerate summary.json from existing per-candidate JSONs in output-dir; "
                        "skip the diagnostic physics. Useful after applying CLI summary-side fixes.")
    args = p.parse_args()

    output_dir = Path(args.output_dir)

    # Reviewer F2/F3 — rebuild-only mode for re-deriving summary.json from
    # existing per-candidate JSONs without re-running the physics.
    if args.rebuild_summary_only:
        if not output_dir.is_dir():
            print(f"[track_b_diagnostic] ERROR: --rebuild-summary-only needs an existing "
                  f"output dir; {output_dir} does not exist", file=sys.stderr)
            sys.exit(1)
        summary = rebuild_summary_from_files(output_dir)
        summary_path = output_dir / "summary.json"
        summary_path.write_text(json.dumps(summary, indent=2))
        n_cands = len(summary.get("candidates", []))
        print(f"[track_b_diagnostic] Rebuilt summary.json from {n_cands} per-candidate "
              f"JSONs in {output_dir} (rollup={summary.get('rollup_verdict')})")
        return

    if not args.candidate_dirs:
        print("[track_b_diagnostic] ERROR: at least one candidate dir is required "
              "(or use --rebuild-summary-only)", file=sys.stderr)
        sys.exit(1)

    # Parse n_seg
    try:
        n_seg_levels = tuple(int(x.strip()) for x in args.n_seg.split(","))
    except ValueError as e:
        print(f"[track_b_diagnostic] ERROR: could not parse --n-seg: {e}", file=sys.stderr)
        sys.exit(1)

    # Parse n_seg_conditional (None if 0)
    n_seg_conditional = args.n_seg_conditional if args.n_seg_conditional != 0 else None

    # Create output directory
    output_dir.mkdir(parents=True, exist_ok=True)

    # Load problem spec (from first candidate's archive)
    first_candidate_dir = Path(args.candidate_dirs[0]).resolve()
    archive_root = find_archive_root(first_candidate_dir)
    spec_path = archive_root / "problem_spec.json"
    try:
        spec = spec_from_json(spec_path.read_text())
    except Exception as e:
        print(f"[track_b_diagnostic] ERROR: could not load spec from {spec_path}: {e}", file=sys.stderr)
        sys.exit(1)

    # Process each candidate
    candidate_summary_entries = []
    overall_start = time.perf_counter()

    for cand_dir_str in args.candidate_dirs:
        cand_dir = Path(cand_dir_str).resolve()
        candidate_id = cand_dir.name

        # Find archive root
        try:
            archive_root = find_archive_root(cand_dir)
        except ValueError as e:
            print(f"[track_b_diagnostic] ERROR: {e}", file=sys.stderr)
            sys.exit(1)

        # Load architecture
        arch_path = cand_dir / "architecture.json"
        if not arch_path.exists():
            print(f"[track_b_diagnostic] ERROR: {arch_path} does not exist", file=sys.stderr)
            sys.exit(1)

        try:
            candidate = _load_architecture_candidate(arch_path)
        except Exception as e:
            print(f"[track_b_diagnostic] ERROR: could not load candidate {candidate_id}: {e}",
                  file=sys.stderr)
            sys.exit(1)

        # Build metadata
        metadata = load_metadata_for_candidate(archive_root, candidate_id)
        metadata["parameter_values"] = extract_parameter_values(arch_path)

        # Run stress diagnostic
        t0 = time.perf_counter()
        try:
            result = run_stress_diagnostic(
                spec, candidate, candidate_metadata=metadata,
                n_seg_levels=n_seg_levels, n_seg_conditional=n_seg_conditional,
                n_steps=args.n_steps, convergence_threshold=args.convergence_threshold,
                target_yield_mpa=args.target_yield_mpa,
            )
        except Exception as e:
            print(f"[track_b_diagnostic] ERROR: stress diagnostic failed for {candidate_id}: {e}",
                  file=sys.stderr)
            sys.exit(1)

        wall_time_s = time.perf_counter() - t0

        # Write per-candidate result JSON
        result_dict = result.to_self_contained_dict()

        # Reviewer F2 — dedup by (archive_ts, candidate_id) at the FILENAME level
        # too. Filename always includes archive_ts now, no collision branch.
        seed = metadata.get("seed")
        seed_tag = f"seed{seed}" if seed is not None else "no_seed"
        archive_ts = archive_root.name
        output_filename = f"{candidate_id}_{seed_tag}__{archive_ts}.json"

        output_path = output_dir / output_filename
        try:
            output_path.write_text(json.dumps(result_dict, indent=2))
        except Exception as e:
            print(f"[track_b_diagnostic] ERROR: could not write {output_path}: {e}",
                  file=sys.stderr)
            sys.exit(1)

        entry = build_candidate_summary_entry(result_dict, archive_ts)
        candidate_summary_entries.append(entry)
        max_str = (f"{entry['max_bending_stress_proxy_mpa']:.1f}"
                   if entry['max_bending_stress_proxy_mpa'] is not None else "N/A")
        p99_str = (f"{entry['p99_bending_stress_proxy_mpa']:.1f}"
                   if entry['p99_bending_stress_proxy_mpa'] is not None else "N/A")
        print(f"[track_b_diagnostic] {candidate_id} ({archive_ts}): "
              f"verdict={result.convergence_verdict}, summary_basis={entry['summary_basis']} "
              f"(n_seg={entry['converged_level_n_seg'] or entry['terminal_level_n_seg']}), "
              f"max={max_str} MPa, p99={p99_str}, wall_time={wall_time_s:.1f}s")

    # Reviewer F2 (initial) + follow-up F2 — assemble full candidate list:
    # rebuild EXISTING entries from per-candidate JSONs in output_dir first
    # (so old summaries created before the F3/F5 schema fixes get the new
    # fields automatically), then merge with the entries from this run.
    # Dedup by (archive_ts, candidate_id); pairwise + rollup recomputed from
    # scratch over the full set.
    summary_path = output_dir / "summary.json"
    if args.append_to_summary and summary_path.exists():
        try:
            rebuilt = rebuild_summary_from_files(output_dir)
            existing_entries = rebuilt.get("candidates", [])
        except Exception as e:
            print(f"[track_b_diagnostic] Warning: could not rebuild existing entries from "
                  f"per-candidate JSONs ({e}); falling back to summary.json as-is",
                  file=sys.stderr)
            try:
                existing_summary = json.loads(summary_path.read_text())
                existing_entries = existing_summary.get("candidates", [])
            except Exception as e2:
                print(f"[track_b_diagnostic] Warning: could not parse existing summary "
                      f"either ({e2}); overwriting", file=sys.stderr)
                existing_entries = []

        seen = set()
        merged = []
        for entry in candidate_summary_entries + existing_entries:
            k = candidate_key(entry)
            if k in seen:
                continue
            seen.add(k)
            merged.append(entry)
        candidate_summary_entries = merged

    summary = compute_summary(candidate_summary_entries)
    summary["candidates"] = candidate_summary_entries

    try:
        summary_path.write_text(json.dumps(summary, indent=2))
    except Exception as e:
        print(f"[track_b_diagnostic] ERROR: could not write summary: {e}", file=sys.stderr)
        sys.exit(1)

    overall_time = time.perf_counter() - overall_start
    print(f"[track_b_diagnostic] Summary written to {summary_path} "
          f"(total time: {overall_time:.1f}s; rollup={summary['rollup_verdict']}, "
          f"n_candidates={len(candidate_summary_entries)})")


if __name__ == "__main__":
    main()
