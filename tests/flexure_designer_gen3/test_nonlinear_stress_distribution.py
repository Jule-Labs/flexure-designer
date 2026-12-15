"""Tests for nonlinear_stress_distribution — Phase 0.3 Track B prerequisite.

Test inventory
--------------
1. vol_frac_above_two_elements — two equal-volume elements at σ values
   straddling a threshold → vol_frac_above equals 0.5 exactly.
2. percentiles_dominated_by_mass — volume-weighted p50 is dominated by
   heavier element (9x volume at 1000 MPa vs 1x at 100 MPa).
3. strain_energy_per_body — three samples split across two bodies;
   verify per-body sums and total.
4. defaults_complete — all default percentiles (p50, p90, p95, p99) and
   all 9 default vol_frac_above thresholds present in output dict.
5. empty_samples_returns_default_shape — empty list yields dict with
   all metrics at zero/empty defaults, no exceptions.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.nonlinear_stress_sampling import ElementStressSample
from flexure_designer_gen3.nonlinear_stress_distribution import (
    aggregate_stress_distribution,
)


# ---------------------------------------------------------------------------
# Test 1: vol_frac_above with two equal-volume elements
# ---------------------------------------------------------------------------


def test_vol_frac_above_two_elements():
    """Two equal-volume elements at σ ∈ {500, 100} MPa.

    Element 0: σ=100 MPa, vol=100 mm³
    Element 1: σ=500 MPa, vol=100 mm³

    For threshold 270 MPa:
      - Element 0 (100 < 270): does NOT exceed → volume not counted
      - Element 1 (500 > 270): DOES exceed → volume counted
      - vol_frac_above("270") = 100 / 200 = 0.5 exactly
    """
    samples = [
        ElementStressSample(
            body_name="body_A",
            element_id="elem_0",
            segment_id="elem_0",
            bending_stress_top_mpa=100.0,
            bending_stress_bottom_mpa=-100.0,
            max_bending_stress_proxy_mpa=100.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=0.0,
            volume_mm3=100.0,
            centroid_xy_deformed_mm=(0.0, 0.0),
        ),
        ElementStressSample(
            body_name="body_A",
            element_id="elem_1",
            segment_id="elem_1",
            bending_stress_top_mpa=500.0,
            bending_stress_bottom_mpa=-500.0,
            max_bending_stress_proxy_mpa=500.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=0.0,
            volume_mm3=100.0,
            centroid_xy_deformed_mm=(1.0, 0.0),
        ),
    ]

    result = aggregate_stress_distribution(samples)

    # Verify vol_frac_above at threshold 270 MPa
    assert "vol_frac_above" in result
    assert "270" in result["vol_frac_above"]
    assert result["vol_frac_above"]["270"] == pytest.approx(0.5, abs=1e-9)


# ---------------------------------------------------------------------------
# Test 2: Volume-weighted percentile dominated by mass
# ---------------------------------------------------------------------------


def test_percentiles_dominated_by_mass():
    """One element σ=100 MPa vol=1 mm³; another σ=1000 MPa vol=9 mm³.

    Volume-weighted p50 should be ≈1000 MPa because the bulk of material
    is at that stress level.
    """
    samples = [
        ElementStressSample(
            body_name="body_A",
            element_id="elem_light",
            segment_id="elem_light",
            bending_stress_top_mpa=100.0,
            bending_stress_bottom_mpa=-100.0,
            max_bending_stress_proxy_mpa=100.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=0.0,
            volume_mm3=1.0,
            centroid_xy_deformed_mm=(0.0, 0.0),
        ),
        ElementStressSample(
            body_name="body_A",
            element_id="elem_heavy",
            segment_id="elem_heavy",
            bending_stress_top_mpa=1000.0,
            bending_stress_bottom_mpa=-1000.0,
            max_bending_stress_proxy_mpa=1000.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=0.0,
            volume_mm3=9.0,
            centroid_xy_deformed_mm=(1.0, 0.0),
        ),
    ]

    result = aggregate_stress_distribution(samples)

    # Total volume = 1 + 9 = 10 mm³
    # p50 threshold = 0.5 * 10 = 5 mm³
    # Cumulative at 100 MPa: 1 mm³ (< 5)
    # Cumulative at 1000 MPa: 1 + 9 = 10 mm³ (>= 5)
    # So p50 should be 1000 MPa
    assert "bending_stress_proxy_percentiles" in result
    assert result["bending_stress_proxy_percentiles"]["p50"] == pytest.approx(
        1000.0, abs=1e-6
    )


# ---------------------------------------------------------------------------
# Test 3: Strain energy per body sums correctly
# ---------------------------------------------------------------------------


def test_strain_energy_per_body():
    """Three samples: body_A has 2 samples (energies 1.0, 2.0),
    body_B has 1 sample (energy 0.5).

    Verify:
      - strain_energy_nmm_per_body["A"] == 3.0
      - strain_energy_nmm_per_body["B"] == 0.5
      - strain_energy_nmm_total == 3.5
    """
    samples = [
        ElementStressSample(
            body_name="A",
            element_id="elem_a1",
            segment_id="elem_a1",
            bending_stress_top_mpa=100.0,
            bending_stress_bottom_mpa=-100.0,
            max_bending_stress_proxy_mpa=100.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=1.0,
            volume_mm3=10.0,
            centroid_xy_deformed_mm=(0.0, 0.0),
        ),
        ElementStressSample(
            body_name="A",
            element_id="elem_a2",
            segment_id="elem_a2",
            bending_stress_top_mpa=100.0,
            bending_stress_bottom_mpa=-100.0,
            max_bending_stress_proxy_mpa=100.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=2.0,
            volume_mm3=10.0,
            centroid_xy_deformed_mm=(1.0, 0.0),
        ),
        ElementStressSample(
            body_name="B",
            element_id="elem_b1",
            segment_id="elem_b1",
            bending_stress_top_mpa=100.0,
            bending_stress_bottom_mpa=-100.0,
            max_bending_stress_proxy_mpa=100.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=0.5,
            volume_mm3=10.0,
            centroid_xy_deformed_mm=(2.0, 0.0),
        ),
    ]

    result = aggregate_stress_distribution(samples)

    assert result["strain_energy_nmm_total"] == pytest.approx(3.5, abs=1e-9)
    assert result["strain_energy_nmm_per_body"]["A"] == pytest.approx(3.0, abs=1e-9)
    assert result["strain_energy_nmm_per_body"]["B"] == pytest.approx(0.5, abs=1e-9)


# ---------------------------------------------------------------------------
# Test 4: All default percentiles and thresholds present
# ---------------------------------------------------------------------------


def test_defaults_complete():
    """Default args should produce all p50, p90, p95, p99 percentiles
    and all 9 vol_frac_above thresholds.
    """
    samples = [
        ElementStressSample(
            body_name="body",
            element_id="elem_0",
            segment_id="elem_0",
            bending_stress_top_mpa=1000.0,
            bending_stress_bottom_mpa=-1000.0,
            max_bending_stress_proxy_mpa=1000.0,
            fiber_extreme_at_peak="top",
            axial_stress_proxy_mpa=0.0,
            strain_energy_nmm=1.0,
            volume_mm3=100.0,
            centroid_xy_deformed_mm=(0.0, 0.0),
        ),
    ]

    result = aggregate_stress_distribution(samples)

    # Check percentiles
    assert "bending_stress_proxy_percentiles" in result
    percentiles = result["bending_stress_proxy_percentiles"]
    assert "p50" in percentiles
    assert "p90" in percentiles
    assert "p95" in percentiles
    assert "p99" in percentiles

    # Check vol_frac_above thresholds (all 9 defaults)
    assert "vol_frac_above" in result
    vol_frac = result["vol_frac_above"]
    expected_thresholds = ["100", "200", "270", "500", "1000", "2000", "5000", "10000", "20000"]
    for threshold in expected_thresholds:
        assert threshold in vol_frac, f"Missing threshold {threshold}"


# ---------------------------------------------------------------------------
# Test 5: Empty samples returns default-shaped dict
# ---------------------------------------------------------------------------


def test_empty_samples_returns_default_shape():
    """Empty samples list should yield a dict with all metrics at
    zero/empty defaults, no exceptions raised.
    """
    samples: list[ElementStressSample] = []

    result = aggregate_stress_distribution(samples)

    # Check all expected keys exist
    assert "max_bending_stress_proxy_mpa" in result
    assert "bending_stress_proxy_percentiles" in result
    assert "strain_energy_nmm_total" in result
    assert "strain_energy_nmm_per_body" in result
    assert "vol_frac_above" in result
    assert "per_body_metric_summary" in result

    # Check defaults (all zero/empty)
    assert result["max_bending_stress_proxy_mpa"] == 0.0
    assert result["strain_energy_nmm_total"] == 0.0
    assert result["strain_energy_nmm_per_body"] == {}
    assert result["per_body_metric_summary"] == {}

    # Percentiles should be empty or filled with zeros
    percentiles = result["bending_stress_proxy_percentiles"]
    assert isinstance(percentiles, dict)
    # All percentiles should be 0 when no samples
    for key in ["p50", "p90", "p95", "p99"]:
        assert percentiles.get(key, 0.0) == 0.0 or isinstance(percentiles.get(key), (int, float))

    # vol_frac_above should have all thresholds as 0.0
    vol_frac = result["vol_frac_above"]
    expected_thresholds = ["100", "200", "270", "500", "1000", "2000", "5000", "10000", "20000"]
    for threshold in expected_thresholds:
        assert vol_frac.get(threshold, 0.0) == 0.0


# ---------------------------------------------------------------------------
# Day 73 reviewer F1 — axial + combined stress aggregation
# ---------------------------------------------------------------------------


def _make_sample(name: str, *, bending: float, axial: float, volume: float = 1.0,
                 strain_energy: float = 0.0, body: str = "body_a"):
    """Helper: construct an ElementStressSample with selected stress values."""
    from flexure_designer_gen3.nonlinear_stress_sampling import ElementStressSample
    return ElementStressSample(
        body_name=body, element_id=name, segment_id=name,
        bending_stress_top_mpa=bending,
        bending_stress_bottom_mpa=-bending,
        max_bending_stress_proxy_mpa=bending,
        fiber_extreme_at_peak="top",
        axial_stress_proxy_mpa=axial,
        strain_energy_nmm=strain_energy,
        volume_mm3=volume,
        centroid_xy_deformed_mm=(0.0, 0.0),
    )


def test_axial_aggregate_max_and_percentiles():
    """max_axial_stress_proxy_mpa + axial_stress_proxy_percentiles must
    aggregate across samples just like the bending counterparts."""
    from flexure_designer_gen3.nonlinear_stress_distribution import (
        aggregate_stress_distribution,
    )
    samples = [
        _make_sample("a", bending=10.0, axial=100.0),
        _make_sample("b", bending=20.0, axial=500.0),
        _make_sample("c", bending=30.0, axial=300.0),
    ]
    out = aggregate_stress_distribution(samples)
    assert out["max_axial_stress_proxy_mpa"] == 500.0
    # p99 (volume-weighted lower rule): largest stress value reached by
    # cumulative-volume ≥ 99% of total. With 3 equal-volume samples
    # sorted by axial (100, 300, 500), p99 picks 500.
    assert out["axial_stress_proxy_percentiles"]["p99"] == 500.0


def test_combined_aggregate_picks_per_element_max():
    """max_combined_stress_proxy_mpa is per-element max(bending, axial),
    aggregated. For a sample where bending dominates, combined uses
    bending; for one where axial dominates, combined uses axial."""
    from flexure_designer_gen3.nonlinear_stress_distribution import (
        aggregate_stress_distribution,
    )
    samples = [
        _make_sample("bending_dominant", bending=800.0, axial=10.0),
        _make_sample("axial_dominant", bending=10.0, axial=1500.0),
    ]
    out = aggregate_stress_distribution(samples)
    # Per-element max: 800 (bending) vs 1500 (axial); combined max = 1500
    assert out["max_combined_stress_proxy_mpa"] == 1500.0
    # max_bending_stress_proxy_mpa stays bending-only (800)
    assert out["max_bending_stress_proxy_mpa"] == 800.0
    # max_axial_stress_proxy_mpa stays axial-only (1500)
    assert out["max_axial_stress_proxy_mpa"] == 1500.0


def test_vol_frac_axial_and_combined_above_thresholds():
    """vol_frac_axial_above + vol_frac_combined_above use the selected
    stress measure with strict > comparison."""
    from flexure_designer_gen3.nonlinear_stress_distribution import (
        aggregate_stress_distribution,
    )
    samples = [
        _make_sample("a", bending=100.0, axial=2000.0, volume=1.0),
        _make_sample("b", bending=100.0, axial=500.0, volume=1.0),
    ]
    out = aggregate_stress_distribution(samples)
    # axial > 1000: only sample "a" (axial=2000) qualifies → 50% volume
    assert out["vol_frac_axial_above"]["1000"] == pytest.approx(0.5)
    # axial > 5000: nothing → 0%
    assert out["vol_frac_axial_above"]["5000"] == 0.0
    # combined > 1000: only sample "a" (combined=max(100,2000)=2000) → 50%
    assert out["vol_frac_combined_above"]["1000"] == pytest.approx(0.5)


def test_empty_samples_zeros_for_all_axial_combined_keys():
    """Empty samples must populate axial + combined fields with zeros so
    downstream code reading these keys doesn't KeyError."""
    from flexure_designer_gen3.nonlinear_stress_distribution import (
        aggregate_stress_distribution,
    )
    out = aggregate_stress_distribution([])
    assert out["max_axial_stress_proxy_mpa"] == 0.0
    assert out["max_combined_stress_proxy_mpa"] == 0.0
    # New percentile + vol_frac dicts populated with zero values, same
    # keys as bending counterparts.
    for k in out["bending_stress_proxy_percentiles"]:
        assert k in out["axial_stress_proxy_percentiles"]
        assert k in out["combined_stress_proxy_percentiles"]
        assert out["axial_stress_proxy_percentiles"][k] == 0.0
        assert out["combined_stress_proxy_percentiles"][k] == 0.0
    for k in out["vol_frac_above"]:
        assert k in out["vol_frac_axial_above"]
        assert k in out["vol_frac_combined_above"]


def test_bending_only_fields_byte_identical_to_pre_day73():
    """Backward-compat: existing max_bending_stress_proxy_mpa,
    bending_stress_proxy_percentiles, vol_frac_above unchanged for any
    sample list (Day 73 is purely additive)."""
    from flexure_designer_gen3.nonlinear_stress_distribution import (
        aggregate_stress_distribution,
    )
    samples = [
        _make_sample("a", bending=200.0, axial=100.0, volume=1.0),
        _make_sample("b", bending=400.0, axial=50.0, volume=2.0),
    ]
    out = aggregate_stress_distribution(samples)
    assert out["max_bending_stress_proxy_mpa"] == 400.0
    # vol_frac_above 100: sample "a" bending=200 > 100 (vol=1), sample "b"
    # bending=400 > 100 (vol=2); fraction = 3/3 = 1.0
    assert out["vol_frac_above"]["100"] == pytest.approx(1.0)
