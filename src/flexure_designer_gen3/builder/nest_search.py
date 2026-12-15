"""Try-all-pairs SERIES nesting search — generalizes Phase 2's compound_search.

Enumerates valid (outer, inner) family pairs from FAMILY_RECIPES, runs NSGA-II per pair
toward a precision-guide objective (minimize tilt, with parasitic + finite-stroke stress,
under a ratio band), and ranks what each pairing achieves. The deterministic "try all +
score" substrate of the generative vision. Chained nesting is deferred (loading finding).
Spec: docs/superpowers/specs/2026-06-01-nest-phase3b-series-engine-design.md

Chained genome extension
------------------------
For kind='chained' the search genome includes two extra variables:
  - coupler_len_mm: bounds [5.0, 12.0] mm  (catalog band floor 5.0, exploration ceiling 12.0)
  - coupler_t_mm: bounds [0.2, 1.0] mm  (catalog band floor 0.2, exploration ceiling 1.0)
These bounds are the intersection of the search exploration range and the fixed_guided_blade
catalog validated band ([5.0, 100.0] × [0.20, 2.0]), so every coupler genome point is
audit-band-compliant.  Bounds tightened from the original [3.0, 12.0] × [0.1, 1.0] on
2026-06-10 (Q-GCS-5 option a).
These are appended after all outer + inner params and are recorded in each
result record under keys 'coupler_len_mm' and 'coupler_t_mm'.
PairResult.best_coupler_params exposes the winning pair's coupler geometry.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from functools import partial

import numpy as np
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.optimize import minimize
from pymoo.termination import get_termination

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.recipes import FAMILY_RECIPES
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

# Coupler search bounds for kind='chained'.
# Clipped to the fixed_guided_blade catalog validated band intersection (Q-GCS-5 option a,
# 2026-06-10).  The catalog validated band for fixed_guided_blade is [5.0, 100.0] mm length
# and [0.20, 2.0] mm thickness; intersecting with the desired exploration range gives:
# Length: [5.0, 12.0] mm  (was [3.0, 12.0]; floor raised to catalog band lower bound 5.0)
# Thickness: [0.2, 1.0] mm  (was [0.1, 1.0]; floor raised to catalog band lower bound 0.2)
_COUPLER_LENGTH_BOUNDS: tuple[float, float] = (5.0, 12.0)
_COUPLER_THICKNESS_BOUNDS: tuple[float, float] = (0.2, 1.0)

_PENALTY = (1e9, 1e9, 1e9)
_AUDIT_STROKE_MM = 0.05


def valid_series_pairs(recipes=FAMILY_RECIPES) -> list[tuple[str, str]]:
    """All (outer, inner) pairs where:
      1. outer is series-capable (has a non-empty host_body_id), AND
      2. the inner recipe's supported_axes intersects the outer recipe's supported_axes.

    Rule (2) excludes cross-axis pairings (e.g., an x-only compound_parallelogram inner
    nested inside a y-only lever outer) that are geometrically definable but untested.
    They will be admitted once there is evidence a cross-axis series nesting works.
    """
    return [
        (o, i)
        for o, or_ in recipes.items() if or_.host_body_id
        for i, ir in recipes.items()
        if set(or_.supported_axes) & set(ir.supported_axes)
    ]


def build_nested_series(outer_key: str, inner_key: str, outer_params: dict, inner_params: dict,
                        recipes=FAMILY_RECIPES) -> Composition:
    """Nest inner_key (series) inside outer_key's host body, auto-folded."""
    o, i = recipes[outer_key], recipes[inner_key]
    return nest(o.build(outer_params), i.build(inner_params), o.host_body_id, placement=None)


def _eval_series(comp: Composition, ratio_band: tuple[float, float]) -> tuple[float, float, float]:
    """(tilt, parasitic, stress) for a nested candidate, or _PENALTY if infeasible."""
    try:
        lo = lower_composition_to_model(comp)
    except (ValueError, KeyError):
        return _PENALTY
    pr = precision_report(comp)
    if not pr.ok or pr.reduction_ratio is None:
        return _PENALTY
    if not (ratio_band[0] <= pr.reduction_ratio <= ratio_band[1]):
        return _PENALTY
    try:
        fs = verify_finite_stroke(lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                                  target_output_stroke_mm=_AUDIT_STROKE_MM,
                                  base_loads=lo.base_loads, fixed_dofs=lo.fixed_dofs)
    except Exception:
        return _PENALTY
    if not fs.converged:
        return _PENALTY
    return (float(pr.tilt_rad_per_mm), float(pr.parasitic_frac),
            float(fs.bending_stress_proxy_in_plane_mpa))


def valid_chained_pairs(recipes=FAMILY_RECIPES, axis: str = "y") -> list[tuple[str, str]]:
    """All (outer, inner) pairs where BOTH recipes support ``axis``.

    Chained nesting builds both mechanisms in the same motion axis so the output of the
    outer couples (via a compliant coupler) to the input of the inner.  A recipe that
    cannot build in ``axis`` (e.g., compound_parallelogram only supports 'x') would raise
    at build time, so such pairs are excluded here.

    Default axis='y' matches the original engine contract and keeps existing results
    unchanged: compound_parallelogram (x-only) is excluded from the default y-axis pairs.
    """
    return [
        (o, i)
        for o, or_ in recipes.items() if axis in or_.supported_axes
        for i, ir in recipes.items() if axis in ir.supported_axes
    ]


def _build_in_axis(recipe, params, axis):
    if "motion_axis" in inspect.signature(recipe.build).parameters:
        return recipe.build(params, motion_axis=axis)
    return recipe.build(params)


def build_nested_chained(outer_key: str, inner_key: str, outer_params: dict, inner_params: dict,
                         recipes=FAMILY_RECIPES, axis: str = "y",
                         coupler_len_mm: float = 6.0,
                         coupler_t_mm: float = 0.2) -> Composition:
    """Chain inner_key after outer_key (both built in `axis` so they couple), via the
    compliant-coupler chained nest mode.

    coupler_len_mm / coupler_t_mm are forwarded to nest() directly.
    """
    o = _build_in_axis(recipes[outer_key], outer_params, axis)
    i = _build_in_axis(recipes[inner_key], inner_params, axis)
    return nest(o, i, mode="chained", placement=None,
                coupler_len_mm=coupler_len_mm,
                coupler_t_mm=coupler_t_mm)


def _eval_chained(comp: Composition, min_amplification: float = 1.4) -> tuple[float, float, float]:
    """(tilt, parasitic, stress) for a chained candidate that amplifies >= min_amplification,
    else _PENALTY (not an amplifier). Objective = minimize tilt (cleanest amplifier)."""
    try:
        lo = lower_composition_to_model(comp)
    except (ValueError, KeyError):
        return _PENALTY
    pr = precision_report(comp)
    if not pr.ok or not pr.reduction_ratio:
        return _PENALTY
    if 1.0 / pr.reduction_ratio < min_amplification:
        return _PENALTY
    try:
        fs = verify_finite_stroke(lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                                  target_output_stroke_mm=_AUDIT_STROKE_MM,
                                  base_loads=lo.base_loads, fixed_dofs=lo.fixed_dofs)
    except Exception:
        return _PENALTY
    if not fs.converged:
        return _PENALTY
    return (float(pr.tilt_rad_per_mm), float(pr.parasitic_frac),
            float(fs.bending_stress_proxy_in_plane_mpa))


class _PairProblem(Problem):
    def __init__(self, outer_recipe, inner_recipe, build_comp, eval_fn,
                 coupler_bounds: list[tuple[float, float]] | None = None):
        self.build_comp = build_comp   # (outer_params, inner_params, **coupler_kw) -> Composition
        self.eval_fn = eval_fn          # (Composition) -> (tilt, parasitic, stress) | _PENALTY
        self.ok = list(outer_recipe.param_bounds)
        self.ik = list(inner_recipe.param_bounds)
        # coupler_bounds: list of (lo, hi) for each coupler genome variable; None = no coupler vars.
        self.coupler_bounds = coupler_bounds or []
        self.coupler_keys = (["coupler_len_mm", "coupler_t_mm"]
                             if self.coupler_bounds else [])
        bounds = ([outer_recipe.param_bounds[k] for k in self.ok] +
                  [inner_recipe.param_bounds[k] for k in self.ik] +
                  list(self.coupler_bounds))
        super().__init__(n_var=len(bounds), n_obj=3,
                         xl=np.array([b[0] for b in bounds], dtype=float),
                         xu=np.array([b[1] for b in bounds], dtype=float))
        self.records: list[dict] = []

    def _evaluate(self, X, out, *args, **kwargs):
        n_o = len(self.ok)
        n_i = len(self.ik)
        F = np.zeros((X.shape[0], 3))
        for r in range(X.shape[0]):
            op = {k: float(v) for k, v in zip(self.ok, X[r][:n_o])}
            ip = {k: float(v) for k, v in zip(self.ik, X[r][n_o:n_o + n_i])}
            coupler_kw: dict = {}
            if self.coupler_keys:
                for j, ck in enumerate(self.coupler_keys):
                    coupler_kw[ck] = float(X[r][n_o + n_i + j])
            try:
                objs = self.eval_fn(self.build_comp(op, ip, **coupler_kw))
            except Exception:
                objs = _PENALTY
            F[r] = objs
            record: dict = {"outer_params": op, "inner_params": ip,
                            "tilt": objs[0], "parasitic": objs[1], "stress": objs[2],
                            "feasible": objs != _PENALTY}
            record.update(coupler_kw)
            self.records.append(record)
        out["F"] = F


@dataclass(frozen=True)
class PairResult:
    outer_key: str
    inner_key: str
    best_objectives: tuple[float, float, float] | None
    best_outer_params: dict | None
    best_inner_params: dict | None
    n_feasible: int
    # Coupler geometry chosen by NSGA-II for kind='chained'; None for kind='series'.
    best_coupler_params: dict | None = None


def run_nest_search(ratio_band: tuple[float, float] = (0.5, 2.0), pop_size: int = 16,
                    n_gen: int = 8, seed: int = 42, stress_ceiling_mpa: float = 600.0,
                    pairs=None, recipes=FAMILY_RECIPES, kind: str = "series",
                    min_amplification: float = 1.4) -> list[PairResult]:
    """Run NSGA-II per (outer, inner) pair; return PairResults ranked by best tilt.

    kind='series' nests inner into outer's body toward a precision-guide target (ratio band).
    kind='chained' couples outer->coupler->inner toward an amplify target (>= min_amplification).
    """
    if kind == "series":
        pairs = pairs if pairs is not None else valid_series_pairs(recipes)
    elif kind == "chained":
        pairs = pairs if pairs is not None else valid_chained_pairs(recipes)
    else:
        raise ValueError(f"kind must be 'series' or 'chained', got {kind!r}")
    results: list[PairResult] = []
    for outer_key, inner_key in pairs:
        if kind == "series":
            build_comp = partial(build_nested_series, outer_key, inner_key, recipes=recipes)
            eval_fn = partial(_eval_series, ratio_band=ratio_band)
            coupler_bounds = None
        else:
            build_comp = partial(build_nested_chained, outer_key, inner_key, recipes=recipes)
            eval_fn = partial(_eval_chained, min_amplification=min_amplification)
            coupler_bounds = [_COUPLER_LENGTH_BOUNDS, _COUPLER_THICKNESS_BOUNDS]
        problem = _PairProblem(recipes[outer_key], recipes[inner_key], build_comp, eval_fn,
                               coupler_bounds=coupler_bounds)
        algo = NSGA2(pop_size=pop_size, eliminate_duplicates=True)
        minimize(problem, algo, get_termination("n_gen", n_gen), seed=seed, verbose=False)
        feas = [r for r in problem.records if r["feasible"] and r["stress"] <= stress_ceiling_mpa]
        if feas:
            best = min(feas, key=lambda r: r["tilt"])
            coupler_params = (
                {"coupler_len_mm": best["coupler_len_mm"],
                 "coupler_t_mm": best["coupler_t_mm"]}
                if kind == "chained" else None
            )
            results.append(PairResult(outer_key, inner_key,
                                      (best["tilt"], best["parasitic"], best["stress"]),
                                      best["outer_params"], best["inner_params"], len(feas),
                                      best_coupler_params=coupler_params))
        else:
            results.append(PairResult(outer_key, inner_key, None, None, None, 0))
    results.sort(key=lambda pr: pr.best_objectives[0] if pr.best_objectives else float("inf"))
    return results
