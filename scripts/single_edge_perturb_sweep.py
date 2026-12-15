"""Reusable single-edge perturbation sweep.

Generalizes the Day 52 (cand_0024 + cand_0007 mount_anchor) and Day 55
(cand_0052 mount_anchor) input-flexure stress relief workflows. For any
existing candidate (canonical-pool member, archive entry, or arbitrary
on-disk candidate dir), perturb one named edge's params on a user-
defined grid and run the three-tier evaluation:

  Tier 0 — surrogate (n_steps CR pass) → sign + ratio band filter
  Tier 1 — diagnostic at n_seg ∈ {1,2,4,8} (sub-yield filter)
  Tier 2 — diagnostic at n_seg=16 (per-level refined ratio is read off
           the Day 56 finite_transform_signed_ratio fields directly,
           no companion verify_finite_stroke pass required)

Output: JSON + CSV leaderboard sorted by all-3-gates-clear, then by
refined closeness to the band centre, then refined max stress.

Day 61 (reviewer Day 58-59 packet next-step #4): the previous one-off
day52_input_flexure_sweep.py / day55_cand_0052_sweep.py +
day53_refined_ratio_audit.py scripts share scaffolding but were not
generalizable. This tool is the productized "stress-relief sweep around
a single base candidate" recipe.

Usage examples
--------------

Reproduce the cand_0024 mount_anchor sweep (subset)::

    PYTHONPATH=src .venv/bin/python scripts/single_edge_perturb_sweep.py \\
        --base-canonical lever_then_lever_cand_0024 \\
        --edge mount_anchor \\
        --param blade_thickness_mm:mult:1.0,1.25,1.5,1.75,2.0 \\
        --param n_blade_pairs:set:2,3,4 \\
        --out-dir runs_gen3/wli_v0/edge_sweep_cand_0024_mount_anchor

Sweep an arbitrary on-disk candidate::

    PYTHONPATH=src .venv/bin/python scripts/single_edge_perturb_sweep.py \\
        --base-archive runs_gen3/wli_v0/20260509T203314Z \\
        --base-candidate-id lever_then_lever_cand_0024 \\
        --edge stage_b_coupler \\
        --param blade_thickness_mm:mult:1.0,1.5,2.0 \\
        --out-dir /tmp/edge_sweep
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import json
import shutil
import subprocess
import sys
import time
from copy import deepcopy
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from flexure_designer_gen3.canonical_seed_pool import (  # noqa: E402
    CANONICAL_SEED_POOL_LEVER_THEN_LEVER,
)
from flexure_designer_gen3.compiler import compile_candidate  # noqa: E402
from flexure_designer_gen3.finite_stroke_surrogate import (  # noqa: E402
    run_finite_stroke_surrogate,
)
from flexure_designer_gen3.search import _load_architecture_candidate  # noqa: E402
from flexure_designer_gen3.spec import spec_from_json  # noqa: E402

# Default policy gates (Day 54 + reviewer-authorized).
_DEFAULT_RATIO_BAND = (70.0, 130.0)
_DEFAULT_TARGET_YIELD_MPA = 1200.0


@dataclass(frozen=True)
class ParamSpec:
    """One param-grid specification.

    `op == "mult"` multiplies the baseline value (read from the source
    architecture.json) by every entry in `values`.
    `op == "set"` replaces the baseline value with each entry in
    `values` directly (useful for integer-valued params like
    n_blade_pairs).
    """
    name: str
    op: str  # "mult" | "set"
    values: tuple[float, ...]


def _parse_param_arg(s: str) -> ParamSpec:
    """Parse `NAME:OP:CSV_VALUES` into a ParamSpec.

    Examples:
        blade_thickness_mm:mult:1.0,1.25,1.5
        n_blade_pairs:set:2,3,4
    """
    parts = s.split(":", 2)
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"--param expects NAME:OP:CSV_VALUES, got {s!r}"
        )
    name, op, vals = parts
    op = op.strip().lower()
    if op not in {"mult", "set"}:
        raise argparse.ArgumentTypeError(
            f"--param op must be 'mult' or 'set', got {op!r}"
        )
    try:
        parsed = tuple(float(v.strip()) for v in vals.split(",") if v.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--param {name}: could not parse values {vals!r} as floats: {exc}"
        )
    if not parsed:
        raise argparse.ArgumentTypeError(f"--param {name}: at least one value required")
    return ParamSpec(name=name.strip(), op=op, values=parsed)


def _resolve_base(args: argparse.Namespace) -> tuple[Path, Path, str]:
    """Return (archive_path, candidate_dir, candidate_id) for the base.

    Three modes:
    - --base-canonical CANDIDATE_ID: look up the canonical pool tuple.
    - --base-archive ARCHIVE + --base-candidate-id ID: explicit on-disk.
    - --base-candidate-dir DIR: arbitrary candidate dir (its parent's
      parent acts as archive root).
    """
    if args.base_canonical is not None:
        for ref in CANONICAL_SEED_POOL_LEVER_THEN_LEVER:
            if ref.candidate_id == args.base_canonical:
                return ref.archive_path, ref.candidate_dir, ref.candidate_id
        raise SystemExit(
            f"--base-canonical {args.base_canonical!r} not in canonical pool"
        )
    if args.base_archive is not None:
        if args.base_candidate_id is None:
            raise SystemExit("--base-archive requires --base-candidate-id")
        archive = Path(args.base_archive).resolve()
        cdir = archive / "candidates" / args.base_candidate_id
        if not cdir.is_dir():
            raise SystemExit(f"candidate dir does not exist: {cdir}")
        return archive, cdir, args.base_candidate_id
    if args.base_candidate_dir is not None:
        cdir = Path(args.base_candidate_dir).resolve()
        if not cdir.is_dir():
            raise SystemExit(f"candidate dir does not exist: {cdir}")
        archive = cdir.parent.parent  # <archive>/candidates/<id>
        return archive, cdir, cdir.name
    raise SystemExit(
        "must pass one of: --base-canonical, --base-archive + "
        "--base-candidate-id, or --base-candidate-dir"
    )


def _modify_edge(arch: dict, *, edge: str, overrides: dict[str, float]) -> dict:
    """Return a deep-copy of `arch` with the named edge's params updated."""
    new = deepcopy(arch)
    for fl in new["flexures"]:
        if fl["name"] == edge:
            for k, v in overrides.items():
                fl["params"][k] = v
            return new
    raise SystemExit(f"edge {edge!r} not found in architecture flexures")


def _enumerate_grid(
    specs: list[ParamSpec],
    baseline_params: dict[str, float],
    *,
    allow_new_param: bool = False,
) -> list[dict[str, float]]:
    """Enumerate the cartesian product of param specs.

    For `mult`, baseline values come from `baseline_params`; for `set`,
    the value is used directly. Returns a list of override-dicts.

    Day 63 reviewer F1 (P1): Both `mult` AND `set` require the param
    name to exist in `baseline_params`. Without this, a typo
    (e.g. `blade_thicknes_mm:set:1.0`) would silently inject a new
    architecture-key that the compiler ignores, producing variants
    physically identical to baseline but labelled as if they
    differed. To intentionally introduce a new param (rare; the
    architecture grammar must already accept it), pass
    `allow_new_param=True`.
    """
    axes: list[list[tuple[str, float]]] = []
    for spec in specs:
        baseline = baseline_params.get(spec.name)
        if baseline is None and not allow_new_param:
            raise SystemExit(
                f"--param {spec.name!r} is not present on the selected edge's "
                f"baseline params (have: {sorted(baseline_params)}). "
                f"Likely a typo. To intentionally introduce a new param, "
                f"pass --allow-new-param."
            )
        axis: list[tuple[str, float]] = []
        for v in spec.values:
            if spec.op == "mult":
                if baseline is None:
                    # allow_new_param=True with mult is ambiguous (no
                    # baseline to multiply); fail loudly rather than
                    # silently treat baseline as 1.0.
                    raise SystemExit(
                        f"--param {spec.name!r} uses 'mult' op but has no "
                        f"baseline value on the selected edge; mult requires "
                        f"a baseline (use 'set' for absolute values)."
                    )
                axis.append((spec.name, float(baseline) * float(v)))
            else:
                axis.append((spec.name, float(v)))
        axes.append(axis)
    return [dict(combo) for combo in product(*axes)]


def _variant_label(overrides: dict[str, float]) -> str:
    parts = []
    for k in sorted(overrides):
        v = overrides[k]
        # Compact representation: float → strip trailing zero, int-like → int
        if float(int(v)) == v:
            parts.append(f"{k}={int(v)}")
        else:
            parts.append(f"{k}={v:g}")
    return "__".join(parts).replace(".", "p")


def _run_diagnostic(
    out_dir: Path,
    candidate_dirs: list[Path],
    *,
    n_seg_levels: str,
    n_seg_conditional: int,
    target_yield_mpa: float,
    archive_root_for_spec: Path,
) -> dict:
    spec_dst = out_dir / "problem_spec.json"
    if not spec_dst.exists():
        spec_src = archive_root_for_spec / "problem_spec.json"
        spec_dst.write_text(spec_src.read_text())
    cmd = [
        str(REPO_ROOT / ".venv" / "bin" / "python"),
        str(REPO_ROOT / "scripts" / "track_b_stress_diagnostic.py"),
        "--output-dir", str(out_dir),
        "--n-seg", n_seg_levels,
        "--n-seg-conditional", str(n_seg_conditional),
        "--target-yield-mpa", str(target_yield_mpa),
    ] + [str(p) for p in candidate_dirs]
    env = {
        "PYTHONPATH": str(REPO_ROOT / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    t0 = time.perf_counter()
    res = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(REPO_ROOT))
    return {
        "returncode": res.returncode,
        "stdout_tail": res.stdout[-2000:],
        "stderr_tail": res.stderr[-2000:],
        "wall_time_s": time.perf_counter() - t0,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    base_group = p.add_argument_group("base candidate")
    base_group.add_argument("--base-canonical", default=None,
                            help="Look up base by candidate_id in the canonical pool.")
    base_group.add_argument("--base-archive", default=None,
                            help="Path to source archive (with candidates/ subdir).")
    base_group.add_argument("--base-candidate-id", default=None,
                            help="Candidate ID under <archive>/candidates/.")
    base_group.add_argument("--base-candidate-dir", default=None,
                            help="Direct path to a candidate dir.")

    p.add_argument("--edge", required=True,
                   help="Name of the flexure edge in architecture.json to perturb.")
    p.add_argument("--param", action="append", required=True, type=_parse_param_arg,
                   metavar="NAME:OP:CSV_VALUES",
                   help="Param-grid spec; repeatable. OP is 'mult' or 'set'.")
    p.add_argument("--out-dir", required=True, type=Path,
                   help="Output directory.")
    p.add_argument("--ratio-band", default=f"{_DEFAULT_RATIO_BAND[0]},{_DEFAULT_RATIO_BAND[1]}",
                   help="Comma-separated lower,upper bounds for sign-aware ratio gate.")
    p.add_argument("--target-yield-mpa", type=float, default=_DEFAULT_TARGET_YIELD_MPA,
                   help="Stress gate threshold (MPa).")
    p.add_argument("--n-steps", type=int, default=20,
                   help="CR continuation steps for surrogate + diagnostic.")
    p.add_argument("--allow-new-param", action="store_true", default=False,
                   help="Permit --param NAME entries that do not exist in the "
                        "selected edge's baseline params (Day 63 reviewer F1: "
                        "default rejects unknown names to catch typos).")

    args = p.parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    ratio_band = tuple(float(x) for x in args.ratio_band.split(","))
    if len(ratio_band) != 2:
        raise SystemExit(f"--ratio-band must have two values, got {args.ratio_band!r}")

    archive_path, candidate_dir, base_id = _resolve_base(args)
    print(f"[edge-sweep] base = {base_id} ({archive_path})")
    print(f"[edge-sweep] edge = {args.edge}")
    print(f"[edge-sweep] params = {args.param}")
    print(f"[edge-sweep] policy: ratio_band={ratio_band}, "
          f"target_yield_mpa={args.target_yield_mpa}")

    spec = spec_from_json((archive_path / "problem_spec.json").read_text())
    base_arch = json.loads((candidate_dir / "architecture.json").read_text())

    baseline_params: dict[str, float] = {}
    for fl in base_arch["flexures"]:
        if fl["name"] == args.edge:
            baseline_params = {k: float(v) for k, v in fl["params"].items()}
            break
    if not baseline_params:
        raise SystemExit(f"edge {args.edge!r} not found in {candidate_dir}")

    # ---------------- Tier 0: surrogate ---------------------------------
    grid = _enumerate_grid(args.param, baseline_params, allow_new_param=args.allow_new_param)
    print(f"[edge-sweep] grid size = {len(grid)} variant(s)")
    # Day 64 reviewer F2: per-run variant arch files under out_dir
    # instead of a shared /tmp path (concurrent invocations would
    # clobber). Also improves auditability — every variant the
    # sweep evaluated is on disk under the run dir.
    tier0_arch_dir = args.out_dir / "tier0_architectures"
    tier0_arch_dir.mkdir(parents=True, exist_ok=True)
    tier0_rows: list[dict[str, Any]] = []
    for overrides in grid:
        arch_v = _modify_edge(base_arch, edge=args.edge, overrides=overrides)
        label = _variant_label(overrides)
        tmp = tier0_arch_dir / f"{label}.json"
        tmp.write_text(json.dumps(arch_v))
        candidate = _load_architecture_candidate(tmp)
        try:
            compiled = compile_candidate(spec, candidate)
            sr = run_finite_stroke_surrogate(spec, compiled, n_steps=args.n_steps)
        except Exception as exc:  # noqa: BLE001
            tier0_rows.append({"overrides": overrides, "compile_error": str(exc)})
            continue
        tier0_rows.append({
            "overrides": overrides,
            "label": label,
            "sign_ok": sr.finite_transform_sign_ok,
            "signed_ratio": sr.finite_transform_signed_ratio,
            "stress_in_plane": sr.bending_stress_proxy_in_plane_mpa,
            "reached": sr.reached,
            "converged": sr.converged,
            "failure_reason": sr.failure_reason,
        })
    (args.out_dir / "tier0_surrogate.json").write_text(
        json.dumps(tier0_rows, indent=2, default=str)
    )

    # Filter by sign + ratio band
    tier0_pass = [
        r for r in tier0_rows
        if r.get("sign_ok") is True and r.get("signed_ratio") is not None
        and ratio_band[0] <= float(r["signed_ratio"]) <= ratio_band[1]
    ]
    print(f"[edge-sweep] Tier 0 pass: {len(tier0_pass)}/{len(tier0_rows)} "
          f"variants (sign + ratio in band)")

    if not tier0_pass:
        print("[edge-sweep] no Tier 0 passers; nothing to refine")
        return 0

    # ---------------- Tier 1: diagnostic at n_seg ∈ {1,2,4,8} -----------
    tier1_archive = args.out_dir / "tier1_archive"
    (tier1_archive / "candidates").mkdir(parents=True, exist_ok=True)
    (tier1_archive / "problem_spec.json").write_text(
        (archive_path / "problem_spec.json").read_text()
    )
    tier1_dir = args.out_dir / "tier1_diagnostic_nseg8"
    tier1_dir.mkdir(parents=True, exist_ok=True)

    candidate_dirs_t1: list[Path] = []
    for r in tier0_pass:
        arch_v = _modify_edge(base_arch, edge=args.edge, overrides=r["overrides"])
        vd = tier1_archive / "candidates" / r["label"]
        vd.mkdir(parents=True, exist_ok=True)
        (vd / "architecture.json").write_text(json.dumps(arch_v, indent=2))
        (vd / "_variant_provenance.json").write_text(json.dumps({
            "base_id": base_id,
            "base_archive": str(archive_path),
            "edge": args.edge,
            "overrides": r["overrides"],
            "purpose": "single-edge perturbation sweep",
        }, indent=2))
        candidate_dirs_t1.append(vd)

    d_res1 = _run_diagnostic(
        tier1_dir, candidate_dirs_t1,
        n_seg_levels="1,2,4,8", n_seg_conditional=0,
        target_yield_mpa=args.target_yield_mpa,
        archive_root_for_spec=tier1_archive,
    )
    print(f"[edge-sweep] Tier 1 diagnostic returncode={d_res1['returncode']} "
          f"wall={d_res1['wall_time_s']:.1f}s")
    if d_res1["returncode"] != 0:
        print(d_res1["stderr_tail"])
        return 1

    tier1_summary = json.loads((tier1_dir / "summary.json").read_text())
    tier1_entries = tier1_summary.get("candidates", [])
    sub_yield = [
        e for e in tier1_entries
        if e.get("max_bending_stress_proxy_mpa") is not None
        and float(e["max_bending_stress_proxy_mpa"]) <= args.target_yield_mpa
    ]
    print(f"[edge-sweep] Tier 1 sub-yield (max <= {args.target_yield_mpa}): "
          f"{len(sub_yield)}/{len(tier1_entries)}")

    # ---------------- Tier 2: n_seg=16 promotion ------------------------
    pareto_archive = args.out_dir / "tier2_archive"
    (pareto_archive / "candidates").mkdir(parents=True, exist_ok=True)
    (pareto_archive / "problem_spec.json").write_text(
        (archive_path / "problem_spec.json").read_text()
    )
    pareto_dir = args.out_dir / "tier2_diagnostic_nseg16"
    pareto_dir.mkdir(parents=True, exist_ok=True)

    leaderboard: list[dict[str, Any]] = []
    if sub_yield:
        cand_dirs_t2: list[Path] = []
        for e in sub_yield:
            cid = e["candidate_id"]
            src = tier1_archive / "candidates" / cid
            dst = pareto_archive / "candidates" / cid
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy(src / "architecture.json", dst / "architecture.json")
            shutil.copy(src / "_variant_provenance.json", dst / "_variant_provenance.json")
            cand_dirs_t2.append(dst)
        d_res2 = _run_diagnostic(
            pareto_dir, cand_dirs_t2,
            n_seg_levels="1,2,4,8", n_seg_conditional=16,
            target_yield_mpa=args.target_yield_mpa,
            archive_root_for_spec=pareto_archive,
        )
        print(f"[edge-sweep] Tier 2 diagnostic (n_seg=16) returncode="
              f"{d_res2['returncode']} wall={d_res2['wall_time_s']:.1f}s")
        # Day 64 reviewer F1: propagate Tier 2 failure. Previously the
        # script printed stderr and continued into summary parsing,
        # producing a leaderboard.json that LOOKED successful with
        # missing/partial refined fields. The pool-wrapper relies on
        # this rc to mark a base failed, so Tier 2 failure must
        # surface as a nonzero exit.
        if d_res2["returncode"] != 0:
            print(d_res2["stderr_tail"])
            print("[edge-sweep] FAIL: Tier 2 (n_seg=16) diagnostic returned "
                  "nonzero; refined leaderboard fields will be incomplete.")
            return 1

        # Day 56: per-level finite-stroke ratio is in the per-level
        # records of the diagnostic JSON, not the summary, so we walk
        # the per-candidate JSONs to extract refined ratio.
        tier2_summary = json.loads((pareto_dir / "summary.json").read_text()) \
            if (pareto_dir / "summary.json").exists() else {"candidates": []}
        tier2_by_id = {e["candidate_id"]: e for e in tier2_summary.get("candidates", [])}

        # Walk per-candidate JSONs for per-level refined ratio
        per_candidate_jsons: dict[str, dict] = {}
        for jf in pareto_dir.glob("*.json"):
            if jf.name in {"summary.json", "_run_diagnostic.json"}:
                continue
            try:
                doc = json.loads(jf.read_text())
                cid = doc.get("candidate_metadata", {}).get("candidate_id")
                if cid:
                    per_candidate_jsons[cid] = doc
            except Exception:  # noqa: BLE001
                continue

        def _refined_ratio_from_doc(doc: dict, target_n_seg: int = 16) -> dict[str, Any]:
            """Return per-level finite-stroke ratio at the highest n_seg
            where finite_transform_signed_ratio is populated.

            For candidates that converge at lower n_seg, the diagnostic
            does not promote to n_seg=16 (saving wall time). The
            refined truth at the converged level is still the policy-
            relevant value, so we fall back to the highest n_seg with
            a non-null ratio. Convergence at n_seg=2 already implies
            n_seg=16 would agree to within convergence_threshold.
            """
            levels = doc.get("per_level_results", [])
            # Prefer target_n_seg first; otherwise the highest n_seg
            # with a non-None ratio.
            best: dict | None = None
            for lvl in levels:
                if lvl.get("n_seg") == target_n_seg:
                    best = lvl
                    break
            if best is None:
                for lvl in sorted(levels, key=lambda l: -int(l.get("n_seg") or 0)):
                    if lvl.get("finite_transform_signed_ratio") is not None:
                        best = lvl
                        break
            if best is None:
                return {
                    "refined_signed_ratio": None,
                    "refined_ratio_magnitude": None,
                    "refined_sign_ok": None,
                    "refined_n_seg_used": None,
                }
            return {
                "refined_signed_ratio": best.get("finite_transform_signed_ratio"),
                "refined_ratio_magnitude": best.get("finite_transform_ratio"),
                "refined_sign_ok": best.get("finite_transform_sign_ok"),
                "refined_n_seg_used": best.get("n_seg"),
            }

        for r in tier0_pass:
            label = r["label"]
            t1 = next((e for e in tier1_entries if e["candidate_id"] == label), None)
            t2 = tier2_by_id.get(label)
            doc = per_candidate_jsons.get(label, {})
            refined = _refined_ratio_from_doc(doc, target_n_seg=16)

            # Day 63 reviewer F2: leaderboard fields named refined_*
            # describe the highest n_seg actually evaluated for the
            # variant (refined_n_seg_used carries the level number).
            # Previously these were named nseg16_* even when the
            # diagnostic stopped at lower n_seg because lower levels
            # had already converged — that was misleading. The Tier 2
            # diagnostic itself ALSO summarises at n_seg=16 when the
            # explicit conditional level is added; for those rows the
            # summary fields and the per-level fields agree. Persist
            # both the per-level (refined_*) values from
            # `_refined_ratio_from_doc` and the diagnostic-summary's
            # max/vol-frac/verdict so downstream code can choose.
            t2_summary_n_seg = t2.get("converged_level_n_seg") or t2.get("terminal_level_n_seg") if t2 else None
            row: dict[str, Any] = {
                "variant": label,
                "overrides": r["overrides"],
                "tier0_sign_ok": r.get("sign_ok"),
                "tier0_signed_ratio": r.get("signed_ratio"),
                "tier0_stress_in_plane": r.get("stress_in_plane"),
                "tier1_max_mpa_nseg8": t1.get("max_bending_stress_proxy_mpa") if t1 else None,
                "tier1_p99_mpa_nseg8": t1.get("p99_bending_stress_proxy_mpa") if t1 else None,
                "tier1_vol_frac_above_yield": t1.get("vol_frac_above_1200") if t1 else None,
                "tier1_convergence_verdict": t1.get("convergence_verdict") if t1 else None,
                # Refined-fidelity stress fields (named so the level may
                # be lower than 16 for converged-at-N variants).
                "refined_max_mpa": t2.get("max_bending_stress_proxy_mpa") if t2 else None,
                "refined_vol_frac_above_yield": t2.get("vol_frac_above_1200") if t2 else None,
                "refined_convergence_verdict": t2.get("convergence_verdict") if t2 else None,
                "refined_stress_n_seg_used": t2_summary_n_seg,
                **refined,  # adds refined_signed_ratio + refined_n_seg_used
            }
            # All-3-gates gate at refined fidelity
            ratio = row.get("refined_signed_ratio")
            in_band = (
                ratio is not None
                and ratio_band[0] <= float(ratio) <= ratio_band[1]
            )
            stress_ok = (
                row.get("refined_max_mpa") is not None
                and float(row["refined_max_mpa"]) <= args.target_yield_mpa
            )
            row["refined_in_band"] = in_band
            row["refined_stress_ok"] = stress_ok
            row["refined_all_3_gates_clear"] = (
                bool(row.get("refined_sign_ok"))
                and bool(in_band) and bool(stress_ok)
            )
            leaderboard.append(row)
    else:
        # Still build leaderboard from Tier 0 surrogate-only data
        for r in tier0_pass:
            leaderboard.append({
                "variant": r["label"],
                "overrides": r["overrides"],
                "tier0_sign_ok": r.get("sign_ok"),
                "tier0_signed_ratio": r.get("signed_ratio"),
                "tier0_stress_in_plane": r.get("stress_in_plane"),
                "tier1_max_mpa_nseg8": None,
                "refined_max_mpa": None,
                "refined_signed_ratio": None,
                "refined_all_3_gates_clear": False,
            })

    # ---------------- Sort + persist leaderboard ------------------------
    band_centre = (ratio_band[0] + ratio_band[1]) / 2.0

    def _key(r: dict) -> tuple:
        gates = bool(r.get("refined_all_3_gates_clear"))
        ratio = r.get("refined_signed_ratio")
        close = abs(float(ratio) - band_centre) if ratio is not None else 9.99
        max_s = r.get("refined_max_mpa") or 9e9
        # Sort: gate-clearing first (group 0), then by closeness, then stress
        return (0 if gates else 1, close, max_s)

    leaderboard.sort(key=_key)
    (args.out_dir / "leaderboard.json").write_text(
        json.dumps(leaderboard, indent=2, default=str)
    )
    if leaderboard:
        # CSV: flatten overrides into separate columns
        flat_rows = []
        for r in leaderboard:
            row = {k: v for k, v in r.items() if k != "overrides"}
            for ok, ov in (r.get("overrides") or {}).items():
                row[f"override.{ok}"] = ov
            flat_rows.append(row)
        with (args.out_dir / "leaderboard.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
            writer.writeheader()
            writer.writerows(flat_rows)

    # Print summary
    n_gates_clear = sum(1 for r in leaderboard if r.get("refined_all_3_gates_clear"))
    print()
    print(f"[edge-sweep] {n_gates_clear}/{len(leaderboard)} variants clear all "
          f"3 refined-fidelity gates")
    print(f"{'variant':40s} {'ref_ratio':>9} {'ref_max':>9} {'n_seg':>5} {'gates':>6} {'verdict':>20}")
    for r in leaderboard[:10]:
        ratio = r.get("refined_signed_ratio")
        rs = f"{ratio:.2f}" if ratio is not None else "-"
        ms = r.get("refined_max_mpa")
        ms_s = f"{ms:.0f}" if ms is not None else "-"
        ns_used = r.get("refined_stress_n_seg_used") or r.get("refined_n_seg_used") or "-"
        gates = "✓✓✓" if r.get("refined_all_3_gates_clear") else (
            ("✓" if r.get("refined_sign_ok") else "✗") +
            ("✓" if r.get("refined_in_band") else "✗") +
            ("✓" if r.get("refined_stress_ok") else "✗")
        )
        v = r.get("refined_convergence_verdict") or r.get("tier1_convergence_verdict") or "-"
        print(f"{r['variant'][:38]:40s} {rs:>9} {ms_s:>9} {str(ns_used):>5} {gates:>6} {v:>20}")

    print(f"[edge-sweep] DONE — {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
