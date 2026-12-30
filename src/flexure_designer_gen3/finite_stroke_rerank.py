"""Day 37 (#231) — finite-stroke re-ranking layer above NSGA-II.

Per Day 36 reviewer Finding 1 + user-authorized 2026-05-08 directive:

The linear-FEA top-level signed_ratio at small load is a 5.4× scoring
blindspot for lever-bearing composites. NSGA-II's per-candidate evaluation
uses linear FEA, so the canonical lever_then_lever seed (+15.42 finite
stroke / +2.84 linear FEA) is Pareto-eliminated by random small-arm
neighbours that score better at linear FEA but produce a worse finite-
stroke result. Bigger compute on the existing scorer would just converge
faster onto the wrong basin.

This module sits ABOVE the NSGA-II inner loop. It composes a candidate
pool from three sources:

1. Top-K-per-family by linear-FEA Pareto rank, drawn from the same
   :data:`flexure_designer_gen3.nonlinear_verify._PARETO_ELIGIBLE_VERDICTS`
   set used by :func:`select_for_verify`. Within each family, the
   ``top_k_per_family`` entries with the lowest ``kinematic_quality`` are
   taken, breaking ties by candidate_id for deterministic output.
2. **Canonical seeds.** For each enabled family in
   :data:`flexure_designer_gen3.wli_v0.WLI_V0_ENABLED_COMPOSITES`, the
   canonical synthetic candidate built by ``build_composite_candidate``.
   These do NOT live in the archive — they exist only to discharge the
   "did the seed beat the production picks at finite stroke?" question.
3. **User-selected ``extra_seed_candidates``.** Optional list of
   candidate_ids from the archive that the user wants to force into the
   pool regardless of selection policy.

Each pool member is then evaluated with
:func:`flexure_designer_gen3.nonlinear_finite_stroke.verify_finite_stroke`
(or has a cached nonlinear_* result reused if present in the archive
entry's ``raw_metrics``). Candidates with NaN finite_transform_ratio
(failed verification) are kept in ``pool_entries`` but excluded from
``ranked``. The ``ranked`` tuple is sorted ascending by

    closeness_to_target = abs(ratio - target_ratio) / target_ratio

so the candidate whose finite-stroke ratio is closest to the spec target
appears first.

Q37a sign-mismatch filter
-------------------------
The top-K-per-family bucket honours the same sign-mismatch filter as
:func:`select_for_verify`. Pass
``include_sign_mismatched_families=True`` to bypass it for diagnostic /
research runs. The filter applies to:

* the top-K-per-family bucket (a guaranteed sign-fail family is excluded);
* the canonical-seed bucket (same logic);
* the extra_user_seed bucket (opt-out: explicit user choice overrides
  the filter when ``include_sign_mismatched_families=True`` is also set
  -- otherwise a user-supplied id from a sign-mismatched family is
  filtered out, matching the rest of the pipeline).

Q35 rotation diagnostic interaction
-----------------------------------
Each entry surfaces ``max_abs_element_rotation_rad`` and
``max_abs_element_rotation_warn`` so callers can flag candidates whose
solver state approached wrap-pi territory. The flag is diagnostic-only;
no entry is rejected or deprioritised based on it.

Composition with verify_top_n
-----------------------------
This module does NOT replace :func:`verify_top_n`; it composes with it.
A typical run will call ``verify_top_n`` first (to populate the archive's
selected candidates with ``nonlinear_*`` metrics), then call
``finite_stroke_rerank`` to widen the comparison set and provide a
finite-stroke-truth-driven leaderboard. The cached-result reuse path
ensures no duplicate evaluation cost on the candidates ``verify_top_n``
already covered.
"""
from __future__ import annotations

import dataclasses
from flexure_designer._json_strict import dumps_strict
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict
from flexure_designer_gen3.families import (
    build_composite_candidate,
    top_level_sign_for_family,
)
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_finite_stroke import (
    FiniteStrokeResult,
    verify_finite_stroke,
)
from flexure_designer_gen3.nonlinear_verify import (
    _PARETO_ELIGIBLE_VERDICTS,
    _is_sign_mismatched,
    _spec_top_level_sign,
)
from flexure_designer_gen3.spec import FlexureProblemSpec
from flexure_designer_gen3.wli_v0 import WLI_V0_ENABLED_COMPOSITES


__all__ = [
    "FiniteStrokeRerankEntry",
    "FiniteStrokeRerankResult",
    "finite_stroke_rerank",
]


_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FiniteStrokeRerankEntry:
    """One candidate's finite-stroke re-rank record.

    All fields are JSON-friendly. NaN floats are serialized as ``None``
    by :meth:`FiniteStrokeRerankResult.to_dict`.
    """

    candidate_id: str
    family: str
    source: str  # "pareto_top_k" / "canonical_seed" / "extra_user_seed"
    finite_transform_ratio: float
    finite_transform_signed_ratio: float
    finite_transform_sign_ok: Optional[bool]
    closeness_to_target: float
    max_abs_element_rotation_rad: float
    max_abs_element_rotation_warn: bool
    arc_error_to_stroke_ratio: float
    stress_proxy_mpa: float
    converged: bool
    failure_reason: Optional[str]
    cached: bool
    # Q42 (2026-05-09): in-plane bending stress proxy field. Default NaN for
    # backward-compat when loading pre-Q42 cached archive entries.
    bending_stress_proxy_in_plane_mpa: float = float("nan")
    # Unwrapped Q35 diagnostics (Day 38/39 reviewer Finding 1, 2026-05-08).
    # Pass-through from FiniteStrokeResult / cached nonlinear_* metrics. No
    # additional ``_warn`` is emitted -- these are surfaced as parallel
    # rad / element_id / step triples per the convention from #232.
    max_abs_unwrapped_chord_rotation_rad: Optional[float] = None
    max_abs_unwrapped_chord_rotation_element_id: Optional[str] = None
    max_abs_unwrapped_chord_rotation_step: Optional[int] = None
    max_abs_unwrapped_theta_bar_rad: Optional[float] = None
    max_abs_unwrapped_theta_bar_element_id: Optional[str] = None
    max_abs_unwrapped_theta_bar_step: Optional[int] = None
    # Q46 Track-B-aware rerank pool source (2026-05-09).
    # One of: "canonical_seed", "kinematic_quality_top_k",
    #         "structural_risk_top_k_above_gate", "near_target_top_k_per_family",
    #         "both", "all", "extra_user_seed".
    # Default "kinematic_quality_top_k" for backward compat with pre-Q46 entries.
    pool_source: str = "kinematic_quality_top_k"


@dataclass(frozen=True)
class FiniteStrokeRerankResult:
    """Aggregate output of :func:`finite_stroke_rerank`.

    ``ranked`` is the **sign-strict primary leaderboard**: candidates with
    ``finite_transform_sign_ok=True`` rank ahead of ``sign_ok in (False,
    None)``; within each sign-group they sort ascending by
    ``closeness_to_target``. NaN-ratio candidates (failed verification)
    are excluded. Pinned by Day 37 reviewer Finding 1 (2026-05-08): the
    WLI same-direction sign is part of the contract, so a sign-failing
    mechanism must not appear above a sign-correct one in the headline
    view.

    ``ranked_magnitude_only`` is the **secondary diagnostic view**: same
    pool, sorted by magnitude closeness only (the legacy ordering).
    Useful for research / breadth analysis; do not surface as the
    production leaderboard.

    ``ranked_track_b_stress`` is the **Track B stress leaderboard**: all
    entries with ``pool_source`` in
    ``{"structural_risk_top_k_above_gate", "both"}`` and a non-NaN
    ``bending_stress_proxy_in_plane_mpa``, sorted ASCENDING by stress.
    Empty tuple when no Track B pool entries exist.

    ``ranked_track_b_near_target_subyield`` is the sub-yield near-target
    subset of the Track B leaderboard: entries where
    ``finite_transform_sign_ok=True``,
    ``finite_transform_signed_ratio`` ∈ [+70, +130], and
    ``bending_stress_proxy_in_plane_mpa < target_yield_mpa``.

    ``track_b_summary`` provides high-level archive-level Track B stats.

    ``pool_entries`` carries every candidate that was attempted, NaN or
    not, so callers can audit the full evaluation set. ``pool_summary``
    aggregates the source counts.
    """

    ranked: tuple[FiniteStrokeRerankEntry, ...]
    ranked_magnitude_only: tuple[FiniteStrokeRerankEntry, ...]
    pool_entries: tuple[FiniteStrokeRerankEntry, ...]
    pool_summary: dict
    target_ratio: float
    n_finite_stroke_runs: int
    # Track B leaderboards (Day 44 reviewer F1, 2026-05-09).
    ranked_track_b_stress: tuple[FiniteStrokeRerankEntry, ...] = field(
        default_factory=tuple
    )
    ranked_track_b_near_target_subyield: tuple[FiniteStrokeRerankEntry, ...] = field(
        default_factory=tuple
    )
    track_b_summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        def _safe(v):
            if isinstance(v, float):
                if np.isnan(v) or np.isinf(v):
                    return None
            return v

        def _entry_dict(e: FiniteStrokeRerankEntry) -> dict:
            d = asdict(e)
            for k, v in list(d.items()):
                d[k] = _safe(v)
            return d

        return {
            "ranked": [_entry_dict(e) for e in self.ranked],
            "ranked_magnitude_only": [
                _entry_dict(e) for e in self.ranked_magnitude_only
            ],
            "ranked_track_b_stress": [
                _entry_dict(e) for e in self.ranked_track_b_stress
            ],
            "ranked_track_b_near_target_subyield": [
                _entry_dict(e) for e in self.ranked_track_b_near_target_subyield
            ],
            "track_b_summary": dict(self.track_b_summary),
            "pool_entries": [_entry_dict(e) for e in self.pool_entries],
            "pool_summary": dict(self.pool_summary),
            "target_ratio": float(self.target_ratio),
            "n_finite_stroke_runs": int(self.n_finite_stroke_runs),
        }


# ---------------------------------------------------------------------------
# Pool composition
# ---------------------------------------------------------------------------


def _entry_kq(entry: ArchiveEntry) -> float:
    v = entry.composite_objectives.get("kinematic_quality")
    return float("inf") if v is None else float(v)


def _entry_srs(entry: ArchiveEntry) -> float:
    """Return structural_risk_surrogate for sorting (ascending = lower risk first)."""
    v = entry.composite_objectives.get("structural_risk_surrogate")
    return float("inf") if v is None else float(v)


def _has_stress_scorer_payload(entry: ArchiveEntry) -> bool:
    """True iff this archive entry carries Track B stress scorer data.

    Uses ``composite_objectives.structural_risk_surrogate_gate_passed`` which
    is set by the Track B scorer in ``search.py``. Pre-Q46-α archives have no
    such field → returns False, giving empty Track B pool and byte-identical
    rerank for old archives.
    """
    return entry.composite_objectives.get(
        "structural_risk_surrogate_gate_passed"
    ) is not None


def _stress_scorer_gate_passed(entry: ArchiveEntry) -> bool:
    """True iff this entry passed the Q46 α amplification gate."""
    return bool(
        entry.composite_objectives.get("structural_risk_surrogate_gate_passed")
    )


def _stress_scorer_in_plane_mpa(entry: ArchiveEntry) -> Optional[float]:
    """Return the in-plane bending stress proxy (MPa) from surrogate data, or None."""
    v = entry.raw_metrics.get("surrogate_bending_stress_proxy_in_plane_mpa")
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _select_top_k_per_family(
    archive: PareteArchive,
    *,
    top_k_per_family: int,
    spec_sign: Optional[str],
    include_sign_mismatched_families: bool,
) -> list[ArchiveEntry]:
    """Group archive entries by family_id, then pick top-K by kq within each
    family from the Pareto-eligible verdict set.

    The Pareto-eligible filter uses the same set as
    :func:`flexure_designer_gen3.nonlinear_verify.select_for_verify` so
    triage / geometry-rejected entries (sentinel kq values) never appear
    in the rerank pool.
    """
    if top_k_per_family <= 0:
        return []
    by_family: dict[str, list[ArchiveEntry]] = {}
    for e in archive.entries:
        if e.verdict not in _PARETO_ELIGIBLE_VERDICTS:
            continue
        if not e.composite_objectives:
            continue
        if "kinematic_quality" not in e.composite_objectives:
            continue
        if not include_sign_mismatched_families and _is_sign_mismatched(
            e, spec_sign
        ):
            continue
        by_family.setdefault(e.family_id, []).append(e)
    selected: list[ArchiveEntry] = []
    for fam, entries in by_family.items():
        entries_sorted = sorted(
            entries, key=lambda e: (_entry_kq(e), e.candidate_id)
        )
        selected.extend(entries_sorted[:top_k_per_family])
    return selected


def _select_top_k_structural_risk_above_gate_per_family(
    archive: PareteArchive,
    *,
    top_k_per_family: int,
    spec_sign: Optional[str],
    include_sign_mismatched_families: bool,
) -> list[ArchiveEntry]:
    """Track-B-aware pool source.

    For each family, selects top-K candidates that:

    - Have a stress scorer payload (``structural_risk_surrogate_gate_passed``
      present in ``composite_objectives``).
    - Passed the Q46 α amplification gate
      (``structural_risk_surrogate_gate_passed == True``).
    - Have a non-None in-plane bending stress proxy
      (``raw_metrics.surrogate_bending_stress_proxy_in_plane_mpa``).

    Sorted ascending by ``structural_risk_surrogate`` (lower = less risk).

    Returns an empty list when the archive has NO stress scorer payloads
    (pre-Q46-α runs) — guaranteeing byte-identical rerank output for old
    archives (no behavior change when Track B data is absent).
    """
    if top_k_per_family <= 0:
        return []
    by_family: dict[str, list[ArchiveEntry]] = {}
    for e in archive.entries:
        if not e.composite_objectives:
            continue
        if not _has_stress_scorer_payload(e):
            continue
        if not _stress_scorer_gate_passed(e):
            continue
        if _stress_scorer_in_plane_mpa(e) is None:
            continue
        if not include_sign_mismatched_families and _is_sign_mismatched(
            e, spec_sign
        ):
            continue
        by_family.setdefault(e.family_id, []).append(e)
    selected: list[ArchiveEntry] = []
    for fam, entries in by_family.items():
        entries_sorted = sorted(
            entries, key=lambda e: (_entry_srs(e), e.candidate_id)
        )
        selected.extend(entries_sorted[:top_k_per_family])
    return selected


def _select_near_target_top_k_per_family(
    archive: PareteArchive,
    *,
    top_k_per_family: int,
    spec_sign: Optional[str],
    include_sign_mismatched_families: bool,
    near_target_lo: float = 70.0,
    near_target_hi: float = 130.0,
    target_ratio: float = 100.0,
    target_yield_mpa: float = 1200.0,
) -> list[ArchiveEntry]:
    """Near-target-band pool source (Day 46 reviewer Finding 1, 2026-05-09).

    For each family, selects top-K candidates that:

    - Have a stress scorer payload (``structural_risk_surrogate_gate_passed``
      present in ``composite_objectives``).
    - Passed the Q46 α amplification gate
      (``structural_risk_surrogate_gate_passed == True``).
    - Have ``stress_scorer_signed_ratio`` in [near_target_lo, near_target_hi].
    - Have ``surrogate_bending_stress_proxy_in_plane_mpa < target_yield_mpa``
      (sub-yield).
    - Have a non-None ``stress_scorer_signed_ratio`` value (not None / NaN).

    Sorted ascending by closeness to target_ratio:
        ``abs(signed_ratio - target_ratio) / target_ratio``
    (closest-to-target first).

    This pool source ensures that near-target, sub-yield, sign-correct archive
    winners surface in ``ranked_track_b_near_target_subyield`` even when the
    low-stress ``structural_risk_top_k_above_gate`` pool does not select them
    (as those candidates tend to cluster at lower signed_ratio values).

    Returns an empty list when no near-target, sub-yield, gate-passed entries
    exist — guaranteeing backward compatibility for pre-Q46-α archives.
    """
    if top_k_per_family <= 0:
        return []
    by_family: dict[str, list[tuple[float, ArchiveEntry]]] = {}
    for e in archive.entries:
        if not e.composite_objectives:
            continue
        if not _has_stress_scorer_payload(e):
            continue
        if not _stress_scorer_gate_passed(e):
            continue
        if not include_sign_mismatched_families and _is_sign_mismatched(
            e, spec_sign
        ):
            continue
        # Read signed_ratio from raw_metrics.
        sr_raw = e.raw_metrics.get("stress_scorer_signed_ratio")
        if sr_raw is None:
            continue
        try:
            sr_f = float(sr_raw)
        except (TypeError, ValueError):
            continue
        import math
        if math.isnan(sr_f):
            continue
        # Band filter.
        if not (near_target_lo <= sr_f <= near_target_hi):
            continue
        # Sub-yield filter.
        ip_raw = e.raw_metrics.get("surrogate_bending_stress_proxy_in_plane_mpa")
        if ip_raw is None:
            continue
        try:
            ip_f = float(ip_raw)
        except (TypeError, ValueError):
            continue
        if math.isnan(ip_f) or ip_f >= target_yield_mpa:
            continue
        # Compute closeness to target_ratio.
        if target_ratio <= 0.0:
            closeness = float("inf")
        else:
            closeness = abs(sr_f - target_ratio) / target_ratio
        by_family.setdefault(e.family_id, []).append((closeness, e))

    selected: list[ArchiveEntry] = []
    for fam, pairs in by_family.items():
        pairs_sorted = sorted(pairs, key=lambda p: (p[0], p[1].candidate_id))
        selected.extend(e for _, e in pairs_sorted[:top_k_per_family])
    return selected


# ---------------------------------------------------------------------------
# Cached-metric reuse
# ---------------------------------------------------------------------------


def _maybe_reuse_cached_metrics(
    entry: ArchiveEntry,
) -> Optional[dict]:
    """Return a dict of nonlinear_* metrics if the archive entry already has
    a finite-stroke result attached, else None.

    The cache hit must include a non-None converged + ratio pair; partial
    entries (compile-failure rows whose metrics dict is empty / sentinel)
    are treated as cache miss and re-evaluated.
    """
    raw = entry.raw_metrics
    if not raw:
        return None
    if raw.get("nonlinear_reached") != 1:
        return None
    if raw.get("nonlinear_source") not in ("verified", "polish_rejected"):
        return None
    namespace = (
        "nonlinear"
        if raw.get("nonlinear_source") == "verified"
        else "nonlinear_polish_rejected"
    )
    ratio_key = f"{namespace}_transform_input_to_output_ratio"
    if ratio_key not in raw:
        return None
    return {
        "ratio": raw.get(ratio_key),
        "signed_ratio": raw.get(
            f"{namespace}_transform_input_to_output_signed_ratio"
        ),
        "sign_ok": raw.get(f"{namespace}_transform_input_to_output_sign_ok"),
        "arc_error_to_stroke_ratio": raw.get(
            f"{namespace}_arc_error_to_stroke_ratio"
        ),
        "stress_proxy_mpa": raw.get(f"{namespace}_stress_proxy_mpa"),
        "bending_stress_proxy_in_plane_mpa": raw.get(
            f"{namespace}_bending_stress_proxy_in_plane_mpa"
        ),
        "converged": bool(raw.get(f"{namespace}_converged", False)),
        "failure_reason": raw.get("nonlinear_failure_reason"),
        "max_abs_element_rotation_rad": raw.get(
            f"{namespace}_max_abs_element_rotation_rad", 0.0
        ),
        "max_abs_element_rotation_warn": bool(
            raw.get(f"{namespace}_max_abs_element_rotation_warn", False)
        ),
        # Unwrapped Q35 diagnostics (Day 38/39 reviewer Finding 1).
        # Source key naming matches nonlinear_verify.py: each emits a
        # parallel rad / element_id / step triple under {namespace}_*.
        "max_abs_unwrapped_chord_rotation_rad": raw.get(
            f"{namespace}_max_abs_unwrapped_chord_rotation_rad"
        ),
        "max_abs_unwrapped_chord_rotation_element_id": raw.get(
            f"{namespace}_max_abs_unwrapped_chord_rotation_element_id"
        ),
        "max_abs_unwrapped_chord_rotation_step": raw.get(
            f"{namespace}_max_abs_unwrapped_chord_rotation_step"
        ),
        "max_abs_unwrapped_theta_bar_rad": raw.get(
            f"{namespace}_max_abs_unwrapped_theta_bar_rad"
        ),
        "max_abs_unwrapped_theta_bar_element_id": raw.get(
            f"{namespace}_max_abs_unwrapped_theta_bar_element_id"
        ),
        "max_abs_unwrapped_theta_bar_step": raw.get(
            f"{namespace}_max_abs_unwrapped_theta_bar_step"
        ),
    }


# ---------------------------------------------------------------------------
# Per-candidate finite-stroke evaluation (reused across sources)
# ---------------------------------------------------------------------------


def _resolve_input_output_dofs(model, spec: FlexureProblemSpec):
    dof_map = {"x": 0, "y": 1, "theta": 2}
    mt = spec.motion_transforms[0]
    return (
        (model.input_port, dof_map.get(mt.input_dof, 1)),
        (model.output_port, dof_map.get(mt.output_dof, 1)),
    )


def _resolve_loads_and_fixed(model, input_dof):
    in_node, in_idx = input_dof
    load_vec = [0.0, 0.0, 0.0]
    load_vec[in_idx] = 1.0
    base_loads = {in_node: tuple(load_vec)}
    fixed: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            fixed.extend([(node.name, 0), (node.name, 1), (node.name, 2)])
    return base_loads, fixed


def _evaluate_candidate_finite_stroke(
    spec: FlexureProblemSpec,
    candidate_id: str,
    family: str,
    source: str,
    run_dir: Optional[Path],
    *,
    architecture_path: Optional[Path] = None,
    canonical_for_family: Optional[str] = None,
    n_steps: Optional[int] = None,
) -> tuple[Optional[FiniteStrokeResult], Optional[str]]:
    """Compile + run :func:`verify_finite_stroke` on a candidate or seed.

    Returns ``(result, failure_reason)``. On success ``failure_reason`` is
    None. On compile or verifier failure ``result`` is None and
    ``failure_reason`` carries the explanatory string. The caller decides
    how to record this in the rerank entry.

    Two paths:

    * ``architecture_path`` is set: compile the persisted candidate JSON.
      Used by Pareto-top-K and extra-user-seed sources.
    * ``canonical_for_family`` is set: build the synthetic seed via
      :func:`build_composite_candidate`. Used by the canonical-seed
      source.
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.search import _load_architecture_candidate

    try:
        if canonical_for_family is not None:
            candidate = build_composite_candidate(
                canonical_for_family, spec=spec
            )
        elif architecture_path is not None:
            candidate = _load_architecture_candidate(architecture_path)
        else:
            return None, "no architecture source supplied"
    except Exception as exc:
        return None, f"architecture load failed: {exc}"

    try:
        compiled = compile_candidate(spec, candidate)
    except Exception as exc:
        return None, f"compile failed: {exc}"

    try:
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    except Exception as exc:
        return None, f"nonlinear compile failed: {exc}"

    in_dof, out_dof = _resolve_input_output_dofs(model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(model, in_dof)
    target_output_stroke_mm = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets
        else 0.01
    )
    try:
        fs = verify_finite_stroke(
            model,
            input_dof=in_dof,
            output_dof=out_dof,
            target_output_stroke_mm=target_output_stroke_mm,
            base_loads=base_loads,
            fixed_dofs=fixed_dofs,
            n_steps=n_steps,
        )
    except Exception as exc:
        return None, f"verify_finite_stroke raised: {exc}"
    return fs, None


def _entry_from_finite_stroke(
    *,
    candidate_id: str,
    family: str,
    source: str,
    fs: Optional[FiniteStrokeResult],
    failure_reason: Optional[str],
    target_ratio: float,
    cached: bool,
) -> FiniteStrokeRerankEntry:
    if fs is None:
        return FiniteStrokeRerankEntry(
            candidate_id=candidate_id,
            family=family,
            source=source,
            finite_transform_ratio=float("nan"),
            finite_transform_signed_ratio=float("nan"),
            finite_transform_sign_ok=None,
            closeness_to_target=float("nan"),
            max_abs_element_rotation_rad=0.0,
            max_abs_element_rotation_warn=False,
            arc_error_to_stroke_ratio=float("nan"),
            stress_proxy_mpa=float("nan"),
            converged=False,
            failure_reason=failure_reason,
            cached=cached,
            bending_stress_proxy_in_plane_mpa=float("nan"),
            max_abs_unwrapped_chord_rotation_rad=None,
            max_abs_unwrapped_chord_rotation_element_id=None,
            max_abs_unwrapped_chord_rotation_step=None,
            max_abs_unwrapped_theta_bar_rad=None,
            max_abs_unwrapped_theta_bar_element_id=None,
            max_abs_unwrapped_theta_bar_step=None,
        )
    ratio = float(fs.finite_transform_ratio)
    if np.isnan(ratio) or target_ratio <= 0.0:
        closeness = float("nan")
    else:
        closeness = abs(ratio - target_ratio) / target_ratio
    return FiniteStrokeRerankEntry(
        candidate_id=candidate_id,
        family=family,
        source=source,
        finite_transform_ratio=ratio,
        finite_transform_signed_ratio=float(fs.finite_transform_signed_ratio),
        finite_transform_sign_ok=fs.finite_transform_sign_ok,
        closeness_to_target=closeness,
        max_abs_element_rotation_rad=float(fs.max_abs_element_rotation_rad),
        max_abs_element_rotation_warn=bool(fs.max_abs_element_rotation_warn),
        arc_error_to_stroke_ratio=float(fs.arc_error_to_stroke_ratio),
        stress_proxy_mpa=float(fs.stress_proxy_mpa),
        converged=bool(fs.converged),
        failure_reason=fs.failure_reason if not fs.converged else None,
        cached=cached,
        bending_stress_proxy_in_plane_mpa=float(
            getattr(fs, "bending_stress_proxy_in_plane_mpa", float("nan"))
        ),
        max_abs_unwrapped_chord_rotation_rad=float(
            fs.max_abs_unwrapped_chord_rotation_rad
        ),
        max_abs_unwrapped_chord_rotation_element_id=str(
            fs.max_abs_unwrapped_chord_rotation_element_id
        ),
        max_abs_unwrapped_chord_rotation_step=int(
            fs.max_abs_unwrapped_chord_rotation_step
        ),
        max_abs_unwrapped_theta_bar_rad=float(
            fs.max_abs_unwrapped_theta_bar_rad
        ),
        max_abs_unwrapped_theta_bar_element_id=str(
            fs.max_abs_unwrapped_theta_bar_element_id
        ),
        max_abs_unwrapped_theta_bar_step=int(
            fs.max_abs_unwrapped_theta_bar_step
        ),
    )


def _entry_from_cached(
    *,
    candidate_id: str,
    family: str,
    source: str,
    cached: dict,
    target_ratio: float,
) -> FiniteStrokeRerankEntry:
    ratio_raw = cached.get("ratio")
    if ratio_raw is None:
        ratio = float("nan")
    else:
        try:
            ratio = float(ratio_raw)
        except (TypeError, ValueError):
            ratio = float("nan")
    if np.isnan(ratio) or target_ratio <= 0.0:
        closeness = float("nan")
    else:
        closeness = abs(ratio - target_ratio) / target_ratio

    def _f(key: str) -> float:
        v = cached.get(key)
        if v is None:
            return float("nan")
        try:
            return float(v)
        except (TypeError, ValueError):
            return float("nan")

    signed = cached.get("signed_ratio")
    if signed is None:
        signed_v = float("nan")
    else:
        try:
            signed_v = float(signed)
        except (TypeError, ValueError):
            signed_v = float("nan")

    def _opt_float(key: str) -> Optional[float]:
        v = cached.get(key)
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def _opt_int(key: str) -> Optional[int]:
        v = cached.get(key)
        if v is None:
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _opt_str(key: str) -> Optional[str]:
        v = cached.get(key)
        if v is None:
            return None
        return str(v)

    return FiniteStrokeRerankEntry(
        candidate_id=candidate_id,
        family=family,
        source=source,
        finite_transform_ratio=ratio,
        finite_transform_signed_ratio=signed_v,
        finite_transform_sign_ok=cached.get("sign_ok"),
        closeness_to_target=closeness,
        max_abs_element_rotation_rad=_f("max_abs_element_rotation_rad"),
        max_abs_element_rotation_warn=bool(
            cached.get("max_abs_element_rotation_warn", False)
        ),
        arc_error_to_stroke_ratio=_f("arc_error_to_stroke_ratio"),
        stress_proxy_mpa=_f("stress_proxy_mpa"),
        converged=bool(cached.get("converged", False)),
        failure_reason=cached.get("failure_reason"),
        cached=True,
        bending_stress_proxy_in_plane_mpa=_f("bending_stress_proxy_in_plane_mpa"),
        max_abs_unwrapped_chord_rotation_rad=_opt_float(
            "max_abs_unwrapped_chord_rotation_rad"
        ),
        max_abs_unwrapped_chord_rotation_element_id=_opt_str(
            "max_abs_unwrapped_chord_rotation_element_id"
        ),
        max_abs_unwrapped_chord_rotation_step=_opt_int(
            "max_abs_unwrapped_chord_rotation_step"
        ),
        max_abs_unwrapped_theta_bar_rad=_opt_float(
            "max_abs_unwrapped_theta_bar_rad"
        ),
        max_abs_unwrapped_theta_bar_element_id=_opt_str(
            "max_abs_unwrapped_theta_bar_element_id"
        ),
        max_abs_unwrapped_theta_bar_step=_opt_int(
            "max_abs_unwrapped_theta_bar_step"
        ),
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def finite_stroke_rerank(
    archive: PareteArchive,
    spec: FlexureProblemSpec,
    *,
    top_k_per_family: int = 2,
    include_canonical_seeds: bool = True,
    extra_seed_candidates: Optional[Sequence[str]] = None,
    run_dir: Optional[Path] = None,
    write_artifact: bool = True,
    include_sign_mismatched_families: bool = False,
    n_steps: Optional[int] = None,
    target_yield_mpa: float = 1200.0,
    stress_gate_ratio_floor: float = 50.0,
    stress_gate_penalty: float = 100.0,
) -> FiniteStrokeRerankResult:
    """Run finite-stroke re-ranking over a wider candidate pool.

    Parameters
    ----------
    archive
        Already-evaluated Gen 3 production archive (post-search,
        post-polish, post-verify_top_n is fine and recommended so cached
        nonlinear_* metrics are reused).
    spec
        Spec used for compilation, target-ratio extraction, and (for
        Q37a) sign-mismatch filtering.
    top_k_per_family
        Number of Pareto-eligible per-family candidates to pull, sorted
        ascending by ``kinematic_quality``. Default 2 for the API; the
        ``run_gen3_wli_v0`` driver overrides this to 10 for WLI v0
        research runs (Day 38/39 reviewer Finding 2, 2026-05-08). API
        consumers calling this function directly keep the conservative
        pool unless they pass ``top_k_per_family=10`` explicitly.
    include_canonical_seeds
        If True (default), build canonical synthetic candidates for each
        family in :data:`WLI_V0_ENABLED_COMPOSITES` and add them to the
        pool with ``source="canonical_seed"``. These do not live in the
        archive.
    extra_seed_candidates
        Optional list of archive ``candidate_id`` strings the user
        wants to force into the pool with ``source="extra_user_seed"``.
        Subject to the same sign-mismatch filter as the other buckets
        unless ``include_sign_mismatched_families=True``.
    run_dir
        Directory to read per-candidate ``architecture.json`` from
        (uses ``ArchiveEntry.candidate_dir`` as the relative path).
        Required for any archive-sourced candidate; canonical seeds do
        not need run_dir.
    write_artifact
        If True (default), persist the result as
        ``<run_dir>/finite_stroke_rerank.json``. Requires ``run_dir``.
    include_sign_mismatched_families
        Q37a operational closure parity. False (default) excludes
        candidates whose family's declared top-level kinematic sign
        disagrees with ``spec.motion_transforms[0].sign``.
    n_steps
        Forwarded to :func:`verify_finite_stroke` for fresh runs.
        Cached entries are not re-driven so this has no effect on them.

    Returns
    -------
    FiniteStrokeRerankResult
    """
    if run_dir is not None:
        run_dir = Path(run_dir)

    if not spec.motion_transforms:
        raise ValueError(
            "finite_stroke_rerank requires spec.motion_transforms to "
            "declare at least one transform"
        )
    target_ratio = float(spec.motion_transforms[0].ratio_input_to_output)
    spec_sign = _spec_top_level_sign(spec)

    # ---- Build pool ----------------------------------------------------
    pool_entries_meta: list[dict] = []  # plain dicts so we can build entries last
    seen_ids: set[str] = set()
    # Track which pool_source bucket(s) each candidate_id came from, to support
    # dedupe-with-"both" labeling when a candidate appears in multiple buckets.
    id_to_pool_source: dict[str, str] = {}

    # Bucket 1: top-K per family by Pareto-eligible kq (Track A pool).
    pareto_picks = _select_top_k_per_family(
        archive,
        top_k_per_family=top_k_per_family,
        spec_sign=spec_sign,
        include_sign_mismatched_families=include_sign_mismatched_families,
    )
    for entry in pareto_picks:
        cid = entry.candidate_id
        id_to_pool_source[cid] = "kinematic_quality_top_k"
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        pool_entries_meta.append({
            "candidate_id": cid,
            "family": entry.family_id,
            "source": "pareto_top_k",
            "pool_source": "kinematic_quality_top_k",
            "archive_entry": entry,
        })

    # Bucket 1b: top-K per family by structural_risk_surrogate above gate
    # (Track B pool — active only when archive has stress scorer payloads).
    # Pre-Q46-α archives have no structural_risk_surrogate_gate_passed →
    # _select_top_k_structural_risk_above_gate_per_family returns [] →
    # no behavior change for old archives.
    srs_picks = _select_top_k_structural_risk_above_gate_per_family(
        archive,
        top_k_per_family=top_k_per_family,
        spec_sign=spec_sign,
        include_sign_mismatched_families=include_sign_mismatched_families,
    )
    for entry in srs_picks:
        cid = entry.candidate_id
        if cid in seen_ids:
            # Already in kinematic_quality bucket → upgrade pool_source to "both".
            # Patch the existing meta entry.
            for m in pool_entries_meta:
                if m["candidate_id"] == cid:
                    m["pool_source"] = "both"
                    break
            id_to_pool_source[cid] = "both"
        else:
            seen_ids.add(cid)
            id_to_pool_source[cid] = "structural_risk_top_k_above_gate"
            pool_entries_meta.append({
                "candidate_id": cid,
                "family": entry.family_id,
                "source": "pareto_top_k",
                "pool_source": "structural_risk_top_k_above_gate",
                "archive_entry": entry,
            })

    # Bucket 1c: top-K per family by closeness to target signed_ratio, within
    # the near-target band [+70,+130] and sub-yield (Day 46 reviewer Finding 1).
    # This ensures that near-target, sub-yield archive winners surface in
    # ranked_track_b_near_target_subyield even when the low-stress SRS pool
    # does not select them (SRS candidates tend to cluster at lower ratios).
    # Pre-Q46-α archives → returns [] → no behavior change for old archives.
    nt_picks = _select_near_target_top_k_per_family(
        archive,
        top_k_per_family=top_k_per_family,
        spec_sign=spec_sign,
        include_sign_mismatched_families=include_sign_mismatched_families,
        target_ratio=target_ratio if target_ratio > 0.0 else 100.0,
        target_yield_mpa=target_yield_mpa,
    )
    for entry in nt_picks:
        cid = entry.candidate_id
        if cid in seen_ids:
            # Already present in one or more earlier buckets.  Upgrade label:
            # "both" → "all" (three-way overlap), anything else → "all".
            # We keep the convention: presence in near_target_top_k_per_family
            # does NOT demote a "both" label — it expands it to "all".
            current = id_to_pool_source.get(cid, "")
            if current == "both":
                new_label = "all"
            elif current in (
                "kinematic_quality_top_k",
                "structural_risk_top_k_above_gate",
            ):
                new_label = "both"
            else:
                new_label = current  # e.g. canonical_seed overlap; preserve
            for m in pool_entries_meta:
                if m["candidate_id"] == cid:
                    m["pool_source"] = new_label
                    break
            id_to_pool_source[cid] = new_label
        else:
            seen_ids.add(cid)
            id_to_pool_source[cid] = "near_target_top_k_per_family"
            pool_entries_meta.append({
                "candidate_id": cid,
                "family": entry.family_id,
                "source": "pareto_top_k",
                "pool_source": "near_target_top_k_per_family",
                "archive_entry": entry,
            })

    # Bucket 2: canonical seeds.
    if include_canonical_seeds:
        for fam in WLI_V0_ENABLED_COMPOSITES:
            if not include_sign_mismatched_families:
                fam_sign = top_level_sign_for_family(fam)
                if (
                    spec_sign is not None
                    and fam_sign is not None
                    and fam_sign != spec_sign
                ):
                    continue
            seed_cid = f"__canonical_seed__{fam}"
            if seed_cid in seen_ids:
                continue
            seen_ids.add(seed_cid)
            pool_entries_meta.append({
                "candidate_id": seed_cid,
                "family": fam,
                "source": "canonical_seed",
                "pool_source": "canonical_seed",
                "canonical_for_family": fam,
            })

    # Bucket 3: explicit user-supplied archive ids.
    if extra_seed_candidates:
        archive_by_id = {e.candidate_id: e for e in archive.entries}
        for cid in extra_seed_candidates:
            if cid in seen_ids:
                continue
            entry = archive_by_id.get(cid)
            if entry is None:
                _logger.warning(
                    "finite_stroke_rerank: extra_seed_candidate %r not in archive; skipping",
                    cid,
                )
                continue
            if not include_sign_mismatched_families and _is_sign_mismatched(
                entry, spec_sign
            ):
                _logger.warning(
                    "finite_stroke_rerank: extra_seed_candidate %r filtered by Q37a "
                    "sign-mismatch (family=%s); pass include_sign_mismatched_families=True to override",
                    cid,
                    entry.family_id,
                )
                continue
            seen_ids.add(cid)
            pool_entries_meta.append({
                "candidate_id": cid,
                "family": entry.family_id,
                "source": "extra_user_seed",
                "pool_source": "extra_user_seed",
                "archive_entry": entry,
            })

    # ---- Evaluate pool -------------------------------------------------
    pool_entries: list[FiniteStrokeRerankEntry] = []
    n_finite_stroke_runs = 0

    for meta in pool_entries_meta:
        cid = meta["candidate_id"]
        fam = meta["family"]
        source = meta["source"]
        pool_source = meta.get("pool_source", "kinematic_quality_top_k")
        archive_entry: Optional[ArchiveEntry] = meta.get("archive_entry")
        canonical_for_family: Optional[str] = meta.get("canonical_for_family")

        # Cache reuse only for archive-sourced entries.
        if archive_entry is not None:
            cached_metrics = _maybe_reuse_cached_metrics(archive_entry)
            if cached_metrics is not None:
                entry = _entry_from_cached(
                    candidate_id=cid,
                    family=fam,
                    source=source,
                    cached=cached_metrics,
                    target_ratio=target_ratio,
                )
                # Inject pool_source (frozen dataclass requires replace).
                pool_entries.append(
                    dataclasses.replace(entry, pool_source=pool_source)
                )
                continue

        # Fresh evaluation.
        architecture_path: Optional[Path] = None
        if archive_entry is not None:
            if run_dir is None or not archive_entry.candidate_dir:
                entry = _entry_from_finite_stroke(
                    candidate_id=cid,
                    family=fam,
                    source=source,
                    fs=None,
                    failure_reason=(
                        "no run_dir or candidate_dir; cannot locate "
                        "architecture.json"
                    ),
                    target_ratio=target_ratio,
                    cached=False,
                )
                pool_entries.append(
                    dataclasses.replace(entry, pool_source=pool_source)
                )
                continue
            architecture_path = (
                run_dir / archive_entry.candidate_dir / "architecture.json"
            )
            if not architecture_path.exists():
                entry = _entry_from_finite_stroke(
                    candidate_id=cid,
                    family=fam,
                    source=source,
                    fs=None,
                    failure_reason=(
                        f"architecture.json not found at {architecture_path}"
                    ),
                    target_ratio=target_ratio,
                    cached=False,
                )
                pool_entries.append(
                    dataclasses.replace(entry, pool_source=pool_source)
                )
                continue

        fs_result, failure_reason = _evaluate_candidate_finite_stroke(
            spec,
            cid,
            fam,
            source,
            run_dir,
            architecture_path=architecture_path,
            canonical_for_family=canonical_for_family,
            n_steps=n_steps,
        )
        n_finite_stroke_runs += 1
        entry = _entry_from_finite_stroke(
            candidate_id=cid,
            family=fam,
            source=source,
            fs=fs_result,
            failure_reason=failure_reason,
            target_ratio=target_ratio,
            cached=False,
        )
        pool_entries.append(
            dataclasses.replace(entry, pool_source=pool_source)
        )

    # ---- Rank -----------------------------------------------------------
    rankable = [
        e for e in pool_entries
        if not np.isnan(e.finite_transform_ratio)
        and not np.isnan(e.closeness_to_target)
    ]
    # Primary (sign-strict): True < False in Python's tuple sort, so
    # ``not sign_ok`` puts sign_ok=True candidates first; sign_ok=False AND
    # sign_ok=None (no expected-sign witness) both fall into the second
    # group. Within each group, sort ascending by magnitude closeness.
    # Pinned by Day 37 reviewer Finding 1 (2026-05-08, recommendation
    # option 1).
    ranked_primary = sorted(
        rankable,
        key=lambda e: (
            not bool(e.finite_transform_sign_ok),
            e.closeness_to_target,
            e.candidate_id,
        ),
    )
    # Secondary (magnitude-only) diagnostic view: legacy ordering.
    ranked_magnitude_only = sorted(
        rankable,
        key=lambda e: (e.closeness_to_target, e.candidate_id),
    )

    pool_summary = {
        "all": 0,
        "both": 0,
        "canonical_seed": 0,
        "extra_user_seed": 0,
        "kinematic_quality_top_k": 0,
        "near_target_top_k_per_family": 0,
        "pareto_top_k": 0,
        "structural_risk_top_k_above_gate": 0,
    }
    for e in pool_entries:
        # Legacy source key (backward compat).
        pool_summary[e.source] = pool_summary.get(e.source, 0) + 1
        # New pool_source key.
        pool_summary[e.pool_source] = pool_summary.get(e.pool_source, 0) + 1

    # ---- Track B leaderboards (Day 44 reviewer F1, 2026-05-09) ------------
    # Read target_yield_mpa, stress_gate_ratio_floor, stress_gate_penalty from
    # config if available.  The config dict is not threaded into this function
    # directly; accept defaults matching the Q46 α evaluator defaults.
    # Callers that have the config can pass it via the public keyword args.
    _target_yield_mpa = target_yield_mpa
    _stress_gate_ratio_floor = stress_gate_ratio_floor
    _stress_gate_penalty = stress_gate_penalty

    # Pool sources that carry Track B stress payload.  "all" = three-way overlap.
    _tb_pool_sources = {
        "structural_risk_top_k_above_gate",
        "near_target_top_k_per_family",
        "both",
        "all",
    }

    # ranked_track_b_stress: all above-gate pool entries with known in-plane
    # stress, sorted ascending by bending_stress_proxy_in_plane_mpa.
    tb_stress_candidates = [
        e for e in pool_entries
        if e.pool_source in _tb_pool_sources
        and not np.isnan(e.bending_stress_proxy_in_plane_mpa)
    ]
    ranked_track_b_stress_list = sorted(
        tb_stress_candidates,
        key=lambda e: (e.bending_stress_proxy_in_plane_mpa, e.candidate_id),
    )

    # ranked_track_b_near_target_subyield: computed from the FULL rerank pool
    # (not just the stress-sorted ranked_track_b_stress_list) to include
    # near_target_top_k_per_family entries (Day 46 reviewer Finding 1 fix).
    # Filter: sign_ok=True, signed_ratio in [+70, +130], in-plane < target_yield_mpa.
    # Sort: ascending by closeness to target_ratio (closest to +100 first).
    _nt_target = target_ratio if target_ratio > 0.0 else 100.0
    _near_target_full_pool = [
        e for e in pool_entries
        if e.finite_transform_sign_ok is True
        and not np.isnan(e.finite_transform_signed_ratio)
        and 70.0 <= e.finite_transform_signed_ratio <= 130.0
        and not np.isnan(e.bending_stress_proxy_in_plane_mpa)
        and e.bending_stress_proxy_in_plane_mpa < _target_yield_mpa
    ]
    ranked_track_b_near_target_subyield_list = sorted(
        _near_target_full_pool,
        key=lambda e: (
            abs(e.finite_transform_signed_ratio - _nt_target) / _nt_target,
            e.candidate_id,
        ),
    )

    # track_b_summary: archive-level stats.
    # Determine whether ANY archive entry has a stress scorer payload.
    _track_b_active = any(
        _has_stress_scorer_payload(e) for e in archive.entries
    )

    # archive_kinematic_stress_hit_count: sign_ok + ratio in [+50,+200]
    # + in_plane < target_yield_mpa.
    _archive_ks_count = 0
    _archive_near_target_count = 0
    for ae in archive.entries:
        co = ae.composite_objectives
        raw = ae.raw_metrics
        if not co.get("structural_risk_surrogate_gate_passed"):
            continue
        _ip = raw.get("surrogate_bending_stress_proxy_in_plane_mpa")
        if _ip is None:
            continue
        try:
            _ip_f = float(_ip)
        except (TypeError, ValueError):
            continue
        if _ip_f >= _target_yield_mpa:
            continue
        _sr = raw.get("stress_scorer_signed_ratio")
        if _sr is None:
            continue
        try:
            _sr_f = float(_sr)
        except (TypeError, ValueError):
            continue
        if _sr_f <= 0 or _sr_f < _stress_gate_ratio_floor or _sr_f > 200.0:
            continue
        _archive_ks_count += 1
        if 70.0 <= _sr_f <= 130.0:
            _archive_near_target_count += 1

    _rerank_pool_tb_count = sum(
        1 for e in pool_entries if e.pool_source in _tb_pool_sources
    )
    _rerank_pool_near_target_count = len(_near_target_full_pool)

    def _safe_entry_dict(e: FiniteStrokeRerankEntry) -> dict:
        d = asdict(e)
        for k, v in list(d.items()):
            if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
                d[k] = None
        return d

    _best_by_stress: Optional[dict] = (
        _safe_entry_dict(ranked_track_b_stress_list[0])
        if ranked_track_b_stress_list else None
    )
    _best_near_target: Optional[dict] = (
        _safe_entry_dict(ranked_track_b_near_target_subyield_list[0])
        if ranked_track_b_near_target_subyield_list else None
    )

    track_b_summary = {
        "archive_kinematic_stress_hit_count": _archive_ks_count,
        "archive_near_target_subyield_hit_count": _archive_near_target_count,
        "best_by_stress": _best_by_stress,
        "best_near_target_subyield": _best_near_target,
        "rerank_pool_near_target_count": _rerank_pool_near_target_count,
        "rerank_pool_track_b_count": _rerank_pool_tb_count,
        "stress_gate_penalty": float(_stress_gate_penalty),
        "stress_gate_ratio_floor": float(_stress_gate_ratio_floor),
        "target_yield_mpa": float(_target_yield_mpa),
        "track_b_active": _track_b_active,
    }

    result = FiniteStrokeRerankResult(
        ranked=tuple(ranked_primary),
        ranked_magnitude_only=tuple(ranked_magnitude_only),
        ranked_track_b_stress=tuple(ranked_track_b_stress_list),
        ranked_track_b_near_target_subyield=tuple(
            ranked_track_b_near_target_subyield_list
        ),
        track_b_summary=track_b_summary,
        pool_entries=tuple(pool_entries),
        pool_summary=pool_summary,
        target_ratio=target_ratio,
        n_finite_stroke_runs=n_finite_stroke_runs,
    )

    if write_artifact:
        if run_dir is None:
            raise ValueError(
                "write_artifact=True requires run_dir to be set"
            )
        run_dir.mkdir(parents=True, exist_ok=True)
        artifact_path = run_dir / "finite_stroke_rerank.json"
        artifact_path.write_text(
            dumps_strict(result.to_dict(), indent=2, sort_keys=True)
        )

    return result
