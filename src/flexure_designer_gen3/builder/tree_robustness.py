"""Fabrication-tolerance robustness scoring for composition trees at screen fidelity.

Monte Carlo perturbation of all numeric leaf params + coupler params, scored via
screen_tree at linear-FE fidelity (~10 ms/solve).  Two regimes model the project's
actual fabrication sequence: FDM prototypes then wire-EDM spring steel.

Tolerance regimes
-----------------
TOLERANCE_REGIMES maps regime name → per-class perturbation spec (1-sigma Gaussian):

  thickness-like params (name contains "_t_mm" or "thickness"):
    "fdm"      → σ = 0.15 mm  (FDM printers; ±~0.45 mm 3-σ)
    "wire_edm" → σ = 0.0075 mm  (wire-EDM spring steel; ±~22.5 µm 3-σ)

  length-like params (name contains "len", "arm", or "span"):
    "fdm"      → σ = 0.20 mm
    "wire_edm" → σ = 0.01 mm

  coupler params (coupler_len_mm / coupler_t_mm) use the matching class above
  (coupler_t_mm → thickness; coupler_len_mm → length).

Params are truncated at floors to avoid non-physical values:
  thickness-like → floor 0.05 mm
  length-like    → floor 1.00 mm

Public API
----------
robustness_report(tree, screen_spec, *, regime, n_samples, seed) -> RobustnessReport
    Monte Carlo robustness for one regime.

robustness_compare(tree, screen_spec, *, n_samples, seed) -> dict[str, RobustnessReport]
    Convenience wrapper: runs both regimes and returns {"fdm": ..., "wire_edm": ...}.

Context: user fabricates FDM prototypes then wire-EDM spring steel (2026-06-11).
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.tree import Leaf, Node
from flexure_designer_gen3.builder.tree_polish import _collect_params, _rebuild_tree
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec, screen_tree

# ---------------------------------------------------------------------------
# Tolerance regime specification
# ---------------------------------------------------------------------------

#: Maps param_class → sigma_mm for each regime.
#: param_class: "thickness" or "length"
TOLERANCE_REGIMES: dict[str, dict[str, float]] = {
    "fdm": {
        "thickness": 0.15,   # σ = 0.15 mm  (FDM; ±~0.45 mm 3-σ)
        "length":    0.20,   # σ = 0.20 mm  (FDM positional accuracy)
    },
    "wire_edm": {
        "thickness": 0.0075,  # σ = 7.5 µm  (wire-EDM spring steel; ±~22.5 µm 3-σ)
        "length":    0.01,    # σ = 10 µm
    },
}

#: Physical floors — perturbed params are clamped to these minimums.
_FLOOR_THICKNESS_MM: float = 0.05   # thinnest physically meaningful blade
_FLOOR_LENGTH_MM:    float = 1.00   # shortest meaningful arm/span/len


def _param_class(name: str) -> str | None:
    """Classify a param name as 'thickness' or 'length' (or None = unclassified).

    Matches on the leaf-level key suffix (the part after the last ".").
    """
    key = name.split(".")[-1]
    if "_t_mm" in key or "thickness" in key:
        return "thickness"
    if "len" in key or "arm" in key or "span" in key:
        return "length"
    return None


def _param_sigma(name: str, regime: str) -> float | None:
    """Return the 1-sigma perturbation for *name* under *regime*.

    Returns None for unclassified params (they are left unperturbed).
    """
    cls = _param_class(name)
    if cls is None:
        return None
    return TOLERANCE_REGIMES[regime][cls]


def _param_floor(name: str) -> float:
    """Return the physical floor for *name*."""
    cls = _param_class(name)
    if cls == "thickness":
        return _FLOOR_THICKNESS_MM
    return _FLOOR_LENGTH_MM


# ---------------------------------------------------------------------------
# RobustnessReport dataclass
# ---------------------------------------------------------------------------


@dataclass
class RobustnessReport:
    """Robustness statistics for one tree under one fabrication regime.

    Fields
    ------
    regime
        "fdm" or "wire_edm".
    n_samples
        Number of Monte Carlo samples requested.
    n_screen_kills
        Samples where the perturbed tree caused a screen failure
        (expand/lower/solve exception or any gate failure).
    survival_frac
        Fraction of samples that passed the screen  =  1 - n_screen_kills / n_samples.
        1.0 means every perturbation survived the screen.
    nominal_record
        ScreenRecord for the unperturbed tree.
    ratio_mean
        Mean ratio across all surviving (non-killed) samples.  None if no survivors.
    ratio_std
        Std-dev of ratio across survivors.  None if fewer than 2 survivors.
    ratio_p95_abs_err_vs_nominal
        95th-percentile absolute |ratio_sample - ratio_nominal| across survivors.
        Measures the tail sensitivity to fabrication variation.
        None if no survivors or nominal ratio is None.
    parasitic_mean
        Mean parasitic_frac across survivors.  None if no survivors.
    parasitic_std
        Std-dev of parasitic_frac across survivors.  None if fewer than 2 survivors.
    parasitic_worst
        Max parasitic_frac across survivors.  None if no survivors.
    tilt_mean
        Mean tilt_rad_per_mm across survivors.  None if no survivors.
    tilt_std
        Std-dev of tilt_rad_per_mm across survivors.  None if fewer than 2 survivors.
    tilt_worst
        Max tilt_rad_per_mm across survivors.  None if no survivors.
    """

    regime: str
    n_samples: int
    n_screen_kills: int
    survival_frac: float
    nominal_record: ScreenRecord

    # Ratio statistics (survivors only)
    ratio_mean: float | None = None
    ratio_std: float | None = None
    ratio_p95_abs_err_vs_nominal: float | None = None

    # Parasitic statistics (survivors only)
    parasitic_mean: float | None = None
    parasitic_std: float | None = None
    parasitic_worst: float | None = None

    # Tilt statistics (survivors only)
    tilt_mean: float | None = None
    tilt_std: float | None = None
    tilt_worst: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict."""
        return {
            "regime": self.regime,
            "n_samples": self.n_samples,
            "n_screen_kills": self.n_screen_kills,
            "survival_frac": self.survival_frac,
            "nominal_record": self.nominal_record.to_dict(),
            "ratio_mean": self.ratio_mean,
            "ratio_std": self.ratio_std,
            "ratio_p95_abs_err_vs_nominal": self.ratio_p95_abs_err_vs_nominal,
            "parasitic_mean": self.parasitic_mean,
            "parasitic_std": self.parasitic_std,
            "parasitic_worst": self.parasitic_worst,
            "tilt_mean": self.tilt_mean,
            "tilt_std": self.tilt_std,
            "tilt_worst": self.tilt_worst,
        }


# ---------------------------------------------------------------------------
# Core: robustness_report
# ---------------------------------------------------------------------------


def robustness_report(
    tree: "Leaf | Node",
    screen_spec: ScreenSpec,
    *,
    regime: str = "wire_edm",
    n_samples: int = 30,
    seed: int = 0,
) -> RobustnessReport:
    """Monte Carlo robustness report for *tree* under the named fabrication *regime*.

    Algorithm
    ---------
    1. Collect all numeric leaf params + coupler params (same walker as tree_polish).
    2. Classify each param as "thickness" or "length"; unclassified params are
       left unperturbed (no sigma assigned).
    3. For each of *n_samples* draws:
       a. Sample independent Gaussian(0, sigma) deltas for each classified param.
       b. Apply delta; clamp to physical floor; reconstruct the tree.
       c. Call screen_tree; record verdict + metrics.
    4. Aggregate statistics over the surviving (non-killed) sample set.

    Determinism
    -----------
    Uses numpy.random.RandomState(seed) — same seed always produces the same samples.

    Parameters
    ----------
    tree
        The composition tree to probe.  Need not be a screen-passer (the nominal
        record is computed for you; kills are noted but the MC still runs).
    screen_spec
        The same ScreenSpec used for the nominal screen — gates consistent.
    regime
        "fdm" or "wire_edm".  KeyError if unknown.
    n_samples
        Number of Monte Carlo samples.  Default 30; use smaller values in tests.
    seed
        numpy.random.RandomState seed for reproducibility.

    Returns
    -------
    RobustnessReport
        Full statistics; call .to_dict() for JSON serialization.

    Raises
    ------
    KeyError
        If *regime* is not in TOLERANCE_REGIMES.
    """
    if regime not in TOLERANCE_REGIMES:
        raise KeyError(
            f"Unknown fabrication regime {regime!r}. "
            f"Valid regimes: {sorted(TOLERANCE_REGIMES)}"
        )

    # --- Nominal screen ---
    nominal_record = screen_tree(tree, screen_spec)

    # --- Collect tunable params (same walker as tree_polish._collect_params) ---
    param_triples = _collect_params(tree)  # list of (name, value, (lo, hi))
    names   = [t[0] for t in param_triples]
    x0      = np.array([t[1] for t in param_triples], dtype=float)
    bounds  = [t[2] for t in param_triples]

    # Classify each param; only classified params are perturbed.
    sigmas: list[float | None] = [_param_sigma(n, regime) for n in names]
    floors:  list[float]        = [_param_floor(n) for n in names]

    rng = np.random.RandomState(seed)  # deterministic, seed-controlled

    # --- Monte Carlo sampling ---
    ratios:    list[float] = []
    parasitics: list[float] = []
    tilts:      list[float] = []
    n_kills = 0

    for _ in range(n_samples):
        # Draw perturbation vector; unclassified params → zero delta
        delta = np.zeros(len(x0), dtype=float)
        for i, sig in enumerate(sigmas):
            if sig is not None:
                delta[i] = rng.normal(0.0, sig)

        x_perturbed = x0 + delta

        # Apply physical floors and respect catalog bounds (clamped)
        for i in range(len(x_perturbed)):
            lo, hi = bounds[i]
            floor_val = floors[i]
            # Floor first, then clamp to catalog bounds
            x_perturbed[i] = min(max(x_perturbed[i], floor_val, lo), hi)

        # Rebuild tree with perturbed params
        perturbed_tree = _rebuild_tree(tree, names, x_perturbed.tolist())

        # Screen the perturbed tree
        rec = screen_tree(perturbed_tree, screen_spec)
        if rec.verdict == "kill":
            n_kills += 1
            continue

        # Collect survivor metrics
        if rec.ratio is not None:
            ratios.append(rec.ratio)
        if rec.parasitic_frac is not None:
            parasitics.append(rec.parasitic_frac)
        if rec.tilt_rad_per_mm is not None:
            tilts.append(rec.tilt_rad_per_mm)

    # --- Aggregate ---
    n_survivors = n_samples - n_kills
    survival_frac = n_survivors / n_samples if n_samples > 0 else 0.0

    # Ratio stats
    ratio_mean: float | None = None
    ratio_std:  float | None = None
    ratio_p95:  float | None = None
    if ratios:
        ratio_arr = np.array(ratios, dtype=float)
        ratio_mean = float(np.mean(ratio_arr))
        ratio_std  = float(np.std(ratio_arr, ddof=1)) if len(ratios) >= 2 else None
        nominal_ratio = nominal_record.ratio
        if nominal_ratio is not None:
            abs_errs = np.abs(ratio_arr - nominal_ratio)
            ratio_p95 = float(np.percentile(abs_errs, 95))

    # Parasitic stats
    parasitic_mean:  float | None = None
    parasitic_std:   float | None = None
    parasitic_worst: float | None = None
    if parasitics:
        par_arr = np.array(parasitics, dtype=float)
        parasitic_mean  = float(np.mean(par_arr))
        parasitic_std   = float(np.std(par_arr, ddof=1)) if len(parasitics) >= 2 else None
        parasitic_worst = float(np.max(par_arr))

    # Tilt stats
    tilt_mean:  float | None = None
    tilt_std:   float | None = None
    tilt_worst: float | None = None
    if tilts:
        tilt_arr = np.array(tilts, dtype=float)
        tilt_mean  = float(np.mean(tilt_arr))
        tilt_std   = float(np.std(tilt_arr, ddof=1)) if len(tilts) >= 2 else None
        tilt_worst = float(np.max(tilt_arr))

    return RobustnessReport(
        regime=regime,
        n_samples=n_samples,
        n_screen_kills=n_kills,
        survival_frac=survival_frac,
        nominal_record=nominal_record,
        ratio_mean=ratio_mean,
        ratio_std=ratio_std,
        ratio_p95_abs_err_vs_nominal=ratio_p95,
        parasitic_mean=parasitic_mean,
        parasitic_std=parasitic_std,
        parasitic_worst=parasitic_worst,
        tilt_mean=tilt_mean,
        tilt_std=tilt_std,
        tilt_worst=tilt_worst,
    )


# ---------------------------------------------------------------------------
# Convenience: compare both regimes
# ---------------------------------------------------------------------------


def robustness_compare(
    tree: "Leaf | Node",
    screen_spec: ScreenSpec,
    *,
    n_samples: int = 30,
    seed: int = 0,
) -> dict[str, RobustnessReport]:
    """Run robustness_report for both fabrication regimes.

    Parameters
    ----------
    tree, screen_spec
        Forwarded to robustness_report for each regime.
    n_samples
        Sample count per regime.
    seed
        Shared seed; each regime draws from RandomState(seed) independently,
        so cross-regime comparisons are valid at the same seed.

    Returns
    -------
    dict with keys "fdm" and "wire_edm", each mapping to a RobustnessReport.
    """
    return {
        "fdm":      robustness_report(tree, screen_spec, regime="fdm",      n_samples=n_samples, seed=seed),
        "wire_edm": robustness_report(tree, screen_spec, regime="wire_edm", n_samples=n_samples, seed=seed),
    }
