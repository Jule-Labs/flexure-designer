"""Track B prerequisite — Stress diagnostic orchestration driver.

Orchestrates the three Phase 0 primitives (nonlinear_refinement,
nonlinear_stress_sampling, nonlinear_stress_distribution) into a
per-candidate, per-refinement-level stress-distribution diagnostic.

Public API
----------
:class:`StressDiagnosticPerLevel`
    Per-refinement-level result (final_step + global_peak_step blobs,
    localization 6-tuple, convergence verdict vs previous level, wall
    time).

:class:`StressDiagnosticResult`
    Full diagnostic outcome for one (spec, candidate) pair; embeds
    candidate metadata, geometry summary, spec summary, solver constants,
    per-level results, and a convergence verdict.

:func:`run_stress_diagnostic`
    Orchestration entry-point. Builds the base NonlinearModel, refines it
    at each n_seg level, runs the H4 finite-stroke continuation (via a
    private _solve_with_cr helper that returns BOTH the FiniteStrokeResult
    summary dict AND the inner CorotationalResult), samples per-element
    stresses at every trajectory step, aggregates distributions, and
    computes convergence verdicts.

Design notes
------------
* Approach A was used for inner CR access: a private ``_solve_with_cr``
  helper replicates the pass-1 (linear estimate of scale_target) + pass-2
  (CR continuation) flow from nonlinear_finite_stroke.py verbatim, returning
  both the scalar summary dict and the CorotationalResult. This avoids
  running the CR solver twice (which Approach B would require) while
  keeping the public verify_finite_stroke API unmodified.

* ``compiled_geometry_summary`` is derived directly from the
  ArchitectureCandidate: bodies are RigidBodyNode objects (name, role,
  region_hint) and flexures are FlexureEdge objects (source, target,
  family, params). If a region_hint centroid is not available it is
  reported as null. This gives interpretable geometry provenance without
  re-running the compiler.

* This module contains NO sigma-formula, NO model-mutation, NO percentile
  arithmetic — those are in Phase 0.1/0.2/0.3 respectively. Only ordering
  and verdict logic lives here.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from typing import Optional

from flexure_designer_gen3.architecture import ArchitectureCandidate
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear import SOLVER_CONSTANTS
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import (
    CorotationalResult,
    solve_corotational,
)
from flexure_designer_gen3.nonlinear_finite_stroke import expected_sign_for
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.nonlinear_stress_distribution import (
    aggregate_stress_distribution,
)
from flexure_designer_gen3.nonlinear_stress_sampling import (
    ElementStressSample,
    sample_element_stresses,
)
from flexure_designer_gen3.spec import FlexureProblemSpec


__all__ = [
    "StressDiagnosticPerLevel",
    "StressDiagnosticResult",
    "run_stress_diagnostic",
]


# ---------------------------------------------------------------------------
# Minimum n_steps guard (mirrors verify_finite_stroke's _MIN_N_STEPS = 5).
# The arc-error metric needs interior samples; this driver enforces the same
# floor.
# ---------------------------------------------------------------------------
_MIN_N_STEPS = 5


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StressDiagnosticPerLevel:
    """Stress diagnostic results at one beam-refinement level.

    Attributes
    ----------
    n_seg
        Number of sub-segments per original flexure element.
    final_step
        Section 5 metric blob (from :func:`aggregate_stress_distribution`)
        at the final trajectory step (step index ``n_steps``).
    global_peak_step
        Section 5 metric blob at the trajectory step where any element's
        ``max_bending_stress_proxy_mpa`` was highest across the whole
        trajectory.  May equal ``final_step`` if the peak lives at the
        last step.
    localization
        Dict with keys: ``peak_body``, ``peak_element_id``,
        ``peak_segment_id``, ``peak_fiber``, ``peak_step``,
        ``peak_centroid_xy_deformed_mm``.  Identifies the global-peak
        element across all steps.
    converged_relative_to_previous
        True iff ALL THREE of {max_bending_stress_proxy_mpa, p99 bending
        stress, strain_energy_nmm_total} differ by < ``convergence_threshold``
        relative to the previous level.  ``None`` for the first (baseline)
        level.
    wall_time_s
        Wall time in seconds for this refinement level's solve + analysis.
    finite_transform_signed_ratio
        Signed input/output finite-stroke ratio at the final CR step,
        ``input_dof_disp / output_dof_disp``. ``None`` if the diagnostic
        CR did not converge or |output| < noise floor. Day 56: added
        per-level so refined-ratio audits don't need a companion script.
    finite_transform_ratio
        Magnitude ratio ``abs(finite_transform_signed_ratio)``. ``None``
        under the same conditions as the signed counterpart.
    finite_transform_sign_ok
        Tri-state ``Optional[bool]``. ``True`` iff the signed ratio's
        sign matches the spec's expected sign (looked up via
        :func:`expected_sign_for` against ``model.motion_transforms``).
        ``None`` if no spec sign witness or no usable ratio.
    """

    n_seg: int
    final_step: dict
    global_peak_step: dict
    localization: dict
    converged_relative_to_previous: Optional[bool]
    wall_time_s: float
    finite_transform_signed_ratio: Optional[float] = None
    finite_transform_ratio: Optional[float] = None
    finite_transform_sign_ok: Optional[bool] = None


@dataclass(frozen=True)
class StressDiagnosticResult:
    """Full stress diagnostic outcome for one (spec, candidate) pair.

    Attributes
    ----------
    candidate_metadata
        Caller-supplied dict embedded verbatim for provenance.
    compiled_geometry_summary
        Bodies (name, role, centroid) + flexures (body_a, body_b, kind,
        params) derived from the ArchitectureCandidate.
    spec_summary
        Key spec fields: target_output_stroke_mm, motion_target.input_port,
        output_port, tolerance_pct.
    solver_constants
        n_steps, n_seg_per_level list, tol_rel, max_iter from
        SOLVER_CONSTANTS.
    per_level_results
        One :class:`StressDiagnosticPerLevel` per n_seg level evaluated.
    convergence_verdict
        ``"converged_at_{n_seg}"`` for the first level that converged, or
        ``"non_converged"`` if no level converged.  The n_seg value is
        determined generically from ``per_level_results`` so any explicit
        continuation level (e.g. n_seg=16) is represented correctly.
    overall_wall_time_s
        Total wall time across all levels.
    """

    candidate_metadata: dict
    compiled_geometry_summary: dict
    spec_summary: dict
    solver_constants: dict
    per_level_results: list
    convergence_verdict: str
    overall_wall_time_s: float

    def to_self_contained_dict(self) -> dict:
        """Return a JSON-serializable dict representing the full result.

        Converts numpy arrays to lists and dataclasses to dicts so the
        output round-trips through ``json.dumps`` without custom encoders.
        All tuple values are converted to lists for JSON compatibility.
        """
        raw = asdict(self)
        return _make_json_safe(raw)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _make_json_safe(obj):
    """Recursively convert numpy arrays, tuples, and other non-JSON types
    to JSON-compatible Python objects.

    Handles:
    - numpy.ndarray → list (via .tolist())
    - tuple → list
    - dict → dict (with recursion on values)
    - list → list (with recursion on elements)
    - float('nan') / float('inf') → None (JSON cannot represent these)
    - All other types: returned as-is (must be JSON primitive)
    """
    import numpy as np

    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, float) and (obj != obj or obj == float("inf") or obj == float("-inf")):
        return None
    if isinstance(obj, dict):
        return {k: _make_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_make_json_safe(v) for v in obj]
    # numpy scalar types
    try:
        import numpy as np
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            v = float(obj)
            if v != v or v == float("inf") or v == float("-inf"):
                return None
            return v
        if isinstance(obj, (np.bool_,)):
            return bool(obj)
    except ImportError:
        pass
    return obj


def _build_compiled_geometry_summary(candidate: ArchitectureCandidate) -> dict:
    """Derive a geometry summary dict from the ArchitectureCandidate.

    Extracts body names + roles + centroid of region_hint (if available),
    and flexure edges as (body_a, body_b, kind, params).

    This is derivable without re-running the compiler; intended to make
    the self-contained artifact interpretable without the original archive.
    """
    bodies = []
    for body in candidate.bodies:
        centroid = None
        if body.region_hint is not None:
            r = body.region_hint
            centroid = [0.5 * (r.x0 + r.x1), 0.5 * (r.y0 + r.y1)]
        bodies.append({
            "name": body.name,
            "role": body.role,
            "region_hint_centroid_mm": centroid,
        })

    flexures = []
    for fx in candidate.flexures:
        flexures.append({
            "name": fx.name,
            "body_a": fx.source,
            "body_b": fx.target,
            "kind": fx.family,
            "params": dict(fx.params),
        })

    return {
        "bodies": bodies,
        "flexures": flexures,
        "family_id": candidate.family_id,
        "symmetry": candidate.symmetry,
    }


def _build_spec_summary(spec: FlexureProblemSpec) -> dict:
    """Extract key spec fields for the self-contained artifact."""
    target_output_stroke_mm = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets
        else None
    )
    input_port = None
    output_port = None
    tolerance_pct = None
    if spec.motion_transforms:
        mt = spec.motion_transforms[0]
        input_port = mt.input_port
        output_port = mt.output_port
        tolerance_pct = mt.tolerance_pct

    return {
        "target_output_stroke_mm": target_output_stroke_mm,
        "motion_target_input_port": input_port,
        "motion_target_output_port": output_port,
        "tolerance_pct": tolerance_pct,
        "material_name": spec.material_name,
        "plate_thickness_mm": spec.plate_thickness_mm,
        "domain_width_mm": spec.domain_width_mm,
        "domain_height_mm": spec.domain_height_mm,
    }


def _resolve_input_output_dofs(
    model,
    spec: FlexureProblemSpec,
) -> tuple[tuple[str, int], tuple[str, int]]:
    """Map spec.motion_transforms[0] to (node, dof_index) tuples.

    Mirrors the logic in nonlinear_verify._resolve_input_output_dofs.
    """
    if not spec.motion_transforms:
        raise ValueError(
            "run_stress_diagnostic requires spec.motion_transforms to declare "
            "at least one transform; got empty list"
        )
    dof_map = {"x": 0, "y": 1, "theta": 2}
    mt = spec.motion_transforms[0]
    in_dof = dof_map.get(mt.input_dof, 1)
    out_dof = dof_map.get(mt.output_dof, 1)
    return (model.input_port, in_dof), (model.output_port, out_dof)


def _resolve_loads_and_fixed(
    model,
    spec: FlexureProblemSpec,
    input_dof: tuple[str, int],
) -> tuple[dict, list[tuple[str, int]]]:
    """Build base_loads and fixed_dofs from model + spec.

    Mirrors nonlinear_verify._resolve_loads_and_fixed.
    """
    in_node, in_idx = input_dof
    load_vec = [0.0, 0.0, 0.0]
    load_vec[in_idx] = 1.0
    base_loads = {in_node: tuple(load_vec)}

    fixed: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    return base_loads, fixed


# Noise floor for linear-output magnitude guard (mirrors verify_finite_stroke)
_INPUT_STROKE_NOISE_FLOOR_MM = 1e-12


def _solve_with_cr(
    model,
    *,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
    target_output_stroke_mm: float,
    base_loads: dict,
    fixed_dofs: list[tuple[str, int]],
    n_steps: int,
    tol_abs: float | None = None,
    tol_rel: float | None = None,
    scale_multiplier: float = 1.0,
) -> tuple[dict, CorotationalResult]:
    """Two-pass finite-stroke continuation returning BOTH a summary dict AND
    the inner CorotationalResult.

    This is Approach A from the spec: replicate the pass-1 (linear estimate
    of scale_target) + pass-2 (CR continuation) flow from
    nonlinear_finite_stroke.py so we get the CorotationalResult directly
    without re-running the CR after the fact (Approach B). This avoids
    doubling the CR cost and keeps the primitive APIs unmodified.

    Parameters
    ----------
    model
        A :class:`NonlinearModel` (refined or base).
    input_dof, output_dof
        ``(node_name, dof_index)`` tuples.
    target_output_stroke_mm
        Desired output stroke at the final step.
    base_loads
        Dict ``{node_name: (Fx, Fy, M)}`` representing load direction.
    fixed_dofs
        Dirichlet pins (model mount nodes; pivot grounding is appended
        automatically from model.pivot_grounded_dofs).
    n_steps
        Number of CR continuation steps.
    tol_abs
        Absolute residual floor passed to solve_corotational.  Defaults to
        SOLVER_CONSTANTS["tol_abs"].  Callers that work with very small
        external forces (e.g., multi-stage reducer compositions where the
        effective load on the output DOF is tiny) may need to relax this;
        the builder audit uses 1e-4 to match the physical force scale.
    tol_rel
        Relative residual tolerance passed to solve_corotational.  Defaults
        to SOLVER_CONSTANTS["tol_rel"].
    scale_multiplier
        Factor applied to the linear-estimate load scale (``scale_target``).
        1.0 (default) is the historical force-controlled solve at the linear
        estimate, bit-identical to before. Stroke-matching callers
        (``builder.audit`` with ``match_stroke=True``) pass other values to
        find the load that actually reaches the declared stroke when
        membrane stiffening makes the linear estimate fall short.

    Returns
    -------
    summary_dict
        Scalar summary (scale_target, converged, n_steps, failure_reason,
        final_output_stroke_mm). Sufficient for the diagnostic driver's
        per-level record.
    cr
        The :class:`CorotationalResult` from the pass-2 CR run; contains
        the full trajectory for per-step stress sampling.
    """
    # Auto-append pivot constraints from the model's H1 records.
    combined = list(fixed_dofs) + list(get_pivot_grounded_dofs(model))
    full_fixed: list[tuple[str, int]] = list(dict.fromkeys(combined))
    moment_springs = get_pivot_moment_springs(model)

    out_node, out_idx = output_dof
    in_node, in_idx = input_dof

    # ---- Pass 1: linear estimate of scale_target -------------------------
    h2 = solve_linear_frame(
        model,
        loads=dict(base_loads),
        fixed_dofs=full_fixed,
        moment_springs=moment_springs,
    )
    out_dof_idx_global = h2.dof_map[out_node][out_idx]
    u_lin_out = float(h2.displacements_mm[out_dof_idx_global])
    if abs(u_lin_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
        scale_target = 1.0
    else:
        scale_target = float(target_output_stroke_mm) / abs(u_lin_out)
    scale_target = scale_target * float(scale_multiplier)

    # ---- Pass 2: CR continuation -----------------------------------------
    scaled_loads = {
        node: tuple(scale_target * c for c in components)
        for node, components in base_loads.items()
    }
    cr_kwargs: dict = {}
    if tol_abs is not None:
        cr_kwargs["tol_abs"] = tol_abs
    if tol_rel is not None:
        cr_kwargs["tol_rel"] = tol_rel
    cr = solve_corotational(
        model,
        loads=scaled_loads,
        fixed_dofs=full_fixed,
        moment_springs=moment_springs,
        n_steps=n_steps,
        **cr_kwargs,
    )

    # ---- Compute final output stroke for summary --------------------------
    def _dof_pos(traj_state, dof_idx_global: int) -> float:
        return float(traj_state[dof_idx_global])

    final_u = cr.trajectory[-1]
    # final stroke = displacement along the output DOF at the final step
    final_output_stroke_mm = float("nan")
    if cr.converged and out_idx < 2:  # x or y DOF
        out_dof_global = cr.dof_map[out_node][out_idx]
        final_output_stroke_mm = float(final_u[out_dof_global])

    summary = {
        "scale_target": float(scale_target),
        "converged": cr.converged,
        "failure_reason": cr.failure_reason,
        "n_steps": n_steps,
        "final_output_stroke_mm": final_output_stroke_mm,
    }

    return summary, cr


def _compute_finite_transform_metrics(
    model,
    cr,
    *,
    input_dof: tuple[str, int],
    output_dof: tuple[str, int],
) -> tuple[Optional[float], Optional[float], Optional[bool]]:
    """Day 56: per-level finite-stroke ratio + sign_ok for the diagnostic.

    Mirrors the ratio/sign logic in :func:`verify_finite_stroke` (in
    :mod:`flexure_designer_gen3.nonlinear_finite_stroke`) so that future
    refined-ratio audits can read these directly off the diagnostic
    artifact. Convention: signed_ratio = input_disp / output_disp at the
    final CR step. Magnitude ratio is ``abs(signed_ratio)``. ``sign_ok``
    is tri-state per the existing finite-stroke contract.

    Returns (signed_ratio, ratio, sign_ok). All three are ``None`` if
    the CR did not converge or the output magnitude is below the
    noise floor.
    """
    if not cr.converged or not cr.trajectory:
        return (None, None, None)
    in_node, in_idx = input_dof
    out_node, out_idx = output_dof
    if in_node not in cr.dof_map or out_node not in cr.dof_map:
        return (None, None, None)
    final_state = cr.trajectory[-1]
    in_global = cr.dof_map[in_node][in_idx]
    out_global = cr.dof_map[out_node][out_idx]
    final_in = float(final_state[in_global])
    final_out = float(final_state[out_global])
    if abs(final_out) < _INPUT_STROKE_NOISE_FLOOR_MM:
        return (None, None, None)
    signed_ratio = final_in / final_out
    ratio = abs(signed_ratio)
    expected_sign = expected_sign_for(model, input_dof, output_dof)
    sign_ok: Optional[bool]
    if expected_sign is None:
        sign_ok = None
    else:
        sign_ok = bool(signed_ratio * expected_sign > 0.0)
    return (signed_ratio, ratio, sign_ok)


def _find_global_peak_step(
    samples_per_step: list[list[ElementStressSample]],
) -> int:
    """Return the step index whose per-element max bending stress is globally highest.

    Parameters
    ----------
    samples_per_step
        List of per-step sample lists; index 0 is the zero initial state,
        index -1 is the final step. Each inner list is the output of
        ``sample_element_stresses`` for that step.

    Returns
    -------
    int
        Index into ``samples_per_step`` for the step with the highest
        ``max_bending_stress_proxy_mpa`` across all elements and steps.
        Returns 0 if ``samples_per_step`` is empty.
    """
    if not samples_per_step:
        return 0
    best_step = 0
    best_stress = -1.0
    for step_idx, samples in enumerate(samples_per_step):
        if not samples:
            continue
        step_max = max(s.max_bending_stress_proxy_mpa for s in samples)
        if step_max > best_stress:
            best_stress = step_max
            best_step = step_idx
    return best_step


def _build_localization(
    samples: list[ElementStressSample],
    peak_step: int,
) -> dict:
    """Build the localization 6-tuple dict from the samples at the peak step.

    Parameters
    ----------
    samples
        Per-element stress samples at the global-peak step.
    peak_step
        The step index at which these samples were taken (recorded in the
        output as ``peak_step``).

    Returns
    -------
    dict
        With keys: ``peak_body``, ``peak_element_id``, ``peak_segment_id``,
        ``peak_fiber``, ``peak_step``, ``peak_centroid_xy_deformed_mm``.
    """
    if not samples:
        return {
            "peak_body": None,
            "peak_element_id": None,
            "peak_segment_id": None,
            "peak_fiber": None,
            "peak_step": peak_step,
            "peak_centroid_xy_deformed_mm": None,
        }
    peak_sample = max(samples, key=lambda s: s.max_bending_stress_proxy_mpa)
    return {
        "peak_body": peak_sample.body_name,
        "peak_element_id": peak_sample.element_id,
        "peak_segment_id": peak_sample.segment_id,
        "peak_fiber": peak_sample.fiber_extreme_at_peak,
        "peak_step": peak_step,
        "peak_centroid_xy_deformed_mm": list(peak_sample.centroid_xy_deformed_mm),
    }


def _is_converged(
    prev_level: StressDiagnosticPerLevel,
    curr_level: StressDiagnosticPerLevel,
    threshold: float,
) -> bool:
    """Return True iff ALL THREE convergence metrics are within threshold.

    Metrics tested (from the ``final_step`` blob):
    - ``max_bending_stress_proxy_mpa``
    - ``bending_stress_proxy_percentiles["p99"]``
    - ``strain_energy_nmm_total``

    Convergence criterion: |Δ| / mean < threshold for all three metrics.
    If either metric is zero for both levels (mean == 0), treat as
    converged (no structure to distinguish).
    """
    def _pct_diff(a: float, b: float) -> float:
        mean = 0.5 * (abs(a) + abs(b))
        if mean < 1e-300:
            return 0.0
        return abs(a - b) / mean

    prev_max = prev_level.final_step.get("max_bending_stress_proxy_mpa", 0.0)
    curr_max = curr_level.final_step.get("max_bending_stress_proxy_mpa", 0.0)
    max_diff = _pct_diff(prev_max, curr_max)

    prev_p99 = prev_level.final_step.get(
        "bending_stress_proxy_percentiles", {}
    ).get("p99", 0.0)
    curr_p99 = curr_level.final_step.get(
        "bending_stress_proxy_percentiles", {}
    ).get("p99", 0.0)
    p99_diff = _pct_diff(prev_p99, curr_p99)

    prev_se = prev_level.final_step.get("strain_energy_nmm_total", 0.0)
    curr_se = curr_level.final_step.get("strain_energy_nmm_total", 0.0)
    se_diff = _pct_diff(prev_se, curr_se)

    return max_diff < threshold and p99_diff < threshold and se_diff < threshold


def _should_run_n_seg_8(
    prev_level: StressDiagnosticPerLevel,
    curr_level: StressDiagnosticPerLevel,
    threshold: float,
) -> bool:
    """Return True iff ANY of the three convergence metrics is NOT within
    threshold between the two levels (i.e., trigger the n_seg=8 run).

    Per spec §4 / Finding 4: trigger fires if ANY one of
    {max, p99, strain_energy} fails the threshold test.
    """
    return not _is_converged(prev_level, curr_level, threshold)


def _compute_convergence_verdict(
    per_level_results: list[StressDiagnosticPerLevel],
) -> str:
    """Derive the convergence verdict from the list of per-level results.

    Rules: iterate all levels after the first (baseline) in order of n_seg.
    Return ``"converged_at_{n_seg}"`` for the first level whose
    ``converged_relative_to_previous`` flag is True.  If no level converged,
    return ``"non_converged"``.

    This generic iteration supersedes the former hardcoded {2, 4, 8} check so
    that explicit continuations to n_seg=16 (or any future level) are
    correctly reflected in the verdict string (Day 50 reviewer F1).

    The convergence flag on each level is ``converged_relative_to_previous``.
    Levels are in order of n_seg; the first (baseline) level always has
    ``converged_relative_to_previous=None`` and is skipped.
    """
    for lvl in per_level_results:
        if lvl.converged_relative_to_previous is True:
            return f"converged_at_{lvl.n_seg}"
    return "non_converged"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_stress_diagnostic(
    spec: FlexureProblemSpec,
    candidate: ArchitectureCandidate,
    *,
    candidate_metadata: dict,
    n_seg_levels: tuple[int, ...] = (1, 2, 4),
    n_seg_conditional: int | None = 8,
    n_steps: int = 20,
    convergence_threshold: float = 0.10,
    target_yield_mpa: float = 1200.0,
) -> StressDiagnosticResult:
    """Run the Track B stress diagnostic on one (spec, candidate) pair.

    Parameters
    ----------
    spec
        A :class:`FlexureProblemSpec` defining the problem domain, loads,
        and motion targets.
    candidate
        An :class:`ArchitectureCandidate` to compile and evaluate.
    candidate_metadata
        Caller-supplied dict (candidate_id, seed, archive_path, etc.)
        embedded verbatim in the result for provenance.
    n_seg_levels
        Tuple of refinement levels to always run. Default (1, 2, 4).
    n_seg_conditional
        Additional level added iff 2-vs-4 (or the last two in
        ``n_seg_levels``) does not converge. ``None`` disables the
        conditional level entirely.
    n_steps
        Number of H3 CR continuation steps per level. Must be >= 5.
    convergence_threshold
        Relative threshold for the three convergence metrics (|Δ|/mean).
        Default 0.10 (10 %).
    target_yield_mpa
        Material yield threshold (MPa) to include in the ``vol_frac_above``
        output of every per-level stress distribution.  Deduped and sorted
        with the fixed historical thresholds so the artifact always contains
        a ``vol_frac_above[str(int(target_yield_mpa))]`` entry (Day 50
        reviewer F3).  Default 1200.0 (spring steel / 17-7 PH Track B
        default).

    Returns
    -------
    StressDiagnosticResult
    """
    if n_steps < _MIN_N_STEPS:
        raise ValueError(
            f"run_stress_diagnostic requires n_steps >= {_MIN_N_STEPS}; "
            f"got n_steps={n_steps}"
        )

    # Day 50 reviewer F3 — always include target_yield_mpa in the vol_frac
    # threshold list so the artifact contains vol_frac_above[str(int(yield))]
    # without rerunning.  Deduplicate and sort; use the default tuple plus the
    # user-supplied yield threshold.
    _BASE_VOL_FRAC_THRESHOLDS = (100, 200, 270, 500, 1000, 2000, 5000, 10000, 20000)
    _yield_key = float(target_yield_mpa)
    _vol_frac_thresholds: tuple[float, ...] = tuple(
        sorted(set(_BASE_VOL_FRAC_THRESHOLDS) | {_yield_key})
    )

    overall_t0 = time.perf_counter()

    # ------------------------------------------------------------------
    # 1. Compile the base NonlinearModel (parametric mode).
    # ------------------------------------------------------------------
    compiled = compile_candidate(spec, candidate)
    base_model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    # ------------------------------------------------------------------
    # 2. Resolve input/output DOFs, loads, fixed DOFs from spec + model.
    # ------------------------------------------------------------------
    input_dof, output_dof = _resolve_input_output_dofs(base_model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(base_model, spec, input_dof)

    target_output_stroke_mm = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets
        else 0.01
    )

    # ------------------------------------------------------------------
    # 3. Build geometry summary and spec summary (metadata, not physics).
    # ------------------------------------------------------------------
    compiled_geometry_summary = _build_compiled_geometry_summary(candidate)
    spec_summary = _build_spec_summary(spec)

    # ------------------------------------------------------------------
    # 4. Run per-level analysis.
    # ------------------------------------------------------------------
    per_level_results: list[StressDiagnosticPerLevel] = []
    levels_to_run = list(n_seg_levels)

    for level_idx, n_seg in enumerate(levels_to_run):
        t0 = time.perf_counter()

        # 4a. Refine the base model.
        model = refine_nonlinear_model(base_model, n_seg)

        # 4b. Re-resolve loads/fixed for the refined model (same logic,
        #     but with the refined model's node list).
        input_dof_r, output_dof_r = _resolve_input_output_dofs(model, spec)
        base_loads_r, fixed_dofs_r = _resolve_loads_and_fixed(
            model, spec, input_dof_r
        )

        # 4c. Solve: Approach A (_solve_with_cr returns both summary + cr).
        _summary, cr = _solve_with_cr(
            model,
            input_dof=input_dof_r,
            output_dof=output_dof_r,
            target_output_stroke_mm=target_output_stroke_mm,
            base_loads=base_loads_r,
            fixed_dofs=fixed_dofs_r,
            n_steps=n_steps,
        )

        # 4d. Sample per-element stresses at EVERY trajectory step.
        n_traj = len(cr.trajectory)
        samples_per_step: list[list[ElementStressSample]] = []
        for step_idx in range(n_traj):
            samples = sample_element_stresses(model, cr, step_idx)
            samples_per_step.append(samples)

        # 4e. Find global-peak step.
        global_peak_step_idx = _find_global_peak_step(samples_per_step)
        final_step_idx = n_traj - 1

        # 4f. Aggregate distributions at both states.
        final_samples = samples_per_step[final_step_idx]
        peak_samples = samples_per_step[global_peak_step_idx]

        final_step_blob = aggregate_stress_distribution(
            final_samples, vol_frac_thresholds_mpa=_vol_frac_thresholds
        )
        global_peak_blob = aggregate_stress_distribution(
            peak_samples, vol_frac_thresholds_mpa=_vol_frac_thresholds
        )

        # 4g. Localization: element with highest stress at the global-peak step.
        localization = _build_localization(peak_samples, global_peak_step_idx)

        # 4h. Convergence vs previous level.
        converged_vs_prev: Optional[bool]
        if level_idx == 0:
            converged_vs_prev = None
        else:
            prev_level = per_level_results[-1]
            curr_mock = StressDiagnosticPerLevel(
                n_seg=n_seg,
                final_step=final_step_blob,
                global_peak_step=global_peak_blob,
                localization=localization,
                converged_relative_to_previous=None,
                wall_time_s=0.0,
            )
            converged_vs_prev = _is_converged(prev_level, curr_mock, convergence_threshold)

        wall_time_s = time.perf_counter() - t0

        # 4h.5 Day 56: per-level finite-stroke ratio + sign_ok from the
        # CR trajectory we already have. Cheap (no extra solve).
        signed_ratio, ratio_mag, sign_ok = _compute_finite_transform_metrics(
            model, cr, input_dof=input_dof_r, output_dof=output_dof_r,
        )

        per_level_results.append(
            StressDiagnosticPerLevel(
                n_seg=n_seg,
                final_step=final_step_blob,
                global_peak_step=global_peak_blob,
                localization=localization,
                converged_relative_to_previous=converged_vs_prev,
                wall_time_s=wall_time_s,
                finite_transform_signed_ratio=signed_ratio,
                finite_transform_ratio=ratio_mag,
                finite_transform_sign_ok=sign_ok,
            )
        )

        # 4i. Conditional n_seg=8 trigger: check if the last two levels
        #     (typically n_seg=2 vs n_seg=4) failed to converge.
        if (
            n_seg_conditional is not None
            and level_idx == len(levels_to_run) - 1  # just finished the last explicit level
            and len(per_level_results) >= 2
            and _should_run_n_seg_8(
                per_level_results[-2],
                per_level_results[-1],
                convergence_threshold,
            )
            and n_seg_conditional not in levels_to_run  # don't double-add
        ):
            levels_to_run.append(n_seg_conditional)

    # ------------------------------------------------------------------
    # 5. Convergence verdict.
    # ------------------------------------------------------------------
    convergence_verdict = _compute_convergence_verdict(per_level_results)

    # ------------------------------------------------------------------
    # 6. Solver constants record.
    # ------------------------------------------------------------------
    solver_constants = {
        "n_steps": n_steps,
        "n_seg_levels_run": [lvl.n_seg for lvl in per_level_results],
        "tol_rel": float(SOLVER_CONSTANTS["tol_rel"]),
        "tol_abs": float(SOLVER_CONSTANTS["tol_abs"]),
        "max_iter": int(SOLVER_CONSTANTS["max_iter"]),
        "line_search_max_backtrack": int(SOLVER_CONSTANTS["line_search_max_backtrack"]),
        "convergence_threshold": convergence_threshold,
    }

    overall_wall_time_s = time.perf_counter() - overall_t0

    return StressDiagnosticResult(
        candidate_metadata=candidate_metadata,
        compiled_geometry_summary=compiled_geometry_summary,
        spec_summary=spec_summary,
        solver_constants=solver_constants,
        per_level_results=per_level_results,
        convergence_verdict=convergence_verdict,
        overall_wall_time_s=overall_wall_time_s,
    )
