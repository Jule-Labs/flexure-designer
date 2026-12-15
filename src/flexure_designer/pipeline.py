"""Evaluation pipeline orchestrator (v1.4 Step 2.3).

The pipeline runs an ordered list of evaluators (PRBM, FEA, ...) per candidate.
Evaluator configs come from ``spec.pipeline``. If ``spec.pipeline`` is None, the
default config is FEA-only — preserving v1 behavior.

Public API
----------
run_pipeline(candidate, spec, is_top_n=False) -> tuple[float, list[EvaluatorResult]]
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from flexure_designer.analysis import AnalysisResult, _degenerate_result, evaluate_candidate
from flexure_designer.fitness import ScoreBreakdown, score
from flexure_designer.spec import (
    EvaluatorConfig,
    EvaluatorMethod,
    ParserFallback,
    PipelineConfig,
    Spec,
)

if TYPE_CHECKING:
    from flexure_designer.topology import MechanismGraph


# ---------------------------------------------------------------------------
# Per-candidate evaluation context (Phase 2 #10)
# ---------------------------------------------------------------------------


@dataclass
class EvaluationContext:
    """Shared state during a single candidate's pipeline pass.

    The context is created fresh per candidate in ``run_pipeline`` and passed
    to every evaluator + the pre-filter. It memoizes expensive shared work
    (currently the topology parse) so each ``parse_topology`` call is paid at
    most once per candidate, regardless of how many evaluators ask for the
    parsed graph.
    """

    parsed_topology: "MechanismGraph | None" = None
    parse_error: BaseException | None = None  # cache failure too


def _get_or_parse(
    ctx: EvaluationContext, plate_polygon, spec: Spec
) -> "MechanismGraph":
    """Return the cached parsed topology, parsing on first request.

    Re-raises a cached exception if a previous parse attempt failed, so
    every caller in a single candidate pass sees the same outcome without
    re-running the parser.
    """
    from flexure_designer.topology import parse_topology

    if ctx.parse_error is not None:
        raise ctx.parse_error
    if ctx.parsed_topology is None:
        try:
            ctx.parsed_topology = parse_topology(plate_polygon, spec)
        except BaseException as exc:
            ctx.parse_error = exc
            raise
    return ctx.parsed_topology


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class EvaluatorResult:
    method: EvaluatorMethod
    score_contribution: float   # 0.0 if validation_only
    analysis_result: AnalysisResult
    breakdown: ScoreBreakdown
    diagnostics: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: float = 0.0


# ---------------------------------------------------------------------------
# Per-method evaluators
# ---------------------------------------------------------------------------


def _evaluate_fea(
    candidate: object,
    spec: Spec,
    knobs: EvaluatorConfig,
    ctx: EvaluationContext | None = None,
) -> AnalysisResult:
    """Wrap the existing FEA evaluator.

    The ``ctx`` parameter is accepted for signature symmetry with the other
    evaluators but is currently unused — the FEA solver does not call
    ``parse_topology`` (region selection in ``analysis.py`` operates on the
    realized polygon directly).
    """
    mesh_size = knobs.target_mesh_size if knobs.target_mesh_size is not None else 1.5
    return evaluate_candidate(candidate, spec, target_mesh_size=mesh_size)


def _evaluate_prbm(
    candidate: object,
    spec: Spec,
    knobs: EvaluatorConfig,
    ctx: EvaluationContext,
) -> AnalysisResult:
    """Run PRBM kinetostatic analysis on the candidate topology.

    Converts a KinetostaticResult into an AnalysisResult.  Fields that the
    PRBM solver cannot produce (peak_stress_mpa, parasitic_compliance_theta,
    actuator_compliance) are set to float('nan') as sentinels.

    Raises
    ------
    RuntimeError
        If topology parsing fails or the graph has < 1 body (the caller is
        responsible for applying parser_fallback logic).
    """
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.prbm import solve_mechanism_prbm
    from flexure_designer.topology import is_kinematically_connected

    from shapely.geometry import MultiPolygon

    # Realize geometry
    try:
        final_shape = realize_candidate(candidate, spec)  # type: ignore[arg-type]
    except Exception as exc:
        raise RuntimeError(f"realize_candidate failed: {exc}") from exc

    if isinstance(final_shape, MultiPolygon) or final_shape.is_empty:
        raise RuntimeError("Degenerate shape (MultiPolygon or empty) from realize_candidate")

    # Parse topology (cached on the per-candidate context)
    try:
        graph = _get_or_parse(ctx, final_shape, spec)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"parse_topology failed: {exc}") from exc
    if len(graph.bodies) < 1:
        raise RuntimeError("parse_topology returned 0 bodies")
    if len(graph.necks) == 0:
        raise RuntimeError(
            f"parse_topology returned 0 necks (bodies={len(graph.bodies)}) — "
            "no flexure necks to analyze with PRBM"
        )
    if not is_kinematically_connected(graph):
        raise RuntimeError(
            f"graph is not kinematically connected: ground and output bodies are not "
            f"linked through any flexure neck path (bodies={len(graph.bodies)}, "
            f"necks={len(graph.necks)})"
        )

    # Run PRBM solver
    try:
        kr = solve_mechanism_prbm(graph, spec)
    except Exception as exc:
        raise RuntimeError(f"solve_mechanism_prbm failed: {exc}") from exc

    # Map KinetostaticResult → AnalysisResult
    # Fields PRBM cannot supply get float('nan') so fitness.score() gracefully
    # handles them (inf compliance → degenerate penalty; nan stress → bypassed).
    if not kr.converged:
        return _degenerate_result()

    C_int = abs(kr.intended_compliance) if kr.intended_compliance != 0 else 1e-12
    C_par = abs(kr.parasitic_compliance) if kr.parasitic_compliance != 0 else 1e-12

    # Peak stress is unknown from PRBM; use nan so the stress term scores 0
    # rather than triggering a penalty (nan is not finite, but we special-case it
    # in fitness.score via math.isfinite — it will produce stress_term = -1.0,
    # which is a mild penalty; acceptable for a fast screening pass).
    return AnalysisResult(
        intended_compliance=C_int,
        parasitic_compliance=C_par,
        parasitic_compliance_theta=float("nan"),  # PRBM doesn't compute θz
        peak_stress_mpa=float("nan"),             # PRBM doesn't compute stress
        parasitic_ratio=C_int / C_par,
        n_dofs=len(graph.bodies) * 3 + len(graph.necks) * 2,
        achieved_amplification=float(kr.achieved_amplification),
        actuator_compliance=float("nan"),
    )


# ---------------------------------------------------------------------------
# BCM evaluator (v1.6 mid-fidelity tier)
# ---------------------------------------------------------------------------


def _evaluate_bcm(
    candidate: object,
    spec: Spec,
    knobs: EvaluatorConfig,
    ctx: EvaluationContext,
) -> AnalysisResult:
    """BCM evaluator — graph-level 2D-frame stiffness solve (Phase 2 #9).

    Builds a plane-frame mechanism graph from the parsed topology (each body
    is a 3-DOF kinematic node, each neck is a 6-DOF Euler-Bernoulli element)
    and solves K·u = f for the compliance + amplification.

    Falls back to the legacy parallel-beam heuristic *only* if the
    mechanism-level solver cannot run (e.g. spec region not on any body).
    """
    from flexure_designer.bcm_mechanism import (
        DegenerateGraphError,
        bcm_evaluate_mechanism,
    )
    from flexure_designer.topology import is_kinematically_connected
    from flexure_designer.geometry import realize_candidate

    # Pre-parse via the context cache so bcm_evaluate_mechanism + the n_dofs
    # diagnostic below both reuse the same parse.
    parsed_for_bcm = None
    try:
        poly = realize_candidate(candidate, spec)  # type: ignore[arg-type]
        parsed_for_bcm = _get_or_parse(ctx, poly, spec)
    except Exception:
        # Let bcm_evaluate_mechanism re-do its own realize/parse and surface
        # the canonical error path.
        parsed_for_bcm = None

    try:
        res = bcm_evaluate_mechanism(candidate, spec, parsed_topology=parsed_for_bcm)
    except DegenerateGraphError as exc:
        # Degenerate graph — surface the error so the caller can decide.
        raise ValueError(f"BCM-mechanism: {exc}") from exc

    if not res.is_kinematically_connected:
        raise ValueError(
            "BCM-mechanism: graph is not kinematically connected (singular K)"
        )

    intended_compliance = max(float(res.compliance_intended), 1e-12)
    parasitic_compliance = max(float(res.compliance_parasitic), 1e-12)
    parasitic_ratio = (
        intended_compliance / parasitic_compliance
        if parasitic_compliance > 1e-15
        else 1e6
    )

    # n_dofs diagnostic from the parsed graph (cached)
    if parsed_for_bcm is not None:
        n_dofs_diag = len(parsed_for_bcm.bodies) * 3
        if not is_kinematically_connected(parsed_for_bcm):
            n_dofs_diag = max(n_dofs_diag, 0)
    else:
        n_dofs_diag = 0

    return AnalysisResult(
        intended_compliance=intended_compliance,
        parasitic_compliance=parasitic_compliance,
        parasitic_compliance_theta=float("nan"),
        peak_stress_mpa=float("nan"),  # mechanism BCM doesn't compute stress
        parasitic_ratio=parasitic_ratio,
        achieved_amplification=float(res.amplification),
        actuator_compliance=intended_compliance,
        n_dofs=n_dofs_diag,
    )


# ---------------------------------------------------------------------------
# Fallback logic
# ---------------------------------------------------------------------------


def _run_with_fallback(
    candidate: object,
    spec: Spec,
    knobs: EvaluatorConfig,
    fallback: ParserFallback,
    ctx: EvaluationContext,
) -> tuple[AnalysisResult, dict[str, Any]]:
    """Try PRBM; apply fallback on failure."""
    diagnostics: dict[str, Any] = {}
    try:
        ar = _evaluate_prbm(candidate, spec, knobs, ctx)
        diagnostics["prbm_status"] = "ok"
        return ar, diagnostics
    except RuntimeError as exc:
        diagnostics["prbm_status"] = "failed"
        diagnostics["prbm_error"] = str(exc)

    if fallback == ParserFallback.PENALTY:
        diagnostics["fallback"] = "penalty"
        return _degenerate_result(), diagnostics

    if fallback == ParserFallback.FEA_ONLY:
        diagnostics["fallback"] = "fea_only"
        ar = _evaluate_fea(candidate, spec, knobs, ctx)
        return ar, diagnostics

    # HYBRID: try FEA; if FEA also fails, penalty
    try:
        ar = _evaluate_fea(candidate, spec, knobs, ctx)
        diagnostics["fallback"] = "hybrid_fea_ok"
        return ar, diagnostics
    except Exception as fea_exc:
        diagnostics["fallback"] = "hybrid_penalty"
        diagnostics["fea_error"] = str(fea_exc)
        return _degenerate_result(), diagnostics


# ---------------------------------------------------------------------------
# Effective pipeline config helper
# ---------------------------------------------------------------------------


def _validate_pipeline(pipeline: PipelineConfig) -> None:
    """Reject pipeline configs whose physics assumptions are unsafe.

    Phase 2 #9: BCM is now a mechanism-level (graph) plane-frame solver
    (``bcm_mechanism``), so BCM-as-primary is allowed. The legacy
    parallel-beam heuristic was retired with that change.

    No other gates are currently active; this hook stays in place so the
    next "this combination is unsafe" rule can land here.
    """
    return None


def _effective_pipeline(spec: Spec) -> PipelineConfig:
    """Return spec.pipeline if present, else the default FEA-only config.

    Also validates the resulting pipeline (rejecting unsafe configurations
    such as BCM as a primary scoring evaluator) before returning it, so the
    error surfaces at pipeline-entry time rather than mid-GA.
    """
    if spec.pipeline is not None:
        _validate_pipeline(spec.pipeline)
        return spec.pipeline
    # Default: FEA-only, matching pre-pipeline behavior
    from flexure_designer.spec import EvaluatorConfig, EvaluatorMethod, PipelineConfig

    return PipelineConfig(
        evaluators=[EvaluatorConfig(method=EvaluatorMethod.FEA, enabled=True, score_weight=1.0)]
    )


# ---------------------------------------------------------------------------
# PRBM pre-filter (cheap screening before paying FEA cost)
# ---------------------------------------------------------------------------


# Compliance plausibility band for the pre-filter (mm/N). Outside this band,
# PRBM is screaming "this is degenerate / wildly out of feasibility range".
_PREFILTER_MIN_COMPLIANCE = 1e-7
_PREFILTER_MAX_COMPLIANCE = 100.0


def prefilter_candidate(
    candidate: object,
    spec: Spec,
    ctx: EvaluationContext | None = None,
) -> tuple[bool, str]:
    """Cheap pre-filter to decide whether to spend FEA cost on a candidate.

    Returns
    -------
    (should_run_fea, reason) : tuple[bool, str]
        ``should_run_fea`` is True if FEA should be run; False means the
        candidate is degenerate / disconnected / wildly out of band and we
        save the FEA cost.

    Decision rules (in order):
    - parse_topology fails → reject (definitely won't be feasible).
    - <2 bodies or <1 neck → reject (no flexure mechanism).
    - graph not kinematically connected → reject (no ground→output path).
    - PRBM solve fails / non-converged → pass through (PRBM is fragile,
      FEA is ground truth).
    - PRBM converged with implausible compliance → reject.
    - Otherwise → pass through to FEA.

    If ``ctx`` is provided, the parsed topology is cached on it so downstream
    evaluators in the same pipeline pass don't re-parse.
    """
    from shapely.geometry import MultiPolygon

    from flexure_designer.geometry import realize_candidate
    from flexure_designer.prbm import solve_mechanism_prbm
    from flexure_designer.topology import is_kinematically_connected

    if ctx is None:
        ctx = EvaluationContext()

    # Realize geometry (cheap — Shapely boolean ops)
    try:
        final_shape = realize_candidate(candidate, spec)  # type: ignore[arg-type]
    except Exception as exc:
        return (False, f"topology parse failed: realize_candidate: {exc}")

    if final_shape.is_empty or isinstance(final_shape, MultiPolygon):
        return (False, "topology parse failed: degenerate shape (empty or MultiPolygon)")

    # Parse topology (cached on ctx)
    try:
        graph = _get_or_parse(ctx, final_shape, spec)
    except RuntimeError as exc:
        return (False, f"topology parse failed: {exc}")
    except Exception as exc:  # defensive: parse_topology should only raise RuntimeError
        return (False, f"topology parse failed: {exc}")

    if len(graph.bodies) < 2 or len(graph.necks) < 1:
        return (False, "no flexure mechanism")

    if not is_kinematically_connected(graph):
        return (False, "no ground→output path")

    # PRBM solve — fragile. If it fails, fall through to FEA (don't reject).
    try:
        kr = solve_mechanism_prbm(graph, spec)
    except Exception:
        return (True, "PRBM inconclusive — running FEA")

    if not kr.converged:
        return (True, "PRBM inconclusive — running FEA")

    C_int = abs(kr.intended_compliance)
    if not math.isfinite(C_int):
        return (False, "PRBM screened out (extreme compliance)")
    if C_int < _PREFILTER_MIN_COMPLIANCE or C_int > _PREFILTER_MAX_COMPLIANCE:
        return (False, "PRBM screened out (extreme compliance)")

    return (True, "PRBM passed — running FEA")


def _maybe_prefilter_target(pipeline: PipelineConfig) -> EvaluatorConfig | None:
    """Identify the FEA evaluator eligible for pre-filtering.

    Returns the FEA EvaluatorConfig iff:
    - There is no PRBM evaluator explicitly configured (enabled or disabled),
    - Exactly one enabled FEA evaluator exists,
    - Its ``prefilter_enabled`` is True.

    Otherwise returns None (pre-filter is skipped).
    """
    has_prbm = any(e.method == EvaluatorMethod.PRBM for e in pipeline.evaluators)
    if has_prbm:
        return None
    fea_configs = [
        e for e in pipeline.evaluators if e.enabled and e.method == EvaluatorMethod.FEA
    ]
    if len(fea_configs) != 1:
        return None
    fea = fea_configs[0]
    if not fea.prefilter_enabled:
        return None
    return fea


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def run_pipeline(
    candidate: object,
    spec: Spec,
    is_top_n: bool = False,
) -> tuple[float, list[EvaluatorResult]]:
    """Run all enabled evaluators in order.

    Parameters
    ----------
    candidate : Candidate
    spec : Spec
    is_top_n : bool
        If True, validation-only evaluators also run.

    Returns
    -------
    total_score : float
        Weighted sum of score contributions from non-validation evaluators.
    results : list[EvaluatorResult]
        Per-evaluator results (including validation-only ones if is_top_n=True).
    """
    pipeline = _effective_pipeline(spec)
    fallback = pipeline.parser_fallback

    total_score = 0.0
    results: list[EvaluatorResult] = []

    prefilter_target = _maybe_prefilter_target(pipeline)
    # Phase 2 #10: per-candidate parser cache shared across all evaluators.
    ctx = EvaluationContext()

    for cfg in pipeline.evaluators:
        if not cfg.enabled:
            continue
        # Validation-only evaluators only run for top-N candidates
        if cfg.validation_only and not is_top_n:
            continue

        t0 = time.perf_counter()
        diagnostics: dict[str, Any] = {"method": cfg.method.value}

        # PRBM pre-filter: skip the FEA solve for obviously-broken candidates.
        if cfg is prefilter_target:
            should_run_fea, reason = prefilter_candidate(candidate, spec, ctx)
            diagnostics["prefilter_reason"] = reason
            if not should_run_fea:
                ar = _degenerate_result()
                bd = ScoreBreakdown(
                    parasitic_ratio_term=0.0,
                    stroke_term=0.0,
                    stress_margin_term=0.0,
                    amplification_term=0.0,
                    rotational_term=0.0,
                    off_axis_term=0.0,
                    over_travel_term=0.0,
                    penalty=0.0,
                    total=-1e6,
                    feasible=False,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                diagnostics["status"] = "prefiltered"
                contribution = 0.0 if cfg.validation_only else bd.total * cfg.score_weight
                total_score += contribution
                results.append(
                    EvaluatorResult(
                        method=cfg.method,
                        score_contribution=contribution,
                        analysis_result=ar,
                        breakdown=bd,
                        diagnostics=diagnostics,
                        elapsed_ms=elapsed_ms,
                    )
                )
                continue

        try:
            if cfg.method == EvaluatorMethod.FEA:
                ar = _evaluate_fea(candidate, spec, cfg, ctx)
                diagnostics["status"] = "ok"
            elif cfg.method == EvaluatorMethod.PRBM:
                ar, extra_diag = _run_with_fallback(candidate, spec, cfg, fallback, ctx)
                diagnostics.update(extra_diag)
            elif cfg.method == EvaluatorMethod.BCM:
                try:
                    ar = _evaluate_bcm(candidate, spec, cfg, ctx)
                    diagnostics["status"] = "ok"
                except (ValueError, RuntimeError) as exc:
                    diagnostics["status"] = "failed"
                    diagnostics["bcm_error"] = str(exc)
                    ar = _degenerate_result()
            else:
                diagnostics["status"] = "unknown_method"
                ar = _degenerate_result()
        except Exception as exc:
            diagnostics["status"] = "exception"
            diagnostics["error"] = str(exc)
            ar = _degenerate_result()

        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        bd = score(ar, spec)

        if cfg.validation_only:
            contribution = 0.0
        else:
            contribution = bd.total * cfg.score_weight

        total_score += contribution

        results.append(
            EvaluatorResult(
                method=cfg.method,
                score_contribution=contribution,
                analysis_result=ar,
                breakdown=bd,
                diagnostics=diagnostics,
                elapsed_ms=elapsed_ms,
            )
        )

    return total_score, results
