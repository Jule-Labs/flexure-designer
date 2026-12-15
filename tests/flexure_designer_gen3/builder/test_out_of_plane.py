"""Tests for builder/out_of_plane.py — closed-form OOP honesty check.

TIER: closed-form-proxy — all assertions are against analytic closed-form
results, not FE evidence.

Test inventory:
  1. ratio (h/t)^2 exact for t=0.5, h=3 → ratio must be exactly 36.
  2. Doubling h → k_op scales as h^3 (8×); k_ip scales as h (2×).
  3. Composition report on build_guide finds 2 blades, weakest_ratio > 0, finite sag.
  4. Thick blade t==h edge case does not crash torsion formula (no division by 0).
  5. to_dict JSON round-trip succeeds and tier label is present.
"""
from __future__ import annotations

import json
import math

import pytest

import flexure_designer_gen3.builder as _builder_pkg  # registers modules as side effect
from flexure_designer_gen3.builder.out_of_plane import (
    OutOfPlaneReport,
    blade_out_of_plane_report,
    composition_out_of_plane_report,
)
from flexure_designer_gen3.builder.recipes import build_guide


# ---------------------------------------------------------------------------
# Test 1 — ratio (h/t)^2 exact
# ---------------------------------------------------------------------------

def test_ratio_exact_h_over_t_squared():
    """k_op / k_ip must equal (h/t)^2 exactly for any blade dimensions.

    For t=0.5 mm, h=3 mm:
        I_ip = h * t^3 / 12 = 3 * 0.125 / 12 = 0.03125 / 12
        I_op = t * h^3 / 12 = 0.5 * 27 / 12 = 13.5 / 12
        ratio = I_op / I_ip = (h/t)^2 = (3/0.5)^2 = 36
    """
    params = {
        "length_mm": 30.0,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
    }
    rpt = blade_out_of_plane_report(params)
    assert rpt["stiffness_ratio_op_over_ip"] == pytest.approx(36.0, rel=1e-10)


# ---------------------------------------------------------------------------
# Test 2 — scaling: double h → 8x k_op, ~2x k_ip
# ---------------------------------------------------------------------------

def test_scaling_double_h():
    """Doubling h should scale k_op by 8 (I_op ∝ h^3) and k_ip by 2 (I_ip ∝ h).

    k_ip = 12 E (h t^3 / 12) / L^3  → linear in h
    k_op = 12 E (t h^3 / 12) / L^3  → cubic in h
    """
    base = {"length_mm": 20.0, "thickness_mm": 0.4, "out_of_plane_thickness_mm": 2.0}
    doubled = {**base, "out_of_plane_thickness_mm": 4.0}

    rpt_base = blade_out_of_plane_report(base)
    rpt_dbl = blade_out_of_plane_report(doubled)

    # k_op scales as h^3: doubling h → 8×
    assert rpt_dbl["k_op_n_per_mm"] == pytest.approx(8.0 * rpt_base["k_op_n_per_mm"], rel=1e-10)

    # k_ip scales as h: doubling h → 2×
    assert rpt_dbl["k_ip_n_per_mm"] == pytest.approx(2.0 * rpt_base["k_ip_n_per_mm"], rel=1e-10)


# ---------------------------------------------------------------------------
# Test 3 — composition report on a guide recipe finds 2 blades
# ---------------------------------------------------------------------------

def test_composition_report_guide_recipe():
    """build_guide with default params produces 2 fixed_guided_blade instances.

    The report must:
    - find exactly 2 blades
    - have a positive weakest_ratio (= (h/t)^2 for these identical blades)
    - have a finite gravity_sag_mm > 0 for a 0.5 kg payload
    - have tier == "closed-form-proxy" in the to_dict() output
    """
    guide_params = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0}
    comp = build_guide(guide_params, motion_axis="x")

    report = composition_out_of_plane_report(comp, payload_kg=0.5)

    # 2 blade instances (bA + bB)
    assert report.n_blades == 2
    assert len(report.blade_reports) == 2

    # Ratio must be positive (and equal (h/t)^2 = (3.0/0.5)^2 = 36)
    assert report.weakest_ratio > 0.0
    expected_ratio = (3.0 / 0.5) ** 2  # h=3mm default, t=0.5
    assert report.weakest_ratio == pytest.approx(expected_ratio, rel=1e-6)

    # Sag must be finite and positive
    assert math.isfinite(report.gravity_sag_mm)
    assert report.gravity_sag_mm > 0.0

    # min_k_op must be positive
    assert report.min_k_op > 0.0


# ---------------------------------------------------------------------------
# Test 4 — t == h edge case does not crash
# ---------------------------------------------------------------------------

def test_square_cross_section_torsion_no_crash():
    """When t == h (square section) the torsion formula must not crash.

    The thin-rectangle approximation J ≈ (1/3) * b * a^3 with b = a = t
    gives J = (1/3) * t^4, which is finite and positive for any t > 0.
    Ratio must equal 1.0 exactly.
    """
    params = {
        "length_mm": 15.0,
        "thickness_mm": 1.0,
        "out_of_plane_thickness_mm": 1.0,
    }
    rpt = blade_out_of_plane_report(params)

    # No exception raised; ratio is 1.0 (square section)
    assert rpt["stiffness_ratio_op_over_ip"] == pytest.approx(1.0, rel=1e-10)

    # Torsional stiffness is finite and positive
    assert math.isfinite(rpt["k_tor_nmm_per_rad"])
    assert rpt["k_tor_nmm_per_rad"] > 0.0


# ---------------------------------------------------------------------------
# Test 5 — to_dict JSON round-trip + tier label present + sag_caveat
# ---------------------------------------------------------------------------

def test_to_dict_json_round_trip_and_tier():
    """OutOfPlaneReport.to_dict() must be JSON-serializable and contain tier & caveat.

    The tier value must be exactly 'closed-form-proxy' at the top level, so
    callers can enforce the tier-honesty rule without inspecting blade_reports.
    The sag_caveat field must be present to carry the single-blade indicator
    disclaimer to downstream consumers.
    """
    guide_params = {"blade_len_mm": 25.0, "blade_t_mm": 0.6, "span_mm": 14.0}
    comp = build_guide(guide_params, motion_axis="x")
    report = composition_out_of_plane_report(comp, payload_kg=1.0)

    d = report.to_dict()

    # Must be JSON-serializable (no numpy arrays, no non-serializable types).
    round_trip = json.loads(json.dumps(d))

    # tier present and correct at top level
    assert round_trip["tier"] == "closed-form-proxy"

    # sag_caveat must be present with mandatory disclaimer text
    assert "sag_caveat" in round_trip
    assert "single-blade weakest-link indicator" in round_trip["sag_caveat"]
    assert "series-loaded blade paths can sag more" in round_trip["sag_caveat"]

    # Spot-check a few numeric fields survive the round-trip
    assert round_trip["n_blades"] == 2
    assert round_trip["payload_kg"] == pytest.approx(1.0)
    assert round_trip["gravity_sag_mm"] == pytest.approx(report.gravity_sag_mm, rel=1e-9)

    # Each blade report also carries the tier label
    for br in round_trip["blade_reports"]:
        assert br["tier"] == "closed-form-proxy"
