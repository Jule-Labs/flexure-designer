"""Short parameter polish for composition-tree screen survivors — spec §3 P4.

After the LLM proposer's cheap screen, each surviving tree carries the LLM's
proposed numeric params verbatim.  This module locally refines those params at
SCREEN fidelity (linear FE, ~10 ms/solve) using Nelder-Mead before the
expensive coupled-FE verify tier.  The goal is to move ratio closer to the
target and reduce parasitic/tilt without ever pushing a survivor outside the
feasible region.

Design
------
- ``polish_tree(tree, screen_spec, *, budget_evals=60, seed=0, footprint_weight=0.0) -> PolishResult``
  - Search space: numeric leaf params + coupler_len_mm/coupler_t_mm on
    nest_chained nodes.
  - Bounds: per FAMILY_RECIPES param_bounds; coupler bounds (5.0,12.0)/(0.2,1.0).
    If the proposed param is already outside bounds, the search is clamped around
    the actual proposed value (bounds widened to contain the starting point).
  - Objective: w1*|ratio-target|/target + w2*parasitic_frac + w3*tilt_rad_per_mm
    + footprint_weight * (footprint_mm2 / 10_000.0)
    (target-free: only parasitic + tilt + footprint terms when no target set).
    Normalization: weight=1.0 adds 1 objective point per 100 cm² of footprint.
    footprint_mm2=None → footprint term is 0 (not computable, not penalized).
    Default footprint_weight=0.0 leaves behavior byte-identical to the previous
    objective.  Infeasible (screen kill) → +inf.
  - Optimizer: scipy.optimize.minimize with method="Nelder-Mead".  Initial
    simplex scaled to 5 % of each bound range.  bounds clipped inside the
    objective wrapper.
  - Determinism: controlled by ``seed`` (used only to select the initial simplex
    perturbation sign — Nelder-Mead in scipy is itself deterministic given x0 +
    initial_simplex; seed=0 is the canonical run).
  - Polish accepted only if objective strictly improves.  Else ``improved=False``
    and the original tree/record are returned unchanged.

Spec: docs/superpowers/specs/2026-06-09-generative-composition-search-design.md §3
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.recipes import FAMILY_RECIPES
from flexure_designer_gen3.builder.tree import Leaf, Node
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec, screen_tree

# ---------------------------------------------------------------------------
# Weights for the polish objective
# ---------------------------------------------------------------------------

_W1 = 1.0    # ratio error term
_W2 = 10.0   # parasitic_frac term
_W3 = 100.0  # tilt_rad_per_mm term

# Coupler param bounds (from spec + catalog validated bounds)
_COUPLER_LEN_BOUNDS: tuple[float, float] = (5.0, 12.0)
_COUPLER_T_BOUNDS:   tuple[float, float] = (0.2, 1.0)


# ---------------------------------------------------------------------------
# PolishResult
# ---------------------------------------------------------------------------

@dataclass
class PolishResult:
    """Result of polishing one screen-survivor tree.

    Attributes
    ----------
    original_tree
        The tree as it came from the proposer (LLM params verbatim).
    polished_tree
        The tree with refined params.  Equal to ``original_tree`` when
        ``improved=False``.
    original_record
        ScreenRecord for the original tree (re-computed by polish_tree
        so the record is always at screen fidelity).
    polished_record
        ScreenRecord for the polished tree.  Equal to ``original_record``
        when ``improved=False``.
    n_evals
        Number of objective evaluations used by Nelder-Mead.
    improved
        True iff the polished objective is strictly better than the original.
    params_delta
        Dict mapping each tuned parameter name to (original_value,
        polished_value).  Empty when ``improved=False``.
    wall_time_s
        Wall-clock seconds for the full polish call.
    """
    original_tree: "Leaf | Node"
    polished_tree: "Leaf | Node"
    original_record: ScreenRecord
    polished_record: ScreenRecord
    n_evals: int
    improved: bool
    params_delta: dict[str, tuple[float, float]] = field(default_factory=dict)
    wall_time_s: float = 0.0


# ---------------------------------------------------------------------------
# Internal: walk the tree and collect tunable (param_name, value, bounds)
# ---------------------------------------------------------------------------

def _collect_params(
    tree: "Leaf | Node",
) -> list[tuple[str, float, tuple[float, float]]]:
    """Walk the tree and collect (qualified_name, value, bounds) for every
    numeric leaf param and every nest_chained coupler param.

    The qualified name uniquely identifies the parameter within the tree:
      - Leaf params: "<leaf_label_or_kind>.<param_key>"
        (uses tree.label if set, else tree.kind + tree object id suffix)
      - Coupler params: "<node_label_or_op_id>.coupler_len_mm" etc.

    Returns
    -------
    list of (name, value, (lo, hi)) tuples, one per tunable scalar.
    """
    results: list[tuple[str, float, tuple[float, float]]] = []
    _collect_params_recursive(tree, results, prefix="")
    return results


def _collect_params_recursive(
    tree: "Leaf | Node",
    out: list[tuple[str, float, tuple[float, float]]],
    prefix: str,
) -> None:
    """Recursively append (name, value, bounds) to ``out``."""
    if isinstance(tree, Leaf):
        label = tree.label or tree.kind
        tag = f"{prefix}{label}" if prefix else label
        recipe = FAMILY_RECIPES.get(tree.kind)
        if recipe is None:
            return  # unknown kind — no bounds; skip
        for key, (lo, hi) in recipe.param_bounds.items():
            raw_val = tree.params.get(key)
            if raw_val is None:
                continue
            val = float(raw_val)
            # Widen bounds to always contain the starting point
            lo_eff = min(lo, val)
            hi_eff = max(hi, val)
            out.append((f"{tag}.{key}", val, (lo_eff, hi_eff)))
        return

    # Node: recurse into outer + inner (defensive: guard for future ops with inner=None)
    node_label = tree.label or tree.op
    tag = f"{prefix}{node_label}" if prefix else node_label

    if tree.op == "nest_chained":
        # Add coupler params
        cl_val = float(tree.coupler_len_mm)
        ct_val = float(tree.coupler_t_mm)
        lo_cl, hi_cl = _COUPLER_LEN_BOUNDS
        lo_ct, hi_ct = _COUPLER_T_BOUNDS
        out.append((f"{tag}.coupler_len_mm", cl_val,
                    (min(lo_cl, cl_val), max(hi_cl, cl_val))))
        out.append((f"{tag}.coupler_t_mm",  ct_val,
                    (min(lo_ct, ct_val), max(hi_ct, ct_val))))

    # Recurse outer always; recurse inner only if it exists (defensive)
    _collect_params_recursive(tree.outer, out, prefix=f"{tag}.")
    inner = getattr(tree, "inner", None)
    if inner is not None:
        _collect_params_recursive(inner, out, prefix=f"{tag}.")


# ---------------------------------------------------------------------------
# Internal: rebuild a new tree from a flat parameter vector
# ---------------------------------------------------------------------------

def _rebuild_tree(
    tree: "Leaf | Node",
    names: list[str],
    values: list[float],
    prefix: str = "",
) -> "Leaf | Node":
    """Return a new tree with numeric params replaced from the names/values mapping.

    Parameters
    ----------
    tree
        Original tree (not mutated — frozen dataclasses).
    names
        Ordered list of qualified parameter names (same ordering as ``_collect_params``).
    values
        New float values for each name.
    prefix
        Internal recursion prefix (matches the prefix used in ``_collect_params_recursive``).

    Returns
    -------
    New Leaf or Node with updated params.
    """
    param_map: dict[str, float] = dict(zip(names, values))
    return _rebuild_recursive(tree, param_map, prefix)


def _rebuild_recursive(
    tree: "Leaf | Node",
    param_map: dict[str, float],
    prefix: str,
) -> "Leaf | Node":
    if isinstance(tree, Leaf):
        label = tree.label or tree.kind
        tag = f"{prefix}{label}" if prefix else label
        new_params = dict(tree.params)
        for key in new_params:
            full_key = f"{tag}.{key}"
            if full_key in param_map:
                new_params[key] = param_map[full_key]
        return Leaf(kind=tree.kind, params=new_params, label=tree.label)

    # Node
    node_label = tree.label or tree.op
    tag = f"{prefix}{node_label}" if prefix else node_label

    # Update coupler params if nest_chained
    new_coupler_len = tree.coupler_len_mm
    new_coupler_t   = tree.coupler_t_mm
    if tree.op == "nest_chained":
        cl_key = f"{tag}.coupler_len_mm"
        ct_key = f"{tag}.coupler_t_mm"
        if cl_key in param_map:
            new_coupler_len = param_map[cl_key]
        if ct_key in param_map:
            new_coupler_t = param_map[ct_key]

    # fold_deg is never tunable — preserve it unchanged from the original node.
    preserved_fold_deg = getattr(tree, "fold_deg", 0.0)

    new_outer = _rebuild_recursive(tree.outer, param_map, prefix=f"{tag}.")
    inner = getattr(tree, "inner", None)
    new_inner = _rebuild_recursive(inner, param_map, prefix=f"{tag}.") if inner is not None else None

    if new_inner is None:
        # Future-proof: if inner is gone, recurse outer only (shouldn't happen in v1)
        return Node(
            op=tree.op,
            outer=new_outer,
            inner=tree.inner,  # keep original
            host_body_id=tree.host_body_id,
            coupler_len_mm=new_coupler_len,
            coupler_t_mm=new_coupler_t,
            fold_deg=preserved_fold_deg,
            label=tree.label,
        )

    return Node(
        op=tree.op,
        outer=new_outer,
        inner=new_inner,
        host_body_id=tree.host_body_id,
        coupler_len_mm=new_coupler_len,
        coupler_t_mm=new_coupler_t,
        fold_deg=preserved_fold_deg,
        label=tree.label,
    )


# ---------------------------------------------------------------------------
# Objective
# ---------------------------------------------------------------------------

def _objective(
    x: np.ndarray,
    names: list[str],
    bounds: list[tuple[float, float]],
    tree: "Leaf | Node",
    spec: ScreenSpec,
    footprint_weight: float = 0.0,
) -> float:
    """Nelder-Mead objective.  Clips x to bounds, rebuilds tree, screens.

    Returns
    -------
    float — the weighted objective value, or +inf if the screen kills the tree.
    """
    # Clip to bounds (makes Nelder-Mead honour box constraints)
    x_clipped = np.array([
        min(max(xi, lo), hi) for xi, (lo, hi) in zip(x, bounds)
    ], dtype=float)

    rebuilt = _rebuild_tree(tree, names, x_clipped.tolist())
    rec = screen_tree(rebuilt, spec)

    if rec.verdict == "kill":
        return float("inf")

    # Assemble objective
    target = spec.target_ratio
    obj = 0.0
    if target is not None and rec.ratio is not None and target > 0:
        obj += _W1 * abs(rec.ratio - target) / target
    if rec.parasitic_frac is not None:
        obj += _W2 * rec.parasitic_frac
    if rec.tilt_rad_per_mm is not None:
        obj += _W3 * rec.tilt_rad_per_mm
    # Footprint term: weight * (footprint_mm2 / 10_000).
    # Normalization: weight=1.0 adds 1 objective point per 100 cm² of footprint.
    # footprint_mm2=None (outline not computable) → term is 0.0 (not penalized).
    if footprint_weight > 0.0 and rec.footprint_mm2 is not None:
        obj += footprint_weight * (rec.footprint_mm2 / 10_000.0)

    return obj


# ---------------------------------------------------------------------------
# polish_tree — public API
# ---------------------------------------------------------------------------

def polish_tree(
    tree: "Leaf | Node",
    screen_spec: ScreenSpec,
    *,
    budget_evals: int = 60,
    seed: int = 0,
    footprint_weight: float = 0.0,
) -> PolishResult:
    """Locally refine the numeric params of a screen-survivor tree.

    Uses scipy Nelder-Mead at screen fidelity (linear FE, ~10 ms/solve).
    The polish is accepted only when it strictly improves the objective.
    The screen gate is enforced inside the objective; an infeasible point
    returns +inf so polish can never move a survivor out of the feasible region.

    Parameters
    ----------
    tree
        A tree that PASSES the screen (the caller is responsible for this).
    screen_spec
        The same ScreenSpec used to pass the survivor (gates + target_ratio).
    budget_evals
        Maximum function evaluations for Nelder-Mead.  Default 60.
    seed
        Seed for the initial simplex perturbation sign (determinism).
        Does not affect Nelder-Mead's internal determinism (which is fixed
        given x0 + initial_simplex).
    footprint_weight
        Weight applied to the footprint term in the Nelder-Mead objective:
        ``footprint_weight * (footprint_mm2 / 10_000.0)``.
        Normalization: weight=1.0 adds 1 objective point per 100 cm² of
        bounding-box footprint.  When footprint_mm2 is None (outline not
        computable) the term is 0.0.  Default 0.0 leaves behavior
        byte-identical to the previous objective (no footprint pressure).

    Returns
    -------
    PolishResult
        Contains original + polished trees and ScreenRecords, plus metadata.
    """
    from scipy.optimize import minimize  # noqa: PLC0415 — lazy import (always available)

    t0 = time.monotonic()

    # --- Gather tunable parameters ---
    param_triples = _collect_params(tree)
    if not param_triples:
        # No tunable params (e.g. depth-0 trivial tree) — return original unchanged
        rec = screen_tree(tree, screen_spec)
        return PolishResult(
            original_tree=tree,
            polished_tree=tree,
            original_record=rec,
            polished_record=rec,
            n_evals=0,
            improved=False,
            wall_time_s=time.monotonic() - t0,
        )

    names  = [t[0] for t in param_triples]
    x0     = np.array([t[1] for t in param_triples], dtype=float)
    bounds = [t[2] for t in param_triples]

    # --- Re-screen original to get a fresh ScreenRecord ---
    original_record = screen_tree(tree, screen_spec)
    orig_obj = _objective(x0, names, bounds, tree, screen_spec, footprint_weight)

    # --- Build initial simplex (5 % of bound range per axis) ---
    # Seed controls the perturbation sign pattern (±) for reproducibility.
    rng = np.random.default_rng(seed)
    n = len(x0)
    simplex = np.zeros((n + 1, n), dtype=float)
    simplex[0] = x0
    for i in range(n):
        lo, hi = bounds[i]
        delta = 0.05 * (hi - lo)
        if delta == 0.0:
            delta = 0.05 * abs(x0[i]) if x0[i] != 0.0 else 0.05
        sign = 1.0 if rng.integers(2) == 0 else -1.0
        row = x0.copy()
        row[i] = min(max(x0[i] + sign * delta, lo), hi)
        simplex[i + 1] = row

    # --- Run Nelder-Mead ---
    eval_count = 0

    def _counted_obj(x: np.ndarray) -> float:
        nonlocal eval_count
        eval_count += 1
        return _objective(x, names, bounds, tree, screen_spec, footprint_weight)

    result = minimize(
        _counted_obj,
        x0=x0,
        method="Nelder-Mead",
        options={
            "maxfev": budget_evals,
            "initial_simplex": simplex,
            "xatol": 1e-6,
            "fatol": 1e-8,
            "adaptive": False,
        },
    )

    best_x = np.array([
        min(max(xi, lo), hi) for xi, (lo, hi) in zip(result.x, bounds)
    ], dtype=float)
    best_obj = _objective(best_x, names, bounds, tree, screen_spec, footprint_weight)

    # --- Accept polish only if strictly better ---
    if best_obj < orig_obj and not np.isinf(best_obj):
        polished_tree = _rebuild_tree(tree, names, best_x.tolist())
        polished_record = screen_tree(polished_tree, screen_spec)
        improved = True
        params_delta = {
            name: (float(x0[i]), float(best_x[i]))
            for i, name in enumerate(names)
            if abs(float(best_x[i]) - float(x0[i])) > 1e-12
        }
    else:
        polished_tree = tree
        polished_record = original_record
        improved = False
        params_delta = {}

    return PolishResult(
        original_tree=tree,
        polished_tree=polished_tree,
        original_record=original_record,
        polished_record=polished_record,
        n_evals=eval_count,
        improved=improved,
        params_delta=params_delta,
        wall_time_s=time.monotonic() - t0,
    )
