"""GA loop, seeders, mutation operators, spatial crossover.

Design notes
------------
* Sequential (workers=1) for v1.  Multiprocessing across uv-managed venvs is
  fiddly; 0.5 s × 40 × 20 = ~6–7 min single-thread is acceptable for the toy
  demo.  ``workers`` is accepted as a parameter for forward compatibility but
  parallelism is not yet implemented.
* ``seed_parallel_double_blade`` produces *vertical* slots (angle_deg=90) so
  the resulting blades flex in X, matching the toy spec's intended_dof: x.
* Elitism: top 10 % survive unmodified each generation.
* Tournament size: 3.
"""

from __future__ import annotations

import copy
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flexure_designer.encoding import Candidate, Cut, Hole, Slot
from flexure_designer.geometry import design_domain
from flexure_designer.parametric import (
    BridgeAmplifierParams,
    CompoundParallelogramParams,
    CrossPivotParams,
    LeverArmParams,
    ParallelBladeParams,
)
from flexure_designer.spec import Spec
from flexure_designer.topologies import cross_pivot, double_parallelogram, lever_arm


# ---------------------------------------------------------------------------
# Seeders
# ---------------------------------------------------------------------------

def seed_parallel_double_blade(spec: Spec, rng_seed: int = 0) -> Candidate:
    """A *real* parallel-blade flexure topology.

    Delegates to ``ParallelBladeParams.to_candidate()`` with sensible defaults
    so every seeded candidate carries a parametric topology tag that preserves
    class identity through GA mutation/crossover.

    Layout (with y-symmetry mirror at ``mirror_axis``):

        | === | || === | === ||
        | INNER ||  outer cut  ||
        | cut  ||  (right-half) ||
        |      || blade (~2mm) ||
        |     mirror axis      ||

    On the right half we emit:

      * Inner slot — from mirror axis to (blade_x - blade_width/2)
      * Outer slot — from (blade_x + blade_width/2) to plate right edge

    Both span the full Y distance between top-of-anchor and bottom-of-platform.
    Mirroring across the Y-symmetry axis leaves exactly two parallel narrow
    blades — the canonical X-translation flexure.
    """
    # Phase 5 audit-fix: amplitude-aware blade_width. The previous hard-coded
    # default (max(2 mm, 1.5 × min_web)) ignored the spec's stroke/force
    # budget, so on toy presets the seed produced ~2× target stroke and
    # failed `stroke_in_tolerance` before the GA could run.
    #
    # Parallel-blade pair (two fixed-guided blades in parallel) translation
    # stiffness, with each blade modelled as a thin cantilever of length L,
    # in-plane width w, and out-of-plane thickness t:
    #     k_per_blade = 12 · E · I / L³ , I = t · w³ / 12
    #     k_translate = 2 · k_per_blade  =  2 · E · t · w³ / L³
    # In practice the FEA-measured stiffness is ~4× higher than this thin-beam
    # model (anchor/platform compliance is not infinite, slots have finite
    # width, end-fixity is not ideal), so we apply an empirical correction
    # ``STIFFNESS_FUDGE`` calibrated against the toy presets at w=2..3 mm.
    # Inverting for w given a target stiffness k* = F_max / stroke_target:
    #     w = (k* · L³ / (FUDGE · 2 · E · t)) ^ (1/3)
    from flexure_designer.geometry import region_polygon
    STIFFNESS_FUDGE = 4.0
    anchor = region_polygon(spec, "fixed_mount")
    platform = region_polygon(spec, "moving_platform")
    blade_length_mm = max(1.0, platform.bounds[1] - anchor.bounds[3])
    t_mm = spec.plate.thickness
    E_mpa = spec.plate.material.young_modulus_gpa * 1000.0  # GPa → N/mm²
    target_k = spec.motion.max_actuator_force_n / spec.motion.target_stroke
    w_target = (
        target_k * blade_length_mm**3 / (STIFFNESS_FUDGE * 2.0 * E_mpa * t_mm)
    ) ** (1.0 / 3.0)
    # Clamp: floor at fab minimum web; ceiling driven by the topology
    # parser's NECK_DT_MULT * min_web cutoff (anything thicker than that
    # collapses to "1 body / 0 necks" and won't pass the audit). We use 95%
    # of that bound to keep half-pixel rasterisation slack out of the way.
    # ``topology.NECK_DT_MULT`` is 2.0 in v1; we hard-code the same value
    # here to avoid taking a runtime dep on the topology module from the
    # seeder hot path.
    w_min = max(2.0, spec.fab.min_web_thickness * 1.5)
    w_parser_ceiling = 0.95 * 2.0 * spec.fab.min_web_thickness
    w_max = max(w_min, min(w_parser_ceiling, spec.motion.target_stroke * 5.0))
    blade_width_mm = max(w_min, min(w_max, w_target))
    params = ParallelBladeParams(
        blade_width_mm=blade_width_mm,
        blade_x_frac=0.75,
    )
    return params.to_candidate(spec)


def seed_random(spec: Spec, rng_seed: int = 0) -> Candidate:
    """Random candidate: 2–6 cuts placed uniformly in the design domain."""
    rng = random.Random(rng_seed)
    domain = design_domain(spec)
    minx, miny, maxx, maxy = domain.bounds
    n_cuts = rng.randint(2, 6)
    cuts: list[Cut] = []
    for _ in range(n_cuts):
        if rng.random() < 0.7:
            cuts.append(
                Slot(
                    center=(rng.uniform(minx, maxx), rng.uniform(miny, maxy)),
                    length=rng.uniform(5.0, max(6.0, (maxy - miny) * 0.5)),
                    width=max(spec.fab.min_cut_radius * 2, rng.uniform(0.8, 2.0)),
                    angle_deg=rng.choice([90.0, 0.0, rng.uniform(-30.0, 30.0)]),
                )
            )
        else:
            cuts.append(
                Hole(
                    center=(rng.uniform(minx, maxx), rng.uniform(miny, maxy)),
                    radius=max(spec.fab.min_cut_radius, rng.uniform(0.5, 3.0)),
                )
            )
    return Candidate(cuts=cuts)


def seed_bridge_amplifier_fixed(
    spec: Spec,
    rng_seed: int = 0,
    v_angle_deg: float = 30.0,
) -> Candidate:
    """Canonical bridge-amplifier topology as a cut-set.

    Delegates to ``BridgeAmplifierParams.to_candidate()`` so every seeded
    candidate carries a parametric topology tag that preserves class identity
    through GA mutation/crossover.

    The ``v_angle_deg`` parameter (range [15, 60]) controls the diagonal beam
    endpoint on the moving_platform.  It is mapped to ``output_offset_frac``
    by the same linear interpolation used in the original seeder.
    """
    # Map the legacy v_angle_deg API to the two independent parametric fields.
    # t=0 at v=15 (beam_end at plat_right → offset_frac=1.0)
    # t=1 at v=60 (beam_end at plat_left  → offset_frac=0.0)
    v_clamped = max(15.0, min(60.0, v_angle_deg))
    t = (v_clamped - 15.0) / 45.0
    output_offset_frac = 1.0 - t  # preserve original beam-endpoint mapping

    params = BridgeAmplifierParams(
        v_angle_deg=v_angle_deg,
        arm_width_mm=5.0,
        hinge_width_mm=max(0.8, spec.fab.min_web_thickness * 1.6),
        beam_length_frac=0.6,
        output_offset_frac=output_offset_frac,
    )
    return params.to_candidate(spec)


def seed_bridge_amplifier_parametric(spec: Spec, rng_seed: int = 0) -> Candidate:
    """Bridge-amplifier seed with randomised parameters.

    Delegates to ``BridgeAmplifierParams.random()`` so every seeded candidate
    carries a parametric topology tag.  Successive seeds produce measurably
    different polygon areas because all four parameters are varied.
    """
    rng = random.Random(rng_seed)
    params = BridgeAmplifierParams.random(spec, rng)
    return params.to_candidate(spec)


def seed_lever_arm(spec: Spec, rng_seed: int = 0) -> Candidate:
    """Parametric Scott-Russell lever-arm seed (tagged candidate)."""
    rng = random.Random(rng_seed)
    params = LeverArmParams.random(spec, rng)
    return params.to_candidate(spec)


def seed_cross_pivot(spec: Spec, rng_seed: int = 0) -> Candidate:
    """Parametric cross-axis pivot seed (tagged candidate)."""
    rng = random.Random(rng_seed)
    params = CrossPivotParams.random(spec, rng)
    return params.to_candidate(spec)


def seed_compound_parallelogram(spec: Spec, rng_seed: int = 0) -> Candidate:
    """Parametric Roberts compound parallelogram seed (tagged candidate)."""
    rng = random.Random(rng_seed)
    params = CompoundParallelogramParams.random(spec, rng)
    return params.to_candidate(spec)


# ---------------------------------------------------------------------------
# Seeder registry
# ---------------------------------------------------------------------------

_SEEDER_REGISTRY = {
    "parallel_double_blade": seed_parallel_double_blade,
    "compound_parallel_blade": seed_compound_parallelogram,
    "bridge_amplifier_fixed": seed_bridge_amplifier_fixed,
    "bridge_amplifier_parametric": seed_bridge_amplifier_parametric,
    "random": seed_random,
    "blank": lambda spec, rng_seed=0: Candidate(cuts=[]),
    # Legacy non-parametric seeders (untagged):
    "cross_pivot": cross_pivot.seed,
    "lever_arm": lever_arm.seed,
    "double_parallelogram": double_parallelogram.seed,
    # Parametric (tagged) seeders for the new topology classes:
    "lever_arm_parametric": seed_lever_arm,
    "cross_pivot_parametric": seed_cross_pivot,
    "compound_parallelogram_parametric": seed_compound_parallelogram,
}


def _ap_is_far_from_platform(spec: Spec) -> bool:
    """Return True if the actuator pad is meaningfully far from the moving
    platform — in which case single-stage parallel-blade seeds will all be
    infeasible and the GA needs a compound seed to have a feasible starting
    point. Threshold: AP centroid is more than ~30% of the flex-zone height
    away from the platform's bottom edge.
    """
    try:
        from flexure_designer.geometry import region_polygon
        ap = region_polygon(spec, "actuator_pad")
        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        if ap.is_empty or anchor.is_empty or platform.is_empty:
            return False
        flex_h = max(1.0, platform.bounds[1] - anchor.bounds[3])
        ap_y = ap.centroid.y
        platform_bottom = platform.bounds[1]
        gap = platform_bottom - ap_y
        return gap > 0.30 * flex_h
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Variation operators
# ---------------------------------------------------------------------------

def _cut_set_mutate(c: Candidate, spec: Spec, rng: random.Random) -> Candidate:
    """Apply one random cut-set mutation and return a new (deep-copied) candidate.

    Internal helper — called by ``mutate()`` for non-parametric candidates.
    """
    new = copy.deepcopy(c)
    op = rng.choice(["add", "remove", "nudge", "resize", "split", "merge"])

    domain = design_domain(spec)
    minx, miny, maxx, maxy = domain.bounds

    if op == "add" or not new.cuts:
        if rng.random() < 0.7:
            new.cuts.append(
                Slot(
                    center=(rng.uniform(minx, maxx), rng.uniform(miny, maxy)),
                    length=rng.uniform(5.0, (maxy - miny) * 0.5),
                    width=max(spec.fab.min_cut_radius * 2, rng.uniform(0.8, 2.0)),
                    angle_deg=rng.choice([90.0, 0.0]),
                )
            )
        else:
            new.cuts.append(
                Hole(
                    center=(rng.uniform(minx, maxx), rng.uniform(miny, maxy)),
                    radius=max(spec.fab.min_cut_radius, rng.uniform(0.5, 3.0)),
                )
            )
    elif op == "remove" and len(new.cuts) > 1:
        new.cuts.pop(rng.randrange(len(new.cuts)))
    elif op == "nudge":
        i = rng.randrange(len(new.cuts))
        cx, cy = new.cuts[i].center
        new.cuts[i].center = (cx + rng.gauss(0.0, 2.0), cy + rng.gauss(0.0, 2.0))
    elif op == "resize":
        i = rng.randrange(len(new.cuts))
        cut = new.cuts[i]
        f = math.exp(rng.gauss(0.0, 0.2))
        if isinstance(cut, Slot):
            cut.length = max(spec.fab.min_cut_radius * 2, cut.length * f)
        elif isinstance(cut, Hole):
            cut.radius = max(spec.fab.min_cut_radius, cut.radius * f)
    elif op == "split":
        slots = [i for i, c2 in enumerate(new.cuts) if isinstance(c2, Slot)]
        if slots:
            i = rng.choice(slots)
            s = new.cuts[i]
            half_len = s.length / 2.0 - spec.fab.min_web_thickness / 2.0
            if half_len > spec.fab.min_cut_radius * 2:
                cx, cy = s.center
                ang = math.radians(s.angle_deg)
                offset_x = (s.length / 4.0) * math.cos(ang)
                offset_y = (s.length / 4.0) * math.sin(ang)
                new.cuts[i] = Slot(
                    center=(cx - offset_x, cy - offset_y),
                    length=half_len,
                    width=s.width,
                    angle_deg=s.angle_deg,
                )
                new.cuts.append(
                    Slot(
                        center=(cx + offset_x, cy + offset_y),
                        length=half_len,
                        width=s.width,
                        angle_deg=s.angle_deg,
                    )
                )
    elif op == "merge":
        slots = [i for i, c2 in enumerate(new.cuts) if isinstance(c2, Slot)]
        if len(slots) >= 2:
            i, j = rng.sample(slots, 2)
            a_cut: Slot = new.cuts[i]  # type: ignore[assignment]
            b_cut: Slot = new.cuts[j]  # type: ignore[assignment]
            mcx = (a_cut.center[0] + b_cut.center[0]) / 2.0
            mcy = (a_cut.center[1] + b_cut.center[1]) / 2.0
            dist = math.hypot(
                a_cut.center[0] - b_cut.center[0],
                a_cut.center[1] - b_cut.center[1],
            )
            merged_len = max(a_cut.length, b_cut.length) + dist
            merged_w = (a_cut.width + b_cut.width) / 2.0
            new.cuts[i] = Slot(
                center=(mcx, mcy),
                length=merged_len,
                width=merged_w,
                angle_deg=a_cut.angle_deg,
            )
            # Remove higher index first to avoid index shift
            del new.cuts[j if j > i else j]

    return new


def mutate(c: Candidate, spec: Spec, rng: random.Random) -> Candidate:
    """Apply one mutation and return a new candidate.

    If the candidate carries a parametric topology tag, delegates to
    ``TopologyParams.mutate()`` — this preserves topology class identity
    across generations (the v1.7 fix for bridge-amplifier degradation).

    Otherwise falls back to the cut-set mutation operators.
    """
    if c.topology is not None:
        new_params = c.topology.mutate(rng)
        return new_params.to_candidate(spec)
    return _cut_set_mutate(c, spec, rng)


def _cut_set_crossover(a: Candidate, b: Candidate, rng: random.Random) -> Candidate:
    """Spatial crossover for untagged (cut-set-only) candidates.

    Split at a random Y coordinate; child takes A's cuts above, B's below.
    """
    all_y = [c.center[1] for c in (a.cuts + b.cuts)]
    if not all_y:
        return Candidate(cuts=[])
    split_y = rng.uniform(min(all_y), max(all_y) + 1e-6)
    child_cuts = [copy.deepcopy(c) for c in a.cuts if c.center[1] >= split_y]
    child_cuts += [copy.deepcopy(c) for c in b.cuts if c.center[1] < split_y]
    if not child_cuts:
        child_cuts = [copy.deepcopy(c) for c in (a.cuts or b.cuts)]
    return Candidate(cuts=child_cuts)


def spatial_crossover(
    a: Candidate,
    b: Candidate,
    rng: random.Random,
    spec: Spec | None = None,
) -> Candidate:
    """Crossover two candidates and return a child.

    Topology-tag preservation rules (when ``spec`` is provided):

    * Both parents tagged with the **same** type → ``TopologyParams.crossover()``.
    * Exactly one parent tagged → take the tagged parent's params, mutate
      once, and return as a tagged candidate.  Cut-set inheritance from the
      untagged parent is intentionally dropped — preserving topology class is
      the priority (otherwise a single random untagged parent dilutes the
      tagged population to extinction within a few generations).
    * Both tagged with **different** types → 50/50 pick one parent's params,
      mutate once.
    * Both untagged → cut-set spatial crossover.

    ``spec`` is required to materialise parametric children (needed by
    ``to_candidate``).  It is optional for backwards compatibility — callers
    that pass only (a, b, rng) will fall through to the cut-set path.
    """
    if spec is not None:
        a_tagged = a.topology is not None
        b_tagged = b.topology is not None
        if a_tagged and b_tagged:
            if type(a.topology) is type(b.topology):
                new_params = a.topology.crossover(b.topology, rng)
                return new_params.to_candidate(spec)
            # Different types — pick one, mutate once.
            picked = a.topology if rng.random() < 0.5 else b.topology
            new_params = picked.mutate(rng)
            return new_params.to_candidate(spec)
        if a_tagged:
            new_params = a.topology.mutate(rng)
            return new_params.to_candidate(spec)
        if b_tagged:
            new_params = b.topology.mutate(rng)
            return new_params.to_candidate(spec)
    return _cut_set_crossover(a, b, rng)


# ---------------------------------------------------------------------------
# GA main loop
# ---------------------------------------------------------------------------

def _sample_point_in_polygon(poly: Any, rng: random.Random) -> tuple[float, float]:
    """Uniformly sample a point inside a (possibly non-rectangular) shapely
    polygon via rejection on the bounding box. Falls back to the centroid
    after a fixed cap of attempts so this never hangs on pathological inputs.
    """
    minx, miny, maxx, maxy = poly.bounds
    from shapely.geometry import Point

    for _ in range(64):
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if poly.covers(Point(x, y)):
            return (x, y)
    c = poly.centroid
    return (float(c.x), float(c.y))


def _spec_with_ap_centre(spec: Spec, new_centre: tuple[float, float]) -> Spec:
    """Return a deep copy of ``spec`` with ``regions.actuator_pad.center``
    replaced by ``new_centre``.

    Rectangle pads carry geometry as ``xy``+``size`` rather than ``center``+
    ``radius``, so we recompute ``xy`` from the requested centre while
    preserving ``size``. This keeps the pad polygon area identical and only
    translates it.
    """
    new = copy.deepcopy(spec)
    pad = new.regions.actuator_pad
    if pad.shape == "circle":
        pad.center = new_centre
    else:
        # Rectangle: recompute xy so the rectangle's centre lands on new_centre.
        assert pad.size is not None, "rectangle actuator_pad must define size"
        w, h = pad.size
        cx, cy = new_centre
        pad.xy = (cx - w / 2.0, cy - h / 2.0)
        pad.center = new_centre
    return new


def _evaluate_one(
    args: tuple[Candidate, Spec, bool] | tuple[Candidate, Spec, bool, float],
) -> tuple[float, list]:
    """Pickle-safe single-candidate evaluation for ProcessPoolExecutor.

    Accepts an optional 4th tuple element ``over_travel_penalty_scale`` (float).
    When supplied and != 1.0, the candidate is scored with the over-travel
    penalty weight temporarily scaled (see penalty-continuation schedule in
    ``run_ga``). pipeline.py / fitness.score() use ``spec.fitness.weights``
    directly, so we apply the scale by mutating that weight on a *deep copy*
    of the spec — this keeps ``_evaluate_one`` pickle-safe and avoids mutating
    the caller's spec across worker processes.
    """
    if len(args) == 4:
        candidate, spec, is_top_n, scale = args  # type: ignore[misc]
    else:
        candidate, spec, is_top_n = args  # type: ignore[misc]
        scale = 1.0
    from flexure_designer.pipeline import run_pipeline
    try:
        if scale != 1.0:
            # Lightweight: only the weights dataclass needs to differ.
            scaled_weights = spec.fitness.weights.model_copy(
                update={"over_travel_penalty": spec.fitness.weights.over_travel_penalty * scale}
            )
            scaled_fitness = spec.fitness.model_copy(update={"weights": scaled_weights})
            scaled_spec = spec.model_copy(update={"fitness": scaled_fitness})
            return run_pipeline(candidate, scaled_spec, is_top_n=is_top_n)
        return run_pipeline(candidate, spec, is_top_n=is_top_n)
    except Exception:
        return -1e6, []


def _feasibility_from_results(results: list) -> bool:
    """Extract feasibility from a list of EvaluatorResult objects.

    A candidate is feasible iff at least one *non-validation_only* evaluator
    flagged its breakdown as feasible. This is what the GA's lex ranking
    keys on: ``(feasible, score)`` ensures no infeasible candidate ever
    outranks a feasible one, while preserving smooth-score gradients within
    each feasibility class.
    """
    for r in results:
        # Validation-only evaluators have score_contribution == 0; we want
        # the primary scoring evaluator(s) to drive feasibility.
        try:
            if r.score_contribution == 0.0:
                continue
            if r.breakdown.feasible:
                return True
        except AttributeError:
            continue
    return False


def _should_polish(spec: Spec, has_feasible: bool) -> bool:
    """Resolve the tri-state ``polish_with_cmaes`` setting.

    * ``True``  -> always polish (back-compat with explicit user opt-in).
    * ``False`` -> never polish (explicit user opt-out).
    * ``None``  -> auto: polish iff at least one feasible candidate exists
      *and* the GA budget is large enough that polish overhead is justified
      (pop × gens >= 100). Tiny smoke-test runs (pop=8 × gens=2) skip auto-
      polish so the CMA-ES budget doesn't dominate runtime.

    The auto branch reflects the design intent: CMA-ES on infeasible-only
    populations is a waste of evaluations because the smooth gradient is
    dominated by penalty terms, not the true objective surface.
    """
    flag = getattr(spec.optimizer, "polish_with_cmaes", None)
    if flag is True:
        return True
    if flag is False:
        return False
    if not has_feasible:
        return False
    budget = spec.optimizer.population * spec.optimizer.generations
    return budget >= 100


# ---------------------------------------------------------------------------
# Diversity helpers (Item 7)
# ---------------------------------------------------------------------------

def _species_label(c: Candidate) -> str:
    """Topology-family label for species protection. Untagged candidates
    fall into a single 'Untagged' species.
    """
    if c.topology is None:
        return "Untagged"
    return type(c.topology).__name__


def _behaviour_coords(results: list) -> tuple[float, float, float] | None:
    """Extract behaviour-space coords (intended_compliance, parasitic_ratio,
    peak_stress_mpa) from a list of EvaluatorResult, returned log-scaled.

    Returns None when no usable, finite analysis result is present — the
    candidate is then treated as having "no" novelty (skipped from the
    nearest-neighbour computation).
    """
    for r in results:
        try:
            ar = r.analysis_result
        except AttributeError:
            continue
        ic = getattr(ar, "intended_compliance", float("nan"))
        pr = getattr(ar, "parasitic_ratio", float("nan"))
        ps = getattr(ar, "peak_stress_mpa", float("nan"))
        if not (math.isfinite(ic) and math.isfinite(pr) and math.isfinite(ps)):
            continue
        # log-scale; clamp to avoid -inf for tiny / zero values
        return (
            math.log10(max(abs(ic), 1e-12)),
            math.log10(max(pr, 1e-6)),
            math.log10(max(ps, 1e-6)),
        )
    return None


def _novelty_scores(coords: list[tuple[float, float, float] | None], k: int = 5) -> list[float]:
    """Mean distance to K nearest neighbours in behaviour space.

    Candidates with ``None`` coords get novelty = 0.0 (no bonus). Ties allowed.
    """
    n = len(coords)
    out = [0.0] * n
    valid = [(i, c) for i, c in enumerate(coords) if c is not None]
    if len(valid) < 2:
        return out
    eff_k = min(k, len(valid) - 1)
    for i, ci in valid:
        dists: list[float] = []
        for j, cj in valid:
            if j == i:
                continue
            dx = ci[0] - cj[0]
            dy = ci[1] - cj[1]
            dz = ci[2] - cj[2]
            dists.append(math.sqrt(dx * dx + dy * dy + dz * dz))
        dists.sort()
        out[i] = sum(dists[:eff_k]) / eff_k
    return out


def _species_aware_elite_indices(
    ranked: list[int],
    species: list[str],
    elite_n: int,
    min_per_species: int,
) -> list[int]:
    """Pick elite indices from ``ranked`` (already sorted best-first) such
    that each species present in the population gets at least
    ``min_per_species`` slots before global ranking fills the remainder.

    If ``min_per_species == 0`` this returns ``ranked[:elite_n]`` unchanged
    (back-compat).
    """
    if min_per_species <= 0:
        return list(ranked[:elite_n])

    # Reserve up to min_per_species slots per species, drawing the *best* of
    # each species from the global ranking first.
    reserved: dict[str, list[int]] = {}
    for idx in ranked:
        sp = species[idx]
        if len(reserved.setdefault(sp, [])) < min_per_species:
            reserved[sp].append(idx)

    selected: list[int] = []
    for sp_idxs in reserved.values():
        selected.extend(sp_idxs)

    # If we already exceed elite_n, trim — but never below min_per_species
    # per represented species.
    if len(selected) > elite_n:
        # Keep at least min_per_species per species; cap ordering by global rank.
        rank_pos = {idx: pos for pos, idx in enumerate(ranked)}
        # Sort the over-filled selection by global rank.
        selected.sort(key=lambda i: rank_pos.get(i, len(ranked)))
        # Even if the trim leaves more than elite_n we keep them: species
        # protection takes precedence, as specified.
    else:
        # Fill remaining slots by global rank, skipping already-selected.
        already = set(selected)
        for idx in ranked:
            if len(selected) >= elite_n:
                break
            if idx not in already:
                selected.append(idx)
                already.add(idx)

    return selected


def run_ga(
    spec: Spec,
    target_mesh_size: float = 1.5,
    workers: int | str = 1,
    progress_callback: Callable[[int, dict[str, float]], None] | None = None,
) -> dict[str, Any]:
    """Minimal GA with optional multi-process fitness evaluation.

    Parameters
    ----------
    spec:
        Loaded and validated spec; ``spec.optimizer.population`` and
        ``spec.optimizer.generations`` control the run.
    target_mesh_size:
        gmsh target edge length (mm).  Larger → faster but less accurate.
        Use 3.0 for smoke tests, 2.0 for validation, 1.5 for production.
    workers:
        Number of worker processes for parallel fitness evaluation.  Default 1
        (sequential).  Pass ``"auto"``, ``0``, or ``-1`` to use
        ``os.cpu_count()``.  When ``> 1`` a single ``ProcessPoolExecutor`` is
        opened for the entire GA run and reused across all three fitness
        loops (initial scoring, per-generation scoring, top-N validation).

    Returns
    -------
    dict with keys:
        ``best_score_per_gen``, ``mean_score_per_gen``,
        ``best_candidate``, ``best_score``, ``resolved_population``,
        ``resolved_generations`` (the latter two reflect any
        ``exploration_mode`` scaling applied to the spec values).
    """
    # === NSGA-II (Item 6) ===
    if getattr(spec.optimizer, "multi_objective", False):
        from flexure_designer.optimizer_nsga import run_nsga
        return run_nsga(spec, target_mesh_size, workers, progress_callback)
    # === end NSGA-II ===

    import os
    from concurrent.futures import ProcessPoolExecutor
    from contextlib import nullcontext

    from flexure_designer.pipeline import _effective_pipeline, run_pipeline
    from flexure_designer.spec import SeederTemplate

    # Resolve worker count.  "auto"/0/-1 → os.cpu_count().
    if workers in (0, "auto", -1):
        workers = max(1, os.cpu_count() or 1)
    workers = int(workers)

    # Determinism note: ``executor.map`` preserves input order, and worker
    # processes never touch the parent's RNG (selection/mutation/crossover all
    # run in-parent), so parallel runs produce the same scores as sequential.

    rng = random.Random(42)

    # Phase 5 #18 (Path A v0): exploration_mode scales pop/gens AFTER the
    # user's explicit values, so explicit values always win.
    #
    # * "deep" raises pop/gens to a floor (300 / 100) when the user's
    #   explicit values are at or below the standard default — so callers
    #   can flip a single flag to enable a real topology hunt without
    #   having to also bump pop/gens by hand.
    # * "fast" caps pop/gens for smoke tests (≤30 / ≤15) and disables the
    #   topology-mutation pass entirely (see below).
    # * "standard" (default) passes through verbatim.
    _expl_mode = getattr(spec.optimizer, "exploration_mode", "standard")
    if _expl_mode == "deep":
        # Apply pop/gens floors INDEPENDENTLY: a user passing pop=200 + gens=50
        # still wants gens lifted to 100. Explicit large values still win
        # because max() never lowers them.
        pop_size = max(spec.optimizer.population, 300)
        n_gens = max(spec.optimizer.generations, 100)
    elif _expl_mode == "fast":
        pop_size = min(spec.optimizer.population, 30)
        n_gens = min(spec.optimizer.generations, 15)
    else:  # "standard"
        pop_size = spec.optimizer.population
        n_gens = spec.optimizer.generations

    # ------------------------------------------------------------------ pipeline config
    pipeline_cfg = _effective_pipeline(spec)

    # Determine max promote_top_n across validation evaluators (for top-N re-evaluation)
    promote_top_n_values = [
        e.promote_top_n
        for e in pipeline_cfg.evaluators
        if e.enabled and e.validation_only and e.promote_top_n is not None
    ]
    max_promote_n: int = max(promote_top_n_values) if promote_top_n_values else 0

    # Per-candidate target_mesh_size: use first FEA evaluator's mesh_size, else param
    _fea_configs = [
        e for e in pipeline_cfg.evaluators
        if e.enabled and e.method.value == "fea" and not e.validation_only
    ]
    if _fea_configs and _fea_configs[0].target_mesh_size is not None:
        _eff_mesh_size = _fea_configs[0].target_mesh_size
    else:
        _eff_mesh_size = target_mesh_size

    # ------------------------------------------------------------------ seed
    population: list[Candidate] = []

    # Prefer pipeline.seeders if specified; fall back to optimizer.seeding (back-compat)
    if pipeline_cfg.seeders is not None:
        for sc in pipeline_cfg.seeders:
            if not sc.enabled or sc.count == 0:
                continue
            seeder_fn = _SEEDER_REGISTRY.get(sc.template.value)
            if seeder_fn is None:
                continue
            for i in range(sc.count):
                try:
                    if sc.template == SeederTemplate.BRIDGE_AMPLIFIER_FIXED and sc.v_angle_deg is not None:
                        population.append(seed_bridge_amplifier_fixed(spec, rng_seed=i, v_angle_deg=sc.v_angle_deg))
                    else:
                        population.append(seeder_fn(spec, rng_seed=i))
                except Exception:
                    pass
                if len(population) >= pop_size:
                    break
            if len(population) >= pop_size:
                break
    else:
        # Auto-augment: when AP is mid-plate, the single-stage parallel-blade
        # seed cannot produce a feasible flexure. Quietly inject compound
        # parallel-blade seeds so the GA has a viable starting topology.
        seeding_entries = list(spec.optimizer.seeding)
        if _ap_is_far_from_platform(spec):
            has_compound = any(
                e.template in (
                    SeederTemplate.COMPOUND_PARALLEL_BLADE,
                    "compound_parallel_blade",
                )
                for e in seeding_entries
            )
            if not has_compound:
                # Steal half of every parallel_double_blade allocation for the
                # compound variant — they share the same job (translate
                # platform under actuator force), but the compound version
                # works for mid-plate AP.
                from flexure_designer.spec import SeederConfig
                augmented: list[SeederConfig] = []
                for e in seeding_entries:
                    if e.template in (
                        SeederTemplate.PARALLEL_DOUBLE_BLADE,
                        "parallel_double_blade",
                    ) and e.count >= 2:
                        keep = e.count // 2
                        compound_count = e.count - keep
                        augmented.append(SeederConfig(
                            template=SeederTemplate.PARALLEL_DOUBLE_BLADE,
                            count=keep,
                        ))
                        augmented.append(SeederConfig(
                            template=SeederTemplate.COMPOUND_PARALLEL_BLADE,
                            count=compound_count,
                        ))
                    else:
                        augmented.append(e)
                seeding_entries = augmented

        for entry in seeding_entries:
            for i in range(entry.count):
                t = entry.template.value if hasattr(entry.template, "value") else entry.template
                if t == "parallel_double_blade":
                    population.append(seed_parallel_double_blade(spec, rng_seed=i))
                elif t == "compound_parallel_blade":
                    population.append(seed_compound_parallelogram(spec, rng_seed=i))
                elif t == "random":
                    population.append(seed_random(spec, rng_seed=i + 10_000))
                elif t == "blank":
                    population.append(Candidate(cuts=[]))
                if len(population) >= pop_size:
                    break
            if len(population) >= pop_size:
                break

    while len(population) < pop_size:
        population.append(seed_random(spec, rng_seed=rng.randrange(1 << 30)))
    population = population[:pop_size]

    # ------------------------------------------------------------------ fitness (via pipeline)
    # Open one executor for the entire GA run when workers > 1; otherwise use
    # a no-op context.  ProcessPoolExecutor uses spawn on macOS, so the
    # module-level ``_evaluate_one`` must be importable (it is).
    executor_ctx = (
        ProcessPoolExecutor(max_workers=workers) if workers > 1 else nullcontext()
    )

    # Diversity / continuation knobs (Item 7)
    min_per_species = getattr(spec.optimizer, "diversity_min_per_species", 0)
    novelty_weight = getattr(spec.optimizer, "novelty_weight", 0.0)
    penalty_continuation = getattr(spec.optimizer, "penalty_continuation", False)
    # Phase 5 #18 (Path A v1+): in deep-exploration mode, automatically enable
    # species protection so topology-mutated candidates aren't out-competed by
    # local-mutation descendants. Only kicks in when the user hasn't set their
    # own non-zero value — explicit user values always win.
    if _expl_mode == "deep" and min_per_species == 0:
        min_per_species = max(2, pop_size // 20)

    # AP-position search inside actuator_allowed_area (AP jitter).
    # When enabled AND AA is set on the spec, every evaluation re-samples the
    # actuator_pad.center uniformly inside the AA polygon and uses that
    # jittered spec for the candidate's score. The best AP centre seen across
    # the whole run is tracked and returned in the log dict.
    ap_search_enabled = bool(
        getattr(spec.optimizer, "search_actuator_position", True)
        and spec.regions.actuator_allowed_area is not None
    )
    aa_polygon = None
    if ap_search_enabled:
        try:
            from flexure_designer.geometry import region_polygon
            aa_polygon = region_polygon(spec, "actuator_allowed_area")
            # Setting AA *is* the user's request for AP-search: "GA, find a good
            # AP location inside this area." We sample inside AA every eval
            # regardless of where the explicit AP sits — the explicit AP is just
            # a placeholder for runs without AA. Specs that use V1 seeders which
            # require AP near the platform should simply omit AA.
        except Exception:
            aa_polygon = None
            ap_search_enabled = False
    best_ap_centre: tuple[float, float] | None = None

    # Surrogate screening (Item 8) — optional GP that learns from FEA observations
    # and skips FEA on candidates highly likely to score below the current best.
    surrogate = None
    if getattr(spec.optimizer, "surrogate_enabled", False):
        try:
            from flexure_designer.surrogate import SurrogateModel
            surrogate = SurrogateModel(
                warmup_evals=spec.optimizer.surrogate_warmup_evals,
            )
        except Exception:
            surrogate = None
    surrogate_best_seen: float = float("-inf")
    _SURROGATE_SKIP_SCORE = -1e6  # sentinel: same magnitude as exception path

    with executor_ctx as executor:
        # Per-evaluation AP centres in the most recent _evaluate_pop call
        # (parallel-indexed with the returned scored list). Used by the run-log
        # to recover the AP centre that produced the best score.
        last_eval_ap_centres: list[tuple[float, float] | None] = []

        def _evaluate_pop(
            pop: list[Candidate],
            is_top_n: bool,
            penalty_scale: float = 1.0,
        ) -> list[tuple[float, list]]:
            # Build per-candidate specs. With AP-search enabled we sample a
            # fresh AP centre inside AA for each candidate and evaluate against
            # that jittered spec. Otherwise reuse the original spec.
            ap_centres: list[tuple[float, float] | None] = []
            specs: list[Spec] = []
            if ap_search_enabled and aa_polygon is not None:
                for _ in pop:
                    centre = _sample_point_in_polygon(aa_polygon, rng)
                    ap_centres.append(centre)
                    specs.append(_spec_with_ap_centre(spec, centre))
            else:
                ap_centres = [None] * len(pop)
                specs = [spec] * len(pop)

            last_eval_ap_centres.clear()
            last_eval_ap_centres.extend(ap_centres)

            # Back-compat: keep the 3-tuple form when scale is unchanged so
            # existing tests that monkeypatch ``_evaluate_one`` keep working.
            if penalty_scale == 1.0:
                args_iter: list = [(c, s, is_top_n) for c, s in zip(pop, specs)]
            else:
                args_iter = [(c, s, is_top_n, penalty_scale) for c, s in zip(pop, specs)]

            # Surrogate screening: ask the GP whether to skip FEA on each
            # candidate. We never screen during top-N validation passes since
            # those drive the polished result rendering.
            if surrogate is not None and not is_top_n:
                results: list[tuple[float, list]] = []
                fea_args: list = []
                fea_indices: list[int] = []
                for i, c in enumerate(pop):
                    skip, _reason = surrogate.should_skip_fea(
                        c,
                        current_best=surrogate_best_seen,
                        sigma_threshold=spec.optimizer.surrogate_sigma_threshold,
                        score_floor_ratio=spec.optimizer.surrogate_score_floor_ratio,
                    )
                    if skip:
                        results.append((_SURROGATE_SKIP_SCORE, []))
                    else:
                        results.append(None)  # type: ignore[arg-type]
                        fea_args.append(args_iter[i])
                        fea_indices.append(i)
                if fea_args:
                    if workers > 1:
                        fea_results = list(executor.map(_evaluate_one, fea_args))
                    else:
                        fea_results = [_evaluate_one(a) for a in fea_args]
                    for idx, (score, diag) in zip(fea_indices, fea_results):
                        results[idx] = (score, diag)
                        # Update the surrogate with the real observation.
                        try:
                            feat = surrogate.featurize(pop[idx])
                            surrogate.update(feat, score)
                        except Exception:
                            pass
                return results  # type: ignore[return-value]

            if workers > 1:
                return list(executor.map(_evaluate_one, args_iter))
            return [_evaluate_one(a) for a in args_iter]

        # Initial evaluation: gen-0 with the softest penalty scale when
        # continuation is on (matches the schedule used inside the loop).
        initial_scale = 0.3 if penalty_continuation else 1.0
        scored: list[tuple[float, list]] = _evaluate_pop(
            population, is_top_n=False, penalty_scale=initial_scale,
        )
        scores = [s for s, _ in scored]
        # Track the best *real* (non-surrogate-skipped) score for the LCB rule.
        if surrogate is not None:
            real_scores = [s for s in scores if s > _SURROGATE_SKIP_SCORE]
            if real_scores:
                surrogate_best_seen = max(surrogate_best_seen, max(real_scores))
        # Lex keys: (feasible, score). Python tuples compare lexicographically,
        # so a feasible candidate always outranks an infeasible one regardless
        # of the smooth score. See ``oracle.feasibility_from_analysis``.
        lex_keys: list[tuple[bool, float]] = [
            (_feasibility_from_results(results), s) for s, results in scored
        ]

        best_idx = max(range(len(scores)), key=lambda i: lex_keys[i])
        best_overall: tuple[Candidate, float] = (population[best_idx], scores[best_idx])
        best_overall_lex: tuple[bool, float] = lex_keys[best_idx]
        best_diagnostics: list = scored[best_idx][1]
        if ap_search_enabled and last_eval_ap_centres:
            best_ap_centre = last_eval_ap_centres[best_idx]

        # Capture the generation-0 candidate (the best of the initial seeded
        # population) so the result UI can render a "before vs after" view.
        # We deep-copy to insulate the snapshot from any subsequent mutation
        # of `population` in-place (e.g., via elitism deep-copy paths).
        initial_candidate: Candidate | None = copy.deepcopy(population[best_idx])
        initial_score: float = scores[best_idx]

        best_per_gen: list[float] = []
        mean_per_gen: list[float] = []

        # ------------------------------------------------------------------ evolution
        for _gen in range(n_gens):
            elite_n = max(1, pop_size // 10)
            ranked = sorted(range(len(scores)), key=lambda i: lex_keys[i], reverse=True)

            # Novelty-augmented lex keys for tournament selection (Item 7).
            # best_overall tracking still uses the raw `lex_keys` — novelty
            # is an exploration pressure, not a fitness redefinition.
            if novelty_weight > 0:
                coords = [_behaviour_coords(results) for _, results in scored]
                novelty = _novelty_scores(coords, k=5)
                sel_lex_keys: list[tuple[bool, float]] = [
                    (lex_keys[i][0], lex_keys[i][1] + novelty_weight * novelty[i])
                    for i in range(len(scores))
                ]
            else:
                sel_lex_keys = lex_keys

            # Species-aware elitism (Item 7).
            species = [_species_label(c) for c in population]
            elite_idxs = _species_aware_elite_indices(
                ranked, species, elite_n, min_per_species,
            )

            new_pop: list[Candidate] = []
            for i in elite_idxs:
                new_pop.append(copy.deepcopy(population[i]))

            # Fill remainder via tournament selection + crossover + mutation
            while len(new_pop) < pop_size:
                t_a = rng.sample(range(len(scores)), 3)
                winner_a = max(t_a, key=lambda i: sel_lex_keys[i])
                t_b = rng.sample(range(len(scores)), 3)
                winner_b = max(t_b, key=lambda i: sel_lex_keys[i])

                if rng.random() < spec.optimizer.crossover_rate:
                    child = spatial_crossover(population[winner_a], population[winner_b], rng, spec=spec)
                else:
                    child = copy.deepcopy(population[winner_a])

                if rng.random() < spec.optimizer.mutation_rate:
                    child = mutate(child, spec, rng)

                # Phase 5 #18 (Path A v0): low-probability topology-level
                # mutation that can hop to a different parametric family.
                # Runs *after* local mutation so a hop replaces the whole
                # cut-set rather than getting overwritten.
                if _expl_mode != "fast":
                    from flexure_designer.topology_mutations import (
                        TOPOLOGY_MUTATION_RATE,
                        TOPOLOGY_MUTATIONS,
                    )
                    if rng.random() < TOPOLOGY_MUTATION_RATE and TOPOLOGY_MUTATIONS:
                        mutation_name = rng.choice(list(TOPOLOGY_MUTATIONS.keys()))
                        topo_mutation = TOPOLOGY_MUTATIONS[mutation_name]
                        hopped = topo_mutation(child, spec, rng)
                        if hopped is not None:
                            child = hopped

                new_pop.append(child)

            # Trim if species protection over-filled (selected > elite_n).
            population = new_pop[:pop_size]

            # Penalty continuation schedule for THIS generation's evaluation.
            # _gen runs 0..n_gens-1; ramp linearly from 0.3 → 1.0.
            if penalty_continuation:
                t = (_gen + 1) / max(1, n_gens)
                gen_penalty_scale = 0.3 + 0.7 * t
            else:
                gen_penalty_scale = 1.0

            scored = _evaluate_pop(
                population, is_top_n=False, penalty_scale=gen_penalty_scale,
            )
            scores = [s for s, _ in scored]
            if surrogate is not None:
                real_scores = [s for s in scores if s > _SURROGATE_SKIP_SCORE]
                if real_scores:
                    surrogate_best_seen = max(surrogate_best_seen, max(real_scores))
            lex_keys = [
                (_feasibility_from_results(results), s) for s, results in scored
            ]

            gen_best_idx = max(range(len(scores)), key=lambda i: lex_keys[i])
            gen_best = scores[gen_best_idx]
            gen_best_lex = lex_keys[gen_best_idx]

            # Top-N validation pass — batched parallel call, then build diagnostics
            gen_diagnostics: dict[str, Any] = {"gen": _gen}
            if max_promote_n > 0:
                # Use fresh ranking from new-population lex keys: `ranked` is the OLD
                # population's ranking and its indices no longer map to the same candidates
                # after population replacement (elitism still uses `ranked` correctly).
                top_n_indices = sorted(range(len(scores)), key=lambda i: lex_keys[i], reverse=True)[:max_promote_n]
                top_n_pop = [population[ti] for ti in top_n_indices]
                top_n_scored = _evaluate_pop(top_n_pop, is_top_n=True)
                for ti, (_, val_results) in zip(top_n_indices, top_n_scored):
                    val_diag = [
                        {
                            "method": r.method.value,
                            "score_contribution": r.score_contribution,
                            "elapsed_ms": r.elapsed_ms,
                            **r.diagnostics,
                        }
                        for r in val_results
                        if r.diagnostics.get("method") != r.method.value  # avoid duplicate key
                    ]
                    gen_diagnostics[f"top_n_candidate_{ti}"] = val_diag

            if gen_best_lex > best_overall_lex:
                best_overall = (population[gen_best_idx], gen_best)
                best_overall_lex = gen_best_lex
                best_diagnostics = scored[gen_best_idx][1]
                if ap_search_enabled and last_eval_ap_centres:
                    best_ap_centre = last_eval_ap_centres[gen_best_idx]

            gen_mean = sum(scores) / len(scores)
            best_per_gen.append(gen_best)
            mean_per_gen.append(gen_mean)

            if progress_callback is not None:
                try:
                    progress_callback(_gen, {"best": gen_best, "mean": gen_mean})
                except Exception:
                    pass  # never let a callback crash the GA

        # === CMA-ES polish (Item 4) ===
        has_feasible = bool(best_overall_lex[0])
        if _should_polish(spec, has_feasible):
            try:
                from flexure_designer.polish_cmaes import polish_top_k

                top_k_n = max(3, pop_size // 4)
                # Rank by lex key (feasible first, then score), then keep only
                # FEASIBLE candidates: polishing infeasibles is misleading
                # because the smooth gradient there is dominated by penalty
                # terms rather than the true objective surface.
                ranked_idx = sorted(
                    range(len(scores)), key=lambda i: lex_keys[i], reverse=True
                )
                feasible_idx = [i for i in ranked_idx if lex_keys[i][0]][:top_k_n]
                top_k_cands = [population[i] for i in feasible_idx]

                if top_k_cands:
                    # Cap budget when auto-triggered: user may not have set
                    # cmaes_max_evals explicitly, so use a reasonable 50-eval
                    # cap unless the user opted-in (polish_with_cmaes=True),
                    # in which case honour their cmaes_max_evals.
                    user_forced = spec.optimizer.polish_with_cmaes is True
                    user_max_evals = getattr(spec.optimizer, "cmaes_max_evals", 100)
                    max_evals = user_max_evals if user_forced else min(user_max_evals, 50)

                    # If AP-search is enabled, freeze the AP at the best
                    # centre found so far for the polish phase; polishing
                    # the AP at the same time as cut geometry would muddy
                    # CMA-ES's gradient signal.
                    polish_spec = (
                        _spec_with_ap_centre(spec, best_ap_centre)
                        if (ap_search_enabled and best_ap_centre is not None)
                        else spec
                    )

                    def _polish_fitness(c: Candidate) -> float:
                        return _evaluate_one((c, polish_spec, False))[0]

                    polished_cands = polish_top_k(
                        top_k_cands,
                        polish_spec,
                        fitness_fn=_polish_fitness,
                        max_evals_per_class=max_evals,
                    )
                    for pc in polished_cands:
                        s, diag = _evaluate_one((pc, polish_spec, False))
                        polished_lex = (_feasibility_from_results(diag), s)
                        if polished_lex > best_overall_lex:
                            best_overall = (pc, s)
                            best_overall_lex = polished_lex
                            best_diagnostics = diag
            except Exception:
                # Polish is opportunistic: never let it crash the GA result.
                pass
        # === end CMA-ES polish ===

        # === Manufacturing-aware polish (Phase 3 #18, additive variant) ===
        # Off by default: only runs when the spec opts in via
        # ``fab.polish_strategy`` AND material density is set.
        #
        # Routing is via ``dispatch_polish``, which returns either:
        #   * a :class:`Candidate` (for ``density_polish``: geometry rewrite),
        #   * a :class:`PolishReport` (legacy ``additive_mass_min`` / skip),
        # Mixed return type is intentional — see polish_manufacturing.
        manufacturing_polish_report = None
        manufacturing_polish_skipped_reason: str | None = None
        try:
            if getattr(spec.fab, "polish_strategy", None) is not None:
                from flexure_designer.polish_manufacturing import (
                    PolishReport,
                    dispatch_polish,
                )

                polish_result = dispatch_polish(best_overall[0], spec)
                if isinstance(polish_result, PolishReport):
                    # Legacy graph-level polish: attach as report metadata.
                    manufacturing_polish_report = polish_result
                    if polish_result.skipped:
                        manufacturing_polish_skipped_reason = polish_result.reason
                else:
                    # density_polish returned a Candidate. Re-evaluate it
                    # through the same pipeline used elsewhere (CMA-ES polish
                    # at line ~1177) and only promote when the lex key
                    # (feasibility, score) does not regress.
                    polished_cand = polish_result
                    try:
                        s_p, diag_p = _evaluate_one(
                            (polished_cand, spec, False)
                        )
                        polished_lex = (
                            _feasibility_from_results(diag_p), s_p,
                        )
                        if polished_lex >= best_overall_lex:
                            best_overall = (polished_cand, s_p)
                            best_overall_lex = polished_lex
                            best_diagnostics = diag_p
                        else:
                            manufacturing_polish_skipped_reason = (
                                "density_polish regressed lex key — kept "
                                "pre-polish candidate."
                            )
                    except Exception as exc:
                        manufacturing_polish_skipped_reason = (
                            f"density_polish re-evaluation failed: {exc!r}"
                        )
        except Exception:
            # Polish is opportunistic: never let it crash the GA result.
            manufacturing_polish_report = None
        # === end Manufacturing-aware polish ===

    # Serialize pipeline summary for the best candidate
    pipeline_summary = []
    for r in best_diagnostics:
        try:
            pipeline_summary.append({
                "method": r.method.value,
                "score_contribution": r.score_contribution,
                "elapsed_ms": r.elapsed_ms,
                "diagnostics": r.diagnostics,
            })
        except Exception:
            pass

    out: dict[str, Any] = {
        "best_score_per_gen": best_per_gen,
        "mean_score_per_gen": mean_per_gen,
        "best_candidate": best_overall[0],
        "best_score": best_overall[1],
        # Phase 5 #18 (Path A v0): post-exploration_mode-scaling values
        # so callers/tests can introspect the actual run budget.
        "resolved_population": pop_size,
        "resolved_generations": n_gens,
        "best_feasible": bool(best_overall_lex[0]),
        "pipeline_summary": pipeline_summary,
        "initial_candidate": initial_candidate,
        "initial_score": initial_score,
        "best_actuator_pad_center": (
            (float(best_ap_centre[0]), float(best_ap_centre[1]))
            if (ap_search_enabled and best_ap_centre is not None)
            else None
        ),
    }
    if surrogate is not None:
        out["surrogate_skip_count"] = surrogate.skip_count
        out["surrogate_stats"] = surrogate.stats()
    # Phase 3 #18: attach the additive-polish report when the spec
    # requested it (None when the spec didn't opt in).
    try:
        out["manufacturing_polish_report"] = manufacturing_polish_report  # type: ignore[name-defined]
    except NameError:
        out["manufacturing_polish_report"] = None
    try:
        out["manufacturing_polish_skipped_reason"] = (
            manufacturing_polish_skipped_reason  # type: ignore[name-defined]
        )
    except NameError:
        out["manufacturing_polish_skipped_reason"] = None
    return out
