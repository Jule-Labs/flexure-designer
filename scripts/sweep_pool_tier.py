"""Run single_edge_perturb_sweep.py against every member of a canonical-pool tier.

Convenience wrapper around `scripts/single_edge_perturb_sweep.py` for the
common "stress-relief sweep across the whole production pool" pattern.
For each pool member matching the requested tier, dispatches the inner
sweep into `<out_dir>/<candidate_id>/`. After all bases complete, writes
a top-level `multi_base_summary.{json,csv}` aggregating each base's
all-3-gates-clear leaderboard rows.

Day 62 (reviewer Day 58-59 packet next-step "multi-base sweep"
follow-up): Day 61 productized the single-base case; this loop adds
the tier-iteration shortcut.

Usage::

    PYTHONPATH=src .venv/bin/python scripts/sweep_pool_tier.py \\
        --tier production \\
        --edge mount_anchor \\
        --param blade_thickness_mm:mult:1.0,1.25,1.5,1.75,2.0 \\
        --param n_blade_pairs:set:2,3,4 \\
        --out-dir runs_gen3/wli_v0/pool_sweep_mount_anchor

The inner script's CLI is preserved verbatim; this wrapper only adds
the `--tier` shortcut and per-base out_dir routing.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from flexure_designer_gen3.canonical_seed_pool import (  # noqa: E402
    production_seeds,
    reference_seeds,
    reserve_seeds,
)


_TIER_LOADER = {
    "production": production_seeds,
    "reserve": reserve_seeds,
    "reference": reference_seeds,
}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--tier", required=True,
                   choices=tuple(_TIER_LOADER.keys()) + ("all",),
                   help="Canonical-pool tier to iterate over.")
    p.add_argument("--family", default="lever_then_lever",
                   help="Family ID (default: lever_then_lever).")
    p.add_argument("--edge", required=True,
                   help="Flexure edge name to perturb on each base.")
    p.add_argument("--param", action="append", required=True,
                   metavar="NAME:OP:CSV_VALUES",
                   help="Param-grid spec; repeatable. Forwarded verbatim "
                        "to single_edge_perturb_sweep.py.")
    p.add_argument("--out-dir", required=True, type=Path,
                   help="Top-level output directory; per-base runs go in "
                        "<out-dir>/<candidate_id>/.")
    p.add_argument("--ratio-band", default="70.0,130.0",
                   help="Forwarded to inner sweep script.")
    p.add_argument("--target-yield-mpa", type=float, default=1200.0,
                   help="Forwarded to inner sweep script.")
    p.add_argument("--n-steps", type=int, default=20,
                   help="Forwarded to inner sweep script.")
    return p


def _enumerate_bases(family: str, tier: str) -> list:
    """Return the list of CanonicalSeedRef for the requested tier."""
    if tier == "all":
        out = []
        for loader in _TIER_LOADER.values():
            out.extend(loader(family))
        return out
    return list(_TIER_LOADER[tier](family))


def _run_one_base(ref, args: argparse.Namespace) -> tuple[int, Path]:
    """Dispatch the inner single_edge_perturb_sweep.py for one base.
    Returns (returncode, out_dir)."""
    base_out = args.out_dir / ref.candidate_id
    base_out.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "single_edge_perturb_sweep.py"),
        "--base-canonical", ref.candidate_id,
        "--edge", args.edge,
        "--out-dir", str(base_out),
        "--ratio-band", args.ratio_band,
        "--target-yield-mpa", str(args.target_yield_mpa),
        "--n-steps", str(args.n_steps),
    ]
    for p in args.param:
        cmd.extend(["--param", p])
    env = {
        "PYTHONPATH": str(REPO_ROOT / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    print(f"[pool-sweep] [{ref.tier:11s}] {ref.candidate_id} → {base_out}")
    t0 = time.perf_counter()
    res = subprocess.run(cmd, env=env, cwd=str(REPO_ROOT))
    wall = time.perf_counter() - t0
    print(f"[pool-sweep] [{ref.tier:11s}] {ref.candidate_id} done "
          f"(rc={res.returncode}, {wall:.1f}s)")
    return res.returncode, base_out


def _aggregate_summary(args: argparse.Namespace, base_runs: list[dict]) -> dict:
    """Roll up each base's leaderboard into a top-level summary.

    Each base's leaderboard.json is read; rows are flagged with the
    base candidate_id and refined-fidelity gate clearance. The summary
    captures: total bases, total all-3-gates-clear variants per base,
    aggregate winner count, and a flat list of all gate-clearing
    variants for downstream consumption.
    """
    summary: dict = {
        "generated_at_utc": _dt.datetime.utcnow().isoformat() + "Z",
        "tier": args.tier,
        "family": args.family,
        "edge": args.edge,
        "params": list(args.param),
        "ratio_band": args.ratio_band,
        "target_yield_mpa": args.target_yield_mpa,
        "n_steps": args.n_steps,
        "bases": [],
        "gate_clearing_variants_flat": [],
    }
    total_clearing = 0
    for run in base_runs:
        lb_path = run["out_dir"] / "leaderboard.json"
        if not lb_path.exists():
            summary["bases"].append({
                "base_id": run["candidate_id"],
                "tier": run["tier"],
                "out_dir": str(run["out_dir"]),
                "returncode": run["returncode"],
                "leaderboard_missing": True,
                "n_gate_clearing": 0,
            })
            continue
        leaderboard = json.loads(lb_path.read_text())
        clearing = [r for r in leaderboard if r.get("refined_all_3_gates_clear")]
        total_clearing += len(clearing)
        summary["bases"].append({
            "base_id": run["candidate_id"],
            "tier": run["tier"],
            "out_dir": str(run["out_dir"]),
            "returncode": run["returncode"],
            "n_total_variants": len(leaderboard),
            "n_gate_clearing": len(clearing),
        })
        for r in clearing:
            # Day 63 reviewer F2: read renamed refined_* fields from the
            # leaderboard (formerly nseg16_*); fall back to the legacy
            # names for backward-compat with leaderboards from prior
            # sweep runs.
            summary["gate_clearing_variants_flat"].append({
                "base_id": run["candidate_id"],
                "variant": r.get("variant"),
                "overrides": r.get("overrides"),
                "refined_signed_ratio": r.get("refined_signed_ratio"),
                "refined_n_seg_used": r.get("refined_n_seg_used"),
                "refined_stress_n_seg_used": r.get("refined_stress_n_seg_used"),
                "refined_max_mpa": (
                    r.get("refined_max_mpa")
                    if r.get("refined_max_mpa") is not None
                    else r.get("nseg16_max_mpa")  # legacy
                ),
                "tier1_max_mpa_nseg8": r.get("tier1_max_mpa_nseg8"),
                "verdict": (r.get("refined_convergence_verdict")
                            or r.get("nseg16_convergence_verdict")  # legacy
                            or r.get("tier1_convergence_verdict")),
            })
    summary["n_total_gate_clearing_variants"] = total_clearing
    return summary


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    bases = _enumerate_bases(args.family, args.tier)
    if not bases:
        print(f"[pool-sweep] no bases match tier={args.tier!r}, "
              f"family={args.family!r}; nothing to do")
        return 0

    print(f"[pool-sweep] tier={args.tier} family={args.family} "
          f"-> {len(bases)} base(s)")
    print(f"[pool-sweep] edge={args.edge} params={args.param}")

    base_runs: list[dict] = []
    overall_t0 = time.perf_counter()
    for ref in bases:
        rc, base_out = _run_one_base(ref, args)
        base_runs.append({
            "candidate_id": ref.candidate_id,
            "tier": ref.tier,
            "returncode": rc,
            "out_dir": base_out,
        })
    overall_wall = time.perf_counter() - overall_t0

    # Aggregate
    summary = _aggregate_summary(args, base_runs)
    summary["overall_wall_time_s"] = overall_wall
    (args.out_dir / "multi_base_summary.json").write_text(
        json.dumps(summary, indent=2, default=str)
    )
    # Flat CSV for spreadsheet consumption
    flat = summary["gate_clearing_variants_flat"]
    if flat:
        with (args.out_dir / "multi_base_gate_clearing.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(flat[0].keys()))
            writer.writeheader()
            for r in flat:
                # Stringify nested overrides for CSV
                row = dict(r)
                if isinstance(row.get("overrides"), dict):
                    row["overrides"] = json.dumps(row["overrides"])
                writer.writerow(row)

    print()
    print(f"[pool-sweep] DONE — {len(bases)} base(s), "
          f"{summary['n_total_gate_clearing_variants']} total gate-clearing "
          f"variants ({overall_wall:.1f}s wall)")
    print(f"[pool-sweep] summary -> {args.out_dir / 'multi_base_summary.json'}")

    # Exit nonzero if any base failed
    if any(b.get("returncode") != 0 for b in summary["bases"]):
        print("[pool-sweep] WARN: at least one base run had nonzero returncode")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
