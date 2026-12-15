"""NSGA-II search over the compound-parallelogram recipe (builder/compound.py).

Minimizes output tilt, trading against parasitic + finite-stroke stress. The tilt is a
property of the compound's proportions (inner-vs-outer blade length/thickness/span), not
placement — so the genome is geometric. Engine + native eval: reuse pymoo NSGA-II + the
gen3 run/Pareto conventions, but evaluate Compositions through the builder
(lower_composition_to_model -> precision_report + verify_finite_stroke).
Spec: docs/superpowers/specs/2026-06-01-compound-search-phase2-design.md
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.optimize import minimize
from pymoo.termination import get_termination

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.compound import (
    DESIGN_STROKE_MM, PARAM_BOUNDS, PARAM_KEYS, build_compound,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

_PENALTY = (1e9, 1e9, 1e9)


def eval_compound(params: dict) -> tuple[float, float, float]:
    """(tilt, parasitic, stress_mpa) for params, or _PENALTY if infeasible (spec §4-5)."""
    try:
        comp = build_compound(params)
        lo = lower_composition_to_model(comp)
    except (ValueError, KeyError):
        return _PENALTY
    pr = precision_report(comp)
    if not pr.ok or pr.reduction_ratio is None or abs(pr.reduction_ratio - 1.0) > 0.05:
        return _PENALTY
    try:
        fs = verify_finite_stroke(
            lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
            target_output_stroke_mm=DESIGN_STROKE_MM,
            base_loads=lo.base_loads, fixed_dofs=lo.fixed_dofs)
    except Exception:
        return _PENALTY
    if not fs.converged:
        return _PENALTY
    return (float(pr.tilt_rad_per_mm), float(pr.parasitic_frac),
            float(fs.bending_stress_proxy_in_plane_mpa))


class _CompoundProblem(Problem):
    def __init__(self):
        lo = np.array([PARAM_BOUNDS[k][0] for k in PARAM_KEYS], dtype=float)
        hi = np.array([PARAM_BOUNDS[k][1] for k in PARAM_KEYS], dtype=float)
        super().__init__(n_var=len(PARAM_KEYS), n_obj=3, xl=lo, xu=hi)
        self.records: list[dict] = []

    def _evaluate(self, X, out, *args, **kwargs):
        F = np.zeros((X.shape[0], 3))
        for i in range(X.shape[0]):
            params = {k: float(v) for k, v in zip(PARAM_KEYS, X[i])}
            objs = eval_compound(params)
            F[i] = objs
            self.records.append({"params": params, "tilt": objs[0], "parasitic": objs[1],
                                 "stress": objs[2], "feasible": objs != _PENALTY})
        out["F"] = F


@dataclass(frozen=True)
class CompoundSearchResult:
    best_params: dict
    best_composition: Composition
    best_objectives: tuple[float, float, float]
    records: tuple[dict, ...]


def run_compound_search(pop_size: int = 24, n_gen: int = 12, seed: int = 42,
                        stress_ceiling_mpa: float = 600.0) -> CompoundSearchResult:
    """Run NSGA-II; return the min-tilt feasible candidate under the stress ceiling."""
    problem = _CompoundProblem()
    algorithm = NSGA2(pop_size=pop_size, eliminate_duplicates=True)
    minimize(problem, algorithm, get_termination("n_gen", n_gen), seed=seed, verbose=False)
    feasible = [r for r in problem.records
                if r["feasible"] and r["stress"] <= stress_ceiling_mpa]
    if not feasible:
        raise RuntimeError("no feasible candidate under the stress ceiling")
    best = min(feasible, key=lambda r: r["tilt"])
    return CompoundSearchResult(
        best_params=best["params"],
        best_composition=build_compound(best["params"]),
        best_objectives=(best["tilt"], best["parasitic"], best["stress"]),
        records=tuple(problem.records),
    )
