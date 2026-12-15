"""Optional post-GA polish phase via CMA-ES.

Takes the top-K candidates from the final GA generation, groups them by
topology class, flattens each group's parametric values to a NumPy
vector, runs CMA-ES on each vector with the existing fitness function
as the objective, and writes the polished candidates back.

CMA-ES dramatically out-performs GA on continuous-parameter polishing
once the topology family is decided. It is NOT a replacement for the GA
(can't change topology); it is a final gradient-free polish step.

License note: depends on pycma (BSD-3) - runtime dependency only.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import fields, replace

import numpy as np

from flexure_designer.encoding import Candidate
from flexure_designer.parametric import TopologyParams
from flexure_designer.spec import Spec


def _flatten_params(p: TopologyParams) -> tuple[np.ndarray, list[str]]:
    """Flatten dataclass fields to (n,) ndarray + ordered field-name list.

    Log-space fields get np.log applied so CMA-ES sees a well-conditioned
    problem.  Only fields that appear in ``_BOUNDS`` are exposed to the
    optimiser (other fields, e.g. integer indices, are kept fixed).
    """
    cls = type(p)
    log_fields = getattr(cls, "_LOG_FIELDS", set())
    bounds = getattr(cls, "_BOUNDS", {})
    names = [f.name for f in fields(p) if f.name in bounds]
    vals: list[float] = []
    for n in names:
        v = getattr(p, n)
        if n in log_fields:
            v = math.log(max(float(v), 1e-9))
        vals.append(float(v))
    return np.array(vals, dtype=float), names


def _unflatten_params(
    x: np.ndarray, names: list[str], proto: TopologyParams
) -> TopologyParams:
    """Inverse of ``_flatten_params``: build a new ``TopologyParams`` instance."""
    cls = type(proto)
    log_fields = getattr(cls, "_LOG_FIELDS", set())
    new_vals: dict[str, float] = {}
    for n, v in zip(names, x, strict=False):
        new_vals[n] = math.exp(float(v)) if n in log_fields else float(v)
    return replace(proto, **new_vals)  # type: ignore[arg-type]


def _bounds_arrays(
    p: TopologyParams, names: list[str]
) -> tuple[np.ndarray, np.ndarray]:
    cls = type(p)
    log_fields = getattr(cls, "_LOG_FIELDS", set())
    bounds = cls._BOUNDS
    lo = np.array(
        [
            math.log(bounds[n][0]) if n in log_fields else bounds[n][0]
            for n in names
        ],
        dtype=float,
    )
    hi = np.array(
        [
            math.log(bounds[n][1]) if n in log_fields else bounds[n][1]
            for n in names
        ],
        dtype=float,
    )
    return lo, hi


def polish_one(
    proto: TopologyParams,
    spec: Spec,
    fitness_fn: Callable[[Candidate], float],
    max_evals: int = 100,
    sigma_frac: float = 0.15,
) -> tuple[TopologyParams, float]:
    """Polish a single topology candidate via CMA-ES.

    Parameters
    ----------
    proto:
        Starting parametric topology (e.g., the GA's best of class).
    spec:
        The Spec; needed for ``to_candidate()``.
    fitness_fn:
        Callable mapping Candidate -> *higher-is-better* score.
        We negate internally because CMA-ES minimises.
    max_evals:
        Max function evaluations across the polish loop.
    sigma_frac:
        Initial step size as a fraction of the bound range.
    """
    import cma  # lazy import — pycma is a runtime dependency

    x0, names = _flatten_params(proto)
    if x0.size == 0:
        # Nothing to optimise (no bounded float fields).
        try:
            return proto, float(fitness_fn(proto.to_candidate(spec)))
        except Exception:
            return proto, -math.inf

    lo, hi = _bounds_arrays(proto, names)
    # Clamp x0 inside bounds so CMA-ES doesn't reject the initial mean.
    x0 = np.clip(x0, lo, hi)
    sigma = float(np.mean(hi - lo) * sigma_frac)
    if sigma <= 0:
        sigma = 1e-3

    if x0.size == 1:
        # CMA-ES needs n>=2; do a simple grid-then-refine over [lo, hi].
        best_score = -math.inf
        best_params = proto
        n_try = max(3, min(int(max_evals), 50))
        for v in np.linspace(lo[0], hi[0], n_try):
            params = _unflatten_params(np.array([v]), names, proto)
            try:
                cand = params.to_candidate(spec)
                s = float(fitness_fn(cand))
            except Exception:
                s = -1e6
            if s > best_score:
                best_score = s
                best_params = params
        return best_params, best_score

    es = cma.CMAEvolutionStrategy(
        x0.tolist(),
        sigma,
        {
            "bounds": [lo.tolist(), hi.tolist()],
            "maxfevals": max_evals,
            "verbose": -9,  # silent
            "tolx": 1e-4,
        },
    )
    best_score = -math.inf
    best_params: TopologyParams = proto

    while not es.stop():
        xs = es.ask()
        scores: list[float] = []
        for x in xs:
            params = _unflatten_params(np.array(x), names, proto)
            try:
                cand = params.to_candidate(spec)
                s = float(fitness_fn(cand))
            except Exception:
                s = -1e6
            scores.append(-s)  # cma minimises
            if s > best_score:
                best_score = s
                best_params = params
        es.tell(xs, scores)

    return best_params, best_score


def polish_top_k(
    candidates: list[Candidate],
    spec: Spec,
    fitness_fn: Callable[[Candidate], float],
    max_evals_per_class: int = 100,
) -> list[Candidate]:
    """Group candidates by topology class, polish each group's best.

    Returns one polished Candidate per topology class encountered.
    Candidates without a ``topology`` tag are skipped — CMA-ES has nothing
    to optimise on a free-form cut-set.
    """
    by_class: dict[type, tuple[Candidate, float]] = {}
    for cand in candidates:
        if cand.topology is None:
            continue
        try:
            score = float(fitness_fn(cand))
        except Exception:
            score = -math.inf
        cls = type(cand.topology)
        if cls not in by_class or score > by_class[cls][1]:
            by_class[cls] = (cand, score)

    polished: list[Candidate] = []
    for _cls, (cand, _score) in by_class.items():
        assert cand.topology is not None  # for the type checker
        best_params, _ = polish_one(
            cand.topology,
            spec,
            fitness_fn,
            max_evals=max_evals_per_class,
        )
        polished.append(best_params.to_candidate(spec))
    return polished
