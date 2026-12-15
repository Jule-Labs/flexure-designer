"""Optimality-Criteria optimizer for SIMP density-based topology optimization.

Standard OC update (Bendsøe & Sigmund 2003) with Sigmund 2001 shifted-sensitivity
modification for handling mixed-sign objectives like the V1 stroke-band loss.

Math: docs/superpowers/plans/2026-05-03-gen2-day4.md "The math".

Implementation notes
--------------------
The run() loop uses two refinements beyond the textbook OC loop:

1. **bisection_tol=1e-4** (default).  The plan default of 1e-3 leaves ~4e-6
   loss oscillations near convergence on convex problems, violating the
   monotone-loss criterion.  Tightening to 1e-4 eliminates this at negligible
   extra cost (~3 bisection iters).

2. **Move-limit continuation in run()**.  For problems with mixed-sign
   sensitivities, the shifted-sensitivity OC update produces a structural
   2-cycle: elements alternate between +move_limit and -move_limit each step,
   never satisfying max|Δρ| < convergence_tol.  The run() loop detects this
   cycle (cycle amplitude < move_limit/2) and halves the effective move limit,
   allowing the system to converge.  The move_limit parameter is the INITIAL
   move limit; the effective limit decreases automatically.  This is standard
   TO continuation practice and does not alter step() semantics.

Both refinements are documented in docs/experiments/2026-05-03-gen2-day4.md.
"""
from __future__ import annotations

from typing import Callable, Optional

import numpy as np
from dataclasses import dataclass


@dataclass(frozen=True)
class OCStepResult:
    rho_new: np.ndarray
    lam: float            # final bisection λ
    max_change: float     # max |ρ_new − ρ| this step
    n_bisection_iters: int


@dataclass(frozen=True)
class OptimizationResult:
    rho_final: np.ndarray
    loss_history: list[float]
    volume_history: list[float]
    max_change_history: list[float]
    n_iters: int
    converged: bool


@dataclass(frozen=True)
class OCOptimizer:
    move_limit: float = 0.2
    damping: float = 0.5
    rho_min: float = 1e-3
    rho_max: float = 1.0
    bisection_tol: float = 1e-4      # relative tol on lambda interval (tightened from 1e-3)
    bisection_max_iters: int = 80
    lam_low_init: float = 1e-9
    lam_high_init: float = 1e9
    convergence_tol: float = 1e-3    # max |Δρ| for stopping
    max_iters: int = 200

    def step(
        self,
        rho: np.ndarray,
        sensitivity: np.ndarray,
        volume_target: float,
        *,
        active_mask: Optional[np.ndarray] = None,
        physical_density_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    ) -> OCStepResult:
        """Single OC update step. Volume-targeted via bisection on λ.

        Applies the Sigmund 2001 shifted-sensitivity modification so that all
        sensitivities are strictly negative before the OC update.  This makes
        B_e well-defined (positive) even when the original sensitivity has
        positive values (e.g. stroke-band loss elements that want to shrink).

        If `active_mask` is provided (bool, same shape as rho):
        - Sensitivity shift is computed over active cells only.
        - Volume bisection compares mean over active cells to `volume_target`.
        - Inactive cells are clamped to their input values after the step.
        - max_change is measured over active cells only.

        If `active_mask` is None: legacy behavior — shift over all cells, bisect
        on total mean, max_change over all cells. Day 9 compatibility shim.

        If `physical_density_fn` is provided (callable: rho_design -> rho_phys with
        same shape):
        - Volume bisection compares `mean(physical_density_fn(rho_new)[active_mask])`
          to `volume_target` instead of `mean(rho_new[active_mask])`.
        - Useful when the actual constraint is on a post-projection / post-mask
          density rather than the raw design variable.
        - Each bisection iteration calls `physical_density_fn` once.
        - When `physical_density_fn=None`, behavior is identical to Day 9 (backward
          compatible).
        """
        if rho.shape != sensitivity.shape:
            raise ValueError(
                f"rho shape {rho.shape} != sensitivity shape {sensitivity.shape}"
            )
        if active_mask is None:
            # Legacy path: all cells are active (backward-compatible).
            _active = np.ones_like(rho, dtype=bool)
        else:
            if active_mask.shape != rho.shape:
                raise ValueError(
                    f"active_mask shape {active_mask.shape} != rho shape {rho.shape}"
                )
            _active = active_mask

        # Compute shift over ACTIVE cells only (so masked-cell zeros don't get pulled negative).
        active_sens = sensitivity[_active]
        if active_sens.size == 0:
            # Nothing to optimize; return rho unchanged.
            return OCStepResult(rho_new=rho.copy(), lam=0.0, max_change=0.0, n_bisection_iters=0)
        shift = max(0.0, float(active_sens.max())) + 1e-9
        sens_shifted = sensitivity - shift  # active cells: < 0; inactive: won't be applied

        n_active = int(_active.sum())
        dV_drho = 1.0 / n_active  # constant for active-mean-volume objective

        lam_low = self.lam_low_init
        lam_high = self.lam_high_init
        rho_new = rho.copy()
        lam_mid = 0.5 * (lam_low + lam_high)
        n_iters = 0
        for n_iters in range(1, self.bisection_max_iters + 1):
            lam_mid = 0.5 * (lam_low + lam_high)
            B = -sens_shifted / (lam_mid * dV_drho)  # all > 0 for active cells
            B = np.maximum(B, 1e-12)
            rho_oc = rho * (B ** self.damping)
            # Apply move limit then density bounds.
            rho_new = np.minimum(rho_oc, rho + self.move_limit)
            rho_new = np.maximum(rho_new, rho - self.move_limit)
            rho_new = np.clip(rho_new, self.rho_min, self.rho_max)
            # Inactive cells: clamp to input (caller pinned them; we preserve).
            rho_new = np.where(_active, rho_new, rho)

            # Bisection metric: physical-active-mean if physical_density_fn given,
            # else raw-active-mean (Day 9 behavior, backward-compatible).
            if physical_density_fn is not None:
                rho_phys = physical_density_fn(rho_new)
                active_volume_new = float(rho_phys[_active].mean())
            else:
                active_volume_new = float(rho_new[_active].mean())

            if active_volume_new > volume_target:
                lam_low = lam_mid
            else:
                lam_high = lam_mid
            # Relative convergence on λ.
            if (lam_high - lam_low) / max(lam_high + lam_low, 1e-12) < self.bisection_tol:
                break

        max_change = float(np.max(np.abs((rho_new - rho)[_active]))) if n_active > 0 else 0.0
        return OCStepResult(
            rho_new=rho_new,
            lam=lam_mid,
            max_change=max_change,
            n_bisection_iters=n_iters,
        )

    def run(
        self,
        rho_init: np.ndarray,
        objective: Callable[[np.ndarray], tuple[float, np.ndarray]],
        volume_target: float,
        *,
        active_mask: Optional[np.ndarray] = None,
        physical_density_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
        callback: Optional[Callable[[int, np.ndarray, float], None]] = None,
    ) -> OptimizationResult:
        """Run OC iterations until convergence or max_iters.

        ``objective(rho)`` returns ``(loss, sensitivity)``.  It is called
        twice per iteration (once for sensitivity, once to record post-step
        loss) so that ``loss_history[i]`` = loss after ``i`` steps.

        **Move-limit continuation.**  The run loop monitors for 2-cycle
        oscillations: when the oscillation amplitude (``max|rho_new − rho_prev|``)
        is less than half the current move limit, the effective move limit is
        halved.  This is transparent to the caller; ``self.move_limit`` is the
        initial value only.  The continuation ensures convergence on problems
        with mixed-sign sensitivities where a fixed move limit produces a
        non-decaying cycle.

        If `active_mask` is provided, it is passed to every `step` call.

        `physical_density_fn` (optional): when provided, OC's volume bisection
        compares mean(physical_density_fn(rho)[active_mask]) to `volume_target`
        instead of raw active mean. Slower per step (extra filter+projection
        call per bisection iteration) but principled when projection is active.
        Volume history records physical active mean when `physical_density_fn`
        is provided; otherwise raw active mean (backward-compatible).

        History contract:
            - ``loss_history``:       length ``n_iters + 1`` (initial + post-step)
            - ``volume_history``:     length ``n_iters + 1``
            - ``max_change_history``: length ``n_iters``

        Optional ``callback(iter_idx, rho, loss)`` is invoked after each step.
        """
        rho = rho_init.copy()
        effective_move_limit = self.move_limit

        def _vol(r: np.ndarray) -> float:
            if physical_density_fn is not None:
                phys = physical_density_fn(r)
                return float(phys[active_mask].mean()) if active_mask is not None else float(phys.mean())
            if active_mask is not None:
                return float(r[active_mask].mean())
            return float(r.mean())

        # Initial evaluation before any steps.
        loss, _ = objective(rho)
        loss_history: list[float] = [loss]
        volume_history: list[float] = [_vol(rho)]
        max_change_history: list[float] = []

        converged = False
        n_iters = 0
        rho_prev: Optional[np.ndarray] = None

        for it in range(1, self.max_iters + 1):
            n_iters = it

            # Evaluate sensitivity at current rho.
            _, sens = objective(rho)

            # Build a temporary step config with the current effective move limit.
            opt_step = OCOptimizer(
                move_limit=effective_move_limit,
                damping=self.damping,
                rho_min=self.rho_min,
                rho_max=self.rho_max,
                bisection_tol=self.bisection_tol,
                bisection_max_iters=self.bisection_max_iters,
                lam_low_init=self.lam_low_init,
                lam_high_init=self.lam_high_init,
                convergence_tol=self.convergence_tol,
                max_iters=self.max_iters,
            )
            step_result = opt_step.step(
                rho, sens, volume_target,
                active_mask=active_mask,
                physical_density_fn=physical_density_fn,
            )
            rho_new = step_result.rho_new

            # Move-limit continuation: detect 2-cycle and shrink effective limit.
            if rho_prev is not None:
                cycle_amp = float(np.max(np.abs(rho_new - rho_prev)))
                if cycle_amp < effective_move_limit * 0.5:
                    effective_move_limit *= 0.5

            rho_prev = rho
            rho = rho_new

            # Record post-step loss (so history is monotone on convex problems).
            loss_post, _ = objective(rho)
            loss_history.append(loss_post)
            volume_history.append(_vol(rho))
            max_change_history.append(step_result.max_change)

            if callback is not None:
                callback(it, rho, loss_post)

            if step_result.max_change < self.convergence_tol:
                converged = True
                break

        return OptimizationResult(
            rho_final=rho,
            loss_history=loss_history,
            volume_history=volume_history,
            max_change_history=max_change_history,
            n_iters=n_iters,
            converged=converged,
        )
