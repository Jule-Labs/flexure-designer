"""Tests for the supported-problem family-envelope module.

The envelope is derived from each family's production-tier canonical seeds
and used by the wizard to distinguish "ratio band matches" from "your
specific problem matches the worked examples". See `family_envelopes.py`.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv
from flexure_designer_gen3.family_envelopes import (
    check_envelope_fit,
    compute_family_envelope,
)


client = TestClient(srv.app)


# ---------------------------------------------------------------------------
# Per-family envelopes
# ---------------------------------------------------------------------------


def test_envelope_for_lever_then_lever_includes_both_targets() -> None:
    """The lever_then_lever envelope has 4 production seeds covering ratios
    50 and 100; the envelope should surface both ratio targets, the 80x80
    seed domain, the bottom-strip mount pattern, and Al6061T6 material."""
    env = compute_family_envelope("lever_then_lever")
    assert env["seed_count"] == 4
    assert env["domain_w_range"] == [80.0, 80.0]
    assert env["domain_h_range"] == [80.0, 80.0]
    assert env["mount_patterns"] == ["bottom_strip"]
    assert sorted(env["ratio_targets"]) == [50.0, 100.0]
    assert env["input_dofs"] == ["y"]
    assert env["output_dofs"] == ["y"]
    assert "Al6061T6" in env["materials"]
    # No xfail caveat on lever_then_lever
    assert env["manufacturing_caveat"] is None
    assert env["policy_n_seg_required"] == 16


def test_envelope_for_parallel_guide_carries_xfail_caveat() -> None:
    """parallel_guide has two production seeds (y-stroke + x-stroke), 60x60
    domain. The manufacturing caveat (M2 xfail) is honestly surfaced."""
    env = compute_family_envelope("parallel_guide")
    assert env["seed_count"] == 2
    assert env["domain_w_range"] == [60.0, 60.0]
    assert env["domain_h_range"] == [60.0, 60.0]
    # The two seeds use different mount patterns (bottom_strip + left_strip)
    assert "bottom_strip" in env["mount_patterns"]
    assert "left_strip" in env["mount_patterns"]
    assert sorted(env["input_dofs"]) == ["x", "y"]
    assert env["ratio_targets"] == [1.0]
    assert env["manufacturing_caveat"] is not None
    assert "xfail" in env["manufacturing_caveat"].lower()
    assert env["policy_n_seg_required"] == 8


def test_envelope_for_unknown_family_returns_empty_pool() -> None:
    """A family with no production seeds (e.g. compound_parallelogram) gets
    an empty envelope with seed_count=0 — the honest 'not productized' state."""
    env = compute_family_envelope("compound_parallelogram")
    assert env["seed_count"] == 0
    assert env["seeds"] == []
    assert env["mount_patterns"] == []
    assert env["domain_w_range"] == []


# ---------------------------------------------------------------------------
# Fit checks
# ---------------------------------------------------------------------------


def _wli100_problem(domain_w: float = 80.0, domain_h: float = 80.0) -> dict:
    """A WLI 100:1 problem matching the seed envelope (80x80 bottom-strip).

    The wizard's spec synthesizer expands input/output ports into a 10x10mm
    body, so port centroids must sit ≥5mm from every domain edge. Use 11mm
    for the input centroid (matches the seed's input centroid y=11) and
    70mm for the output centroid (within the seed's 72-80mm output region,
    edge-clearance-safe at y=70)."""
    return {
        "domain_width_mm": domain_w,
        "domain_height_mm": domain_h,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": domain_w, "y1": 0.1 * domain_h}],
        "input_point": {"x": 0.5 * domain_w, "y": 0.1375 * domain_h, "dof": "y"},
        "output_point": {"x": 0.5 * domain_w, "y": 0.875 * domain_h, "dof": "y"},
        "magnitude_mm": 0.01,
        "sign": "same",
        "ratio_input_to_output": 100.0,
        "input_force_n": 75.0,
    }


def test_envelope_fit_in_problem_returns_match() -> None:
    """A problem matching the cand_0007 envelope (80x80, bottom-strip,
    100:1, 75N input, y/y DOF, 0.01mm stroke, Al6061T6) returns match=True."""
    fit = check_envelope_fit("lever_then_lever", _wli100_problem())
    assert fit["match"] is True, fit["reasons"]
    assert fit["best_seed"] in (
        "lever_then_lever_cand_0007",
        "lever_then_lever_cand_0024",
        "cand_0052__t1_n3",
    )
    assert "Matches" in fit["match_summary"]


def test_envelope_fit_out_of_domain_returns_mismatch() -> None:
    """A 200x200 problem against 80x80 seeds returns match=False with
    domain in the short-reason tag."""
    big = _wli100_problem(domain_w=200.0, domain_h=200.0)
    fit = check_envelope_fit("lever_then_lever", big)
    assert fit["match"] is False
    joined = "; ".join(fit["reasons"])
    assert "domain" in joined.lower()
    assert "differs" in fit["match_summary"].lower() or "outside" in joined.lower()


def test_envelope_fit_out_of_mount_returns_mismatch() -> None:
    """The standard wizard-test WLI 100x body uses a left-right mount pair
    + 60x40 domain. Both dimensions fall outside the envelope; the mount
    layout also mismatches the seed's bottom_strip."""
    body = {
        "domain_width_mm": 60.0,
        "domain_height_mm": 40.0,
        "mounts": [
            {"x0": 0, "y0": 0, "x1": 10, "y1": 40},
            {"x0": 50, "y0": 0, "x1": 60, "y1": 40},
        ],
        "input_point": {"x": 25, "y": 5, "dof": "y"},
        "output_point": {"x": 25, "y": 35, "dof": "y"},
        "magnitude_mm": 1.0,
        "sign": "same",
        "ratio_input_to_output": 100.0,
    }
    fit = check_envelope_fit("lever_then_lever", body)
    assert fit["match"] is False
    joined = "; ".join(fit["reasons"]).lower()
    assert "mount" in joined or "domain" in joined


def test_envelope_fit_out_of_force_scale_returns_mismatch() -> None:
    """An input force >> 4x the seed range trips the force-scale check."""
    p = _wli100_problem()
    p["input_force_n"] = 75.0 * 100.0  # 7500N, way out of 75N seed
    fit = check_envelope_fit("lever_then_lever", p)
    assert fit["match"] is False
    joined = "; ".join(fit["reasons"]).lower()
    assert "force" in joined


def test_envelope_fit_unknown_family_returns_mismatch() -> None:
    """A family with no production seeds (compound_parallelogram) is
    declared match=False with the 'no production seeds' reason — the
    wizard should demote the label."""
    fit = check_envelope_fit("compound_parallelogram", _wli100_problem())
    assert fit["match"] is False
    assert any("no production seeds" in r for r in fit["reasons"])


# ---------------------------------------------------------------------------
# Server-side wiring (envelope-fit endpoint + recommend integration)
# ---------------------------------------------------------------------------


def test_get_family_envelope_endpoint() -> None:
    resp = client.get("/api/families/lever_then_lever/envelope")
    assert resp.status_code == 200
    data = resp.json()
    assert data["family_id"] == "lever_then_lever"
    assert data["seed_count"] == 4
    assert data["mount_patterns"] == ["bottom_strip"]


def test_post_envelope_fit_endpoint_returns_match_for_in_envelope() -> None:
    body = dict(family_id="lever_then_lever", **_wli100_problem())
    resp = client.post("/api/wizard/envelope-fit", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["match"] is True


def test_post_envelope_fit_endpoint_requires_family_id() -> None:
    resp = client.post("/api/wizard/envelope-fit", json={"domain_width_mm": 80})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# P1.2 — DOF-aware seed selection (reviewer finding 2026-05-16)
# ---------------------------------------------------------------------------


def _x_stroke_problem() -> dict:
    """A parallel_guide x-stroke problem: input + output DOF = x, left_strip mount."""
    return {
        "domain_width_mm": 60.0,
        "domain_height_mm": 60.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 6.0, "y1": 60.0}],
        "input_point": {"x": 9.0, "y": 30.0, "dof": "x"},
        "output_point": {"x": 55.0, "y": 30.0, "dof": "x"},
        "magnitude_mm": 0.5,
        "sign": "same",
        "ratio_input_to_output": 1.0,
        "input_force_n": 5.0,
    }


def _y_stroke_problem() -> dict:
    """A parallel_guide y-stroke problem: input + output DOF = y, bottom_strip mount."""
    return {
        "domain_width_mm": 60.0,
        "domain_height_mm": 60.0,
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 60.0, "y1": 6.0}],
        "input_point": {"x": 30.0, "y": 9.0, "dof": "y"},
        "output_point": {"x": 30.0, "y": 55.0, "dof": "y"},
        "magnitude_mm": 0.5,
        "sign": "same",
        "ratio_input_to_output": 1.0,
        "input_force_n": 5.0,
    }


def test_best_seed_prefers_x_stroke_for_x_problem() -> None:
    """An x-stroke parallel_guide problem picks parallel_guide_cand_0030,
    not the y-stroke cand_0001, even though both have ratio=1.0."""
    fit = check_envelope_fit("parallel_guide", _x_stroke_problem())
    assert fit["best_seed"] == "parallel_guide_cand_0030", (
        f"x-stroke problem must anchor to cand_0030; got {fit['best_seed']!r}"
    )


def test_best_seed_prefers_y_stroke_for_y_problem() -> None:
    """A y-stroke parallel_guide problem picks parallel_guide_cand_0001."""
    fit = check_envelope_fit("parallel_guide", _y_stroke_problem())
    assert fit["best_seed"] == "parallel_guide_cand_0001", (
        f"y-stroke problem must anchor to cand_0001; got {fit['best_seed']!r}"
    )


# ---------------------------------------------------------------------------
# P1.3 — Max-stress envelope check (reviewer finding 2026-05-16)
# ---------------------------------------------------------------------------


def test_envelope_fit_max_stress_below_seed_evidence_mismatches() -> None:
    """WLI 100x problem with max_stress_mpa=200 must return match=False because
    the production seeds clear at 946-1177 MPa bending — far above 200 MPa."""
    p = _wli100_problem()
    p["max_stress_mpa"] = 200.0
    fit = check_envelope_fit("lever_then_lever", p)
    assert fit["match"] is False, (
        "max_stress=200 MPa must mismatch against seeds clearing at 946-1177 MPa"
    )
    joined = " ".join(fit["reasons"]).lower()
    assert "max_stress" in joined or "below" in joined or "evidence" in joined, (
        f"reasons must mention max_stress/below/evidence; got: {fit['reasons']}"
    )


def test_envelope_fit_max_stress_within_or_above_seed_evidence_matches() -> None:
    """WLI 100x problem with max_stress_mpa >= the lowest seed evidence (946 MPa)
    must not trip the stress mismatch gate."""
    p = _wli100_problem()
    p["max_stress_mpa"] = 1200.0
    fit = check_envelope_fit("lever_then_lever", p)
    assert fit["match"] is True, (
        f"max_stress=1200 MPa must match (seeds top out at 1177 MPa); reasons: {fit['reasons']}"
    )
    # Also verify that a value above 1200 (strictly more permissive) does not mismatch.
    p2 = _wli100_problem()
    p2["max_stress_mpa"] = 1500.0
    fit2 = check_envelope_fit("lever_then_lever", p2)
    assert fit2["match"] is True, (
        f"max_stress=1500 MPa (more permissive than seeds) must match; reasons: {fit2['reasons']}"
    )


def test_envelope_fit_handles_missing_user_max_stress() -> None:
    """When max_stress_mpa is absent from the problem body the stress gate is
    skipped entirely — no regression for older clients."""
    p = _wli100_problem()
    p.pop("max_stress_mpa", None)
    fit = check_envelope_fit("lever_then_lever", p)
    # The base problem is in-envelope; absence of max_stress must not cause a mismatch.
    assert fit["match"] is True, (
        f"missing max_stress_mpa must not trip the gate; reasons: {fit['reasons']}"
    )


def test_wizard_recommend_surfaces_envelope_status() -> None:
    """The recommend payload must carry envelope_match + envelope_summary so
    the wizard frontend can render the new badge. For the in-envelope problem
    the value is True; for the out-of-envelope 60x40 problem it's False."""
    # In-envelope (80x80 bottom-strip): match=True
    in_env = _wli100_problem()
    in_env["label"] = "wli100-in-envelope"
    data = client.post("/api/wizard/recommend", json=in_env).json()
    by_fid = {r["family_id"]: r for r in data["recommendations"]}
    rec = by_fid["lever_then_lever"]
    assert rec["envelope_match"] is True
    assert rec["ui_label"] == "Family ready"
    assert "envelope_reasons" in rec["details"]

    # Out-of-envelope (60x40 left-right pair): match=False, label suffixed
    out_env = {
        "domain_width_mm": 60, "domain_height_mm": 40,
        "mounts": [
            {"x0": 0, "y0": 0, "x1": 10, "y1": 40},
            {"x0": 50, "y0": 0, "x1": 60, "y1": 40},
        ],
        "input_point": {"x": 25, "y": 5, "dof": "y"},
        "output_point": {"x": 25, "y": 35, "dof": "y"},
        "magnitude_mm": 1.0, "sign": "same", "ratio_input_to_output": 100.0,
        "label": "wli100-out-of-envelope",
    }
    data2 = client.post("/api/wizard/recommend", json=out_env).json()
    by_fid2 = {r["family_id"]: r for r in data2["recommendations"]}
    rec2 = by_fid2["lever_then_lever"]
    assert rec2["envelope_match"] is False
    assert rec2["ui_label"] == "Family ready (out of envelope)"
    assert rec2["details"]["envelope_reasons"], "expected non-empty reasons list"
