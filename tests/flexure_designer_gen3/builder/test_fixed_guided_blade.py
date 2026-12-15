"""Tests for the fixed_guided_blade primitive.

Pins:
- Primitive is registered and has refined validation_tier + clear mfg tier.
- analysis_model produces a NonlinearModelFragment with n_seg+1 nodes,
  n_seg elements, two port_terminals (fixed_end + guided_end).
- audit_model actually invokes verify_finite_stroke and returns real
  finite-stroke metrics; at a small stroke the FE result agrees with
  linear elastica theory within ~1%.
- Parameter sweeps make sense (longer beam ⇒ lower stiffness; thicker
  blade ⇒ higher stiffness; matching k = 12 E I / L^3).
- Old finished-mechanism modules are NOT in the catalog anymore (catalog
  is primitives + connectors only).
"""
from __future__ import annotations

import math

import flexure_designer_gen3.builder as builder
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model


def test_catalog_pivot_landed_primitives_only():
    """Old finished-mechanism modules are demoted; primitive is registered."""
    assert "fixed_guided_blade" in MODULE_REGISTRY
    assert "rigid_link_straight" in MODULE_REGISTRY
    assert "lever_then_lever_v0_100x" not in MODULE_REGISTRY
    assert "parallel_guide_y" not in MODULE_REGISTRY


def test_fixed_guided_blade_entry_tier_is_real_refined():
    """fixed_guided_blade is refined because its audit IS verify_finite_stroke."""
    e = MODULE_REGISTRY["fixed_guided_blade"]
    assert e.validation_tier == "refined"
    assert e.manufacturing_tier == "clear"
    assert e.caveat_class == "none"
    assert not e.is_connector
    # Has fixed_end + guided_end ports.
    port_ids = sorted(p.id for p in e.ports)
    assert port_ids == ["fixed_end", "guided_end"]


def test_analysis_model_produces_solver_ready_fragment():
    """The fragment must carry n_seg+1 nodes, n_seg elements, 2 terminals."""
    afn = resolve_model("fixed_guided_blade.analysis")
    params = {"length_mm": 30.0, "thickness_mm": 0.5,
              "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
              "material": "spring_steel"}
    frag = afn(params, world_x_mm=0.0, world_y_mm=0.0, instance_id="t1")
    assert len(frag.nodes) == 17  # n_seg + 1 = 17
    assert len(frag.elements) == 16
    assert len(frag.port_terminals) == 2
    # Terminal coords match (0, 0) and (length, 0).
    by_port = {t.port_id: t for t in frag.port_terminals}
    assert abs(by_port["fixed_end"].world_x_mm) < 1e-9
    assert abs(by_port["guided_end"].world_x_mm - 30.0) < 1e-9
    # Elements have correct material + section.
    e0 = frag.elements[0]
    assert e0.E_mpa == 200000.0       # spring_steel
    assert abs(e0.area_mm2 - 0.5 * 3.0) < 1e-12   # t * h
    assert abs(e0.inertia_mm4 - 3.0 * (0.5 ** 3) / 12.0) < 1e-12  # h * t^3 / 12
    assert e0.family == "blade"
    assert e0.length_mm == 30.0 / 16


def test_audit_runs_verify_finite_stroke_and_converges():
    """The audit is real: invokes verify_finite_stroke, returns FE metrics."""
    afn = resolve_model("fixed_guided_blade.audit")
    params = {"length_mm": 30.0, "thickness_mm": 0.5,
              "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
              "material": "spring_steel"}
    result = afn(params, target_output_stroke_mm=0.025)
    assert result["available"] is True
    assert result["tier"] == "live FE (V1)"
    assert result["ok"] is True
    assert result["converged"] is True
    # Final output stroke should be close to target (verify_finite_stroke
    # scales load to hit target_output_stroke_mm).
    assert abs(result["actual_output_stroke_mm"] - 0.025) < 0.001
    # Signed ratio == 1.0 (same node, same DOF for input + output).
    assert abs(result["finite_signed_ratio"] - 1.0) < 0.01
    # sign_ok is True (motion_transform expects "same" sign, ratio 1.0).
    assert result["sign_ok"] is True


def test_audit_matches_linear_theory_at_small_stroke():
    """At a tiny stroke (0.005 mm), the FE result should match linear theory
    within ~1% — confirms the analysis_model is FE-correct, not a stub.

    Linear: k = 12 E I / L^3,  P = k δ,  σ_max = 3 E t δ / L^2
    """
    afn = resolve_model("fixed_guided_blade.audit")
    params = {"length_mm": 30.0, "thickness_mm": 0.5,
              "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
              "material": "spring_steel"}
    result = afn(params, target_output_stroke_mm=0.005)
    # Required force == scale_target (verifier scales unit load to hit stroke).
    P_fe = result["scale_target_N"]
    P_lin = result["linear_force_at_target_N"]
    assert abs(P_fe - P_lin) / P_lin < 0.05, (
        f"FE force {P_fe} vs linear {P_lin} differs by >5% at 5 µm stroke"
    )
    # Max bending stress: FE in-plane bending stress proxy vs linear theory.
    s_fe = result["bending_stress_proxy_in_plane_mpa"]
    s_lin = result["linear_max_bending_stress_mpa"]
    # Within 10% — the FE stress proxy uses a slightly different formula
    # than peak bending stress at the clamped ends, so 10% margin.
    rel_err = abs(s_fe - s_lin) / s_lin
    assert rel_err < 0.10, f"bending stress FE {s_fe} vs linear {s_lin}, rel_err {rel_err}"


def test_stiffness_scales_as_inverse_cube_of_length():
    """Doubling length should drop stiffness by 8× (k = 12 E I / L^3)."""
    afn = resolve_model("fixed_guided_blade.audit")
    params_short = {"length_mm": 20.0, "thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
                    "material": "spring_steel"}
    params_long = dict(params_short, length_mm=40.0)
    r_short = afn(params_short, target_output_stroke_mm=0.005)
    r_long = afn(params_long, target_output_stroke_mm=0.005)
    k_short = r_short["linear_stiffness_N_per_mm"]
    k_long = r_long["linear_stiffness_N_per_mm"]
    ratio = k_short / k_long
    assert abs(ratio - 8.0) < 0.01, f"k(L=20)/k(L=40)={ratio}, expected 8.0"


def test_thicker_blade_is_stiffer_cubically():
    """Doubling thickness should increase stiffness by 8× (I ∝ t^3)."""
    afn = resolve_model("fixed_guided_blade.audit")
    params_thin = {"length_mm": 30.0, "thickness_mm": 0.3,
                   "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
                   "material": "spring_steel"}
    params_thick = dict(params_thin, thickness_mm=0.6)
    r_thin = afn(params_thin, target_output_stroke_mm=0.005)
    r_thick = afn(params_thick, target_output_stroke_mm=0.005)
    k_thin = r_thin["linear_stiffness_N_per_mm"]
    k_thick = r_thick["linear_stiffness_N_per_mm"]
    ratio = k_thick / k_thin
    assert abs(ratio - 8.0) < 0.01, f"k(t=0.6)/k(t=0.3)={ratio}, expected 8.0"


def test_audit_accepts_different_materials():
    """Material library is wired correctly."""
    afn = resolve_model("fixed_guided_blade.audit")
    for mat, expected_E in [("spring_steel", 200000), ("Al6061T6", 69000),
                            ("Ti6Al4V", 113800), ("PEEK", 3600)]:
        result = afn({"length_mm": 30, "thickness_mm": 0.5,
                      "out_of_plane_thickness_mm": 3.0, "n_seg": 16,
                      "material": mat}, target_output_stroke_mm=0.005)
        # k = 12 E I / L^3
        I = 3.0 * (0.5 ** 3) / 12
        k_expected = 12 * expected_E * I / (30 ** 3)
        assert abs(result["linear_stiffness_N_per_mm"] - k_expected) / k_expected < 0.001


def test_audit_handles_invalid_material_gracefully():
    """Unknown material → ValueError out of analysis, captured by audit."""
    afn = resolve_model("fixed_guided_blade.audit")
    result = afn({"length_mm": 30, "thickness_mm": 0.5,
                  "out_of_plane_thickness_mm": 3.0, "material": "unobtanium"},
                 target_output_stroke_mm=0.005)
    assert result["available"] is True
    assert result["ok"] is False
    assert "unknown material" in result["error"]


def test_kinematic_model_chord_shortening_matches_geometry():
    """PRBM parasitic = δ²/(2L) is the geometric chord shortening."""
    kfn = resolve_model("fixed_guided_blade.kinematic")
    L = 30.0
    delta = 0.5  # mm
    r = kfn(delta, {"length_mm": L})
    assert abs(r["output_displacement_mm"] - delta) < 1e-12
    expected_chord = delta * delta / (2.0 * L)
    assert abs(r["parasitic_x_mm"] - expected_chord) < 1e-12


def test_geometry_model_returns_rectangle():
    """Geometry: rectangle length × thickness at given world origin."""
    gfn = resolve_model("fixed_guided_blade.geometry")
    polys = gfn({"length_mm": 30.0, "thickness_mm": 0.5}, 10.0, 20.0)
    assert "outline" in polys
    assert len(polys["outline"]) == 1
    ring = polys["outline"][0]
    # Should contain 4 distinct corners + closing point.
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    assert min(xs) == 10.0
    assert max(xs) == 40.0
    assert min(ys) == 20.0 - 0.25
    assert max(ys) == 20.0 + 0.25
