"""Gen 3 v0 WLI driver — Gate 1 attempt."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

import flexure_designer_gen3
from flexure_designer_gen3.archive import write_archive, write_candidate_artifacts
from flexure_designer_gen3.finite_stroke_rerank import finite_stroke_rerank
from flexure_designer_gen3.nonlinear_verify import (
    apply_verification_to_archive,
    verify_top_n,
)
from flexure_designer_gen3.search import polish_top_n, run_search_multi_family
from flexure_designer_gen3.spec import FlexureProblemSpec, spec_to_json
from flexure_designer_gen3.topology_observation import generate_topology_observation
# Day 67: spec is resolved dynamically via --spec-module (default
# flexure_designer_gen3.wli_v0). The wli_v0 module's
# WLI_V0_ENABLED_COMPOSITES tuple is read via getattr in main() rather
# than imported here, so the driver does not hard-depend on the WLI v0
# module structure.


def _build_argparser() -> argparse.ArgumentParser:
    """Build and return the argument parser for the Gen 3 driver.

    Day 67: the driver is now spec-module-agnostic. By default it
    resolves to ``flexure_designer_gen3.wli_v0`` (the original WLI v0
    template) but can be pointed at any module that exposes a
    ``<basename>_spec()`` callable returning a ``FlexureProblemSpec``.
    The run output directory derives from ``spec.name`` so each
    template gets its own sub-tree under ``runs_gen3/``.

    Day 95 Step 2: ``--spec-from-json <path>`` is a mutually exclusive
    alternative to ``--spec-module``.  The server passes a synthesized
    spec as a JSON file (keyed by content-hash) rather than a Python
    module path.  When ``--spec-from-json`` is given, the driver loads
    the spec via ``flexure_designer_gen3.spec.spec_from_json(path.read_text())``
    and the ``<SPEC>_ENABLED_COMPOSITES`` filter falls back to "all 8
    families" since there is no module to introspect.
    """
    parser = argparse.ArgumentParser(description="Gen 3 NSGA-II driver (template-agnostic; default: WLI v0)")
    spec_source = parser.add_mutually_exclusive_group()
    spec_source.add_argument(
        "--spec-module",
        default=None,
        help=(
            "Python dotted-path module exposing a ``<basename>_spec()`` "
            "callable that returns a FlexureProblemSpec. The module "
            "MAY also expose a ``<BASENAME>_ENABLED_COMPOSITES`` tuple "
            "to whitelist composite families for the search; if absent, "
            "the search runs against all registered composites unless "
            "``--families`` is set explicitly. Default: "
            "flexure_designer_gen3.wli_v0."
        ),
    )
    spec_source.add_argument(
        "--spec-from-json",
        default=None,
        type=Path,
        dest="spec_from_json",
        metavar="SPEC_JSON_PATH",
        help=(
            "Day 95: path to a JSON file produced by ``spec_to_json(spec)`` "
            "(or ``/api/specs/synthesize``).  Mutually exclusive with "
            "``--spec-module``.  When set, the driver loads the spec via "
            "``flexure_designer_gen3.spec.spec_from_json(path.read_text())`` "
            "and the ENABLED_COMPOSITES filter falls back to all 8 registered "
            "families (no module to introspect for an allow-list)."
        ),
    )
    parser.add_argument("--pop-size", type=int, default=12)
    parser.add_argument("--n-gen", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    # Default left unset (None); resolved at runtime in main() from the
    # spec module's <BASENAME>_ENABLED_COMPOSITES tuple if present, or
    # fall back to a sane all-composites default. Passing --families
    # explicitly overrides both.
    parser.add_argument(
        "--families",
        default=None,
        help=(
            "Comma-separated composite family whitelist for the search. "
            "Defaults to the spec module's ENABLED_COMPOSITES tuple "
            "(e.g. WLI_V0_ENABLED_COMPOSITES) when not set."
        ),
    )
    parser.add_argument("--polish-top-n", type=int, default=5, dest="polish_top_n",
                        help="Number of top Pareto-front candidates to polish (default: 5)")
    parser.add_argument("--no-polish", action="store_true", default=False,
                        help="Skip post-search polish step")
    parser.add_argument("--topology-top-n", type=int, default=3, dest="topology_top_n",
                        help="Number of top candidates for topology observation (default: 3)")
    parser.add_argument("--no-topology-observation", action="store_true", default=False,
                        help="Skip topology observation generation")
    parser.add_argument("--verify-top-n", type=int, default=3, dest="verify_top_n",
                        help="Number of top candidates to push through Phase H verification (default: 3; LE baseline added on top)")
    parser.add_argument("--no-verify", action="store_true", default=False,
                        help="Skip Phase H finite-stroke verification step")
    parser.add_argument(
        "--retry-nonlinear-failures",
        action="store_true",
        default=False,
        dest="retry_nonlinear_failures",
        help=(
            "Allow NONLINEAR_FAIL candidates to re-enter the verify selection "
            "bucket. Default off so reruns on a verified archive do not re-pick "
            "compile-failed candidates (Day 34 reviewer Finding 4)."
        ),
    )
    parser.add_argument(
        "--include-sign-mismatched-families",
        action="store_true",
        default=False,
        dest="include_sign_mismatched_families",
        help=(
            "Bypass the verify-time sign-mismatch filter so families whose "
            "declared top-level kinematic sign disagrees with the spec's "
            "primary motion_transform sign (e.g. compound_then_lever vs WLI "
            "v0 sign='same') become verify-eligible. Default off; the family "
            "stays whitelisted for search and polish either way (Q37a "
            "operational closure, Day 36 reviewer Finding 2, 2026-05-08)."
        ),
    )
    parser.add_argument(
        "--finite-stroke-rerank-top-k-per-family",
        type=int,
        default=10,
        dest="finite_stroke_rerank_top_k_per_family",
        help=(
            "Per-family top-K for the finite-stroke re-ranking layer "
            "(Day 37 #231 / Q39 closure / Day 36 reviewer Finding 1). "
            "Default 10 for WLI v0 research runs (Day 38/39 reviewer "
            "Finding 2): each enabled family contributes its 10 best "
            "Pareto-eligible candidates by kinematic_quality to the "
            "re-rank pool, alongside canonical seeds, and finite-stroke "
            "verification re-ranks them by closeness to the spec target. "
            "The underlying ``finite_stroke_rerank`` API default is 2 if "
            "invoked programmatically."
        ),
    )
    parser.add_argument(
        "--no-finite-stroke-rerank",
        action="store_true",
        default=False,
        dest="no_finite_stroke_rerank",
        help=(
            "Skip the finite-stroke re-ranking layer (Day 37 #231). The "
            "layer runs by default after verify_top_n; disable when only "
            "the linear-Pareto-driven verify_top_n leaderboard is wanted."
        ),
    )
    parser.add_argument(
        "--finite-stroke-in-loop-scorer",
        action="store_true",
        default=True,
        dest="finite_stroke_in_loop_scorer",
        help=(
            "Track A (Q40 path A v0): activate finite-stroke surrogate for the "
            "top-level transform inside NSGA-II's per-candidate composite scorer. "
            "Default ON for WLI Gen 3 research runs (paired-control multi-seed evidence "
            "Day 40 supports the flip; reviewer Rec 1 authorized 2026-05-09). "
            "Pass --no-finite-stroke-in-loop-scorer to opt out."
        ),
    )
    parser.add_argument(
        "--no-finite-stroke-in-loop-scorer",
        action="store_false",
        dest="finite_stroke_in_loop_scorer",
        help=(
            "Opt out of finite-stroke surrogate (Track A); use to reproduce "
            "Day 38 K=10 post-hoc-only behaviour."
        ),
    )
    parser.add_argument(
        "--finite-stroke-stress-in-loop",
        action="store_true",
        default=True,
        dest="finite_stroke_stress_in_loop",
        help=(
            "Track B v0 (Q42 / spec §6.5) with Q46 α v0.1 amplification gate: "
            "activate finite-stroke stress scorer for the structural_risk composite "
            "objective inside NSGA-II's per-candidate scorer. Replaces linear-FEA "
            "structural_risk = v1_shim_max_stress_mpa / 138.0 with the gated stress "
            "ratio (p99_bending_stress_proxy_in_plane_mpa / target_yield_mpa above "
            "ratio floor; hard penalty below). Default ON for WLI Gen 3 research "
            "runs (Day 44 multi-seed paired-control: 3/4 seeds hit kinematic_stress; "
            "Day 44 reviewer F1 surfaced first-class Track B leaderboard 2026-05-09). "
            "Pass --no-finite-stroke-stress-in-loop to opt out."
        ),
    )
    parser.add_argument(
        "--no-finite-stroke-stress-in-loop",
        action="store_false",
        dest="finite_stroke_stress_in_loop",
        help=(
            "Opt out of finite-stroke stress scorer (Track B). Falls back to the "
            "linear-FEA structural_risk path used through Day 41."
        ),
    )
    parser.add_argument(
        "--target-yield-mpa",
        type=float,
        default=1200.0,
        dest="target_yield_mpa",
        help=(
            "Track B v0: yield threshold (MPa) for the stress scorer's "
            "structural_risk ratio and vol_frac_above lookup. Default 1200.0 "
            "(spring steel / 17-7 PH per Track B v0 spec §2). Persisted in "
            "config.json for provenance. Any material threshold is selectable "
            "without code change (e.g. 270.0 for Al, 880.0 for Ti-6Al-4V)."
        ),
    )
    parser.add_argument(
        "--stress-gate-ratio-floor",
        type=float,
        default=None,
        dest="stress_gate_ratio_floor",
        help=(
            "Q46 α v0.1: kinematic ratio floor for the stress objective gate. "
            "Only candidates with |finite_transform_signed_ratio| >= this value "
            "AND sign_ok=True are gated in-regime; below-floor candidates receive "
            "structural_risk_surrogate=stress_gate_penalty hard penalty. "
            "Day 68: default resolved from "
            "spec.motion_transforms[0].ratio_input_to_output (0.5 * target_ratio "
            "for the WLI v0 case = 50.0; for parallel_guide_v0 1:1 = 0.5). "
            "Pass explicitly to override. Persisted in config.json for provenance."
        ),
    )
    parser.add_argument(
        "--stress-gate-penalty",
        type=float,
        default=100.0,
        dest="stress_gate_penalty",
        help=(
            "Q46 α v0.1: penalty value applied to below-gate candidates. "
            "Must be > worst plausible above-floor stress ratio to prevent "
            "below-gate candidates winning the structural_risk axis. Default 100.0. "
            "Persisted in config.json for provenance."
        ),
    )
    parser.add_argument(
        "--stress-gate-target-ratio",
        type=float,
        default=None,
        dest="stress_gate_target_ratio",
        help=(
            "Q46 α v0.2 (Day 46 target-shape): ideal signed_ratio target for the "
            "target-shape bonus. Within the gate, structural_risk_surrogate = "
            "(p99/target_yield) + target_shape_weight * |signed_ratio - target_ratio| "
            "/ target_ratio. Day 68: default resolved from "
            "abs(spec.motion_transforms[0].ratio_input_to_output) — 100.0 for WLI v0, "
            "1.0 for parallel_guide_v0. Pass explicitly to override. Persisted in "
            "config.json for provenance."
        ),
    )
    parser.add_argument(
        "--stress-gate-target-shape-weight",
        type=float,
        default=0.0,
        dest="stress_gate_target_shape_weight",
        help=(
            "Q46 α v0.2 (Day 46 target-shape): weight of the target-shape penalty "
            "term inside the gate. Default 0.0 → v0.1 behaviour preserved exactly "
            "(no target-shape preference). Set to a positive value (e.g. 0.10) to "
            "activate target-shape scoring so +85 beats +58 when stresses are "
            "comparable. Persisted in config.json for provenance."
        ),
    )
    parser.add_argument(
        "--lever-then-lever-seed-inject",
        action="store_true",
        default=False,
        dest="lever_then_lever_seed_inject",
        help=(
            "Day 36 reviewer-recommended experiment: seed slot 0 of the "
            "lever_then_lever family's NSGA-II initial population with the "
            "canonical build_composite_candidate('lever_then_lever', spec) "
            "genome. Other families' initial populations are unchanged. The "
            "canonical seed produces +15.42 finite-stroke top signed_ratio at "
            "H6 (Day 35); pop=12 production search reaches only +3.17. This "
            "flag tests whether NSGA-II can refine the +15:1 basin upward "
            "when started near it."
        ),
    )
    # Q41(c) seeded local refinement flags (validated seeded-refinement workflow 2026-05-09 Day 46-48; see docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md)
    parser.add_argument(
        "--use-canonical-seed-pool",
        action="store_true",
        default=False,
        dest="use_canonical_seed_pool",
        help=(
            "Q41(c) seeded-refinement: load the initial population from "
            "the production canonical seed pool "
            "(``src/flexure_designer_gen3/canonical_seed_pool.py``; "
            "currently three ``lever_then_lever`` seeds that clear all "
            "three Day 54 verification gates at n_seg=16 refined fidelity). "
            "Reference-tier seeds (research material) are NOT included by "
            "default. Mutually exclusive with ``--seeded-local-refinement-from`` "
            "(the canonical pool takes precedence if both are set). Default off."
        ),
    )
    parser.add_argument(
        "--seeded-local-refinement-from",
        default=None,
        dest="seeded_local_refinement_from",
        metavar="ARCHIVE_PATH",
        help=(
            "Q41(c): path to an existing run directory containing "
            "finite_stroke_rerank.json. When set, the top-K candidates "
            "from that archive's sign-strict ranked list are used as seeds "
            "for the initial NSGA-II population (per family), with "
            "ε-perturbed copies filling the rest. Enables seeded local "
            "refinement within the finite-stroke basin discovered by a "
            "prior Track A run. Default: OFF (standard random init)."
        ),
    )
    parser.add_argument(
        "--seeded-refinement-noise-pct",
        type=float,
        default=10.0,
        dest="seeded_refinement_noise_pct",
        help=(
            "Q41(c): Gaussian noise standard deviation for ε-perturbed "
            "seed copies, expressed as a percentage of each parameter's "
            "[xl, xu] range. Default 10.0. Too small → diversity collapse; "
            "too large → equivalent to random init."
        ),
    )
    parser.add_argument(
        "--seeded-refinement-pop-multiplier",
        type=float,
        default=0.5,
        dest="seeded_refinement_pop_multiplier",
        help=(
            "[DEPRECATED as of Day 51, 2026-05-10] This flag is ignored. "
            "The canonical-pool and archive-based loaders now return all "
            "available unique seeds as exact rows; the sampler "
            "(_MultiSeededFloatSampling) fills remaining pop_size slots with "
            "ε-perturbed copies at noise_pct. Passing a value emits a "
            "DeprecationWarning to stderr. Kept for backward compatibility."
        ),
    )
    parser.add_argument(
        "--seeded-refinement-family-filter",
        type=str,
        default=None,
        dest="seeded_refinement_family_filter",
        help=(
            "Q41(c): when set, filter seeded initial populations to only this "
            "family_id. For example, '--seeded-refinement-family-filter lever_then_lever' "
            "will load seeds only from the lever_then_lever family in the source archive, "
            "ignoring other families. Default: None (no filtering; all families in the "
            "source archive are used)."
        ),
    )
    parser.add_argument(
        "--progress-json",
        type=Path,
        default=None,
        dest="progress_json",
        help=(
            "Day 95: path for per-generation progress JSON file. Written "
            "atomically (via .tmp + rename) on init, each generation "
            "completion, rerank, and done phases. When not provided, the "
            "driver behaves byte-identically to baseline (no file written)."
        ),
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        dest="run_dir",
        help=(
            "Day 95 Step 2.6 fix: pin the run directory to an externally-"
            "created path (e.g. the FastAPI server's pre-created run dir). "
            "Without this flag, the driver creates its own timestamped dir "
            "under runs_gen3/<spec.name>/ — which races with any caller "
            "that wants to know the run dir upfront (404-on-/archive bug "
            "from Day 95 Step 2 when --progress-json was passed to a path "
            "in dir A but the driver created dir B one second later). "
            "When provided, the driver skips its own mkdir + uses this "
            "path verbatim for problem_spec.json, config.json, "
            "archive.json, candidates/, and the run-complete log."
        ),
    )
    return parser


def _emit_progress(
    path: Path,
    phase: str,
    generation: int,
    n_gen_total: int,
    started_at: str,
    best_so_far: "dict | None" = None,
    error: "str | None" = None,
) -> None:
    """Atomically write a progress JSON file.

    Writes to <path>.tmp then renames to <path> to avoid partial reads.
    When path is None, this is a no-op (driver runs byte-identically to
    baseline).

    Shape per Day 95 spec:
        {schema_version, phase, generation, n_gen_total, best_so_far,
         started_at, elapsed_seconds, error}

    Day 95 Step 1 reviewer F1 (P2, closed Day 95 Step 1.5):
    `schema_version=1` is the contract pin between this writer and the
    FastAPI poll endpoint Step 2 will land. Adding it now is cheap;
    retrofitting after the UI ships forces lockstep updates writer↔
    endpoint↔UI. Bumping this integer is the migration path for any
    future shape change.
    """
    if path is None:
        return
    now = dt.datetime.utcnow()
    # Parse as naive UTC (strip Z suffix) to stay consistent with utcnow().
    started_dt = dt.datetime.fromisoformat(started_at.rstrip("Z"))
    elapsed = (now - started_dt).total_seconds()
    payload: dict[str, Any] = {
        "schema_version": 1,
        "phase": phase,
        "generation": generation,
        "n_gen_total": n_gen_total,
        "best_so_far": best_so_far,
        "started_at": started_at,
        "elapsed_seconds": elapsed,
        "error": error,
    }
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, default=str))
    tmp_path.replace(path)


def _extract_best_so_far(archive_entries: list) -> "dict | None":
    """Extract best candidate by kinematic_quality (lowest = best) from
    a list of ArchiveEntry objects. Returns None if archive is empty."""
    eligible = [
        e for e in archive_entries
        if e.composite_objectives and "kinematic_quality" in e.composite_objectives
    ]
    if not eligible:
        return None
    best = min(eligible, key=lambda e: e.composite_objectives["kinematic_quality"])
    return {
        "candidate_id": best.candidate_id,
        "ratio": best.raw_metrics.get("transform_input_to_output_signed_ratio"),
        "stress_mpa": best.raw_metrics.get("v1_shim_max_stress_mpa"),
    }


def _load_seeded_populations_from_canonical_pool(
    spec: "FlexureProblemSpec",
    pop_size: int,
    pop_multiplier: float,
    noise_pct: float,
    run_dir: Path | None = None,
    rng_seed: int = 42,
    family_filter: str | None = None,
) -> tuple["dict[str, np.ndarray]", dict]:
    """Load seeded populations directly from the canonical seed pool
    (``src/flexure_designer_gen3/canonical_seed_pool.py``) instead of from
    a single source archive's rerank list.

    Each pool member references its own source archive + candidate_id.
    For each family represented in the pool, loads every member's
    architecture.json from its candidate_dir, encodes the genome, and
    builds the seed matrix (exact-seed rows only; the sampler fills the
    remaining pop_size slots with ε-perturbed copies at noise_pct).

    The returned manifest records the canonical pool members used,
    distinguishing this loader from the archive-based one via
    ``manifest["source"]`` = ``"canonical_seed_pool"``.

    .. deprecated:: Day 51 (2026-05-10)
        ``pop_multiplier`` is ignored.  The loader returns all available
        unique seeds as exact rows regardless of pop_size.  Pass the value
        through for audit-trail purposes only.

    # Q41(c) seeded-refinement workflow (validated 2026-05-09 Day 46-48; see docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md)
    """
    import datetime as _dt
    import warnings

    import numpy as np

    from flexure_designer_gen3.search import (
        _load_architecture_candidate,
        encode_genome,
        flatten_genome_for_pymoo,
    )
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.canonical_seed_pool import (
        load_canonical_seed_pool,
        CanonicalSeedRef,
    )

    # Day 51 (2026-05-10) deprecation: pop_multiplier is now ignored.
    # Emit a DeprecationWarning so callers that pass an explicit value are
    # alerted; the loader returns all available unique seeds regardless.
    warnings.warn(
        "pop_multiplier is deprecated as of Day 51 (2026-05-10) and is "
        "ignored by _load_seeded_populations_from_canonical_pool. "
        "The canonical pool / archive-based loaders now return all available "
        "unique seeds as exact rows; the sampler fills remaining pop_size slots "
        "with ε-perturbed copies at noise_pct. Pass pop_multiplier only for "
        "audit-trail provenance.",
        DeprecationWarning,
        stacklevel=3,
    )

    # Default to the only family currently in the pool
    effective_filter = family_filter if family_filter is not None else "lever_then_lever"

    pool_members: tuple[CanonicalSeedRef, ...] = load_canonical_seed_pool(effective_filter)

    manifest: dict = {
        "source": "canonical_seed_pool",
        "loaded_at_utc": _dt.datetime.utcnow().isoformat() + "Z",
        "noise_pct": noise_pct,
        "pop_multiplier": pop_multiplier,
        "_note": "pop_multiplier deprecated; ignored as of Day 51 (2026-05-10)",
        "rng_seed": rng_seed,
        "family_filter": effective_filter,
        "per_family": {},
        "summary": {"total_selected": 0, "total_skipped": 0},
    }

    result: dict[str, np.ndarray] = {}

    if not pool_members:
        print(
            f"Q41(c): canonical pool has no members for family '{effective_filter}'; "
            "falling back to random init for all families.",
            flush=True,
        )
        if run_dir is not None:
            manifest_path = Path(run_dir) / "seeded_local_refinement_manifest.json"
            manifest_path.write_text(json.dumps(manifest, indent=2))
        return result, manifest

    # Group by family (the pool may span multiple families in the future)
    by_family: dict[str, list[CanonicalSeedRef]] = {}
    for ref in pool_members:
        by_family.setdefault(ref.family_id, []).append(ref)

    rng = np.random.default_rng(rng_seed)

    for fam, refs in by_family.items():
        vectors: list[np.ndarray] = []
        selected_refs_info: list[dict] = []
        skipped_with_reasons: list[dict] = []

        for ref in refs:
            arch_path = ref.candidate_dir / "architecture.json"
            if not arch_path.exists():
                skip_reason = f"architecture.json not found at {arch_path}"
                print(
                    f"Q41(c): {skip_reason}; skipping canonical pool member {ref.candidate_id}.",
                    flush=True,
                )
                skipped_with_reasons.append({"id": ref.candidate_id, "reason": skip_reason})
                continue
            try:
                candidate = _load_architecture_candidate(arch_path)
                compiled = compile_candidate(spec, candidate)
                bundle = encode_genome(compiled.candidate)
                vectors.append(flatten_genome_for_pymoo(bundle))
                # Day 58 reviewer F1: emit BOTH legacy in-loop fields (now
                # explicitly named in_loop_*) AND refined-fidelity policy
                # fields + tier. Old field names made surrogate-fidelity
                # numbers look like truth; the in_loop_* prefix makes
                # the fidelity contract explicit. Production canonical
                # runs should consume the refined_* fields.
                selected_refs_info.append({
                    "candidate_id": ref.candidate_id,
                    "source_archive_path": str(ref.archive_path),
                    "tier": ref.tier,
                    # Legacy in-loop / surrogate-fidelity numbers (Day 47-48
                    # promotion-time values; not the policy gate values).
                    "in_loop_finite_signed_ratio": ref.finite_signed_ratio,
                    "in_loop_in_plane_stress_mpa": ref.in_plane_stress_mpa,
                    "in_loop_closeness": ref.closeness,
                    # Refined-fidelity policy fields (Day 54+). May be None
                    # for legacy refs that have not been audited at
                    # refined fidelity yet.
                    "refined_n_seg": ref.refined_n_seg,
                    "refined_signed_ratio": ref.refined_signed_ratio,
                    "refined_max_bending_stress_proxy_in_plane_mpa":
                        ref.refined_max_bending_stress_proxy_in_plane_mpa,
                    "refined_vol_frac_above_1200": ref.refined_vol_frac_above_1200,
                })
            except Exception as exc:
                skip_reason = f"failed to encode seed: {exc}"
                print(
                    f"Q41(c): {skip_reason}",
                    flush=True,
                )
                skipped_with_reasons.append({"id": ref.candidate_id, "reason": skip_reason})
                continue

        if vectors:
            k_actual = len(vectors)
            encoded_genome_length = vectors[0].shape[0]
            # Q41(c) Day 49 noise-plumbing fix (F1/P1): return exact-seed rows
            # ONLY.  The sampler (_MultiSeededFloatSampling) is the single
            # source of ε-perturbation; pre-perturbing here was double-noise.
            result[fam] = np.stack(vectors, axis=0)
            manifest["per_family"][fam] = {
                "encoded_genome_length": encoded_genome_length,
                "selected_canonical_pool_refs": selected_refs_info,
                "skipped_candidate_ids_with_reasons": skipped_with_reasons,
            }
            manifest["summary"]["total_selected"] += k_actual
            manifest["summary"]["total_skipped"] += len(skipped_with_reasons)
            print(
                f"Q41(c): loaded {k_actual} exact canonical pool seeds for family {fam} "
                f"(pop_multiplier deprecated; sampler fills remaining slots "
                f"with ε-perturbed copies)",
                flush=True,
            )
        else:
            # Family had pool entries but all were skipped
            manifest["per_family"][fam] = {
                "encoded_genome_length": None,
                "selected_canonical_pool_refs": [],
                "skipped_candidate_ids_with_reasons": skipped_with_reasons,
            }
            manifest["summary"]["total_skipped"] += len(skipped_with_reasons)

    if run_dir is not None:
        manifest_path = Path(run_dir) / "seeded_local_refinement_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print(f"Q41(c): manifest written to {manifest_path}", flush=True)

    return result, manifest


def _load_seeded_populations_from_archive(
    archive_path: Path,
    spec: "FlexureProblemSpec",
    pop_size: int,
    pop_multiplier: float,
    noise_pct: float,
    run_dir: Path | None = None,
    rng_seed: int = 42,
    family_filter: str | None = None,
) -> tuple["dict[str, np.ndarray]", dict]:
    """Load candidates from a prior archive's finite_stroke_rerank.json
    and build per-family seed matrices for Q41(c) seeded local refinement.

    Returns a tuple (result_dict, manifest_dict) where:
      result_dict: dict mapping family_id -> 2-D seed matrix (K_actual, n_var).
        Families with no sign-strict ranked entries in the source archive are
        absent from the returned dict (those families will use random sampling).
      manifest_dict: structured manifest recording which candidates were
        selected and which were skipped, with reasons. Written to
        seeded_local_refinement_manifest.json if run_dir is provided.

    Args:
      family_filter: when set, only candidates from this family_id are loaded;
        all other families are ignored. Default None (no filtering).

    .. deprecated:: Day 51 (2026-05-10)
        ``pop_multiplier`` is ignored.  All ranked entries for each family
        are loaded as exact seeds; the sampler fills remaining pop_size slots
        with ε-perturbed copies.

    # Q41(c) seeded-refinement workflow (validated 2026-05-09 Day 46-48; see docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md)
    """
    import warnings
    import numpy as np

    from flexure_designer_gen3.search import (
        _load_architecture_candidate,
        encode_genome,
        flatten_genome_for_pymoo,
    )
    from flexure_designer_gen3.compiler import compile_candidate

    # Day 51 (2026-05-10) deprecation: pop_multiplier is now ignored.
    warnings.warn(
        "pop_multiplier is deprecated as of Day 51 (2026-05-10) and is "
        "ignored by _load_seeded_populations_from_archive. "
        "All ranked entries for each family are loaded as exact seeds; "
        "the sampler fills remaining pop_size slots with ε-perturbed copies "
        "at noise_pct. Pass pop_multiplier only for audit-trail provenance.",
        DeprecationWarning,
        stacklevel=3,
    )

    archive_path = Path(archive_path)
    rerank_json = archive_path / "finite_stroke_rerank.json"
    if not rerank_json.exists():
        print(
            f"Q41(c): finite_stroke_rerank.json not found at {rerank_json}; "
            "falling back to random init for all families.",
            flush=True,
        )
        return {}, {"source_archive_path": str(archive_path), "per_family": {}, "summary": {"total_selected": 0, "total_skipped": 0}}

    rerank_data = json.loads(rerank_json.read_text())
    ranked = rerank_data.get("ranked", [])

    # Group by family, keeping sign-strict ranked order within each family
    by_family: dict[str, list[dict]] = {}
    for entry in ranked:
        fam = entry.get("family")
        if fam:
            # If family_filter is set, skip entries not matching the filter
            if family_filter is not None and fam != family_filter:
                continue
            by_family.setdefault(fam, []).append(entry)

    result: dict[str, np.ndarray] = {}
    manifest: dict = {
        "source_archive_path": str(archive_path.resolve()),
        "loaded_at_utc": dt.datetime.utcnow().isoformat() + "Z",
        "noise_pct": noise_pct,
        "pop_multiplier": pop_multiplier,
        "_note": "pop_multiplier deprecated; ignored as of Day 51 (2026-05-10)",
        "rng_seed": rng_seed,
        "family_filter": family_filter,
        "per_family": {},
        "summary": {"total_selected": 0, "total_skipped": 0},
    }

    for fam, entries in by_family.items():
        # Q41(c) Day 49 noise-plumbing fix (F1/P1): load ALL ranked entries for
        # this family; the sampler fills remaining pop_size slots via
        # ε-perturbation; the loader's job is exact seeds only.
        vectors: list[np.ndarray] = []
        selected_ids: list[str] = []
        skipped_with_reasons: list[dict] = []

        for e in entries:
            cid = e["candidate_id"]
            # Canonical seeds don't have a persisted architecture.json
            if cid.startswith("__canonical_seed__"):
                skip_reason = "canonical seed (no persisted architecture.json)"
                print(
                    f"Q41(c): skipping canonical seed {cid} ({skip_reason})",
                    flush=True,
                )
                skipped_with_reasons.append({"id": cid, "reason": skip_reason})
                continue
            arch_path = archive_path / "candidates" / cid / "architecture.json"
            if not arch_path.exists():
                skip_reason = f"architecture.json not found at {arch_path}"
                print(
                    f"Q41(c): {skip_reason}; skipping this seed.",
                    flush=True,
                )
                skipped_with_reasons.append({"id": cid, "reason": skip_reason})
                continue
            try:
                candidate = _load_architecture_candidate(arch_path)
                compiled = compile_candidate(spec, candidate)
                bundle = encode_genome(compiled.candidate)
                vectors.append(flatten_genome_for_pymoo(bundle))
                selected_ids.append(cid)
            except Exception as exc:
                skip_reason = f"failed to encode seed: {exc}"
                print(
                    f"Q41(c): {skip_reason}",
                    flush=True,
                )
                skipped_with_reasons.append({"id": cid, "reason": skip_reason})
                continue

        if vectors:
            result[fam] = np.stack(vectors, axis=0)
            encoded_genome_length = vectors[0].shape[0] if vectors else 0
            manifest["per_family"][fam] = {
                "encoded_genome_length": encoded_genome_length,
                "selected_candidate_ids": selected_ids,
                "skipped_candidate_ids_with_reasons": skipped_with_reasons,
            }
            manifest["summary"]["total_selected"] += len(selected_ids)
            manifest["summary"]["total_skipped"] += len(skipped_with_reasons)
            print(
                f"Q41(c): loaded {len(vectors)} exact seeds for family {fam} "
                f"(pop_multiplier deprecated; sampler fills remaining slots "
                f"with ε-perturbed copies)",
                flush=True,
            )
        else:
            # Family had entries but all were skipped
            manifest["per_family"][fam] = {
                "encoded_genome_length": None,
                "selected_candidate_ids": [],
                "skipped_candidate_ids_with_reasons": skipped_with_reasons,
            }
            manifest["summary"]["total_skipped"] += len(skipped_with_reasons)

    # Write manifest to disk if run_dir is provided
    if run_dir is not None:
        manifest_path = Path(run_dir) / "seeded_local_refinement_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print(f"Q41(c): manifest written to {manifest_path}", flush=True)

    return result, manifest


def main() -> None:
    parser = _build_argparser()
    args = parser.parse_args()
    _progress_path: "Path | None" = args.progress_json

    # Day 95 Step 2: --spec-from-json takes precedence over --spec-module.
    # When neither is given, default to flexure_designer_gen3.wli_v0 for
    # backward compat with every pre-Day-95 invocation.
    import importlib as _importlib

    _families_source: str
    _spec_mod_name: str | None  # Only set when --spec-module path is taken.

    if args.spec_from_json is not None:
        # JSON file path given by the server (synthesized spec).
        _json_path = Path(args.spec_from_json)
        if not _json_path.exists():
            raise SystemExit(
                f"--spec-from-json {_json_path!r}: file not found"
            )
        from flexure_designer_gen3.spec import spec_from_json as _spec_from_json
        try:
            spec = _spec_from_json(_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SystemExit(
                f"--spec-from-json {_json_path!r}: failed to parse spec: {exc}"
            ) from exc
        _spec_mod_name = None
        # Fall back to all 8 registered composite families — no module to introspect.
        # Day 98 P1-2: derive from the canonical architecture registry so this
        # list stays in sync automatically when new families are registered.
        if args.families is None:
            from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES as _cf
            from flexure_designer_gen3.canonical_seed_pool import FAMILY_GATE_POLICY as _fgp
            _all = sorted(_cf)
            _skipped = [f for f in _all if _fgp.get(f, {}).get("acceptance_tier") == "unsupported"]
            _enabled = tuple(f for f in _all if f not in _skipped)
            _families_source = "fallback_policy_supported_families_spec_from_json"
            if _skipped:
                print(
                    f"[driver] policy-skip: {', '.join(f + ' (unsupported)' for f in _skipped)}",
                    file=__import__("sys").stderr,
                    flush=True,
                )
            print(
                f"[driver] --spec-from-json: no ENABLED_COMPOSITES module to "
                f"introspect; falling back to {len(_enabled)} policy-supported composite "
                f"families ({', '.join(_enabled)}). Pass --families explicitly to narrow.",
                flush=True,
            )
            args.families = ",".join(_enabled)
        else:
            _families_source = "explicit_cli_arg"
        # No per-module provenance fields for JSON-spec runs.
        _spec_fn_name = "(spec_from_json)"
        _enabled_attr = "(none — spec_from_json path)"
    else:
        # Day 67: dynamic spec-module resolution. Default --spec-module is
        # ``flexure_designer_gen3.wli_v0`` for backward compat with every
        # pre-Day-67 invocation. Convention: the module exposes a
        # ``<basename>_spec()`` callable; the run dir uses ``spec.name``.
        _spec_mod_name = args.spec_module if args.spec_module is not None else "flexure_designer_gen3.wli_v0"
        _spec_basename = _spec_mod_name.rsplit(".", 1)[-1]
        _spec_fn_name = f"{_spec_basename}_spec"
        try:
            _spec_mod = _importlib.import_module(_spec_mod_name)
        except ImportError as exc:
            raise SystemExit(
                f"--spec-module {_spec_mod_name!r}: import failed: {exc}"
            ) from exc
        if not hasattr(_spec_mod, _spec_fn_name):
            raise SystemExit(
                f"--spec-module {_spec_mod_name!r}: module has no "
                f"{_spec_fn_name}() callable. Convention: a spec module named "
                f"<BASENAME> must expose <BASENAME>_spec()."
            )
        spec = getattr(_spec_mod, _spec_fn_name)()

        # Resolve --families default from the spec module's ENABLED_COMPOSITES
        # tuple if present (e.g. WLI_V0_ENABLED_COMPOSITES). If --families
        # was passed explicitly, use that. If neither, fall back to all five
        # composite families (research mode).
        _enabled_attr = f"{_spec_basename.upper()}_ENABLED_COMPOSITES"
        if args.families is None:
            _enabled = getattr(_spec_mod, _enabled_attr, None)
            if _enabled is None:
                _enabled = ("compound_only", "lever_then_compound", "stacked_compound",
                            "compound_then_lever", "lever_then_lever")
                _families_source = "fallback_all_five"
                print(
                    f"[driver] --spec-module {_spec_mod_name} has no "
                    f"{_enabled_attr} tuple; falling back to all 5 composite "
                    f"families. Pass --families explicitly to narrow.",
                    flush=True,
                )
            else:
                _families_source = f"spec_module_attr:{_enabled_attr}"
            args.families = ",".join(_enabled)
        else:
            _families_source = "explicit_cli_arg"

    # Day 68 reviewer F1: resolve stress-gate defaults from the spec.
    # When --stress-gate-target-ratio / --stress-gate-ratio-floor were
    # not explicitly set (= None), derive them from the primary motion
    # transform: target = abs(ratio_input_to_output); floor = 0.5 * target.
    # This makes the WLI v0 default unchanged (target=100, floor=50)
    # while keeping the parallel_guide_v0 default useful (target=1,
    # floor=0.5) instead of corrupting the search with WLI numbers.
    _stress_gate_defaults_source: str
    if (args.stress_gate_target_ratio is None
            or args.stress_gate_ratio_floor is None):
        if not spec.motion_transforms:
            raise SystemExit(
                f"--spec-module {_spec_mod_name!r}: spec has no "
                f"motion_transforms; cannot derive stress-gate defaults. "
                f"Pass --stress-gate-target-ratio and "
                f"--stress-gate-ratio-floor explicitly."
            )
        _primary_ratio = abs(float(spec.motion_transforms[0].ratio_input_to_output))
        if args.stress_gate_target_ratio is None:
            args.stress_gate_target_ratio = _primary_ratio
        if args.stress_gate_ratio_floor is None:
            args.stress_gate_ratio_floor = 0.5 * _primary_ratio
        _stress_gate_defaults_source = (
            f"derived_from_spec_motion_transforms[0].ratio_input_to_output"
            f"={_primary_ratio}"
        )
    else:
        _stress_gate_defaults_source = "explicit_cli_args"

    # Validate target_ratio > 0 (Finding 4: P3) — moved post-resolution
    if args.stress_gate_target_ratio <= 0:
        raise ValueError(
            f"--stress-gate-target-ratio must be > 0, got {args.stress_gate_target_ratio}"
        )

    # Day 95 Step 2.6: honor --run-dir when the caller (e.g. FastAPI server)
    # has already created the directory and needs the driver to write into
    # it. Without this, the driver picks its own timestamp and the
    # progress.json + archive.json land in different directories — the
    # "404 on /archive after a server-triggered run" bug.
    if args.run_dir is not None:
        run_dir = args.run_dir
        run_dir.mkdir(parents=True, exist_ok=True)
        timestamp = run_dir.name  # for downstream config.json provenance
    else:
        timestamp = dt.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        run_dir = Path(f"runs_gen3/{spec.name}/{timestamp}")
        run_dir.mkdir(parents=True, exist_ok=True)

    (run_dir / "problem_spec.json").write_text(spec_to_json(spec))

    config = {
        # Day 68 reviewer F2: spec-module provenance. Allows reconstructing
        # the driver invocation (which spec module was used + how
        # --families resolved + how stress-gate defaults resolved) from
        # config.json alone.
        # Day 95: when --spec-from-json is used, spec_module is None.
        "spec_module": _spec_mod_name,
        "spec_from_json": str(args.spec_from_json) if args.spec_from_json else None,
        "spec_function": _spec_fn_name,
        "enabled_composites_attr": _enabled_attr,
        "families_source": _families_source,
        "stress_gate_defaults_source": _stress_gate_defaults_source,
        "pop_size": args.pop_size,
        "n_gen": args.n_gen,
        "seed": args.seed,
        "families": args.families.split(","),
        "polish_top_n": args.polish_top_n,
        "no_polish": args.no_polish,
        "lever_then_lever_seed_inject": args.lever_then_lever_seed_inject,
        # Day 37 reviewer Finding 3 (2026-05-08): persist verify + finite-
        # stroke re-rank knobs so the archived config.json explains the
        # selection that produced finite_stroke_rerank.json. Without
        # these, a defaults change later silently invalidates rerun
        # reproducibility for prior runs.
        "verify_top_n": args.verify_top_n,
        "no_verify": args.no_verify,
        "finite_stroke_rerank_top_k_per_family": (
            args.finite_stroke_rerank_top_k_per_family
        ),
        "no_finite_stroke_rerank": args.no_finite_stroke_rerank,
        "include_sign_mismatched_families": (
            args.include_sign_mismatched_families
        ),
        "finite_stroke_in_loop_scorer": args.finite_stroke_in_loop_scorer,
        # Track B v0 stress scorer flags (2026-05-09, Q42 / spec §6.5)
        "finite_stroke_stress_in_loop": args.finite_stroke_stress_in_loop,
        "target_yield_mpa": args.target_yield_mpa,
        # Q46 α v0.1 stress gate flags (2026-05-09, Day 43 reviewer Finding F3)
        "stress_gate_ratio_floor": args.stress_gate_ratio_floor,
        "stress_gate_penalty": args.stress_gate_penalty,
        # Q46 α v0.2 target-shape flags (2026-05-09, Day 46)
        "stress_gate_target_ratio": args.stress_gate_target_ratio,
        "stress_gate_target_shape_weight": args.stress_gate_target_shape_weight,
        # Q41(c) seeded local refinement provenance (validated 2026-05-09 Day 46-48)
        "use_canonical_seed_pool": args.use_canonical_seed_pool,
        "seeded_local_refinement_from": args.seeded_local_refinement_from,
        "seeded_refinement_noise_pct": args.seeded_refinement_noise_pct,
        "seeded_refinement_pop_multiplier": args.seeded_refinement_pop_multiplier,
        "gen3_version": flexure_designer_gen3.__version__,
    }
    (run_dir / "config.json").write_text(json.dumps(config, indent=2))

    seed_genomes: dict = {}
    if args.lever_then_lever_seed_inject:
        from flexure_designer_gen3.families import build_composite_candidate
        from flexure_designer_gen3.search import encode_genome, flatten_genome_for_pymoo

        ltl_seed = build_composite_candidate("lever_then_lever", spec=spec)
        seed_genomes["lever_then_lever"] = flatten_genome_for_pymoo(
            encode_genome(ltl_seed)
        )
        print(
            "Seed-injection enabled for lever_then_lever (Day 36): "
            f"slot 0 = canonical seed; n_var={seed_genomes['lever_then_lever'].shape[0]}",
            flush=True,
        )

    # Q41(c) seeded local refinement (validated 2026-05-09 Day 46-48; see docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md)
    seeded_initial_populations: "dict | None" = None
    if args.use_canonical_seed_pool:
        if args.seeded_local_refinement_from is not None:
            print(
                "Q41(c): WARNING — both --use-canonical-seed-pool and "
                "--seeded-local-refinement-from are set; canonical pool takes precedence.",
                flush=True,
            )
        print("Q41(c): loading seeded populations from canonical seed pool ...", flush=True)
        seeded_initial_populations, manifest = _load_seeded_populations_from_canonical_pool(
            spec=spec,
            pop_size=args.pop_size,
            pop_multiplier=args.seeded_refinement_pop_multiplier,
            noise_pct=args.seeded_refinement_noise_pct,
            run_dir=run_dir,
            rng_seed=args.seed,
            family_filter=args.seeded_refinement_family_filter,
        )
        if not seeded_initial_populations:
            print(
                "Q41(c): canonical pool yielded no seeds; "
                "proceeding with random init for all families.",
                flush=True,
            )
            seeded_initial_populations = None
    elif args.seeded_local_refinement_from is not None:
        print(
            f"Q41(c): loading seeded populations from {args.seeded_local_refinement_from} "
            f"(noise_pct={args.seeded_refinement_noise_pct}, "
            f"pop_multiplier={args.seeded_refinement_pop_multiplier})",
            flush=True,
        )
        seeded_initial_populations, manifest = _load_seeded_populations_from_archive(
            archive_path=Path(args.seeded_local_refinement_from),
            spec=spec,
            pop_size=args.pop_size,
            pop_multiplier=args.seeded_refinement_pop_multiplier,
            noise_pct=args.seeded_refinement_noise_pct,
            run_dir=run_dir,
            rng_seed=args.seed,
            family_filter=args.seeded_refinement_family_filter,
        )
        if not seeded_initial_populations:
            print(
                "Q41(c): no seeds loaded (empty or unrepresented families); "
                "proceeding with random init for all families.",
                flush=True,
            )
            seeded_initial_populations = None

    # Day 95: timestamp for progress-json elapsed_seconds calculation.
    _started_at = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

    # Day 95: build pymoo gen_callback when --progress-json is set.
    # Each call to notify() fires after a generation completes.
    _gen_callback = None
    if _progress_path is not None:
        from pymoo.core.callback import Callback as _PymooCallback

        # Capture the n_gen from args into the closure.
        _n_gen_for_cb = args.n_gen
        _started_at_for_cb = _started_at
        _progress_path_for_cb = _progress_path

        class _ProgressCallback(_PymooCallback):
            def __init__(self) -> None:
                super().__init__()
                self._gen = 0

            def notify(self, algorithm: object) -> None:  # type: ignore[override]
                self._gen += 1
                _emit_progress(
                    _progress_path_for_cb,
                    phase="search",
                    generation=self._gen,
                    n_gen_total=_n_gen_for_cb,
                    started_at=_started_at_for_cb,
                )

        _gen_callback = _ProgressCallback()

        _emit_progress(
            _progress_path,
            phase="init",
            generation=0,
            n_gen_total=args.n_gen,
            started_at=_started_at,
        )

    try:
        archive = run_search_multi_family(
            spec=spec,
            family_ids=tuple(args.families.split(",")),
            pop_size=args.pop_size,
            n_gen=args.n_gen,
            seed=args.seed,
            run_dir=run_dir,
            seed_genomes=seed_genomes or None,
            use_finite_stroke_in_loop=args.finite_stroke_in_loop_scorer,
            seeded_initial_populations=seeded_initial_populations,
            use_finite_stroke_stress_in_loop=args.finite_stroke_stress_in_loop,
            target_yield_mpa=args.target_yield_mpa,
            stress_gate_ratio_floor=args.stress_gate_ratio_floor,
            stress_gate_penalty=args.stress_gate_penalty,
            stress_gate_target_ratio=args.stress_gate_target_ratio,
            stress_gate_target_shape_weight=args.stress_gate_target_shape_weight,
            # Q41(c) Day 49 noise-plumbing fix (F1/P1): wire user-specified noise
            # pct through to the sampler. The loaders now return exact-seed rows
            # only; the sampler is the single source of perturbation.
            seeded_refinement_noise_pct=(
                args.seeded_refinement_noise_pct
                if seeded_initial_populations is not None
                else None
            ),
            gen_callback=_gen_callback,
        )
        archive.run_dir = run_dir

        if not args.no_polish:
            # Emit phase="polish" so the UI progress badge advances past
            # search instead of looking stuck at "generation N of N".
            _emit_progress(
                _progress_path,
                phase="polish",
                generation=args.n_gen,
                n_gen_total=args.n_gen,
                started_at=_started_at,
                best_so_far=_extract_best_so_far(archive.entries),
            )
            print(f"Running polish on top {args.polish_top_n} Pareto-front candidates...", flush=True)
            archive = polish_top_n(
                archive,
                spec=spec,
                n=args.polish_top_n,
            )

        # Phase H5: finite-stroke verification on a small selection.
        # Phase H is a separate gate from the existing composite-scoring path;
        # nonlinear metrics are NOT piped into score_composite_objectives here.
        if not args.no_verify:
            # Day 95 Step 3.5 reviewer F1: emit phase="audit" here so the UI
            # progress badge ticks through audit during the H-phase verify
            # step. The UI references this phase (index.html line ~759); the
            # spec lists it. Without the emit, the badge skipped audit and
            # users would see search → done with verify happening invisibly.
            _emit_progress(
                _progress_path,
                phase="audit",
                generation=args.n_gen,
                n_gen_total=args.n_gen,
                started_at=_started_at,
                best_so_far=_extract_best_so_far(archive.entries),
            )
            print(
                f"Running Phase H verify on top {args.verify_top_n} candidates "
                "(plus LE baseline)...",
                flush=True,
            )
            verifications = verify_top_n(
                archive,
                spec,
                n=args.verify_top_n,
                run_dir=run_dir,
                retry_nonlinear_failures=args.retry_nonlinear_failures,
                include_sign_mismatched_families=args.include_sign_mismatched_families,
            )
            apply_verification_to_archive(archive, verifications)
            verdict_counts: dict[str, int] = {}
            for v in verifications:
                verdict_counts[v.new_verdict.value] = (
                    verdict_counts.get(v.new_verdict.value, 0) + 1
                )
            verified_count = sum(
                1 for v in verifications if v.failure_reason is None
            )
            print(
                f"verify_top_n: verified {verified_count} of {len(verifications)} "
                f"selected candidates; verdicts: {verdict_counts}",
                flush=True,
            )

        # Day 37 #231 / Q39 closure: finite-stroke re-ranking layer above the
        # NSGA-II inner loop. Composes a wider candidate pool (top-K per family
        # by Pareto-eligible kq, plus canonical seeds, plus optional user-pinned
        # ids) and re-ranks by closeness of finite-stroke transform ratio to the
        # spec target. Surface finite-stroke truth as the production-run primary
        # metric (Day 36 reviewer Finding 1, user-authorized 2026-05-08).
        if not args.no_finite_stroke_rerank:
            # Day 95: emit rerank phase before the rerank step.
            _emit_progress(
                _progress_path,
                phase="rerank",
                generation=args.n_gen,
                n_gen_total=args.n_gen,
                started_at=_started_at,
                best_so_far=_extract_best_so_far(archive.entries),
            )
            print(
                "Running finite-stroke re-rank "
                f"(top-{args.finite_stroke_rerank_top_k_per_family}-per-family + "
                "canonical seeds)...",
                flush=True,
            )
            rerank_result = finite_stroke_rerank(
                archive,
                spec,
                top_k_per_family=args.finite_stroke_rerank_top_k_per_family,
                include_canonical_seeds=True,
                run_dir=run_dir,
                write_artifact=True,
                include_sign_mismatched_families=args.include_sign_mismatched_families,
            )
            leaderboard = rerank_result.ranked[:5]
            leader_str_parts = []
            for e in leaderboard:
                warn = " (max_rot_warn)" if e.max_abs_element_rotation_warn else ""
                leader_str_parts.append(
                    f"{e.candidate_id}({e.family}/{e.source}, "
                    f"ratio={e.finite_transform_ratio:.4f}, "
                    f"closeness={e.closeness_to_target:.4f}, "
                    f"sign_ok={e.finite_transform_sign_ok}){warn}"
                )
            if leader_str_parts:
                leaderboard_msg = (
                    "finite_stroke_rerank: sign-strict top 5 — "
                    + "; ".join(leader_str_parts)
                )
            else:
                leaderboard_msg = (
                    "finite_stroke_rerank: sign-strict top 5 — (empty)"
                )
            print(leaderboard_msg, flush=True)
            print(
                f"finite_stroke_rerank: pool_summary={rerank_result.pool_summary}, "
                f"n_finite_stroke_runs={rerank_result.n_finite_stroke_runs}, "
                f"target_ratio={rerank_result.target_ratio}",
                flush=True,
            )

        write_archive(archive)

        if not args.no_topology_observation:
            print(f"Generating topology observation (top {args.topology_top_n})...", flush=True)
            obs = generate_topology_observation(archive, spec, top_n=args.topology_top_n)
            (run_dir / "topology_observation.json").write_text(json.dumps(obs, indent=2))
            print(f"  topology_observation.json written ({len(obs['top_candidates'])} top candidates)")

        print(f"Run complete: {run_dir}")
        print(f"Total entries: {len(archive.entries)}")

        # Detect all-rejected archive: zero finite kinematic_quality entries.
        # Emit phase="error" with an actionable message rather than a silent
        # phase="done" that looks successful from the UI.
        _n_total = len(archive.entries)
        _sentinel = 1e8
        _n_finite = sum(
            1
            for e in archive.entries
            if e.composite_objectives.get("kinematic_quality", _sentinel) < _sentinel
        )
        if _n_total > 0 and _n_finite == 0:
            # Tally rejection reasons and surface the most common one.
            _reason_counts: dict[str, int] = {}
            for e in archive.entries:
                r = e.reason.strip() if e.reason else "(no reason recorded)"
                _reason_counts[r] = _reason_counts.get(r, 0) + 1
            _top_reason, _top_count = max(_reason_counts.items(), key=lambda kv: kv[1])
            _all_rejected_msg = (
                f"All {_n_total} candidates rejected at compile time. "
                f"Top reason: '{_top_reason}' ({_top_count}/{_n_total})."
            )
            print(f"WARNING: {_all_rejected_msg}", flush=True)
            _emit_progress(
                _progress_path,
                phase="error",
                generation=args.n_gen,
                n_gen_total=args.n_gen,
                started_at=_started_at,
                error=_all_rejected_msg,
            )
        else:
            # Day 95: emit done phase at successful completion.
            _emit_progress(
                _progress_path,
                phase="done",
                generation=args.n_gen,
                n_gen_total=args.n_gen,
                started_at=_started_at,
                best_so_far=_extract_best_so_far(archive.entries),
            )

    except Exception as _exc:
        # Day 95: emit error phase and re-raise so caller sees the exception.
        # Day 95 Step 2.5 reviewer F3: report the current generation count
        # from the callback instead of hardcoded 0 — Step 1 reviewer noted
        # that a crash at gen 50 reported "generation=0" identically to a
        # crash at init. Read from `_gen_callback._gen` when it exists (only
        # when --progress-json was set), else fall back to 0.
        _err_gen = (
            _gen_callback._gen
            if _gen_callback is not None and hasattr(_gen_callback, "_gen")
            else 0
        )
        _emit_progress(
            _progress_path,
            phase="error",
            generation=_err_gen,
            n_gen_total=args.n_gen,
            started_at=_started_at,
            error=f"{type(_exc).__name__}: {_exc}",
        )
        raise


if __name__ == "__main__":
    main()
