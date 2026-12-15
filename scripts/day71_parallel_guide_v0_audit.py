"""Day 71: refined-fidelity audit on the Day 70 parallel_guide_v0 archive.

Reviewer Day 70 packet's recommended next step: produce refined-fidelity
sign / ratio / stress evidence for the parallel_guide_v0 template's
best candidates BEFORE any canonical-pool promotion is considered.

Approach:

  1. Load the Day 70 archive
     (``runs_gen3/parallel_guide_v0/20260510T063053Z/``).
  2. Pick top-K candidates by `composite_objectives.kinematic_quality`
     among entries that pass sign + ratio gates (linear-FEA signed
     ratio in [0.5, 2.0]; transform_input_to_output_sign_ok=1.0). This
     mirrors the WLI v0 verify-shortlist policy without committing to
     it as a permanent contract.
  3. For each candidate: refine the model to n_seg=16, run
     ``verify_finite_stroke`` for the refined finite-stroke ratio
     (sign_ok + signed_ratio at refined fidelity), and run
     ``run_stress_diagnostic`` for refined stress + per-level
     verdicts.
  4. Persist a Day 71 leaderboard with both sets of fields per
     candidate so a future canonical-pool decision sees refined
     fidelity at every gate.

NOT a pool promotion. The reviewer's standing rule is: refined-fidelity
artifacts must exist BEFORE pool promotion is considered. Day 71
produces those artifacts.

Usage:

    PYTHONPATH=src .venv/bin/python scripts/day71_parallel_guide_v0_audit.py \\
        --top-k 5 \\
        --archive-dir runs_gen3/parallel_guide_v0/20260510T063053Z

Output goes to <archive-dir>/day71_refined_audit.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from flexure_designer_gen3.audit import (  # noqa: E402
    _audit_candidate,
    _resolve_signed_ratio,
    _resolve_sign_ok,
)
from flexure_designer_gen3.spec import spec_from_json  # noqa: E402


def _select_top_k(
    archive: dict,
    k: int,
    *,
    ratio_lo: float,
    ratio_hi: float,
    per_family: bool = False,
) -> list[dict]:
    """Return top-K archive entries sorted by kinematic_quality (asc),
    filtered by sign + ratio band.

    Day 72 reviewer F2 (P2): when ``per_family=True``, pick top-K from
    each ``family_id`` independently and concatenate. The Day 71 audit's
    single global top-K skipped all stacked_compound candidates because
    compound_only candidates dominated the kinematic_quality ranking;
    per-family selection ensures every enabled family gets refined-
    fidelity evidence when explicitly enabled in the spec module.

    Day 89: signed-ratio resolution falls back through linear → track-A
    surrogate → H3 verifier (see `_resolve_signed_ratio`) so that
    parallel_guide x-stroke archives — where the linear-FEA reading is
    None — can be shortlisted without an explicit candidate-ID list.
    """
    entries = archive["entries"]
    eligible = []
    for e in entries:
        rm = e.get("raw_metrics", {})
        sr, source = _resolve_signed_ratio(rm)
        if sr is None:
            continue
        sok = _resolve_sign_ok(rm, source)
        if sok is not True:
            continue
        if not (ratio_lo <= abs(sr) <= ratio_hi):
            continue
        kq = e.get("composite_objectives", {}).get("kinematic_quality")
        if kq is None:
            continue
        eligible.append(e)
    eligible.sort(key=lambda e: e["composite_objectives"]["kinematic_quality"])

    if not per_family:
        return eligible[:k]

    # Per-family: pick top-K from each family_id, in family-name order.
    by_family: dict[str, list[dict]] = {}
    for e in eligible:
        by_family.setdefault(e.get("family_id", "<unknown>"), []).append(e)
    out: list[dict] = []
    for fam in sorted(by_family.keys()):
        out.extend(by_family[fam][:k])
    return out


def _derive_ratio_band(
    spec, ratio_lo: float | None, ratio_hi: float | None,
) -> tuple[float, float]:
    """Auto-derive shortlist ratio band [target/4, target*4] from spec when
    defaults aren't explicitly overridden (Day 82; mirror of Day 68
    stress-gate-defaults pattern). The 4x margin around the spec target
    accommodates linear-FEA over/under-prediction (Day 38 surrogate pattern
    ~25%; parallel_guide Day 81 pattern ~2.2x for ratio=1 specs).

    Day 84 (reviewer F2 followup): extracted from main() so the regression
    test can exercise the actual implementation rather than a re-derivation.
    """
    target_ratio = abs(spec.motion_transforms[0].ratio_input_to_output)
    if ratio_lo is None:
        ratio_lo = target_ratio / 4.0
    if ratio_hi is None:
        ratio_hi = target_ratio * 4.0
    return float(ratio_lo), float(ratio_hi)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--archive-dir", type=Path,
                   default=REPO_ROOT / "runs_gen3" / "parallel_guide_v0" / "20260510T063053Z",
                   help="Source archive directory.")
    p.add_argument("--top-k", type=int, default=5,
                   help="Top-K candidates by kinematic_quality to audit.")
    p.add_argument("--top-k-per-family", action="store_true", default=False,
                   help="Per-family selection: pick top-K from EACH family_id "
                        "independently. Day 72 reviewer F2 fix; ensures every "
                        "enabled family gets refined-fidelity evidence.")
    p.add_argument("--ratio-lo", type=float, default=None,
                   help="Linear-FEA signed-ratio lower bound for shortlist. "
                        "If omitted, auto-derives as target/4 from "
                        "spec.motion_transforms[0].ratio_input_to_output. "
                        "Day 82 fix: was hardcoded 0.5; that excluded "
                        "parallel_guide_v0 candidates whose linear-FEA "
                        "reading is ~2.19 even though refined finite-stroke "
                        "is correctly 1.0.")
    p.add_argument("--ratio-hi", type=float, default=None,
                   help="Linear-FEA signed-ratio upper bound for shortlist. "
                        "If omitted, auto-derives as target*4 from "
                        "spec.motion_transforms[0].ratio_input_to_output.")
    p.add_argument("--family", default=None,
                   help="Optional family filter (e.g. stacked_compound).")
    args = p.parse_args()

    archive_dir = args.archive_dir.resolve()
    archive_path = archive_dir / "archive.json"
    if not archive_path.exists():
        raise SystemExit(f"missing {archive_path}")

    archive = json.loads(archive_path.read_text())
    spec = spec_from_json((archive_dir / "problem_spec.json").read_text())

    # Day 82: auto-derive ratio band from spec when defaults aren't
    # explicitly overridden. Day 84 (reviewer F2 followup): extracted
    # into _derive_ratio_band so the regression test can exercise it.
    args.ratio_lo, args.ratio_hi = _derive_ratio_band(
        spec, args.ratio_lo, args.ratio_hi
    )

    # Optional family filter
    if args.family:
        archive["entries"] = [
            e for e in archive["entries"] if e.get("family_id") == args.family
        ]
        print(f"[day71-audit] family filter: {args.family} → "
              f"{len(archive['entries'])} entries")

    selected = _select_top_k(
        archive, args.top_k,
        ratio_lo=args.ratio_lo, ratio_hi=args.ratio_hi,
        per_family=args.top_k_per_family,
    )
    mode_desc = "top-K per family" if args.top_k_per_family else "global top-K"
    print(f"[day71-audit] selected {len(selected)} candidates by "
          f"kinematic_quality ({mode_desc}; sign + ratio in [{args.ratio_lo}, "
          f"{args.ratio_hi}])")

    rows = []
    overall_t0 = time.perf_counter()
    for e in selected:
        cid = e.get("candidate_id", "<unknown>")
        rm = e.get("raw_metrics", {})
        co = e.get("composite_objectives", {})
        sr_disp, sr_source = _resolve_signed_ratio(rm)
        sr_str = f"{sr_disp:.3f}" if sr_disp is not None else "n/a"
        print(f"  auditing {cid} ({sr_source} ratio={sr_str}, "
              f"family={e.get('family_id')})")
        try:
            row = _audit_candidate(spec, archive_dir, cid)
        except Exception as exc:  # noqa: BLE001
            row = {"candidate_id": cid, "error": f"{type(exc).__name__}: {exc}"}
        # Echo the in-loop reading for comparison
        row["family_id"] = e.get("family_id")
        row["in_loop_signed_ratio"] = rm.get("transform_input_to_output_signed_ratio")
        row["in_loop_kinematic_quality"] = co.get("kinematic_quality")
        row["in_loop_stress_scorer_gate_passed"] = rm.get("stress_scorer_gate_passed")
        rows.append(row)
        if "error" not in row:
            print(f"    refined ratio={row.get('refined_signed_ratio'):.3f} "
                  f"bending={row.get('refined_max_bending_stress_proxy_mpa'):.0f} "
                  f"axial={row.get('refined_max_axial_stress_proxy_mpa'):.0f} "
                  f"combined={row.get('refined_max_combined_stress_proxy_mpa'):.0f} "
                  f"gates={'✓' if row['all_3_gates_clear'] else '✗'}")

    out = {
        "audit_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "archive_dir": str(archive_dir),
        "spec_name": spec.name,
        "top_k": args.top_k,
        "ratio_band": [args.ratio_lo, args.ratio_hi],
        "results": rows,
        "summary": {
            "total_audited": len(rows),
            "all_3_gates_clear": sum(1 for r in rows if r.get("all_3_gates_clear")),
            "refined_sign_ok": sum(1 for r in rows if r.get("refined_sign_ok") is True),
            "refined_in_band": sum(1 for r in rows if r.get("refined_in_band_0p5_2p0")),
            "refined_stress_under_1200": sum(1 for r in rows if r.get("stress_gate_clear")),
        },
        "overall_wall_s": time.perf_counter() - overall_t0,
    }

    # Day 72: write a fresh artifact alongside the (now-superseded)
    # day71_refined_audit.json. The new name reflects the axial-aware
    # gate + per-family selection.
    out_name = (
        "day72_refined_audit_per_family.json"
        if args.top_k_per_family else "day72_refined_audit.json"
    )
    out_path = archive_dir / out_name
    out_path.write_text(json.dumps(out, indent=2, default=str))
    print(f"[day71-audit] wrote {out_path} (wall={out['overall_wall_s']:.1f}s)")
    print(f"[day71-audit] summary: {out['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
