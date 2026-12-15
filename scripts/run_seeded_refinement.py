"""Seeded local refinement wrapper — Day 48 first-class WLI rescue workflow.

This script bundles the validated Q41(c) flag stack for
``run_gen3_wli_v0.py`` so users don't have to remember all the flags.

**Default mode** (``--use-canonical-pool``, the default): seeds the initial
population from the **production canonical seed pool** — currently three
``lever_then_lever`` seeds (cand_0007, cand_0024, cand_0052__t1_n3) that
clear all three Day 54 verification gates (sign + ratio in [70, 130] +
max stress ≤ 1200 MPa) at refined fidelity (n_seg=16). The pool is
defined in:

  src/flexure_designer_gen3/canonical_seed_pool.py

Reference-tier seeds (e.g. baseline cand_0052) are research material
only and excluded from the default loader; pass ``include_reference``
in calls to ``load_canonical_seed_pool`` if you want them.

**Override mode** (``--source-archive PATH``): seeds from a single
source archive's ``finite_stroke_rerank.json``, same as the Day 47
original path. Use this for archive-specific research; the canonical-
pool default is the production-grade entry point.

Documentation:
  docs/workflows/seeded-refinement.md
  docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md

Constraint: the pool is single-family (lever_then_lever). If a future pool
covers additional families, add a flag and extend accordingly; do not
silently change the --families lock here.

**pop_multiplier — DEPRECATED as of Day 51 (2026-05-10)**:
The ``--pop-multiplier`` flag is kept for backward compatibility but is
**ignored**. The loaders return all available unique seeds as exact rows;
the sampler (_MultiSeededFloatSampling) fills remaining pop_size slots with
ε-perturbed copies at ``--noise-pct``. Passing ``--pop-multiplier`` emits
a DeprecationWarning from the underlying driver.

Usage (default — canonical pool):
  PYTHONPATH=src .venv/bin/python scripts/run_seeded_refinement.py \\
      --seed 99 \\
      [--noise-pct 3.0] \\
      [--family-filter lever_then_lever] \\
      [--pop-size 12] \\
      [--n-gen 8]

Usage (explicit source-archive override):
  PYTHONPATH=src .venv/bin/python scripts/run_seeded_refinement.py \\
      --seed 99 \\
      --source-archive runs_gen3/wli_v0/20260509T203308Z \\
      [--noise-pct 3.0] \\
      [--family-filter lever_then_lever] \\
      [--pop-size 12] \\
      [--n-gen 8]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Validated defaults for Q41(c) seeded refinement (Day 47).
# noise_pct=3.0 and pop_multiplier=0.75 are explicitly calibrated;
# changing them requires a new ablation.
_DEFAULT_NOISE_PCT = 3.0
_DEFAULT_POP_MULTIPLIER = 0.75
_DEFAULT_FAMILY_FILTER = "lever_then_lever"
_DEFAULT_POP_SIZE = 12
_DEFAULT_N_GEN = 8

# Fixed post-processing flags — do not reduce without a documented reason.
_POLISH_TOP_N = 3
_VERIFY_TOP_N = 3
_FINITE_STROKE_TOP_K = 10


def _build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Seeded local refinement wrapper for the Gen 3 WLI v0 driver. "
            "Bundles the Q41(c) flag stack validated in Day 46-47. "
            "By default loads from the production canonical seed pool "
            "(currently three lever_then_lever seeds that clear all 3 "
            "verification gates at n_seg=16 refined fidelity). Pass "
            "--source-archive to override with a single archive path "
            "instead (research mode). Pass --seed to select the RNG seed. "
            "See docs/workflows/seeded-refinement.md for the full recipe."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--seed",
        type=int,
        required=True,
        help="RNG seed for the NSGA-II refinement run (required).",
    )

    # Mutually-exclusive source selection: canonical pool (default) vs explicit archive
    source_group = p.add_mutually_exclusive_group()
    source_group.add_argument(
        "--use-canonical-pool",
        action="store_true",
        default=True,
        dest="use_canonical_pool",
        help=(
            "Load initial population from the production canonical seed "
            "pool (src/flexure_designer_gen3/canonical_seed_pool.py; "
            "currently three lever_then_lever seeds that clear all 3 "
            "verification gates at n_seg=16 refined). This is the "
            "default. Reference-tier seeds (research material) are not "
            "included by default."
        ),
    )
    source_group.add_argument(
        "--source-archive",
        default=None,
        dest="source_archive",
        metavar="PATH",
        help=(
            "Override: path (relative to repo root or absolute) to a source "
            "archive containing finite_stroke_rerank.json. When set, seeds from "
            "that archive's ranked list instead of the canonical pool. "
            "Mutually exclusive with --use-canonical-pool."
        ),
    )

    p.add_argument(
        "--noise-pct",
        type=float,
        default=_DEFAULT_NOISE_PCT,
        dest="noise_pct",
        help=(
            "Gaussian noise std dev for ε-perturbed seed copies, as %% of "
            "parameter range. 3%% is the validated default; larger values "
            "escape the basin."
        ),
    )
    p.add_argument(
        "--pop-multiplier",
        type=float,
        default=_DEFAULT_POP_MULTIPLIER,
        dest="pop_multiplier",
        help=(
            "[DEPRECATED as of Day 51, 2026-05-10] Ignored. The loaders return "
            "all available unique seeds as exact rows; the sampler fills "
            "remaining pop_size slots with ε-perturbed copies at --noise-pct. "
            "Kept for backward compat so existing scripts do not fail."
        ),
    )
    p.add_argument(
        "--family-filter",
        default=_DEFAULT_FAMILY_FILTER,
        dest="family_filter",
        help=(
            "Family filter for seeded init. Must match the canonical pool's "
            "family (lever_then_lever). Only change if the pool is extended."
        ),
    )
    p.add_argument(
        "--pop-size",
        type=int,
        default=_DEFAULT_POP_SIZE,
        dest="pop_size",
        help="NSGA-II population size.",
    )
    p.add_argument(
        "--n-gen",
        type=int,
        default=_DEFAULT_N_GEN,
        dest="n_gen",
        help="Number of NSGA-II generations.",
    )
    return p


def main() -> None:
    args = _build_argparser().parse_args()

    driver = REPO_ROOT / "scripts" / "run_gen3_wli_v0.py"
    python = Path(sys.executable)

    cmd = [
        str(python),
        str(driver),
        "--seed", str(args.seed),
        "--pop-size", str(args.pop_size),
        "--n-gen", str(args.n_gen),
        # Locked to lever_then_lever; the canonical pool is single-family today.
        "--families", "lever_then_lever",
        # Q41(c) seeded refinement noise / pop-multiplier / family flags.
        "--seeded-refinement-noise-pct", str(args.noise_pct),
        "--seeded-refinement-pop-multiplier", str(args.pop_multiplier),
        "--seeded-refinement-family-filter", args.family_filter,
        # Post-processing: fixed at validated defaults.
        "--polish-top-n", str(_POLISH_TOP_N),
        "--verify-top-n", str(_VERIFY_TOP_N),
        "--finite-stroke-rerank-top-k-per-family", str(_FINITE_STROKE_TOP_K),
    ]

    # Source selection: canonical pool (default) vs explicit archive override
    if args.source_archive is not None:
        source_archive = Path(args.source_archive)
        if not source_archive.is_absolute():
            source_archive = REPO_ROOT / source_archive
        cmd += ["--seeded-local-refinement-from", str(source_archive)]
    else:
        # Default: canonical pool
        cmd += ["--use-canonical-seed-pool"]

    print("run_seeded_refinement: resolved command:")
    print("  " + " \\\n    ".join(cmd))
    print(flush=True)

    result = subprocess.run(cmd, cwd=str(REPO_ROOT))
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
