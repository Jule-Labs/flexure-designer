"""Tests for the fixed_fixed_blade primitive.

Pins:
- Primitive is registered with 3 ports: {end_a, end_b, guided_mid}.
- analysis_model produces a NonlinearModelFragment with n_seg+1 nodes,
  n_seg elements, 3 port_terminals; guided_mid terminal is at midspan.
- audit_model invokes verify_finite_stroke, converges, finite_signed_ratio ≈ 1.0,
  sign_ok True; FE stress agrees with linear theory.
- kinematic model: output==input, parasitic_x==0, parasitic_y==0,
  deformed_outline_local is non-empty.
- Odd n_seg is rounded up to even.
"""
from __future__ import annotations

import math

import flexure_designer_gen3.builder  # noqa: F401 — side-effect: registers all modules
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, MODEL_REGISTRY, resolve_model

# Default material / geometry constants (spring steel, 60 mm span, 0.5 mm thick, 3 mm OOP)
_DEFAULT_PARAMS = {
    "length_mm": 60.0,
    "thickness_mm": 0.5,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 16,
    "material": "spring_steel",
}

_E = 200_000.0      # MPa
_L = 60.0           # mm
_t = 0.5            # mm
_h = 3.0            # mm
_I = _h * (_t ** 3) / 12.0   # mm^4 = 0.03125


def test_registered():
    """fixed_fixed_blade is in MODULE_REGISTRY with exactly 3 ports."""
    assert "fixed_fixed_blade" in MODULE_REGISTRY
    entry = MODULE_REGISTRY["fixed_fixed_blade"]
    port_ids = {p.id for p in entry.ports}
    assert port_ids == {"end_a", "end_b", "guided_mid"}


def test_analysis_fragment_shape():
    """Default params → fragment has n_seg+1 nodes, n_seg elements, 3 terminals;
    guided_mid terminal is at world x ≈ L/2 (rotation=0, world origin=0).
    """
    afn = resolve_model("fixed_fixed_blade.analysis")
    frag = afn(_DEFAULT_PARAMS, world_x_mm=0.0, world_y_mm=0.0, instance_id="t1")

    n_seg = 16
    assert len(frag.nodes) == n_seg + 1
    assert len(frag.elements) == n_seg
    assert len(frag.port_terminals) == 3

    by_port = {t.port_id: t for t in frag.port_terminals}
    assert "end_a" in by_port
    assert "end_b" in by_port
    assert "guided_mid" in by_port

    # end_a at (0, 0)
    assert abs(by_port["end_a"].world_x_mm) < 1e-9
    assert abs(by_port["end_a"].world_y_mm) < 1e-9

    # end_b at (L, 0)
    assert abs(by_port["end_b"].world_x_mm - _L) < 1e-9
    assert abs(by_port["end_b"].world_y_mm) < 1e-9

    # guided_mid at (L/2, 0)
    assert abs(by_port["guided_mid"].world_x_mm - _L / 2.0) < 1e-9
    assert abs(by_port["guided_mid"].world_y_mm) < 1e-9

    # The guided_mid node name must correspond to the midspan node (index 8 of 16).
    mid_node = by_port["guided_mid"].node_name
    # Verify it is node index n_seg//2 = 8 by checking x position directly.
    all_nodes_by_name = {n.name: n for n in frag.nodes}
    mid_node_obj = all_nodes_by_name[mid_node]
    assert abs(mid_node_obj.x_mm - _L / 2.0) < 1e-9


def test_audit_converges_and_matches_linear():
    """Audit converges; finite_signed_ratio ≈ 1.0; sign_ok True;
    linear stiffness k = 192*E*I/L^3; linear_max_bending_stress ≈ 8.33 MPa
    (assert 7.5 < it < 9.2); FE bending stress within ~25% of linear.
    """
    afn = resolve_model("fixed_fixed_blade.audit")
    result = afn(_DEFAULT_PARAMS, target_output_stroke_mm=0.025)

    assert result["available"] is True
    assert result["tier"] == "live FE (V1)"
    assert result["ok"] is True
    assert result["converged"] is True

    # finite_signed_ratio should be ≈ 1.0 (same node, same DOF)
    assert abs(result["finite_signed_ratio"] - 1.0) < 0.02, (
        f"finite_signed_ratio={result['finite_signed_ratio']}, expected ≈ 1.0"
    )
    assert result["sign_ok"] is True

    # Linear stiffness: k = 192 * E * I / L^3
    k_expected = 192.0 * _E * _I / (_L ** 3)
    k_reported = result["linear_stiffness_N_per_mm"]
    assert abs(k_reported - k_expected) / k_expected < 1e-9, (
        f"k_linear={k_reported}, expected {k_expected}"
    )

    # Linear max bending stress = 12 * E * t * delta / L^2
    delta = 0.025
    sigma_expected = 12.0 * _E * _t * delta / (_L ** 2)
    sigma_reported = result["linear_max_bending_stress_mpa"]
    assert abs(sigma_reported - sigma_expected) / sigma_expected < 1e-9
    # The value must be in [7.5, 9.2] MPa for default params.
    assert 7.5 < sigma_reported < 9.2, (
        f"linear_max_bending_stress_mpa={sigma_reported}, expected in (7.5, 9.2)"
    )

    # FE bending stress proxy should be within ~25% of linear at this small stroke.
    fe_stress = result["bending_stress_proxy_in_plane_mpa"]
    rel_err = abs(fe_stress - sigma_reported) / sigma_reported
    assert rel_err < 0.25, (
        f"FE bending stress {fe_stress} vs linear {sigma_reported}, rel_err {rel_err}"
    )


def test_parasitic_zero_at_output():
    """_kinematic with any input: parasitic_x==0, parasitic_y==0,
    deformed_outline_local is non-empty.
    """
    kfn = resolve_model("fixed_fixed_blade.kinematic")
    result = kfn(0.02, _DEFAULT_PARAMS)

    assert result["output_displacement_mm"] == 0.02
    assert result["parasitic_x_mm"] == 0.0
    assert result["parasitic_y_mm"] == 0.0
    assert result["parasitic_tip_rad"] == 0.0
    assert len(result["deformed_outline_local"]) > 0
    assert len(result["deformed_outline_local"][0]) > 2  # at least a polygon


def test_odd_nseg_rounds_to_even():
    """Passing n_seg=15 yields effective n_seg=16; fragment has a node at midspan."""
    afn = resolve_model("fixed_fixed_blade.analysis")
    params = dict(_DEFAULT_PARAMS, n_seg=15)
    frag = afn(params, world_x_mm=0.0, world_y_mm=0.0, instance_id="t_odd")

    # n_seg=15 is odd → rounds up to 16 → 17 nodes.
    assert len(frag.nodes) == 17
    assert len(frag.elements) == 16

    # guided_mid should exist and be at x = L/2.
    by_port = {t.port_id: t for t in frag.port_terminals}
    assert "guided_mid" in by_port
    assert abs(by_port["guided_mid"].world_x_mm - _L / 2.0) < 1e-9


# ---------------------------------------------------------------------------
# Reviewer F2 (2026-06-13): the refined-tier claim must hold through NORMAL
# composition lowering, where the midspan rotation is a FREE DOF (the audit
# harness clamps it, but ordinary lowering does not). Proven here: with both
# ends mounted and input/output at guided_mid and NO manual midspan clamp, the
# lowered fragment reproduces k = 192*E*I/L^3 and the midspan rotation stays ~0
# by loading symmetry.
# ---------------------------------------------------------------------------

def _ffb_guide_composition(length_mm=60.0, t=0.5, oop=3.0, n_seg=16):
    from flexure_designer_gen3.builder.composition import (
        Anchor, Composition, EnvelopeRect, ModuleInstance,
    )
    return Composition(
        envelope=EnvelopeRect(length_mm + 20.0, 40.0),
        anchors=(
            Anchor("mA", "mount", 0.0, 0.0),
            Anchor("mB", "mount", length_mm, 0.0),
            Anchor("din", "input", length_mm / 2.0, 0.0,
                   force_n=1.0, max_stroke_mm=0.05, force_axis="y"),
            Anchor("dout", "output", length_mm / 2.0, 0.0, motion_axis="y"),
        ),
        modules=(
            ModuleInstance(
                "ffb", "fixed_fixed_blade", 0.0, 0.0, 0.0,
                {"length_mm": length_mm, "thickness_mm": t,
                 "out_of_plane_thickness_mm": oop, "n_seg": n_seg},
                label="ffb",
            ),
        ),
        label="ffb_guide",
    )


def test_composition_lowering_free_midspan_matches_theory():
    """Through normal lowering (midspan rotation FREE), k == 192*E*I/L^3 and the
    midspan rotation is ~0 by symmetry — the refined claim does not depend on the
    audit's redundant midspan clamp."""
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    L, t, oop = 60.0, 0.5, 3.0
    comp = _ffb_guide_composition(L, t, oop, 16)
    lo = lower_composition_to_model(comp)
    mid_node = lo.input_dof[0]

    # The reviewer's exact concern: midspan rotation must be a FREE DOF here.
    assert (mid_node, 2) not in set(lo.fixed_dofs), (
        "normal lowering should leave the guided_mid rotation free"
    )

    res = solve_linear_frame(
        lo.model, loads={mid_node: (0.0, 1.0, 0.0)},
        fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()) or (),
    )
    u = res.displacements_mm
    bx, by, bth = res.dof_map[mid_node]
    uy = u[by]
    mid_rot = u[bth]

    I = oop * t ** 3 / 12.0
    k_theory = 192.0 * _E * I / L ** 3
    k_eff = 1.0 / uy
    assert abs(k_eff / k_theory - 1.0) < 1e-3, (
        f"free-midspan k_eff {k_eff:.4f} != 192EI/L^3 {k_theory:.4f}"
    )
    # Midspan rotation ~ machine zero by symmetry (no clamp involved).
    assert abs(mid_rot) < 1e-9, f"midspan rotation should be ~0, got {mid_rot:.3e}"


def test_audit_midspan_clamp_is_redundant():
    """The audit's (mid_node, 2) clamp is non-load-bearing: removing it yields a
    bit-identical converged result (symmetry holds the midspan level)."""
    from flexure_designer_gen3.nonlinear import NonlinearModel
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    afn = resolve_model("fixed_fixed_blade.analysis")
    frag = afn(_DEFAULT_PARAMS, world_x_mm=0.0, world_y_mm=0.0, instance_id="ff")
    by_port = {tt.port_id: tt for tt in frag.port_terminals}
    end_a = by_port["end_a"].node_name
    end_b = by_port["end_b"].node_name
    mid = by_port["guided_mid"].node_name
    mt = ({"input_port": mid, "input_dof": "y", "output_port": mid,
           "output_dof": "y", "ratio_input_to_output": 1.0, "sign": "same"},)
    model = NonlinearModel(
        nodes=frag.nodes, elements=frag.elements, input_port=mid, output_port=mid,
        motion_transforms=mt, witness_motion_transforms=(), mode="parametric",
        model_warnings=(),
    )
    base = {mid: (0.0, 1.0, 0.0)}
    ends = [(end_a, 0), (end_a, 1), (end_a, 2), (end_b, 0), (end_b, 1), (end_b, 2)]

    r_clamped = verify_finite_stroke(
        model, input_dof=(mid, 1), output_dof=(mid, 1), target_output_stroke_mm=0.025,
        base_loads=base, fixed_dofs=ends + [(mid, 2)],
    )
    r_free = verify_finite_stroke(
        model, input_dof=(mid, 1), output_dof=(mid, 1), target_output_stroke_mm=0.025,
        base_loads=base, fixed_dofs=ends,
    )
    assert r_clamped.converged and r_free.converged
    assert abs(r_clamped.bending_stress_proxy_in_plane_mpa
               - r_free.bending_stress_proxy_in_plane_mpa) < 1e-6
    assert abs(r_clamped.scale_target - r_free.scale_target) < 1e-9
