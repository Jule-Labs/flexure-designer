"""Template-constrained compact generation (Q-COMPACT-GRAMMAR option E, engine core).

The linear tree grammar cannot express compact folded 2D layouts (proven empty
for compact 100:1; see docs/experiments/2026-06-15-compactness-ceiling-linear-grammar.md).
The validated path is TEMPLATE-CONSTRAINED generation: a small registry of
parametric compact-template CONSTRUCTORS (each `build(params) -> Composition`
with bounded params), and a search that, for a stated goal, optimizes a
template's parameters against an objective, then SCORES (reference-likeness) and
PROVES (coupled-FE audit) each candidate — reusing the existing trustworthy
oracle. This is the "tool that generates compact, optimized, proven flexures"
core, decoupled from the server/UI.

Templates are registered, not invented per call — novelty comes from the library
of validated constructors (`compound_parallelogram`, the coupled mirror guide,
…) plus parameter search, not from free-form 2D drawing (which the evidence
de-prioritized).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from flexure_designer_gen3.builder.composition import Composition


@dataclass(frozen=True)
class CompactTemplate:
    """A registered parametric compact-template constructor."""
    name: str
    build: Callable[[dict], Composition]
    param_bounds: dict  # {param_name: (lo, hi)}
    transform_class: str  # "guide" (1:1), "reducer", "amplifier"
    nominal_ratio: float = 1.0
    notes: str = ""
    # When True the engine injects the requested target_ratio into params before
    # building (reducers are parameterized BY their target ratio, not 1:1 like guides).
    inject_target_ratio: bool = False


def _compound_build(params: dict) -> Composition:
    from flexure_designer_gen3.builder.compound import build_compound  # noqa: PLC0415
    return build_compound(params, motion_axis="x")


def _registry() -> list[CompactTemplate]:
    """The compact-template library. Lazily built so a template module that is
    absent/in-progress never breaks import of this engine."""
    out: list[CompactTemplate] = []
    try:
        from flexure_designer_gen3.builder.compound import PARAM_BOUNDS  # noqa: PLC0415
        out.append(CompactTemplate(
            name="compound_parallelogram",
            build=_compound_build,
            param_bounds=dict(PARAM_BOUNDS),
            transform_class="guide",
            nominal_ratio=1.0,
            notes="Series-nest 1:1 guide; sub-nm parasitic achievable.",
        ))
    except Exception:
        pass
    # Coupled mirror guide is registered once its module lands (see
    # coupled_mirror_guide.py). Kept optional so import never fails.
    try:
        from flexure_designer_gen3.builder.coupled_mirror_guide import (  # noqa: PLC0415
            build_coupled_mirror_guide, PARAM_BOUNDS as _CM_BOUNDS,
        )
        out.append(CompactTemplate(
            name="coupled_mirror_guide",
            build=lambda p: build_coupled_mirror_guide(p, motion_axis="y"),
            param_bounds=dict(_CM_BOUNDS),
            transform_class="guide",
            nominal_ratio=1.0,
            notes="Parallel-coupled mirror double-parallelogram; cancels systematic parasitic.",
        ))
    except Exception:
        pass
    try:
        from flexure_designer_gen3.builder.nrrr_guide import (  # noqa: PLC0415
            build_nrrr_guide, PARAM_BOUNDS as _NR_BOUNDS,
        )
        out.append(CompactTemplate(
            name="nrrr_guide",
            build=lambda p: build_nrrr_guide({**p, "n_chains": 4}, motion_axis="y"),
            param_bounds=dict(_NR_BOUNDS),
            transform_class="guide",
            nominal_ratio=1.0,
            notes="4-chain coupled (QUADRI) — near-square, high support stiffness.",
        ))
    except Exception:
        pass
    try:
        from flexure_designer_gen3.builder.t1_folded_guide import (  # noqa: PLC0415
            build_t1_folded_guide, PARAM_BOUNDS as _T1_BOUNDS,
        )
        out.append(CompactTemplate(
            name="t1_folded_guide",
            build=lambda p: build_t1_folded_guide(p, motion_axis="y"),
            param_bounds=dict(_T1_BOUNDS),
            transform_class="guide",
            nominal_ratio=1.0,
            notes="User's printed folded-guide motif (pad + spine islands + blade pairs).",
        ))
    except Exception:
        pass
    try:
        from flexure_designer_gen3.builder.compact_reducer import (  # noqa: PLC0415
            build_compact_reducer, PARAM_BOUNDS as _RED_BOUNDS,
        )
        out.append(CompactTemplate(
            name="compact_reducer",
            build=build_compact_reducer,
            param_bounds=dict(_RED_BOUNDS),
            transform_class="reducer",
            notes="Folded split-ratio two-lever cascade — compact motion reducer at the requested ratio.",
            inject_target_ratio=True,
        ))
        # guided_reducer is WITHDRAWN (Q-GUIDE-GROUNDING): nest(mode="chained")
        # re-grounds the inner guide's mounts onto lever-2's MOVING body, so the
        # guide's frame and stage both move with lever-2 — the guide is carried
        # RIGIDLY and never articulates (user caught this on the rendered part).
        # Its "350x parasitic reduction" was an artifact of the idealized FE using
        # the snap-joints, not the real over-constrained geometry. A real output
        # guide must be grounded to FIXED ground, which the chained nest can't do.
        # build_guided_reducer is kept (for the experiment trail) but NOT offered.
    except Exception:
        pass
    return out


def list_templates() -> list[str]:
    return [t.name for t in _registry()]


def rebuild(candidate: "Candidate") -> Composition:
    """Rebuild the Composition for a returned candidate (engine returns params, not
    the heavy Composition). Raises KeyError if the template is no longer registered."""
    for t in _registry():
        if t.name == candidate.template:
            return t.build(candidate.params)
    raise KeyError(f"unknown template {candidate.template!r}; have {list_templates()}")


def _eligible(t: CompactTemplate, target_ratio: float) -> bool:
    # Guides serve ~1:1 requests; reducers serve a stated reduction (ratio ≥ ~2).
    if t.transform_class == "guide":
        return abs(target_ratio - 1.0) <= 0.1
    if t.transform_class == "reducer":
        return target_ratio >= 2.0
    return False


@dataclass
class Candidate:
    template: str
    params: dict
    badge: str
    converged: bool
    signed_ratio: float | None
    parasitic_mm: float | None
    aspect: float | None
    wraps_output: bool | None
    bbox_w_mm: float | None = None
    bbox_h_mm: float | None = None
    max_stress_mpa: float | None = None
    score: float = field(default=0.0)


def _evaluate(t: CompactTemplate, params: dict, process: str = "wire_edm") -> Candidate | None:
    """Build → gate (for the TARGET process) → coupled-FE audit → scorecard. None if
    it fails to build or isn't manufacturable for the requested process."""
    from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability  # noqa: PLC0415
    from flexure_designer_gen3.builder.audit import audit_composition  # noqa: PLC0415
    from flexure_designer_gen3.builder.reference_likeness import reference_likeness  # noqa: PLC0415
    try:
        comp = t.build(params)
    except Exception:
        return None
    if not gate_manufacturability(comp, process=process, make_overlay=False).passed:
        return None
    a = audit_composition(comp)
    rl = reference_likeness(comp)
    return Candidate(
        template=t.name, params=params, badge=a.badge,
        converged=bool(a.coupled_converged),
        signed_ratio=a.coupled_signed_ratio,
        parasitic_mm=a.coupled_parasitic_mm,
        aspect=rl.get("bbox_aspect"), wraps_output=rl.get("wraps_output"),
        bbox_w_mm=rl.get("bbox_w_mm"), bbox_h_mm=rl.get("bbox_h_mm"),
        max_stress_mpa=getattr(a, "max_bending_stress_mpa", None),
    )


def _sign_ok(signed_ratio: float, expected_sign: str) -> bool:
    """expected_sign: 'same' (output co-directional, ratio>0), 'opposite' (ratio<0),
    or 'either' (no constraint). Wrong-sign convergence is real negative evidence
    (reviewer F2), not a harmless magnitude match — reject it unless 'either'."""
    if expected_sign == "either":
        return True
    if expected_sign == "opposite":
        return signed_ratio < 0
    return signed_ratio > 0  # 'same'


def _fits_envelope(c: Candidate, envelope_mm: tuple[float, float] | None) -> bool:
    """Reject candidates that don't fit the user's fixed area (reviewer F3). A
    candidate within the envelope won't trigger the export frame-fallback."""
    if envelope_mm is None:
        return True
    if c.bbox_w_mm is None or c.bbox_h_mm is None:
        return False
    w, h = envelope_mm
    return c.bbox_w_mm <= w and c.bbox_h_mm <= h


def _score(c: Candidate, target_ratio: float, ratio_tol: float,
           max_aspect: float, expected_sign: str,
           envelope_mm: tuple[float, float] | None) -> float | None:
    """Lower is better. None = disqualified (not audit-valid / off-ratio / wrong
    sign / not compact / doesn't fit the envelope)."""
    if c.badge != "audit-valid" or not c.converged or c.signed_ratio is None:
        return None
    if not _sign_ok(c.signed_ratio, expected_sign):
        return None
    # RELATIVE tolerance (reviewer F1): an absolute ±ratio_tol rejected the 100:1
    # reducer (measured ~100.8) under the 0.02 default. ratio_tol is a FRACTION.
    if abs(abs(c.signed_ratio) - target_ratio) / max(target_ratio, 1e-9) > ratio_tol:
        return None
    if c.parasitic_mm is None or c.aspect is None:
        return None
    if c.aspect > max_aspect:          # compact generator: enforce compactness
        return None
    if not _fits_envelope(c, envelope_mm):
        return None
    # parasitic in mm normalized to a 1 µm reference; aspect penalty above 1:1.
    parasitic_term = abs(c.parasitic_mm) / 1e-3
    aspect_term = max(c.aspect - 1.0, 0.0)
    return parasitic_term + 0.5 * aspect_term


def _refine(t: CompactTemplate, base: Candidate, base_score: float,
            target_ratio: float, ratio_tol: float, max_aspect: float,
            expected_sign: str, envelope_mm, rounds: int, process: str = "wire_edm"):
    """Coordinate-descent local refinement around a template's best sample.
    Perturbs each param ±10%/±5% within bounds, keeps improvements. Returns the
    best (score, Candidate) found (the base if nothing beats it)."""
    best_params = dict(base.params)
    best_score, best_c = base_score, base
    for _ in range(rounds):
        improved = False
        for k in t.param_bounds:
            lo, hi = t.param_bounds[k]
            for frac in (0.1, -0.1, 0.05, -0.05):
                trial = dict(best_params)
                trial[k] = min(max(best_params[k] * (1 + frac), lo), hi)
                c = _evaluate(t, trial, process=process)
                if c is None:
                    continue
                s = _score(c, target_ratio, ratio_tol, max_aspect, expected_sign, envelope_mm)
                if s is not None and s < best_score:
                    c.score = s
                    best_score, best_c, best_params, improved = s, c, trial, True
        if not improved:
            break
    return best_score, best_c


def generate_compact(target_ratio: float = 1.0, *, ratio_tol: float = 0.02,
                     max_aspect: float = 2.0, expected_sign: str = "same",
                     envelope_mm: tuple[float, float] | None = None,
                     process: str = "wire_edm",
                     budget: int = 60, seed: int = 0, refine: int = 0,
                     templates: list[CompactTemplate] | None = None) -> list[Candidate]:
    """Template-constrained compact generation: optimize each eligible template's
    params against (min parasitic + compactness), keep only candidates that are
    audit-valid, on-ratio, RIGHT-SIGN (`expected_sign`), COMPACT (aspect ≤
    max_aspect), and FIT the fixed area (`envelope_mm=(w,h)` if given). Return
    ranked best-first.

    `expected_sign`: 'same' (default; output co-directional), 'opposite', or
    'either'. `envelope_mm`: hard (width,height) area the candidate's bbox must fit
    inside — None = no area constraint (template-library smoke mode).

    Returns a ranked list of `Candidate` (best first). Empty if nothing qualifies
    within budget.
    """
    from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM  # noqa: PLC0415
    min_feat = _PROCESS_FLOOR_MM.get(process)  # printable-flexure floor for this process
    rng = random.Random(seed)
    pool = templates if templates is not None else _registry()
    pool = [t for t in pool if _eligible(t, target_ratio)]
    if not pool:
        return []
    scored: list[tuple[float, Candidate]] = []
    best_by_template: dict[str, tuple[float, Candidate]] = {}
    per = max(1, budget // len(pool))
    for t in pool:
        keys = list(t.param_bounds)
        for _ in range(per):
            params = {k: rng.uniform(*t.param_bounds[k]) for k in keys}
            if t.inject_target_ratio:
                params["target_ratio"] = target_ratio
                if min_feat is not None:
                    params["min_feature_mm"] = min_feat  # build flexures printable for this process
            c = _evaluate(t, params, process=process)
            if c is None:
                continue
            s = _score(c, target_ratio, ratio_tol, max_aspect, expected_sign, envelope_mm)
            if s is None:
                continue
            c.score = s
            scored.append((s, c))
            if t.name not in best_by_template or s < best_by_template[t.name][0]:
                best_by_template[t.name] = (s, c)
    # Local coordinate-descent refinement of each template's best sample.
    if refine > 0:
        for t in pool:
            if t.name not in best_by_template:
                continue
            bs, bc = best_by_template[t.name]
            rs, rc = _refine(t, bc, bs, target_ratio, ratio_tol, max_aspect,
                             expected_sign, envelope_mm, refine, process)
            if rc is not bc:
                scored.append((rs, rc))
    scored.sort(key=lambda sc: sc[0])
    return [c for _s, c in scored]
