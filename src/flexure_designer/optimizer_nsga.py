"""NSGA-II multi-objective optimisation for flexure design.

Maintains a Pareto frontier across user-selected objectives instead of
collapsing them to a scalar. Off by default; enable with
``spec.optimizer.multi_objective: true`` (or ``--multiobjective`` from the CLI).

References
----------
- Deb et al. 2002 ("A Fast and Elitist Multiobjective Genetic Algorithm:
  NSGA-II").
- DEAP's ``deap.tools.selNSGA2`` and ``deap.tools.sortNondominated`` provide
  the non-dominated sorting + crowding-distance selection.

Design notes
------------
* Reuses the same seeders, mutation, and crossover from ``optimizer.py`` —
  this is purely a different *selection* strategy.
* All objectives are converted to "maximise" form internally (negate any
  "minimise" axes) so DEAP's selNSGA2 handles them uniformly.
* The pipeline runs in non-validation mode (``is_top_n=False``); we read
  objective values off the **first** evaluator's ``analysis_result``.
* Failures (exceptions, NaN, non-finite) are mapped to a sentinel
  ``-1e6`` per-objective so dominance comparisons still work.
"""
from __future__ import annotations

import copy
import math
import random
from collections.abc import Callable
from typing import Any

from deap import tools as deap_tools

from flexure_designer.encoding import Candidate
from flexure_designer.spec import Spec


# ---------------------------------------------------------------------------
# Objective registry
# ---------------------------------------------------------------------------

# Each entry maps name → (extractor, direction).
# direction: +1 → maximise; -1 → minimise (we'll negate before handing to
# selNSGA2 so it's always a maximisation problem internally).
#
# Extractors take (analysis_result, spec) and return a float. Some don't need
# the spec — they ignore it. All accept both.

def _obj_parasitic_ratio(ar, spec) -> float:
    return float(ar.parasitic_ratio)


def _obj_stroke_achievement(ar, spec) -> float:
    """How close is achievable_stroke to target_stroke (1.0 = perfect)?

    Returns a value in (-inf, 1] — 1.0 is perfect, lower is worse.
    Mirrors the Gaussian shape used by ``fitness.score`` but here we
    expose the underlying (1 - |ratio - 1|) signal directly so NSGA-II
    sees a smoother gradient.
    """
    if not (math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0):
        return -1e6
    achievable_stroke = spec.motion.max_actuator_force_n * ar.intended_compliance
    stroke_ratio = achievable_stroke / spec.motion.target_stroke
    return 1.0 - abs(stroke_ratio - 1.0)


def _obj_stress_margin(ar, spec) -> float:
    """Fraction of yield/SF margin remaining (1.0 = unstressed, <0 = overstressed)."""
    yield_allowable = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    if not math.isfinite(ar.peak_stress_mpa):
        return -1e6
    return float((yield_allowable - ar.peak_stress_mpa) / yield_allowable)


def _obj_amplification(ar, spec) -> float:
    """Closeness of achieved/target amplification ratio to 1.0."""
    target_amp = spec.motion.amplification_ratio
    if target_amp == 1.0:
        return 0.0
    if not (math.isfinite(ar.achieved_amplification) and ar.achieved_amplification > 0):
        return -1e6
    return -abs(ar.achieved_amplification / target_amp - 1.0)


def _obj_rotational_stiffness(ar, spec) -> float:
    """log10(intended / parasitic_theta); higher is rotationally stiffer."""
    if not (ar.parasitic_compliance_theta > 0 and math.isfinite(ar.parasitic_compliance_theta)):
        return -1e6
    if not (math.isfinite(ar.intended_compliance) and ar.intended_compliance > 0):
        return -1e6
    ratio = ar.intended_compliance / max(ar.parasitic_compliance_theta, 1e-12)
    return math.log10(max(ratio, 1.0))


def _obj_off_axis_coupling(ar, spec) -> float:
    """Negative coupling (so larger = better, since coupling is to be minimised)."""
    if not (math.isfinite(ar.off_axis_coupling) and ar.off_axis_coupling >= 0):
        return -1e6
    return -float(ar.off_axis_coupling)


_OBJECTIVES: dict[str, tuple[Callable[[Any, Spec], float], int]] = {
    "parasitic_ratio": (_obj_parasitic_ratio, +1),
    "stroke_achievement": (_obj_stroke_achievement, +1),
    "stress_margin": (_obj_stress_margin, +1),
    "amplification": (_obj_amplification, +1),
    "rotational_stiffness": (_obj_rotational_stiffness, +1),
    "off_axis_coupling": (_obj_off_axis_coupling, +1),
}


def extract_objectives(ar, spec: Spec, names: list[str]) -> tuple[float, ...]:
    """Map an AnalysisResult to a tuple of objective values (all maximised).

    Any NaN or non-finite negative-direction extracted value is mapped to
    the sentinel -1e6 so DEAP's dominance comparisons remain well-defined.
    """
    out: list[float] = []
    for name in names:
        if name not in _OBJECTIVES:
            raise ValueError(
                f"Unknown objective {name!r}; available: {list(_OBJECTIVES)}"
            )
        extractor, direction = _OBJECTIVES[name]
        try:
            v = extractor(ar, spec)
        except Exception:
            v = -1e6
        if v != v:  # NaN
            v = -1e6
        if not math.isfinite(v):
            # Allow finite -1e6 but cap +inf and -inf
            v = -1e6 if v < 0 else 1e6
        out.append(float(direction) * float(v))
    return tuple(out)


# ---------------------------------------------------------------------------
# DEAP Individual wrapper
# ---------------------------------------------------------------------------

class _MOIndividual:
    """Lightweight DEAP-compatible container holding a Candidate + fitness.

    DEAP's selNSGA2 only needs ``individual.fitness`` to expose ``values``
    (tuple), ``valid`` (bool), ``wvalues`` (signed tuple) and ``weights``.
    We provide the minimum surface area. (No ``__slots__`` — selNSGA2 may
    attach bookkeeping attributes on the individual.)
    """

    def __init__(self, candidate: Candidate, fitness: "_MOFitness") -> None:
        self.candidate = candidate
        self.fitness = fitness


class _MOFitness:
    """Mimics DEAP's Fitness API (multi-objective, all weights = +1).

    Note: no ``__slots__`` — DEAP's ``selNSGA2`` attaches a ``crowding_dist``
    attribute to each individual's fitness in-place, and we want that to work.
    """

    def __init__(self, n_objectives: int) -> None:
        self.weights: tuple[float, ...] = (1.0,) * n_objectives
        self._values: tuple[float, ...] = ()
        self.crowding_dist: float = 0.0

    @property
    def values(self) -> tuple[float, ...]:
        return self._values

    @values.setter
    def values(self, vals: tuple[float, ...]) -> None:
        self._values = tuple(vals)

    @values.deleter
    def values(self) -> None:
        self._values = ()

    @property
    def valid(self) -> bool:
        return len(self._values) > 0

    @property
    def wvalues(self) -> tuple[float, ...]:
        # DEAP uses wvalues for dominance comparisons; same as values when
        # weights are all +1 (we already negated minimise-axes).
        return tuple(w * v for w, v in zip(self.weights, self._values))

    # DEAP's selNSGA2 calls fitness.dominates; the default deap.base.Fitness
    # implements it from wvalues. We replicate Pareto dominance here.
    def dominates(self, other: "_MOFitness", obj=slice(None)) -> bool:
        a = self.wvalues[obj] if isinstance(obj, slice) else self.wvalues
        b = other.wvalues[obj] if isinstance(obj, slice) else other.wvalues
        if isinstance(a, float):
            a = (a,)
            b = (b,)
        not_equal = False
        for av, bv in zip(a, b):
            if av > bv:
                not_equal = True
            elif av < bv:
                return False
        return not_equal

    def __lt__(self, other: "_MOFitness") -> bool:
        return self.wvalues < other.wvalues

    def __le__(self, other: "_MOFitness") -> bool:
        return self.wvalues <= other.wvalues

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _MOFitness):
            return NotImplemented
        return self.wvalues == other.wvalues

    def __hash__(self) -> int:
        return hash(self.wvalues)


# ---------------------------------------------------------------------------
# Evaluation helper
# ---------------------------------------------------------------------------

def _evaluate_one_mo(
    candidate: Candidate, spec: Spec, objective_names: list[str]
) -> tuple[float, ...]:
    """Run the pipeline (non-validation) and extract objective tuple.

    On any pipeline-level failure, returns a tuple of -1e6 sentinels.
    """
    from flexure_designer.pipeline import run_pipeline

    try:
        _total, results = run_pipeline(candidate, spec, is_top_n=False)
    except Exception:
        return tuple(-1e6 for _ in objective_names)
    if not results:
        return tuple(-1e6 for _ in objective_names)
    # Use the first (non-validation) evaluator's analysis_result
    ar = results[0].analysis_result
    return extract_objectives(ar, spec, objective_names)


# ---------------------------------------------------------------------------
# Main NSGA-II loop
# ---------------------------------------------------------------------------

def run_nsga(
    spec: Spec,
    target_mesh_size: float = 1.5,
    workers: int | str = 1,
    progress_callback: Callable[[int, dict[str, float]], None] | None = None,
) -> dict[str, Any]:
    """NSGA-II Pareto-frontier search.

    Returns a dict shaped like ``run_ga``'s return but with extra
    ``pareto_frontier`` and ``objective_names`` keys.
    """
    from flexure_designer.optimizer import (
        _SEEDER_REGISTRY,
        mutate,
        seed_bridge_amplifier_fixed,
        seed_random,
        spatial_crossover,
    )
    from flexure_designer.pipeline import _effective_pipeline
    from flexure_designer.spec import SeederTemplate

    objective_names: list[str] = list(getattr(spec.optimizer, "objectives", None) or [])
    if not objective_names:
        objective_names = ["parasitic_ratio", "stroke_achievement", "stress_margin"]
    n_obj = len(objective_names)

    rng = random.Random(42)
    pop_size = spec.optimizer.population
    n_gens = spec.optimizer.generations

    pipeline_cfg = _effective_pipeline(spec)

    # ------------------------------------------------------------------ seed
    population: list[Candidate] = []
    if pipeline_cfg.seeders is not None:
        for sc in pipeline_cfg.seeders:
            if not sc.enabled or sc.count == 0:
                continue
            seeder_fn = _SEEDER_REGISTRY.get(sc.template.value)
            if seeder_fn is None:
                continue
            for i in range(sc.count):
                try:
                    if (
                        sc.template == SeederTemplate.BRIDGE_AMPLIFIER_FIXED
                        and sc.v_angle_deg is not None
                    ):
                        population.append(
                            seed_bridge_amplifier_fixed(spec, rng_seed=i, v_angle_deg=sc.v_angle_deg)
                        )
                    else:
                        population.append(seeder_fn(spec, rng_seed=i))
                except Exception:
                    pass
                if len(population) >= pop_size:
                    break
            if len(population) >= pop_size:
                break

    while len(population) < pop_size:
        population.append(seed_random(spec, rng_seed=rng.randrange(1 << 30)))
    population = population[:pop_size]

    # ------------------------------------------------------------------ wrap as MO individuals
    individuals: list[_MOIndividual] = []
    n_evals = 0
    for cand in population:
        fit = _MOFitness(n_obj)
        fit.values = _evaluate_one_mo(cand, spec, objective_names)
        individuals.append(_MOIndividual(cand, fit))
        n_evals += 1

    best_scalar_per_gen: list[float] = []
    mean_scalar_per_gen: list[float] = []

    def _scalar_of(ind: _MOIndividual) -> float:
        return float(sum(ind.fitness.values))

    # ------------------------------------------------------------------ NSGA-II loop
    # Initial sort to assign crowding distances
    individuals = deap_tools.selNSGA2(individuals, len(individuals))

    for gen in range(n_gens):
        # Tournament-by-crowding selection (binary tournament on (rank, crowd))
        offspring: list[_MOIndividual] = []
        while len(offspring) < pop_size:
            parent_a = _binary_tournament(individuals, rng)
            parent_b = _binary_tournament(individuals, rng)

            if rng.random() < spec.optimizer.crossover_rate:
                child_cand = spatial_crossover(parent_a.candidate, parent_b.candidate, rng, spec=spec)
            else:
                child_cand = copy.deepcopy(parent_a.candidate)

            if rng.random() < spec.optimizer.mutation_rate:
                child_cand = mutate(child_cand, spec, rng)

            child_fit = _MOFitness(n_obj)
            child_fit.values = _evaluate_one_mo(child_cand, spec, objective_names)
            offspring.append(_MOIndividual(child_cand, child_fit))
            n_evals += 1

        # Combined population, then non-dominated truncation back to pop_size
        combined = individuals + offspring
        individuals = deap_tools.selNSGA2(combined, pop_size)

        scalars = [_scalar_of(ind) for ind in individuals]
        gen_best = max(scalars)
        gen_mean = sum(scalars) / max(len(scalars), 1)
        best_scalar_per_gen.append(gen_best)
        mean_scalar_per_gen.append(gen_mean)

        if progress_callback is not None:
            try:
                progress_callback(gen, {"best": gen_best, "mean": gen_mean})
            except Exception:
                pass

    # ------------------------------------------------------------------ extract Pareto frontier
    fronts = deap_tools.sortNondominated(individuals, len(individuals), first_front_only=True)
    front0 = fronts[0] if fronts else []
    pareto_frontier: list[tuple[Candidate, tuple[float, ...]]] = [
        (ind.candidate, tuple(ind.fitness.values)) for ind in front0
    ]

    # Pick a single representative: the front-0 member with highest L2 norm of objectives.
    if front0:
        def _l2(ind: _MOIndividual) -> float:
            return math.sqrt(sum(v * v for v in ind.fitness.values))
        rep = max(front0, key=_l2)
    else:
        rep = max(individuals, key=_scalar_of)

    return {
        "pareto_frontier": pareto_frontier,
        "objective_names": objective_names,
        "best_scalar_per_gen": best_scalar_per_gen,
        "mean_scalar_per_gen": mean_scalar_per_gen,
        # Compatibility keys with run_ga (so downstream callers don't crash)
        "best_score_per_gen": best_scalar_per_gen,
        "mean_score_per_gen": mean_scalar_per_gen,
        "best_candidate": rep.candidate,
        "best_score": _scalar_of(rep),
        "n_evaluations": n_evals,
        "pipeline_summary": [],
        "multi_objective": True,
    }


def _binary_tournament(pop: list[_MOIndividual], rng: random.Random) -> _MOIndividual:
    """Binary tournament. selNSGA2 has already attached rank+crowding to each
    individual; we use lexicographic dominance via wvalues as a fallback."""
    a, b = rng.sample(pop, 2)
    if a.fitness.dominates(b.fitness):
        return a
    if b.fitness.dominates(a.fitness):
        return b
    # Both non-dominated → pick the one with higher crowd distance if available;
    # selNSGA2 attaches `crowding_dist` to fitness.
    a_cd = getattr(a.fitness, "crowding_dist", 0.0)
    b_cd = getattr(b.fitness, "crowding_dist", 0.0)
    if a_cd != b_cd:
        return a if a_cd > b_cd else b
    return a if rng.random() < 0.5 else b
