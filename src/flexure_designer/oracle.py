"""Flexure-quality oracle.

A programmatic answer to: *"is this candidate actually a good flexure, or did
the GA just find a way to game the fitness function?"*

Background — why this module exists
------------------------------------
The fitness function in ``fitness.py`` is a smooth scalar score: it sums many
log/Gaussian terms so the GA has a continuous gradient to climb. That makes it
a great optimization target but a *bad* judge of correctness. A perfectly rigid
block (no motion at all) can score very high because:

* parasitic_ratio_term goes huge (tiny ÷ tiny ≈ huge)
* stress_margin_term goes huge (no motion → no stress)
* rotational_term goes huge (rigid in all DOFs)
* the only counter-pressure (stroke_term) is bounded at -1.5 (bipolar Gaussian)

This module gives the GA — and the test suite — a *separate*, hard-coded
"is this physically a flexure?" check. Used three ways:

1. ``feasibility_from_analysis(ar, spec)`` — boolean fed into the GA's
   *lexicographic* (feasibility, score) ranking. Among feasible candidates the
   smooth score still picks the winner; an infeasible candidate can never
   outrank a feasible one no matter how high its smooth score.

2. ``is_good_flexure(candidate, spec, ar)`` — full-detail verdict used by
   ``tests/test_ga_quality.py`` to assert that known-good seeds pass, and by
   the post-run web report to surface why a result is or isn't trustworthy.

3. As a debugging aid: every check has a ``message`` explaining the failure,
   so when the GA produces nonsense you can see *which physical assumption*
   is being violated.

See ``docs/superpowers/notes/2026-04-28-ga-quality-investigation.md`` for the
end-to-end analysis that motivated this module.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from flexure_designer.analysis import AnalysisResult
from flexure_designer.spec import Spec

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Verdict dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OracleCheck:
    """A single physical sanity check on a candidate."""
    name: str
    passed: bool
    value: float | str
    target: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "passed": self.passed,
            "value": self.value,
            "target": self.target,
            "message": self.message,
        }


@dataclass(frozen=True)
class FlexureVerdict:
    """Result of running ``is_good_flexure`` on a candidate.

    Attributes
    ----------
    is_feasible : bool
        Result of the *physics* checks — used for GA lex ranking. True iff
        the candidate moves under rated force, doesn't yield, has acceptable
        parasitic ratio, and is kinematically connected.
    is_good : bool
        Stricter verdict: feasibility *plus* topology + stroke-tolerance
        checks. Used by tests as the "known-good seed should pass" assertion.
    checks : list[OracleCheck]
        One entry per check, both passed and failed. Iterate to display.
    """
    is_feasible: bool
    is_good: bool
    checks: list[OracleCheck] = field(default_factory=list)

    def failures(self) -> list[OracleCheck]:
        return [c for c in self.checks if not c.passed]

    def summary(self) -> str:
        if self.is_good:
            return "GOOD — all checks passed"
        if self.is_feasible:
            failed = ", ".join(c.name for c in self.failures())
            return f"FEASIBLE BUT DEGRADED — failed: {failed}"
        failed = ", ".join(c.name for c in self.failures())
        return f"INFEASIBLE — failed: {failed}"

    def as_dict(self) -> dict[str, object]:
        return {
            "is_feasible": self.is_feasible,
            "is_good": self.is_good,
            "summary": self.summary(),
            "checks": [c.as_dict() for c in self.checks],
        }


# ---------------------------------------------------------------------------
# Tunable thresholds (kept as module constants so tests can monkey-patch)
# ---------------------------------------------------------------------------

# Minimum fraction of target_stroke that must be reachable under rated force.
# A "rigid block" candidate has near-zero realised stroke; this is what catches
# the GA's degenerate winners.
RIGID_STROKE_FLOOR = 0.10

# Maximum tolerated overcompliance — realised stroke at rated force above
# this multiple of target_stroke means the design has no end-stops and is a
# noodle that would yield in service.
NOODLE_STROKE_CEILING = 3.0

# Stroke-tolerance band used by ``is_good`` (stricter than feasibility).
GOOD_STROKE_BAND = 0.30  # ±30% of target

# Stress beyond yield * SINGULARITY_STRESS_FACTOR is treated as a numerical
# singularity (e.g. sharp corner from polygon.simplify), not a real result.
# A candidate with such a stress is *infeasible*, not just "high stress".
SINGULARITY_STRESS_FACTOR = 5.0

# Minimum fraction of each port region (fixed_mount, actuator_pad,
# moving_platform) that must be covered by the candidate's material polygon.
# Below this, the actuator/anchor/output is "floating in mid-air" — the FEA's
# buffered node-selection fallback may still produce numbers by snapping to
# nearby mesh nodes, but those numbers don't reflect the spec's physical setup.
MIN_REGION_COVERAGE = 0.50


# ---------------------------------------------------------------------------
# Feasibility (lex-ranking gate)
# ---------------------------------------------------------------------------


def feasibility_from_analysis(ar: AnalysisResult, spec: Spec) -> bool:
    """Return True iff the candidate passes the physics-feasibility checks.

    This is the *fast path* used by the GA's lex ranking — it does not need
    the full check breakdown, just the boolean. ``is_good_flexure`` calls
    the same logic but also returns the per-check details.

    Returns False for any of:

    * intended_compliance is non-finite or non-positive (degenerate / disconnected)
    * realised stroke at ``max_actuator_force_n`` is < ``RIGID_STROKE_FLOOR``
      times ``target_stroke`` (rigid block — does not move)
    * realised stroke is > ``NOODLE_STROKE_CEILING`` times target (noodle — no
      end-stops, would yield in service)
    * peak_stress ≥ yield (already past yield even at target stroke)
    * peak_stress > yield × ``SINGULARITY_STRESS_FACTOR`` (numerical singularity)
    * parasitic_ratio < spec.fitness.parasitic_ratio_min (intended DOF not
      meaningfully more compliant than parasitic DOF)
    """
    return _feasibility_checks(ar, spec)[0]


def _feasibility_checks(ar: AnalysisResult, spec: Spec) -> tuple[bool, list[OracleCheck]]:
    """Build the feasibility check list. Returns (all_passed, checks)."""
    if spec.fitness.formulation == "v1_precision":
        return _feasibility_checks_v1_precision(ar, spec)
    if spec.fitness.formulation == "v1_min_force":
        return _feasibility_checks_v1_min_force(ar, spec)
    return _feasibility_checks_legacy(ar, spec)


def _feasibility_checks_legacy(ar: AnalysisResult, spec: Spec) -> tuple[bool, list[OracleCheck]]:
    checks: list[OracleCheck] = []

    # 1. Compliance is finite / positive
    finite = math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0.0
    checks.append(OracleCheck(
        name="compliance_finite",
        passed=finite,
        value=ar.intended_compliance,
        target="finite, > 0",
        message=(
            "OK"
            if finite
            else f"intended_compliance={ar.intended_compliance} (degenerate or disconnected)"
        ),
    ))

    # If compliance is degenerate, the stroke / overcompliance checks are
    # meaningless — bail out with a single failure.
    if not finite:
        return False, checks

    target_stroke = spec.motion.target_stroke
    max_force = spec.motion.max_actuator_force_n
    realised_stroke = ar.intended_compliance * max_force
    stroke_ratio = realised_stroke / target_stroke if target_stroke > 0 else 0.0

    # 2. Not a rigid block
    not_rigid = stroke_ratio >= RIGID_STROKE_FLOOR
    checks.append(OracleCheck(
        name="not_rigid_block",
        passed=not_rigid,
        value=stroke_ratio,
        target=f">= {RIGID_STROKE_FLOOR:.2f} of target",
        message=(
            f"realised stroke {realised_stroke:.3f} mm = {stroke_ratio:.1%} of target — OK"
            if not_rigid
            else f"realised stroke only {realised_stroke:.3f} mm "
                 f"({stroke_ratio:.1%} of target) — looks rigid"
        ),
    ))

    # 3. Not a noodle
    not_noodle = stroke_ratio <= NOODLE_STROKE_CEILING
    checks.append(OracleCheck(
        name="not_overcompliant",
        passed=not_noodle,
        value=stroke_ratio,
        target=f"<= {NOODLE_STROKE_CEILING:.1f} × target",
        message=(
            f"realised stroke {stroke_ratio:.2f}× target — OK"
            if not_noodle
            else f"realised stroke {stroke_ratio:.2f}× target "
                 "— overcompliant, would yield without end-stops"
        ),
    ))

    # 4. Peak stress within yield (and not a numerical singularity)
    yield_mpa = spec.plate.material.yield_mpa
    sf = spec.fitness.yield_safety_factor
    yield_allowable = yield_mpa / sf
    peak = ar.peak_stress_mpa
    if not math.isfinite(peak):
        # NaN from PRBM is treated as "stress unknown" → pass; inf from
        # degenerate FEA → fail.
        if math.isnan(peak):
            stress_passed = True
            stress_msg = "peak stress unknown (PRBM result) — pass"
        else:
            stress_passed = False
            stress_msg = "peak stress is +inf — degenerate"
    else:
        # Anything past the singularity threshold is rejected outright.
        if peak > yield_mpa * SINGULARITY_STRESS_FACTOR:
            stress_passed = False
            stress_msg = (
                f"peak stress {peak:.0f} MPa is {peak / yield_mpa:.1f}× yield "
                "— suspected FEA singularity, not a real result"
            )
        else:
            stress_passed = peak <= yield_allowable
            stress_msg = (
                f"peak stress {peak:.1f} MPa < {yield_allowable:.1f} MPa allowable — OK"
                if stress_passed
                else f"peak stress {peak:.1f} MPa exceeds allowable {yield_allowable:.1f} MPa "
                     f"(yield={yield_mpa:.0f}, SF={sf})"
            )
    checks.append(OracleCheck(
        name="stress_within_yield",
        passed=stress_passed,
        value=peak,
        target=f"<= {yield_allowable:.1f} MPa",
        message=stress_msg,
    ))

    # 5. Parasitic ratio meets spec floor
    par_min = spec.fitness.parasitic_ratio_min
    par_passed = ar.parasitic_ratio >= par_min
    checks.append(OracleCheck(
        name="parasitic_ratio_min",
        passed=par_passed,
        value=ar.parasitic_ratio,
        target=f">= {par_min}",
        message=(
            f"parasitic_ratio {ar.parasitic_ratio:.1f} >= {par_min} — OK"
            if par_passed
            else f"parasitic_ratio {ar.parasitic_ratio:.1f} below required {par_min}"
        ),
    ))

    # 6. Cross-coupling ratio (Q6) — optional gate for amplifier/compound
    # topologies. ``motion.cross_coupling_max`` is None by default so this
    # check is skipped on legacy single-stage parallel-blade specs and only
    # bites when the spec explicitly opts in. Distinct from `parasitic_ratio_min`:
    # parasitic_ratio uses two separate load cases (intended vs parasitic
    # direction); cross_coupling_ratio is the orthogonal *response* to the
    # intended-direction loading from a single solve, which captures what
    # amplifier/compound topologies are actually designed to minimise.
    cc_max = getattr(spec.motion, "cross_coupling_max", None)
    if cc_max is not None:
        cc_value = ar.cross_coupling_ratio
        if math.isfinite(cc_value):
            cc_passed = cc_value <= cc_max
            cc_msg = (
                f"cross_coupling_ratio {cc_value:.3g} <= {cc_max} — OK"
                if cc_passed
                else f"cross_coupling_ratio {cc_value:.3g} exceeds spec cap "
                     f"{cc_max} (parasitic component of the platform output "
                     "under intended loading)"
            )
        else:
            cc_passed = False
            cc_msg = (
                "cross_coupling_ratio is non-finite "
                "(degenerate / no intended displacement)"
            )
        checks.append(OracleCheck(
            name="cross_coupling_max",
            passed=cc_passed,
            value=cc_value,
            target=f"<= {cc_max}",
            message=cc_msg,
        ))

    # 7. Port regions are actually covered by material — catches "AP floating
    # in mid-air" cases where the GA has cut material out from under the
    # actuator pad / anchor / platform. ``AnalysisResult.*_coverage`` defaults
    # to 1.0 for analysis paths that don't compute it (e.g. PRBM), so PRBM
    # candidates aren't penalized by a check they can't measure.
    for region_name, coverage in (
        ("fixed_mount", ar.fixed_mount_coverage),
        ("actuator_pad", ar.actuator_pad_coverage),
        ("moving_platform", ar.moving_platform_coverage),
    ):
        passed = coverage >= MIN_REGION_COVERAGE
        checks.append(OracleCheck(
            name=f"{region_name}_supported",
            passed=passed,
            value=coverage,
            target=f">= {MIN_REGION_COVERAGE:.0%} of region area",
            message=(
                f"{region_name} {coverage:.1%} covered by material — OK"
                if passed
                else f"{region_name} only {coverage:.1%} covered by material "
                     f"— region appears to float in air, FEA result not trustworthy"
            ),
        ))

    all_passed = all(c.passed for c in checks)
    return all_passed, checks


def _feasibility_checks_v1_precision(
    ar: AnalysisResult, spec: Spec
) -> tuple[bool, list[OracleCheck]]:
    """V1 precision feasibility: drops parasitic_ratio_min (warns instead),
    adds stroke_in_band_v1 only in gate mode. Cross-coupling stays binding."""
    # Run legacy then strip parasitic_ratio_min from feasibility (keep warn).
    _, legacy_checks = _feasibility_checks_legacy(ar, spec)
    checks: list[OracleCheck] = []
    for c in legacy_checks:
        if c.name == "parasitic_ratio_min":
            if not c.passed:
                _log.warning(
                    "v1_precision: parasitic_ratio_min would have failed legacy "
                    "(value=%s, target=%s); demoted to warning under V1.",
                    c.value, c.target,
                )
            continue
        checks.append(c)

    # Stroke-in-band gate (only in gate mode)
    if (
        spec.fitness.stroke_constraint_mode == "gate"
        and math.isfinite(ar.intended_compliance)
        and ar.intended_compliance > 0
    ):
        target = spec.motion.target_stroke
        actual = ar.intended_compliance * spec.motion.max_actuator_force_n
        tol = spec.fitness.stroke_tolerance_pct / 100.0
        low, high = target * (1.0 - tol), target * (1.0 + tol)
        in_band = low <= actual <= high
        checks.append(OracleCheck(
            name="stroke_in_band_v1",
            passed=in_band,
            value=actual,
            target=f"[{low:.4g}, {high:.4g}]",
            message=(
                f"actual stroke {actual:.4g} mm in band — OK"
                if in_band
                else f"actual stroke {actual:.4g} mm outside band [{low:.4g}, {high:.4g}]"
            ),
        ))

    all_passed = all(c.passed for c in checks)
    return all_passed, checks


def _feasibility_checks_v1_min_force(
    ar: AnalysisResult, spec: Spec
) -> tuple[bool, list[OracleCheck]]:
    """V1 min-force feasibility: stroke FLOOR (not band), cross-coupling cap,
    stress cap. Drops parasitic_ratio_min (warns instead) and the noodle
    upper-bound (more stroke is fine — the question is "lowest force to reach
    target stroke", and exceeding target under rated force is a feature, not
    a bug, in this formulation).
    """
    # Run legacy then customise: drop parasitic_ratio_min (warn), drop
    # not_overcompliant (no upper bound on stroke under v1_min_force), and
    # replace not_rigid_block with the stricter stroke_floor check.
    _, legacy_checks = _feasibility_checks_legacy(ar, spec)
    checks: list[OracleCheck] = []
    for c in legacy_checks:
        if c.name == "parasitic_ratio_min":
            if not c.passed:
                _log.warning(
                    "v1_min_force: parasitic_ratio_min would have failed legacy "
                    "(value=%s, target=%s); demoted to warning under V1.",
                    c.value, c.target,
                )
            continue
        if c.name in ("not_rigid_block", "not_overcompliant"):
            # Replaced by ``stroke_floor`` below; ``not_overcompliant`` dropped
            # entirely (more stroke than target is fine here).
            continue
        checks.append(c)

    # Stroke floor: realised stroke under rated force must be at least the
    # target stroke. This replaces v1_precision's stroke band — we only care
    # about a one-sided lower bound here.
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        target = spec.motion.target_stroke
        actual = ar.intended_compliance * spec.motion.max_actuator_force_n
        passed = actual >= target
        checks.append(OracleCheck(
            name="stroke_floor",
            passed=passed,
            value=actual,
            target=f">= {target:.4g}",
            message=(
                f"actual stroke {actual:.4g} mm >= target {target:.4g} mm — OK"
                if passed
                else f"actual stroke {actual:.4g} mm < target {target:.4g} mm "
                     "(flexure too stiff to reach target under available force)"
            ),
        ))

    all_passed = all(c.passed for c in checks)
    return all_passed, checks


# ---------------------------------------------------------------------------
# Full oracle (feasibility + topology + stroke tolerance)
# ---------------------------------------------------------------------------


def is_good_flexure(
    candidate: object,
    spec: Spec,
    ar: AnalysisResult | None = None,
) -> FlexureVerdict:
    """Run all flexure-quality checks on a candidate.

    Parameters
    ----------
    candidate : Candidate
        The flexure design to evaluate.
    spec : Spec
        The design spec (used for thresholds and material properties).
    ar : AnalysisResult, optional
        Pre-computed FEA result. If None, ``evaluate_candidate`` is called.
        Provide this when integrating into the GA loop to avoid double-FEA.

    Returns
    -------
    FlexureVerdict
        ``is_feasible`` and ``is_good`` flags plus per-check details.
    """
    from flexure_designer.analysis import evaluate_candidate
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import is_kinematically_connected, parse_topology

    if ar is None:
        ar = evaluate_candidate(candidate, spec, is_top_n=True)

    feasible, checks = _feasibility_checks(ar, spec)

    # ------------------------------------------------------------------
    # Stricter "is_good" checks — only meaningful if feasibility passed
    # ------------------------------------------------------------------

    # Stroke is in tolerance band (not just "moves"; also "moves the right
    # amount"). Skipped if compliance was degenerate.
    if math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0:
        realised_stroke = ar.intended_compliance * spec.motion.max_actuator_force_n
        target_stroke = spec.motion.target_stroke
        stroke_ratio = realised_stroke / target_stroke if target_stroke > 0 else 0.0
        in_band = abs(stroke_ratio - 1.0) <= GOOD_STROKE_BAND
        checks.append(OracleCheck(
            name="stroke_in_tolerance",
            passed=in_band,
            value=stroke_ratio,
            target=f"1.0 ± {GOOD_STROKE_BAND:.0%}",
            message=(
                f"realised stroke {stroke_ratio:.1%} of target — in tolerance"
                if in_band
                else f"realised stroke {stroke_ratio:.1%} of target — outside ±{GOOD_STROKE_BAND:.0%}"
            ),
        ))

    # Topology connectivity: parse the realized geometry and verify there's a
    # ground→output kinematic path. Failures here mean the parser sees the
    # plate as a single rigid body (or two disconnected fixtures), which is
    # the topological signature of a degenerate GA winner.
    try:
        final_shape = realize_candidate(candidate, spec)
        graph = parse_topology(final_shape, spec)
        n_bodies = len(graph.bodies)
        n_necks = len(graph.necks)
        connected = is_kinematically_connected(graph)
        checks.append(OracleCheck(
            name="kinematic_connectivity",
            passed=connected,
            value=f"bodies={n_bodies}, necks={n_necks}",
            target="ground→output path through necks",
            message=(
                f"{n_bodies} bodies, {n_necks} necks, ground→output path exists — OK"
                if connected
                else f"no ground→output path (bodies={n_bodies}, necks={n_necks}) "
                     "— GA found a rigid plate, not a mechanism"
            ),
        ))
    except Exception as exc:  # noqa: BLE001 — parser failures are themselves a verdict
        checks.append(OracleCheck(
            name="kinematic_connectivity",
            passed=False,
            value="parse_failed",
            target="ground→output path through necks",
            message=f"topology parse failed: {exc}",
        ))

    is_good = all(c.passed for c in checks)
    return FlexureVerdict(is_feasible=feasible, is_good=is_good, checks=checks)
