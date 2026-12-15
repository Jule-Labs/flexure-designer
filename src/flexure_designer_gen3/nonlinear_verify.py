"""Phase H5 - verifier orchestrator + archive integration.

Selection policy, verdict transition, and POLISH_REJECTED handling are
pinned in the merged plan
(``docs/superpowers/plans/2026-05-07-phase-h-merged.md``) and the
2026-05-07 reviewer packets. This module is the integration layer that:

1. Selects up to ``n + 1`` archive entries to verify (best LE baseline +
   transform-improved POLISH_REJECTED entries + best cost_compactness on
   the Pareto front).
2. Compiles each selected candidate (parametric, or density_calibrated
   when a polished_density.npy is available).
3. Runs :func:`flexure_designer_gen3.nonlinear_finite_stroke.verify_finite_stroke`
   on each.
4. Writes per-candidate artifacts using the H0 filename constants.
5. Updates the archive: non-rejected entries get a new verdict from the
   pinned ``_verify_verdict`` rule and ``nonlinear_*`` metrics; POLISH_REJECTED
   entries KEEP their verdict and get ``nonlinear_polish_rejected_*`` metrics.

Phase H is a separate gate from the existing composite-scoring path;
``score_composite_objectives`` is intentionally NOT fed nonlinear metrics
here.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Optional

import numpy as np

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict
from flexure_designer_gen3.families import top_level_sign_for_family
from flexure_designer_gen3.nonlinear import (
    ARTIFACT_FILENAMES,
    NonlinearModel,
    write_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_finite_stroke import (
    FiniteStrokeResult,
    verify_finite_stroke,
    write_finite_stroke_artifacts,
)
from flexure_designer_gen3.spec import FlexureProblemSpec


__all__ = [
    "VerificationResult",
    "select_for_verify",
    "verify_top_n",
    "apply_verification_to_archive",
]


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VerificationResult:
    """One candidate's H5 verification outcome.

    Composes (does not subclass) :class:`FiniteStrokeResult` per the H4
    module's design note. The verdict here is the *new* verdict that
    should be applied to the archive entry; for POLISH_REJECTED sources
    this is left as POLISH_REJECTED so :func:`apply_verification_to_archive`
    has a single rule.
    """

    candidate_id: str
    source_verdict: Verdict
    new_verdict: Verdict
    nonlinear_source: str  # "verified" or "polish_rejected"
    metrics: dict
    finite_stroke_result: Optional[FiniteStrokeResult]
    compile_mode: str
    model_warnings: list[str] = field(default_factory=list)
    failure_reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Selection policy (pinned)
# ---------------------------------------------------------------------------


def _entry_kq(entry: ArchiveEntry) -> float:
    v = entry.composite_objectives.get("kinematic_quality")
    return float("inf") if v is None else float(v)


def _entry_cost(entry: ArchiveEntry) -> float:
    v = entry.composite_objectives.get("cost_compactness")
    return float("inf") if v is None else float(v)


#: Verdicts whose entries successfully reached evaluation and therefore
#: carry meaningful composite-objective values for Pareto-front
#: computation. Excludes triage/geometry/linear/polish-failure verdicts
#: whose objectives are sentinel (e.g. 1e9) values today, but the filter
#: is forward-looking robustness so a future change that uses real values
#: still won't silently include non-evaluated candidates.
#:
#: NONLINEAR_FAIL is intentionally NOT in the default eligibility set
#: (Day 34 reviewer Finding 4, 2026-05-08): once Phase H promotes a
#: compile-failed candidate to NONLINEAR_FAIL, rerunning
#: :func:`select_for_verify` on the same archive must not re-pick that
#: candidate -- it will fail in exactly the same way and waste a verify
#: slot. Callers who want to retry NONLINEAR_FAIL entries (e.g. after a
#: precheck fix) pass ``retry_nonlinear_failures=True`` to
#: :func:`select_for_verify` / :func:`verify_top_n`, which augments the
#: eligibility set for that single call.
_PARETO_ELIGIBLE_VERDICTS: frozenset[Verdict] = frozenset({
    Verdict.LINEAR_EVALUATED,
    Verdict.ARCHITECTURAL_PASS,
    Verdict.POLISH_REJECTED,
    Verdict.PARETO_SURVIVOR,
    Verdict.TRUE_PASS,
})


def _pareto_front_ids(
    entries: list[ArchiveEntry],
    *,
    retry_nonlinear_failures: bool = False,
) -> set[str]:
    """Return the candidate_ids on the non-dominated front.

    Mirrors :func:`flexure_designer_gen3.search._pareto_front` but returns
    the id set; we recompute here because archive entries don't persist
    a Pareto-flag field.

    Filters to verdicts in :data:`_PARETO_ELIGIBLE_VERDICTS` so that
    triage/geometry/linear/polish-failure entries (whose composite
    objectives may be sentinel values today and could leak real values
    in future) never appear on the Pareto front.

    When ``retry_nonlinear_failures`` is True, NONLINEAR_FAIL is added to
    the eligibility set for this call only (Day 34 reviewer Finding 4
    explicit-retry path).
    """
    eligible_verdicts = _PARETO_ELIGIBLE_VERDICTS
    if retry_nonlinear_failures:
        eligible_verdicts = eligible_verdicts | {Verdict.NONLINEAR_FAIL}
    eligible = [
        e for e in entries
        if e.verdict in eligible_verdicts
        and e.composite_objectives
        and "kinematic_quality" in e.composite_objectives
        and "structural_risk" in e.composite_objectives
        and "cost_compactness" in e.composite_objectives
    ]
    if not eligible:
        return set()

    def vec(e: ArchiveEntry) -> tuple[float, float, float]:
        co = e.composite_objectives
        return (
            float(co["kinematic_quality"]),
            float(co["structural_risk"]),
            float(co["cost_compactness"]),
        )

    front: set[str] = set()
    for cand in eligible:
        pv = vec(cand)
        dominated = False
        for other in eligible:
            if other is cand:
                continue
            ov = vec(other)
            if all(ov[i] <= pv[i] for i in range(3)) and any(
                ov[i] < pv[i] for i in range(3)
            ):
                dominated = True
                break
        if not dominated:
            front.add(cand.candidate_id)
    return front


def _spec_top_level_sign(spec: Optional[FlexureProblemSpec]) -> Optional[str]:
    """Return the spec's primary motion_transform sign, or ``None`` if no
    transform is declared (in which case the sign-mismatch filter is a
    no-op and all candidates flow through unchanged)."""
    if spec is None:
        return None
    if not spec.motion_transforms:
        return None
    return spec.motion_transforms[0].sign


def _is_sign_mismatched(
    entry: ArchiveEntry,
    spec_sign: Optional[str],
) -> bool:
    """Return True iff ``entry``'s family declares a top-level kinematic
    sign that disagrees with the spec's primary-transform sign.

    Conservative: returns False when the spec has no declared sign or the
    family has no declared top-level sign (e.g. primitives or a future
    composite without an entry in ``COMPOSITE_TOP_LEVEL_SIGN``). Only a
    declared spec-sign + declared family-sign disagreement triggers the
    filter, so unknown families continue to flow through verify unchanged.
    """
    if spec_sign is None:
        return False
    family_sign = top_level_sign_for_family(entry.family_id)
    if family_sign is None:
        return False
    return family_sign != spec_sign


def select_for_verify(
    archive: PareteArchive,
    *,
    n: int = 3,
    eps: float = 1e-6,
    retry_nonlinear_failures: bool = False,
    spec: Optional[FlexureProblemSpec] = None,
    include_sign_mismatched_families: bool = False,
) -> list[ArchiveEntry]:
    """Return the candidates to push through Phase H verification.

    Policy (lift from researcher feedback section C, merged plan H5):

    1. Best pre-polish ``LINEAR_EVALUATED`` entry by ``kinematic_quality``.
    2. Best ``cost_compactness`` entry on the Pareto front (different
       mechanism trade-off).
    3. ``POLISH_REJECTED`` entries whose transform genuinely improved
       during polish (``polish_accept_post_transform_violation`` <
       ``polish_accept_pre_transform_violation`` - eps), sorted by the
       violation delta (``pre - post``, descending: most-improved first).

    Selection order with bucket reservation (P2.3):

    1. Reserve at most one slot for the LE baseline, if present.
    2. Reserve at most one slot for the cc-best Pareto pick, if present
       and not already in the LE bucket.
    3. Fill the remaining slots up to ``n + 1`` total with PR-improved
       entries in delta-descending order (P2.2: most-improved survives
       the cap).
    4. Final cap: ``n + 1`` total (LE baseline + ``n`` others).

    De-duplicated by ``candidate_id``. The function reads the archive;
    it does not mutate it.

    The ordering above is documented so a future maintainer doesn't
    re-flatten the buckets and silently lose the cc-best slot under PR
    overflow (P2.3 reviewer finding).

    Rerun stability (Day 34 reviewer Finding 4, 2026-05-08):
    NONLINEAR_FAIL entries are excluded from the default Pareto-eligible
    set, so rerunning ``select_for_verify`` on an archive where Phase H
    has already promoted some candidates to NONLINEAR_FAIL will not
    re-pick those compile-failed candidates -- they would fail in
    exactly the same way and waste a verify slot. Pass
    ``retry_nonlinear_failures=True`` to opt back into eligibility for
    NONLINEAR_FAIL (e.g. after a triage / compiler fix lands that may
    unblock previously-failed candidates).

    Sign-mismatch filter (Q37a operational closure, Day 36 reviewer
    Finding 2, 2026-05-08):
    When ``spec`` is provided and a family's declared top-level kinematic
    sign (see :data:`flexure_designer_gen3.families.COMPOSITE_TOP_LEVEL_SIGN`)
    disagrees with ``spec.motion_transforms[0].sign``, that candidate is
    excluded from every selection bucket so verify slots are not spent on
    guaranteed sign-fails. The family stays whitelisted for search and
    polish; the filter is verify-only. Pass
    ``include_sign_mismatched_families=True`` to bypass the filter for
    diagnostic / research runs.
    """
    cap = n + 1

    spec_sign = _spec_top_level_sign(spec)

    def _passes_sign_filter(entry: ArchiveEntry) -> bool:
        if include_sign_mismatched_families:
            return True
        return not _is_sign_mismatched(entry, spec_sign)

    # Pre-filter the archive entries once so every bucket sees the same
    # eligibility set (Pareto front computed on the filtered set; LE / PR
    # buckets drawn from it too).
    eligible_entries = [e for e in archive.entries if _passes_sign_filter(e)]

    # ------------------------------------------------------------------
    # Bucket 1: best LE baseline by kq
    # ------------------------------------------------------------------
    le_bucket: list[ArchiveEntry] = []
    le = [e for e in eligible_entries if e.verdict == Verdict.LINEAR_EVALUATED]
    if le:
        le_bucket.append(min(le, key=lambda e: (_entry_kq(e), e.candidate_id)))

    # ------------------------------------------------------------------
    # Bucket 2: best cost_compactness on Pareto front
    # ------------------------------------------------------------------
    cc_bucket: list[ArchiveEntry] = []
    front_ids = _pareto_front_ids(
        list(eligible_entries),
        retry_nonlinear_failures=retry_nonlinear_failures,
    )
    pareto_entries = [e for e in eligible_entries if e.candidate_id in front_ids]
    if pareto_entries:
        cc_bucket.append(
            min(pareto_entries, key=lambda e: (_entry_cost(e), e.candidate_id))
        )

    # ------------------------------------------------------------------
    # Bucket 3: transform-improved POLISH_REJECTED, sorted by delta desc
    # ------------------------------------------------------------------
    pr_with_delta: list[tuple[float, ArchiveEntry]] = []
    for e in eligible_entries:
        if e.verdict != Verdict.POLISH_REJECTED:
            continue
        pre = e.raw_metrics.get("polish_accept_pre_transform_violation")
        post = e.raw_metrics.get("polish_accept_post_transform_violation")
        if pre is None or post is None:
            continue
        pre_f = float(pre)
        post_f = float(post)
        if post_f < pre_f - eps:
            pr_with_delta.append((pre_f - post_f, e))
    # Sort by delta descending (largest improvement first), tie-break by
    # candidate_id for deterministic ordering.
    pr_with_delta.sort(key=lambda t: (-t[0], t[1].candidate_id))
    pr_bucket: list[ArchiveEntry] = [e for _, e in pr_with_delta]

    # ------------------------------------------------------------------
    # Compose with bucket reservation + dedupe in single pass
    # ------------------------------------------------------------------
    seen: set[str] = set()
    selected: list[ArchiveEntry] = []

    def _add(entry: ArchiveEntry) -> bool:
        """Add entry if new; return True if appended."""
        if entry.candidate_id in seen:
            return False
        if len(selected) >= cap:
            return False
        seen.add(entry.candidate_id)
        selected.append(entry)
        return True

    # 1. LE baseline reserved first
    for e in le_bucket:
        _add(e)
    # 2. cc-best reserved next (skipped automatically if same as LE)
    for e in cc_bucket:
        _add(e)
    # 3. Fill remaining slots with PR-improved (delta-sorted)
    for e in pr_bucket:
        if len(selected) >= cap:
            break
        _add(e)

    return selected


# ---------------------------------------------------------------------------
# Verdict transition (pinned)
# ---------------------------------------------------------------------------


def _verify_verdict(result: FiniteStrokeResult, spec: FlexureProblemSpec) -> Verdict:
    """Map a finite-stroke result to a verdict for *non-rejected* sources.

    POLISH_REJECTED entries do NOT pass through this rule -
    :func:`verify_top_n` short-circuits and preserves their verdict.

    Sign-ok tri-state from H4: ``None`` means no expected-sign witness
    was found; treat as informational only (not fail-closed).
    """
    if not result.converged:
        return Verdict.NONLINEAR_FAIL

    if not spec.motion_transforms or not spec.motion_targets:
        # No targets to check against; verifier reached but nothing to
        # promote against. Treat as PARETO_SURVIVOR.
        return Verdict.PARETO_SURVIVOR

    sign_ok = result.finite_transform_sign_ok
    ratio = result.finite_transform_ratio
    target_ratio = float(spec.motion_transforms[0].ratio_input_to_output)
    tol = float(spec.motion_transforms[0].tolerance_pct) / 100.0
    output = result.final_output_stroke_mm
    target_stroke = float(spec.motion_targets[0].target_mm)
    stroke_band = float(spec.motion_targets[0].band_pct) / 100.0
    arc_err = result.arc_error_to_stroke_ratio

    sign_satisfied = sign_ok in (True, None)

    # sign already enforced upstream via sign_satisfied; magnitude-only stroke check is intentional
    if (
        sign_satisfied
        and not np.isnan(ratio)
        and target_ratio > 0.0
        and abs(ratio - target_ratio) / target_ratio <= tol
        and not np.isnan(output)
        and target_stroke != 0.0
        and abs(abs(output) - abs(target_stroke)) / abs(target_stroke) <= stroke_band
        and not np.isnan(arc_err)
        and arc_err < 0.05
    ):
        return Verdict.TRUE_PASS
    return Verdict.PARETO_SURVIVOR


# ---------------------------------------------------------------------------
# Metric namespacing
# ---------------------------------------------------------------------------


def _build_metrics_dict(
    result: FiniteStrokeResult,
    *,
    namespace: str,
) -> dict:
    """Build the per-candidate metric dict to merge into raw_metrics.

    ``namespace`` is one of:

    * ``"nonlinear"``: for non-rejected sources (LINEAR_EVALUATED, etc).
    * ``"nonlinear_polish_rejected"``: for POLISH_REJECTED sources
      (preserves archive truth; never overwrites the original linear
      transform metrics).
    """
    def _safe(v):
        if isinstance(v, float):
            if np.isnan(v) or np.isinf(v):
                return None
        return v

    sign_ok = result.finite_transform_sign_ok
    sign_ok_payload: object
    if sign_ok is None:
        sign_ok_payload = None
    else:
        sign_ok_payload = bool(sign_ok)

    metrics = {
        f"{namespace}_transform_input_to_output_ratio": _safe(
            result.finite_transform_ratio
        ),
        f"{namespace}_transform_input_to_output_signed_ratio": _safe(
            result.finite_transform_signed_ratio
        ),
        f"{namespace}_transform_input_to_output_sign_ok": sign_ok_payload,
        f"{namespace}_arc_error_mm": _safe(result.arc_error_mm),
        f"{namespace}_arc_error_to_stroke_ratio": _safe(
            result.arc_error_to_stroke_ratio
        ),
        f"{namespace}_stress_proxy_mpa": _safe(result.stress_proxy_mpa),
        f"{namespace}_converged": bool(result.converged),
        f"{namespace}_final_input_stroke_mm": _safe(result.final_input_stroke_mm),
        f"{namespace}_final_output_stroke_mm": _safe(result.final_output_stroke_mm),
        # Q35 rotation diagnostic (Day 36 reviewer Finding 3). Pass-through
        # from FiniteStrokeResult; same namespace prefix convention as the
        # rest of the H5 metrics. Diagnostic-only -- no verdict consumes
        # these fields. Persisted into raw_metrics so post-hoc archive
        # audits can answer "did any element exceed 1.0 rad of local
        # rotation on this candidate" without re-running the solver.
        f"{namespace}_max_abs_element_rotation_rad": _safe(
            float(result.max_abs_element_rotation_rad)
        ),
        f"{namespace}_max_abs_element_rotation_element_id": str(
            result.max_abs_element_rotation_element_id
        ),
        f"{namespace}_max_abs_element_rotation_step": int(
            result.max_abs_element_rotation_step
        ),
        f"{namespace}_max_abs_element_rotation_warn": bool(
            result.max_abs_element_rotation_warn
        ),
        # Unwrapped Q35 diagnostics (Day 37 reviewer Finding 2,
        # 2026-05-08). Pass-through from FiniteStrokeResult, same
        # namespace prefix convention. Diagnostic-only -- the wrapped
        # diagnostic above cannot witness wrap-pi aliasing on local
        # nodal rotations; these fields can.
        f"{namespace}_max_abs_unwrapped_chord_rotation_rad": _safe(
            float(result.max_abs_unwrapped_chord_rotation_rad)
        ),
        f"{namespace}_max_abs_unwrapped_chord_rotation_element_id": str(
            result.max_abs_unwrapped_chord_rotation_element_id
        ),
        f"{namespace}_max_abs_unwrapped_chord_rotation_step": int(
            result.max_abs_unwrapped_chord_rotation_step
        ),
        f"{namespace}_max_abs_unwrapped_theta_bar_rad": _safe(
            float(result.max_abs_unwrapped_theta_bar_rad)
        ),
        f"{namespace}_max_abs_unwrapped_theta_bar_element_id": str(
            result.max_abs_unwrapped_theta_bar_element_id
        ),
        f"{namespace}_max_abs_unwrapped_theta_bar_step": int(
            result.max_abs_unwrapped_theta_bar_step
        ),
    }
    # Witness transform metrics (P2 from 2026-05-08 reviewer packet).
    # Same key shape as the linear stack: ``<ns>_transform_<in>_to_<out>_*``.
    # Per-witness sign_ok is a tri-state Optional[bool] serialized as
    # True / False / None.
    for w in result.witness_transforms:
        prefix = f"{namespace}_transform_{w.input_port}_to_{w.output_port}"
        if w.sign_ok is None:
            ws_sign_ok: object = None
        else:
            ws_sign_ok = bool(w.sign_ok)
        metrics[f"{prefix}_ratio"] = _safe(w.ratio)
        metrics[f"{prefix}_signed_ratio"] = _safe(w.signed_ratio)
        metrics[f"{prefix}_sign_ok"] = ws_sign_ok
        metrics[f"{prefix}_final_input_stroke_mm"] = _safe(
            w.final_input_stroke_mm
        )
        metrics[f"{prefix}_final_output_stroke_mm"] = _safe(
            w.final_output_stroke_mm
        )
    return metrics


# ---------------------------------------------------------------------------
# Compile + verify single candidate
# ---------------------------------------------------------------------------


def _resolve_input_output_dofs(
    model: NonlinearModel,
    spec: FlexureProblemSpec,
) -> tuple[tuple[str, int], tuple[str, int]]:
    """Map the spec's primary motion_transform to ``(node, dof_index)``.

    Raises ``ValueError`` if ``spec.motion_transforms`` is empty -- a
    spec without transforms shouldn't reach verify in production, and
    silently defaulting to y-axis would mask config errors (P3.4).
    """
    if not spec.motion_transforms:
        raise ValueError(
            "verify_top_n requires spec.motion_transforms to declare at "
            "least one transform; got empty list"
        )
    dof_map = {"x": 0, "y": 1, "theta": 2}
    mt = spec.motion_transforms[0]
    in_dof = dof_map.get(mt.input_dof, 1)
    out_dof = dof_map.get(mt.output_dof, 1)
    # Use the model's resolved input/output ports (already mapped)
    return (model.input_port, in_dof), (model.output_port, out_dof)


def _resolve_loads_and_fixed(
    model: NonlinearModel,
    spec: FlexureProblemSpec,
    input_dof: tuple[str, int],
) -> tuple[dict, list[tuple[str, int]]]:
    """Build base_loads and fixed_dofs from the model + spec."""
    in_node, in_idx = input_dof
    # Unit load along the input DOF axis. The H4 driver scales this by
    # scale_target derived from the linear pre-pass, so the magnitude is
    # informational only.
    load_vec = [0.0, 0.0, 0.0]
    load_vec[in_idx] = 1.0
    base_loads = {in_node: tuple(load_vec)}

    # Fixed DOFs: every model node flagged ``fixed=True`` (mounts) gets
    # all three DOFs pinned. The H4 driver auto-appends pivot grounding.
    fixed: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    return base_loads, fixed


def _verify_single(
    archive_entry: ArchiveEntry,
    spec: FlexureProblemSpec,
    *,
    run_dir: Optional[Path],
    n_steps: Optional[int] = None,
) -> VerificationResult:
    """Compile + verify a single archive entry. Never raises - failure
    is encoded in the returned :class:`VerificationResult`.
    """
    cid = archive_entry.candidate_id
    source_verdict = archive_entry.verdict

    # Locate architecture.json (mirrors polish_top_n behavior)
    if run_dir is None or not archive_entry.candidate_dir:
        return VerificationResult(
            candidate_id=cid,
            source_verdict=source_verdict,
            new_verdict=(
                source_verdict
                if source_verdict == Verdict.POLISH_REJECTED
                else Verdict.NONLINEAR_FAIL
            ),
            nonlinear_source=(
                "polish_rejected"
                if source_verdict == Verdict.POLISH_REJECTED
                else "verified"
            ),
            metrics={},
            finite_stroke_result=None,
            compile_mode="failed",
            model_warnings=[],
            failure_reason="no run_dir or candidate_dir; cannot locate architecture.json",
        )

    cand_dir = run_dir / archive_entry.candidate_dir
    arch_json = cand_dir / "architecture.json"
    if not arch_json.exists():
        return VerificationResult(
            candidate_id=cid,
            source_verdict=source_verdict,
            new_verdict=(
                source_verdict
                if source_verdict == Verdict.POLISH_REJECTED
                else Verdict.NONLINEAR_FAIL
            ),
            nonlinear_source=(
                "polish_rejected"
                if source_verdict == Verdict.POLISH_REJECTED
                else "verified"
            ),
            metrics={},
            finite_stroke_result=None,
            compile_mode="failed",
            model_warnings=[],
            failure_reason=f"architecture.json not found at {arch_json}",
        )

    # Load + compile the candidate. Localize imports to avoid circulars.
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.search import _load_architecture_candidate

    warnings: list[str] = []
    try:
        candidate = _load_architecture_candidate(arch_json)
        compiled = compile_candidate(spec, candidate)
    except Exception as exc:
        return VerificationResult(
            candidate_id=cid,
            source_verdict=source_verdict,
            new_verdict=(
                source_verdict
                if source_verdict == Verdict.POLISH_REJECTED
                else Verdict.NONLINEAR_FAIL
            ),
            nonlinear_source=(
                "polish_rejected"
                if source_verdict == Verdict.POLISH_REJECTED
                else "verified"
            ),
            metrics={},
            finite_stroke_result=None,
            compile_mode="failed",
            model_warnings=[],
            failure_reason=f"compile failed: {exc}",
        )

    # Compile mode: density_calibrated for POLISH_REJECTED iff
    # polished_density.npy exists; else parametric (with a fallback warning).
    compile_mode = "parametric"
    polished_density = None
    if source_verdict == Verdict.POLISH_REJECTED:
        density_path = cand_dir / "polished_density.npy"
        if density_path.exists():
            try:
                polished_density = np.load(density_path)
                compile_mode = "density_calibrated"
            except Exception as exc:
                warnings.append(
                    f"polished_density.npy load failed ({exc}); "
                    "falling back to parametric"
                )
                compile_mode = "parametric"
                polished_density = None
        else:
            warnings.append(
                "no polished_density.npy in candidate dir; "
                "POLISH_REJECTED falls back to parametric compile mode"
            )

    try:
        if compile_mode == "density_calibrated":
            model = compile_nonlinear_model(
                compiled,
                mode=CompileMode.DENSITY_CALIBRATED,
                polished_density=polished_density,
            )
        else:
            model = compile_nonlinear_model(
                compiled, mode=CompileMode.PARAMETRIC
            )
    # NonlinearCompilationError is a subclass of Exception; catching the
    # broader class covers both. Naming it here for documentation/intent.
    except Exception as exc:  # incl. NonlinearCompilationError
        return VerificationResult(
            candidate_id=cid,
            source_verdict=source_verdict,
            new_verdict=(
                source_verdict
                if source_verdict == Verdict.POLISH_REJECTED
                else Verdict.NONLINEAR_FAIL
            ),
            nonlinear_source=(
                "polish_rejected"
                if source_verdict == Verdict.POLISH_REJECTED
                else "verified"
            ),
            metrics={},
            finite_stroke_result=None,
            compile_mode=compile_mode,
            model_warnings=warnings,
            failure_reason=f"nonlinear compile failed: {exc}",
        )

    warnings.extend(model.model_warnings)

    # Resolve DOFs, loads, fixed dofs from spec
    input_dof, output_dof = _resolve_input_output_dofs(model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(model, spec, input_dof)

    target_output_stroke_mm = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets
        else 0.01
    )

    try:
        fs_result = verify_finite_stroke(
            model,
            input_dof=input_dof,
            output_dof=output_dof,
            target_output_stroke_mm=target_output_stroke_mm,
            base_loads=base_loads,
            fixed_dofs=fixed_dofs,
            n_steps=n_steps,
        )
    except Exception as exc:
        return VerificationResult(
            candidate_id=cid,
            source_verdict=source_verdict,
            new_verdict=(
                source_verdict
                if source_verdict == Verdict.POLISH_REJECTED
                else Verdict.NONLINEAR_FAIL
            ),
            nonlinear_source=(
                "polish_rejected"
                if source_verdict == Verdict.POLISH_REJECTED
                else "verified"
            ),
            metrics={},
            finite_stroke_result=None,
            compile_mode=compile_mode,
            model_warnings=warnings,
            failure_reason=f"verify_finite_stroke raised: {exc}",
        )

    # Write artifacts. Even on solver divergence we write what we have so
    # the failed run is forensically inspectable; that's why
    # ``nonlinear_artifact_dir`` is set to the candidate_dir on this path.
    artifact_dir_rel: Optional[str] = None
    if run_dir is not None:
        try:
            cand_dir.mkdir(parents=True, exist_ok=True)
            write_nonlinear_model(model, cand_dir)
            write_finite_stroke_artifacts(fs_result, cand_dir)
            artifact_dir_rel = archive_entry.candidate_dir
        except Exception as exc:
            warnings.append(f"artifact write failed: {exc}")
            artifact_dir_rel = None

        # Best-effort: emit deformation.json for the interactive UI viewer.
        # Re-solves the CR continuation; on any failure we just skip the
        # artifact (verification is the authoritative path).
        from flexure_designer_gen3.deformation_export import (
            solve_and_write_deformation,
        )
        try:
            solve_and_write_deformation(
                model,
                cand_dir,
                candidate_id=cid,
                input_dof=input_dof,
                output_dof=output_dof,
                base_loads=base_loads,
                fixed_dofs=fixed_dofs,
                target_output_stroke_mm=target_output_stroke_mm,
                n_steps=fs_result.n_steps,
                candidate=candidate,
            )
        except Exception as exc:
            warnings.append(f"deformation export failed: {exc}")

    # Build metrics dict in the right namespace
    if source_verdict == Verdict.POLISH_REJECTED:
        namespace = "nonlinear_polish_rejected"
        nonlinear_source = "polish_rejected"
        new_verdict = Verdict.POLISH_REJECTED  # preserve!
    else:
        namespace = "nonlinear"
        nonlinear_source = "verified"
        new_verdict = _verify_verdict(fs_result, spec)

    metrics = _build_metrics_dict(fs_result, namespace=namespace)
    metrics["nonlinear_reached"] = 1
    metrics["nonlinear_source"] = nonlinear_source
    metrics["nonlinear_compile_mode"] = compile_mode
    # Audit-trail fields (Finding 5, 2026-05-08 H6 reviewer packet): the
    # failure_reason from FiniteStrokeResult must be persisted so a durable
    # archive can explain why a NONLINEAR_FAIL happened. None on success.
    metrics["nonlinear_failure_reason"] = (
        fs_result.failure_reason if not fs_result.converged else None
    )
    metrics["nonlinear_artifact_dir"] = artifact_dir_rel

    # Surface the FS-level failure_reason to the VerificationResult so callers
    # that only inspect the result object (and not the metrics dict) still see
    # why it failed. Keep None on success.
    vr_failure_reason: Optional[str] = (
        fs_result.failure_reason if not fs_result.converged else None
    )

    return VerificationResult(
        candidate_id=cid,
        source_verdict=source_verdict,
        new_verdict=new_verdict,
        nonlinear_source=nonlinear_source,
        metrics=metrics,
        finite_stroke_result=fs_result,
        compile_mode=compile_mode,
        model_warnings=warnings,
        failure_reason=vr_failure_reason,
    )


# ---------------------------------------------------------------------------
# Public orchestrator
# ---------------------------------------------------------------------------


def verify_top_n(
    archive: PareteArchive,
    spec: FlexureProblemSpec,
    *,
    n: int = 3,
    run_dir: Optional[Path] = None,
    density_calibrated: bool = True,  # informational; mode chosen per-candidate
    n_steps: Optional[int] = None,
    retry_nonlinear_failures: bool = False,
    include_sign_mismatched_families: bool = False,
) -> list[VerificationResult]:
    """Verify the top-N candidates per the pinned selection policy.

    Returns a list of :class:`VerificationResult`. Each is "complete" - the
    function never raises on per-candidate failure; the failure surfaces
    in :attr:`VerificationResult.failure_reason` and a NONLINEAR_FAIL
    verdict (or preserved POLISH_REJECTED for rejected sources).

    Phase H is a separate gate: this orchestrator does NOT pipe metrics
    into ``score_composite_objectives``. To apply results to the archive,
    use :func:`apply_verification_to_archive`.

    Parameters
    ----------
    density_calibrated : bool, default True
        Currently informational only -- actual mode selection is
        per-candidate based on whether
        ``<run_dir>/candidates/<candidate_id>/polished_density.npy``
        exists. Reserved for future use as a hard override.
    retry_nonlinear_failures : bool, default False
        When False (default), NONLINEAR_FAIL entries are excluded from
        the Pareto-eligible selection bucket so reruns on a verified
        archive do not re-pick compile-failed candidates (Day 34
        reviewer Finding 4, 2026-05-08). When True, NONLINEAR_FAIL
        entries become eligible again -- explicit user opt-in for
        retrying previously-failed candidates after a fix lands.
    include_sign_mismatched_families : bool, default False
        Q37a operational closure (Day 36 reviewer Finding 2, 2026-05-08).
        When False (default), candidates whose family's declared
        top-level kinematic sign disagrees with the spec's primary
        motion_transform sign are filtered out at selection time so
        verify slots are not spent on guaranteed sign-fails. Set True
        to bypass the filter for diagnostic / research runs (the family
        stays whitelisted for search and polish either way).
    """
    if run_dir is not None:
        run_dir = Path(run_dir)

    selected = select_for_verify(
        archive,
        n=n,
        retry_nonlinear_failures=retry_nonlinear_failures,
        spec=spec,
        include_sign_mismatched_families=include_sign_mismatched_families,
    )
    results: list[VerificationResult] = []
    for entry in selected:
        result = _verify_single(entry, spec, run_dir=run_dir, n_steps=n_steps)
        results.append(result)
    return results


# ---------------------------------------------------------------------------
# Apply verification results to archive
# ---------------------------------------------------------------------------


def apply_verification_to_archive(
    archive: PareteArchive,
    results: list[VerificationResult],
) -> PareteArchive:
    """Update archive entries in place from verification results.

    Rule:

    * For POLISH_REJECTED sources: keep verdict; merge
      ``nonlinear_polish_rejected_*`` metrics into ``raw_metrics``;
      always set ``nonlinear_reached = 1`` and
      ``nonlinear_source = "polish_rejected"``.
    * For non-rejected sources: replace verdict with the new one (TRUE_PASS,
      PARETO_SURVIVOR, or NONLINEAR_FAIL); merge ``nonlinear_*`` metrics;
      set ``nonlinear_reached = 1`` and ``nonlinear_source = "verified"``.

    Audit-trail invariant (Finding 5, 2026-05-08 H6 reviewer packet):
    every verified entry, regardless of verdict, gets the five-field audit
    trail populated in ``raw_metrics`` so the durable archive can always
    explain why a NONLINEAR_FAIL was reported:

    * ``nonlinear_reached``: 1 if the verifier reached
      ``verify_finite_stroke`` (i.e., compile + mode-select succeeded), else
      0 for compile-time failures.
    * ``nonlinear_source``: ``"verified"`` or ``"polish_rejected"``.
    * ``nonlinear_failure_reason``: the failure reason string for failed
      runs (compile-time error or solver divergence reason), ``None`` on
      success.
    * ``nonlinear_compile_mode``: ``"parametric"``, ``"density_calibrated"``,
      or ``"failed"`` if mode selection itself never completed.
    * ``nonlinear_artifact_dir``: relative path from run_dir to the
      per-candidate artifact directory if any artifacts were written, else
      ``None``.

    The compile-failure path returns a ``VerificationResult`` with an empty
    ``metrics`` dict; this function backfills the audit-trail fields from
    the result object so those entries don't lose their explanation.

    Returns the same archive object (mutated in place; returned for
    chaining).
    """
    by_id = {e.candidate_id: i for i, e in enumerate(archive.entries)}
    for result in results:
        if result.candidate_id not in by_id:
            continue
        idx = by_id[result.candidate_id]
        entry = archive.entries[idx]
        updated_raw = dict(entry.raw_metrics)
        # Merge the metrics dict (which already includes the namespaced
        # keys + audit-trail fields on the success / divergence paths).
        updated_raw.update(result.metrics)
        # Audit-trail backfill: ensure every verified entry has the five
        # fields populated, even compile-failure entries whose metrics dict
        # was empty.
        nonlinear_reached_default = 1 if result.finite_stroke_result is not None else 0
        updated_raw.setdefault("nonlinear_reached", nonlinear_reached_default)
        updated_raw.setdefault("nonlinear_source", result.nonlinear_source)
        updated_raw.setdefault("nonlinear_failure_reason", result.failure_reason)
        updated_raw.setdefault("nonlinear_compile_mode", result.compile_mode)
        updated_raw.setdefault("nonlinear_artifact_dir", None)
        new_entry = replace(
            entry,
            verdict=result.new_verdict,
            raw_metrics=updated_raw,
        )
        archive.entries[idx] = new_entry
    return archive
