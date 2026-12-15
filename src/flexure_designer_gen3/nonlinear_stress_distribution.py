"""Phase 0.3 — Volume-weighted stress distribution aggregation over per-element
samples.

This module consumes a flat list of :class:`ElementStressSample` records (from
``nonlinear_stress_sampling``) and computes aggregate stress distribution
metrics required by Track B's lower-stress-class design diagnostic.

Design notes
------------
* All functions are pure — no mutable state, no side effects.
* Empty sample list is valid; all metrics default to 0.0 / empty dict.
* Volume-weighted percentiles use the "lower" rule: pick the smallest stress
  value σ such that cumulative volume >= p/100 * total_volume.
* vol_frac_above uses strict comparison (>): an element's full volume is
  counted if its max_bending_stress_proxy_mpa strictly exceeds the threshold.
* Percentile key format: "p" + str(int(p)) if p is integer-valued,
  else "p" + str(p).
* vol_frac_above key format: str(int(σ)) if σ is integer-valued, else str(σ).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flexure_designer_gen3.nonlinear_stress_sampling import ElementStressSample


__all__ = [
    "aggregate_stress_distribution",
]


def aggregate_stress_distribution(
    samples: list[ElementStressSample],
    *,
    percentiles: tuple[float, ...] = (50.0, 90.0, 95.0, 99.0),
    vol_frac_thresholds_mpa: tuple[float, ...] = (
        100, 200, 270, 500, 1000, 2000, 5000, 10000, 20000,
    ),
) -> dict:
    """Volume-weighted distribution metrics over the per-element samples.

    Computes aggregate stress distribution and energy metrics from a list of
    per-element stress sample records. All metrics are volume-weighted where
    applicable.

    Parameters
    ----------
    samples : list[ElementStressSample]
        Per-element stress samples (from ``sample_element_stresses``).
        May be empty; all metrics default to 0.0 / empty dict in that case.
    percentiles : tuple[float, ...], optional
        Percentile values to compute (default: (50.0, 90.0, 95.0, 99.0)).
        Each p in [0, 100] is a valid input.
    vol_frac_thresholds_mpa : tuple[float, ...], optional
        Stress thresholds (MPa) at which to compute volume fractions above
        threshold (default: (100, 200, 270, 500, 1000, 2000, 5000, 10000, 20000)).

    Returns
    -------
    dict
        Dictionary with keys:

        - **max_bending_stress_proxy_mpa** : float
            Maximum bending stress proxy across all samples (0.0 if empty).

        - **bending_stress_proxy_percentiles** : dict[str, float]
            Volume-weighted percentiles. Keys are "p50", "p90", etc.
            (or "p<value>" for non-integer percentiles). Values are stress
            in MPa. Empty dict if samples is empty.

        - **strain_energy_nmm_total** : float
            Sum of strain energy across all samples (N·mm).

        - **strain_energy_nmm_per_body** : dict[str, float]
            Per-body strain energy totals {body_name: energy_nmm}.
            Empty dict if samples is empty.

        - **vol_frac_above** : dict[str, float]
            Volume fraction exceeding each threshold. Keys are stringified
            thresholds ("100", "270", etc.). Values in [0, 1]. All
            default thresholds present even if samples is empty (as 0.0).

        - **per_body_metric_summary** : dict[str, dict]
            Per-body roll-ups {body_name: {max_bending_stress_proxy_mpa,
            strain_energy_nmm_total, volume_mm3, n_elements}}. Provides
            per-body aggregates for downstream analysis.

    Notes
    -----
    * Volume-weighted percentiles use the "lower" rule: the smallest stress
      value σ such that cumulative volume up to σ is >= p/100 * total_volume.
    * vol_frac_above uses strict comparison: an element's volume is counted
      if its max_bending_stress_proxy_mpa > threshold (not >=).
    * Empty samples list returns all metrics at zero/empty defaults.
    """
    # -----------------------------------------------------------------------
    # Handle empty case
    # -----------------------------------------------------------------------
    if not samples:
        percentile_keys = _percentile_keys(percentiles)
        threshold_keys = _threshold_keys(vol_frac_thresholds_mpa)
        zeros_p = {k: 0.0 for k in percentile_keys}
        zeros_v = {k: 0.0 for k in threshold_keys}
        return {
            "max_bending_stress_proxy_mpa": 0.0,
            "bending_stress_proxy_percentiles": zeros_p,
            "strain_energy_nmm_total": 0.0,
            "strain_energy_nmm_per_body": {},
            "vol_frac_above": zeros_v,
            "per_body_metric_summary": {},
            # Day 73 axial + combined aggregates (empty-case zeros)
            "max_axial_stress_proxy_mpa": 0.0,
            "axial_stress_proxy_percentiles": dict(zeros_p),
            "vol_frac_axial_above": dict(zeros_v),
            "max_combined_stress_proxy_mpa": 0.0,
            "combined_stress_proxy_percentiles": dict(zeros_p),
            "vol_frac_combined_above": dict(zeros_v),
            "max_sum_stress_proxy_mpa": 0.0,
        }

    # -----------------------------------------------------------------------
    # Compute basic aggregates
    # -----------------------------------------------------------------------
    max_bending_stress = max(s.max_bending_stress_proxy_mpa for s in samples)
    # Day 73 reviewer F1: axial + combined aggregates. axial = abs(N)/A
    # already tracked per-element in ElementStressSample.axial_stress_proxy_mpa.
    # combined = per-element max(bending, axial) — captures whichever mode
    # dominates for that element. WLI v0 (lever-driven) is bending-dominated;
    # parallel_guide_v0 (collinear translation) is axial-dominated. Combined
    # is the spec-shape-agnostic gate metric.
    max_axial_stress = max(s.axial_stress_proxy_mpa for s in samples)
    max_combined_stress = max(
        max(s.max_bending_stress_proxy_mpa, s.axial_stress_proxy_mpa)
        for s in samples
    )
    # Extreme-fibre stress: bending and axial add at the loaded fibre, so the
    # peak is max over elements of (bending + |axial|). Additive field; the
    # per-element-max "combined" above is unchanged. (axial proxy is |N|/A >= 0.)
    max_sum_stress = max(
        s.max_bending_stress_proxy_mpa + abs(s.axial_stress_proxy_mpa)
        for s in samples
    )
    total_volume = sum(s.volume_mm3 for s in samples)
    total_strain_energy = sum(s.strain_energy_nmm for s in samples)

    # -----------------------------------------------------------------------
    # Per-body aggregates
    # -----------------------------------------------------------------------
    per_body_energy: dict[str, float] = {}
    per_body_volume: dict[str, float] = {}
    per_body_max_stress: dict[str, float] = {}
    per_body_count: dict[str, int] = {}

    for sample in samples:
        body = sample.body_name
        per_body_energy[body] = per_body_energy.get(body, 0.0) + sample.strain_energy_nmm
        per_body_volume[body] = per_body_volume.get(body, 0.0) + sample.volume_mm3
        per_body_max_stress[body] = max(
            per_body_max_stress.get(body, 0.0),
            sample.max_bending_stress_proxy_mpa,
        )
        per_body_count[body] = per_body_count.get(body, 0) + 1

    # -----------------------------------------------------------------------
    # Volume-weighted percentiles (bending + Day 73 axial + combined)
    # -----------------------------------------------------------------------
    percentiles_dict = _compute_percentiles(samples, percentiles, total_volume)
    axial_percentiles_dict = _compute_percentiles(
        samples, percentiles, total_volume,
        stress_of=lambda s: s.axial_stress_proxy_mpa,
    )
    combined_percentiles_dict = _compute_percentiles(
        samples, percentiles, total_volume,
        stress_of=lambda s: max(s.max_bending_stress_proxy_mpa, s.axial_stress_proxy_mpa),
    )

    # -----------------------------------------------------------------------
    # Volume fraction above each threshold (strict >; bending + axial + combined)
    # -----------------------------------------------------------------------
    vol_frac_dict = _compute_vol_frac_above(
        samples, vol_frac_thresholds_mpa, total_volume
    )
    vol_frac_axial_dict = _compute_vol_frac_above(
        samples, vol_frac_thresholds_mpa, total_volume,
        stress_of=lambda s: s.axial_stress_proxy_mpa,
    )
    vol_frac_combined_dict = _compute_vol_frac_above(
        samples, vol_frac_thresholds_mpa, total_volume,
        stress_of=lambda s: max(s.max_bending_stress_proxy_mpa, s.axial_stress_proxy_mpa),
    )

    # -----------------------------------------------------------------------
    # Per-body metric summary
    # -----------------------------------------------------------------------
    per_body_summary = {
        body: {
            "max_bending_stress_proxy_mpa": per_body_max_stress[body],
            "strain_energy_nmm_total": per_body_energy[body],
            "volume_mm3": per_body_volume[body],
            "n_elements": per_body_count[body],
        }
        for body in per_body_energy
    }

    return {
        "max_bending_stress_proxy_mpa": max_bending_stress,
        "bending_stress_proxy_percentiles": percentiles_dict,
        "strain_energy_nmm_total": total_strain_energy,
        "strain_energy_nmm_per_body": per_body_energy,
        "vol_frac_above": vol_frac_dict,
        "per_body_metric_summary": per_body_summary,
        # Day 73 reviewer F1 (P2): axial + combined stress aggregates
        # alongside the historical bending-only fields. Existing fields
        # are byte-identical for backward compat (WLI v0 archives don't
        # regress); the new fields are additive.
        "max_axial_stress_proxy_mpa": max_axial_stress,
        "axial_stress_proxy_percentiles": axial_percentiles_dict,
        "vol_frac_axial_above": vol_frac_axial_dict,
        "max_combined_stress_proxy_mpa": max_combined_stress,
        "combined_stress_proxy_percentiles": combined_percentiles_dict,
        "vol_frac_combined_above": vol_frac_combined_dict,
        # Extreme-fibre (bending + |axial|) peak; additive.
        "max_sum_stress_proxy_mpa": max_sum_stress,
    }


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _percentile_keys(percentiles: tuple[float, ...]) -> list[str]:
    """Generate percentile key strings from percentile values."""
    keys = []
    for p in percentiles:
        if p == int(p):
            keys.append(f"p{int(p)}")
        else:
            keys.append(f"p{p}")
    return keys


def _threshold_keys(thresholds: tuple[float, ...]) -> list[str]:
    """Generate threshold key strings from threshold values."""
    keys = []
    for t in thresholds:
        if t == int(t):
            keys.append(str(int(t)))
        else:
            keys.append(str(t))
    return keys


def _compute_percentiles(
    samples: list[ElementStressSample],
    percentiles: tuple[float, ...],
    total_volume: float,
    *,
    stress_of=None,
) -> dict[str, float]:
    """Compute volume-weighted percentiles using the lower rule.

    Sorts samples by stress ascending; for each percentile p, finds the
    smallest stress value σ such that cumulative volume up to σ is
    >= p/100 * total_volume.

    Day 73: ``stress_of`` is an optional callable that maps a sample to
    a scalar stress value. Defaults to ``s.max_bending_stress_proxy_mpa``
    for backward compatibility; pass ``lambda s: s.axial_stress_proxy_mpa``
    or ``lambda s: max(...)`` for axial / combined modes.
    """
    if stress_of is None:
        stress_of = lambda s: s.max_bending_stress_proxy_mpa  # noqa: E731
    if not samples or total_volume == 0.0:
        return {}

    # Sort by stress ascending
    sorted_samples = sorted(samples, key=stress_of)

    result = {}
    for p in percentiles:
        target_volume = (p / 100.0) * total_volume
        cumulative_volume = 0.0

        # Find the first stress value where cumulative volume >= target
        for sample in sorted_samples:
            cumulative_volume += sample.volume_mm3
            if cumulative_volume >= target_volume:
                key = f"p{int(p)}" if p == int(p) else f"p{p}"
                result[key] = stress_of(sample)
                break

    return result


def _compute_vol_frac_above(
    samples: list[ElementStressSample],
    thresholds: tuple[float, ...],
    total_volume: float,
    *,
    stress_of=None,
) -> dict[str, float]:
    """Compute volume fraction exceeding each threshold.

    For each threshold σ, counts the total volume of samples where the
    selected stress measure > σ (strict comparison) and divides by
    total volume.

    Day 73: ``stress_of`` is an optional callable that maps a sample to
    a scalar stress value. Defaults to ``s.max_bending_stress_proxy_mpa``.
    """
    if stress_of is None:
        stress_of = lambda s: s.max_bending_stress_proxy_mpa  # noqa: E731
    if not samples or total_volume == 0.0:
        # Return dict with all thresholds at 0.0
        return {
            (str(int(t)) if t == int(t) else str(t)): 0.0
            for t in thresholds
        }

    result = {}
    for threshold in thresholds:
        volume_above = sum(
            s.volume_mm3
            for s in samples
            if stress_of(s) > threshold
        )
        frac = volume_above / total_volume
        key = str(int(threshold)) if threshold == int(threshold) else str(threshold)
        result[key] = frac

    return result
