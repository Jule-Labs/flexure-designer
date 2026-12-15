"""Kinematic-compatibility oracle for Gen 3 family selection.

Given a :class:`~flexure_designer_gen3.spec.FlexureProblemSpec`, the oracle
statically classifies every v1 composite family into ``applicable`` (kinematic
contract compatible) or ``out_of_scope`` (kinematic contract violated), without
running FEA or search.

The oracle is intentionally conservative — it can produce false positives
(says "applicable" but the search may still fail) but never false negatives
(FAMILY_GATE_POLICY band is the actual admission test upstream). The user
understands "applicable" means "you can try it", not "guaranteed success."

**Response contract** (per §Day 96 of the UI MVP v1 spec)::

    {
      "applicable": [
        {"family": "<id>", "reason": "...", "has_production_seed": bool},
        ...
      ],
      "out_of_scope": [
        {"family": "<id>", "reason": "..."},
        ...
      ],
      "oracle_warning": "...",   # only present when applicable == []
    }

**Decision logic per family (in order of evaluation)**:

1. **DOF-count gate** — every family in the v1 grammar supports exactly one
   ``motion_transform``. If ``len(spec.motion_transforms) != 1``, all families
   go to ``out_of_scope`` with reason citing Q-MD-3.
2. **Sign compatibility** — compare ``spec.motion_transforms[0].sign`` against
   ``top_level_sign_for_family(family_id)`` from ``families.py``. Mismatch →
   ``out_of_scope``.
3. **Ratio compatibility** — for policy-tier families (those with a
   ``FAMILY_GATE_POLICY`` entry), compute the admission band via
   :func:`_oracle_ratio_band`, which calls ``derive_family_ratio_band`` for
   same-family sibling specs and falls back to the absolute ``ratio_band`` for
   cross-family evaluation (see §Ratio-band derivation). If the spec ratio lies
   outside the computed band → ``out_of_scope``.
4. **Production-seed presence** — call ``load_canonical_seed_pool(family_id)``
   and check whether any production seed's refined ratio falls within the
   admission band. Sets ``has_production_seed`` on the ``applicable`` entry.
5. **Q-SR-1 sign-convention** — resolved 2026-06-09 (option a1): ``scott_russell``
   spec now declares ``sign="opposite"`` matching the compiled mechanism polarity
   (+y input → −x output via CCW arm rotation).  No sign-disagreement note emitted.
6. **Research-tier families** — families present in ``COMPOSITE_FAMILIES`` but
   absent from ``FAMILY_GATE_POLICY`` (currently ``compound_only``,
   ``lever_then_compound``, ``stacked_compound``, ``compound_then_lever``,
   ``bridge_amplifier``, and ``scott_russell``) are treated as
   kinematically-scaffolded research families.  They bypass the ratio-band
   check but are subject to a practical sanity cap
   (``_RESEARCH_TIER_RATIO_SANITY_RANGE``) to prevent nonsensical suggestions
   for wildly unachievable ratios (e.g. ratio=500 should not surface a research
   scaffold suggestion). When within cap, placed in ``applicable`` with
   ``has_production_seed=False`` and a "research scaffold" note.

**Ratio-band derivation for policy-tier families** (key design decision):

``derive_family_ratio_band(fid, spec)`` was designed for *same-family* sibling
specs — e.g. WLI 50:1 and WLI 100:1 both share ``lever_then_lever``, and the
multiplier (0.7, 1.3) × spec_ratio correctly yields [35,65] for 50:1 and
[70,130] for 100:1.  However, for *cross-family* evaluation the function
produces wrong results: ``derive_family_ratio_band("parallel_guide", 100:1_spec)``
= (0.5×100, 2.0×100) = (50, 200), which contains 100 and would erroneously
admit ``parallel_guide`` for an amplification spec.

The internal helper :func:`_oracle_ratio_band` detects this cross-family
scenario via a "sibling range" heuristic (×2 margin around the absolute band):
if the spec ratio falls outside the sibling range, the absolute ``ratio_band``
from ``FAMILY_GATE_POLICY`` is used; if within the sibling range, the derived
band from ``derive_family_ratio_band`` is used.  This satisfies both:

- Test (a/b): lever_then_lever OOS for 1:1 spec (1.0 ∉ [70,130] absolute),
  parallel_guide OOS for 100:1 spec (100 ∉ [0.5,2.0] absolute).
- Test (d) Day 90 F1 regression pin: lever_then_lever applicable for 50:1 spec
  (50 ∈ [35,65] derived, 50 within sibling range [35,260]).

Callers outside the oracle module should use ``derive_family_ratio_band``
directly for same-family sibling spec evaluation (canonical-pool tests,
audit scripts, etc.) — the sibling-range heuristic is oracle-specific.

**Tie-break order for ``applicable`` list** (Q-96-A decision, per spec):

1. ``has_production_seed`` (True before False) — primary.
2. Ratio-band-centre proximity to the spec ratio — secondary. For research-tier
   families (no ratio band), proximity is treated as infinite (sorted last
   among same-seed-status entries).
3. Alphabetical ``family_id`` — last-resort tiebreaker.

This order was chosen to surface production-credible families first (most
actionable), then families closest to the spec ratio (best shot at success
without a seed), then deterministic alpha ordering. A known tradeoff: a
research-tier family may appear before a policy-tier family at the same
seed-status level because research families get infinite proximity (and thus
sort last by alpha), while policy-tier no-seed families sort by actual
proximity first.

**Multi-DOF gating (Q-MD-3)**: all v1 families require exactly one
``motion_transform``. The canvas enforces a single output port; the oracle
enforces the same contract here. This gate fires before per-family evaluation.

**Q-SR-1**: resolved 2026-06-09 — ``scott_russell`` now declares ``sign="opposite"``
matching the compiled mechanism (output_x < 0 for input_y > 0; +y input →
−x output via CCW arm rotation). No oracle note emitted for this family.

**Q-CR (research-tier)**: ``bridge_amplifier``, ``scott_russell``, and the
non-policy compound families lack a ``FAMILY_GATE_POLICY`` entry. They are
admitted as kinematically compatible research scaffolds when sign matches and
the spec ratio is within the sanity cap, but always ``has_production_seed=False``.

**Performance**: sub-200ms (typically <1ms for 8 families × band derivation).
No caching needed at this scale.
"""
from __future__ import annotations

from typing import Any

from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES
from flexure_designer_gen3.canonical_seed_pool import (
    FAMILY_GATE_POLICY,
    derive_family_ratio_band,
    load_canonical_seed_pool,
)
from flexure_designer_gen3.families import top_level_sign_for_family
from flexure_designer_gen3.spec import FlexureProblemSpec

# Canonical declaration order for COMPOSITE_FAMILIES iteration.
# frozenset has no stable order; we reproduce the source declaration order
# from architecture.py so the oracle output is deterministic.
_COMPOSITE_FAMILY_ORDER: tuple[str, ...] = (
    "compound_only",
    "lever_then_compound",
    "compound_then_lever",
    "lever_then_lever",
    "stacked_compound",
    "parallel_guide",
    "bridge_amplifier",
    "scott_russell",
)

# Families whose compiled mechanism's realized sign disagrees with the declared
# COMPOSITE_TOP_LEVEL_SIGN, with a reference to the open design question that
# documents the discrepancy.  The oracle MUST surface this note; it MUST NOT
# auto-resolve it.
# Q-SR-1 resolved 2026-06-09: scott_russell entry removed; spec sign is now
# "opposite" matching the compiled mechanism.
_SIGN_DISAGREEMENT_NOTES: dict[str, str] = {}

# Warning text for the oracle_warning field when no family is applicable.
_NO_FAMILY_WARNING = (
    "no family in v1 grammar covers this spec; consider filing a "
    "family-extension request via the OPEN_DESIGN_QUESTIONS process"
)

# Practical sanity cap for research-tier families (those without a
# FAMILY_GATE_POLICY entry).  Prevents the oracle from suggesting research
# scaffolds for wildly unrealistic ratios (e.g., ratio=500 should not
# surface compound_only as "research scaffold — try it").  The cap is loose
# ([0.01, 100]) to cover the entire realistic flexure design space without
# encoding family-specific limits that belong in a future FAMILY_GATE_POLICY
# entry.  When a research family matures and gets a FAMILY_GATE_POLICY entry,
# the cap no longer applies to it.
_RESEARCH_TIER_RATIO_SANITY_RANGE: tuple[float, float] = (0.01, 100.0)

# Sibling-range margin: how far (as a multiplier) outside the absolute ratio
# band a spec ratio can be while still being considered a "sibling spec" that
# warrants using the derive_family_ratio_band result rather than the absolute
# band.  ×2 means: if the spec ratio is within [abs_lo / 2, abs_hi * 2], the
# family likely belongs to the same design family and the derived band is used.
_SIBLING_RANGE_MARGIN: float = 2.0


def _oracle_ratio_band(
    family_id: str,
    spec: FlexureProblemSpec,
) -> tuple[float, float]:
    """Return the ratio admission band to use for oracle evaluation of
    ``family_id`` against ``spec``.

    This is an oracle-internal helper that applies the sibling-range heuristic
    (see module docstring §Ratio-band derivation).  Callers that need the
    spec-aware derived band for same-family canonical-pool checks should call
    ``derive_family_ratio_band`` directly.

    The heuristic:

    - If ``spec.motion_transforms[0].ratio_input_to_output`` is within
      ``[abs_lo / _SIBLING_RANGE_MARGIN, abs_hi * _SIBLING_RANGE_MARGIN]``
      (the "sibling range"), return ``derive_family_ratio_band(family_id, spec)``
      — this handles 50:1 WLI sibling spec for lever_then_lever correctly
      ([35, 65]).
    - Otherwise return the absolute ``ratio_band`` from ``FAMILY_GATE_POLICY``
      — this correctly excludes cross-family mismatch (parallel_guide for 100:1
      spec, lever_then_lever for 1:1 spec).
    """
    policy = FAMILY_GATE_POLICY[family_id]
    abs_lo, abs_hi = policy["ratio_band"]
    spec_ratio = abs(float(spec.motion_transforms[0].ratio_input_to_output))

    sibling_lo = abs_lo / _SIBLING_RANGE_MARGIN
    sibling_hi = abs_hi * _SIBLING_RANGE_MARGIN

    if sibling_lo <= spec_ratio <= sibling_hi:
        # Spec ratio is in the "sibling range" of this family's absolute band.
        # Use the spec-aware derived band (handles 50:1/200:1 WLI siblings for
        # lever_then_lever, etc.).
        return derive_family_ratio_band(family_id, spec)
    else:
        # Spec ratio is far outside the family's canonical operating regime.
        # The derived band would erroneously scale to contain the spec ratio
        # (e.g. derive_family_ratio_band("parallel_guide", 100:1_spec) = [50,200]).
        # Use the absolute band to correctly exclude cross-family mismatches.
        return (abs_lo, abs_hi)


def family_applicability(
    spec: FlexureProblemSpec,
    *,
    include_reasoning: bool = True,
) -> dict[str, Any]:
    """Classify every v1 composite family as applicable or out-of-scope.

    Parameters
    ----------
    spec:
        A fully constructed :class:`~flexure_designer_gen3.spec.FlexureProblemSpec`.
    include_reasoning:
        When ``False``, the ``reason`` fields are omitted from the return value.
        Default ``True`` — the Day 97 canvas live-preview and the HTTP endpoint
        both consume the reason strings.

    Returns
    -------
    dict
        Shape::

            {
              "applicable": [{"family": str, "reason": str, "has_production_seed": bool}, ...],
              "out_of_scope": [{"family": str, "reason": str}, ...],
              "oracle_warning": str,   # only present when applicable == []
            }

        The ``applicable`` list is sorted by (has_production_seed desc,
        ratio-band-centre proximity asc, family_id asc) per Q-96-A.
        The ``out_of_scope`` list is in canonical declaration order.
    """
    applicable: list[dict[str, Any]] = []
    out_of_scope: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ #
    # Gate 0 — Multi-DOF check (Q-MD-3): all families fail together.     #
    # ------------------------------------------------------------------ #
    if len(spec.motion_transforms) != 1:
        reason = (
            "multi-DOF specs unsupported in v1 grammar; see Q-MD-3"
        )
        for fid in _COMPOSITE_FAMILY_ORDER:
            if fid not in COMPOSITE_FAMILIES:
                continue
            entry: dict[str, Any] = {"family": fid}
            if include_reasoning:
                entry["reason"] = reason
            out_of_scope.append(entry)
        result: dict[str, Any] = {
            "applicable": [],
            "out_of_scope": out_of_scope,
        }
        result["oracle_warning"] = _NO_FAMILY_WARNING
        return result

    transform = spec.motion_transforms[0]
    spec_ratio = abs(float(transform.ratio_input_to_output))
    spec_sign = transform.sign

    # ------------------------------------------------------------------ #
    # Per-family evaluation                                               #
    # ------------------------------------------------------------------ #
    for fid in _COMPOSITE_FAMILY_ORDER:
        if fid not in COMPOSITE_FAMILIES:
            continue

        # ---- Sign check -------------------------------------------- #
        family_sign = top_level_sign_for_family(fid)
        if family_sign is not None and family_sign != spec_sign:
            entry = {"family": fid}
            if include_reasoning:
                entry["reason"] = (
                    f"sign mismatch: family declares '{family_sign}', "
                    f"spec declares '{spec_sign}'"
                )
            out_of_scope.append(entry)
            continue

        # ---- Research-tier (no FAMILY_GATE_POLICY entry) ----------- #
        is_research_tier = fid not in FAMILY_GATE_POLICY

        if is_research_tier:
            # Apply sanity cap: research-tier families are only suggested for
            # ratios within the practical flexure design space.  Extreme ratios
            # (e.g. 500:1) are excluded to prevent misleading suggestions.
            r_lo, r_hi = _RESEARCH_TIER_RATIO_SANITY_RANGE
            if not (r_lo <= spec_ratio <= r_hi):
                entry = {"family": fid}
                if include_reasoning:
                    entry["reason"] = (
                        f"ratio {spec_ratio} outside research-tier sanity range "
                        f"({r_lo}, {r_hi}); no architecture in v1 grammar covers "
                        "this regime"
                    )
                out_of_scope.append(entry)
                continue

            # Research scaffold: kinematically compatible by topology grammar
            # (sign matched above), no ratio-band check, no seed.
            reason_parts = [
                "research scaffold — kinematic-validity established but no "
                "canonical seed; expect lower confidence"
            ]
            # Q-SR-1 sign-convention note
            if fid in _SIGN_DISAGREEMENT_NOTES:
                reason_parts.append(_SIGN_DISAGREEMENT_NOTES[fid])

            entry = {
                "family": fid,
                "has_production_seed": False,
            }
            if include_reasoning:
                entry["reason"] = "; ".join(reason_parts)
            applicable.append(entry)
            continue

        # ---- Ratio-band check (policy-tier families only) ----------- #
        lo, hi = _oracle_ratio_band(fid, spec)
        if not (lo <= spec_ratio <= hi):
            entry = {"family": fid}
            if include_reasoning:
                entry["reason"] = (
                    f"ratio {spec_ratio} outside band ({lo}, {hi})"
                )
            out_of_scope.append(entry)
            continue

        # ---- Production-seed check ---------------------------------- #
        # A production seed "covers this regime" when the pool is non-empty
        # AND at least one seed's refined_signed_ratio (absolute value) falls
        # within the admission band [lo, hi].  This prevents marking
        # has_production_seed=True for a ratio=5 spec merely because the pool
        # has seeds for the 100:1 or 50:1 regime.
        production_pool = load_canonical_seed_pool(fid)
        covering_seeds = [
            s for s in production_pool
            if s.refined_signed_ratio is not None
            and lo <= abs(float(s.refined_signed_ratio)) <= hi
        ]
        has_seed = len(covering_seeds) > 0

        if has_seed:
            seed_id = covering_seeds[0].candidate_id
            reason_parts = [
                f"ratio {spec_ratio} ∈ band ({lo}, {hi}); "
                f"sign={spec_sign}; "
                f"canonical_seed={seed_id} (production)"
            ]
        else:
            reason_parts = [
                f"ratio {spec_ratio} ∈ band ({lo}, {hi}); "
                f"sign={spec_sign}; "
                "no canonical seed for this regime — search needed"
            ]

        # Q-SR-1 sign-convention note (also applies to policy-tier if any)
        if fid in _SIGN_DISAGREEMENT_NOTES:
            reason_parts.append(_SIGN_DISAGREEMENT_NOTES[fid])

        entry = {
            "family": fid,
            "has_production_seed": has_seed,
        }
        if include_reasoning:
            entry["reason"] = "; ".join(reason_parts)
        applicable.append(entry)

    # ------------------------------------------------------------------ #
    # Sort applicable list per Q-96-A tie-break order                     #
    # ------------------------------------------------------------------ #
    def _sort_key(entry: dict[str, Any]) -> tuple:
        fid = entry["family"]
        has_seed: bool = entry.get("has_production_seed", False)

        # Band-centre proximity: lower = better match
        if fid in FAMILY_GATE_POLICY:
            lo, hi = _oracle_ratio_band(fid, spec)
            centre = (lo + hi) / 2.0
            proximity = abs(spec_ratio - centre)
        else:
            # Research-tier: no ratio band — sort last among same-seed-status
            proximity = float("inf")

        return (
            not has_seed,    # False (has seed) sorts before True (no seed)
            proximity,       # smaller proximity sorts first
            fid,             # alpha tiebreaker
        )

    applicable.sort(key=_sort_key)

    # ------------------------------------------------------------------ #
    # Build result dict                                                   #
    # ------------------------------------------------------------------ #
    result: dict[str, Any] = {
        "applicable": applicable,
        "out_of_scope": out_of_scope,
    }

    if not applicable:
        result["oracle_warning"] = _NO_FAMILY_WARNING

    return result
