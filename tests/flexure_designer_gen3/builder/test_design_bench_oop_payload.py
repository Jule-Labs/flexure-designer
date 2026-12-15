"""Out-of-plane payload gate and plate depth as a design variable (design-bench amendment 17, 2026-11-11).

Validation of the stiffness path against closed-form beam formulas on a plain two-blade parallelogram, depth
scaling, the rigid-body mass terms, and the scorer wiring (depth range, G5.oop keys, other specs untouched).
"""
from __future__ import annotations

import dataclasses
import math
import warnings

import numpy as np
import pytest

from flexure_designer_gen3.builder import oop_frame as of
from flexure_designer_gen3.builder import recipes
from flexure_designer_gen3.builder.design_bench import evaluate as ev
from flexure_designer_gen3.builder.design_bench import oop_payload as op
from flexure_designer_gen3.builder.design_bench.pilot_baselines import (
    place, s6_floating_stage_negative_example, s6_reference_two_lever_guided)
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_compiler import get_pivot_grounded_dofs

warnings.filterwarnings("ignore")

E, NU = 200000.0, 0.3
G = E / (2 * (1 + NU))
_STUB_FRAC = 1.0 / 8.0          # build_guide: 8 elements per blade, the last one a rigid stub at the stage end


def _hub_stiffness(depth: float, *, blade=20.0, t=0.5, span=20.0):
    """Model: (k_z with theta_y held, k_rx with theta_y held, k_ry with z free) at the stage hub, in-plane DOF held.
    Blades run along x, spaced ``span`` apart in y; rx is then the torsion axis of both blades."""
    comp = op.with_plate_depth(recipes.build_guide({"blade_len_mm": blade, "blade_t_mm": t, "span_mm": span}, "y"),
                               depth)
    lo = lower_composition_to_model(comp)
    fixed2 = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(lo.model))))
    K, dm = op.assemble_k(lo.model, NU)
    base = {dm[n] + d for n, d in of._fixed_dofs_3d(fixed2)}
    hub = "stage::hub"
    inplane = {dm[hub] + d for d in (0, 1, 5)}
    kg = op.condense_to_node(K, dm, hub, base | inplane | {dm[hub] + 4})
    kf = op.condense_to_node(K, dm, hub, base | inplane)
    return kg[2, 2], kg[3, 3], kf[4, 4] - kf[4, 2] ** 2 / kf[2, 2]


def _hand(depth: float, *, blade=20.0, t=0.5, span=20.0):
    """Closed forms for two clamped blades of free length L = 7/8 of the nominal length (the last eighth is the rigid
    stub): EB guided z stiffness 2 x 12 E I / L^3, torsion-plus-spacing rocking 2 G J / L + k_z (span/2)^2,
    cantilever slope stiffness 2 E I / L; ``phi`` is the Timoshenko shear parameter."""
    L = blade * (1 - _STUB_FRAC)
    I = t * depth ** 3 / 12.0
    phi = 12 * E * I / (G * (5.0 / 6.0) * t * depth * L ** 2)
    J = t ** 3 * depth * (1 / 3 - 0.21 * (t / depth) * (1 - t ** 4 / (12 * depth ** 4)))
    kz_eb = 2 * 12 * E * I / L ** 3
    kz_t = kz_eb / (1 + phi)
    krx_eb = 2 * G * J / L + kz_eb * (span / 2) ** 2
    krx_t = 2 * G * J / L + kz_t * (span / 2) ** 2
    kry = 2 * E * I / L
    return {"kz_eb": kz_eb, "kz_t": kz_t, "krx_eb": krx_eb, "krx_t": krx_t, "kry": kry, "phi": phi}


@pytest.mark.parametrize("depth", [3.0, 6.0, 12.0])
def test_parallelogram_stiffness_matches_hand_formulas(depth):
    kz, krx, kry = _hub_stiffness(depth)
    h = _hand(depth)
    # the model IS Timoshenko beam theory: it must agree with the Timoshenko closed form to numerical precision
    assert kz == pytest.approx(h["kz_t"], rel=1e-3)
    assert krx == pytest.approx(h["krx_t"], rel=1e-3)
    assert kry == pytest.approx(h["kry"], rel=1e-3)             # pure moment: no shear term
    # and against the plain Euler-Bernoulli hand formula to the task's 15 percent where shear is modest
    if depth <= 3.0:                                           # shear is 8 percent here; 27 percent at 6 mm
        assert kz == pytest.approx(h["kz_eb"], rel=0.15)
        assert krx == pytest.approx(h["krx_eb"], rel=0.15)


def test_euler_bernoulli_overstates_short_deep_flexures():
    """A 12 mm deep plate with 17.5 mm blades: shear parameter 1.47, the Timoshenko z stiffness is 2.5x below the
    Euler-Bernoulli one (the oop_frame model), and the new path reads the lower number."""
    kz, _, _ = _hub_stiffness(12.0)
    h = _hand(12.0)
    assert h["phi"] > 1.0 and kz < 0.45 * h["kz_eb"]


def test_depth_scaling_bending_terms_go_with_depth_cubed():
    k3, _, y3 = _hub_stiffness(3.0)
    k6, _, y6 = _hub_stiffness(6.0)
    assert y6 / y3 == pytest.approx(8.0, rel=2e-3)                              # pure bending: depth^3
    h3, h6 = _hand(3.0), _hand(6.0)
    assert k6 / k3 == pytest.approx(8.0 * (1 + h3["phi"]) / (1 + h6["phi"]), rel=2e-3)   # depth^3 less shear growth


def test_rocking_stiffness_goes_with_blade_spacing_squared():
    _, r20, _ = _hub_stiffness(3.0, span=20.0)
    _, r30, _ = _hub_stiffness(3.0, span=30.0)
    h20, h30 = _hand(3.0, span=20.0), _hand(3.0, span=30.0)
    assert r20 == pytest.approx(h20["krx_t"], rel=1e-3) and r30 == pytest.approx(h30["krx_t"], rel=1e-3)
    assert 2.0 < r30 / r20 < 2.25               # (30/20)^2 = 2.25 less the spacing-independent torsion term


def test_rigid_stub_is_rigid_out_of_plane_at_any_depth():
    """oop_frame's stub convention (I_op = I_z) is soft against a 20 mm deep blade; the payload path overrides it."""
    comp = op.with_plate_depth(recipes.build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.35, "span_mm": 20.0}, "y"),
                               20.0)
    model = lower_composition_to_model(comp).model
    secs = op._sections(model.elements, NU)
    blade = max(s["Iop"] for s in secs if not s["stub"])
    stub = [s["Iop"] for s in secs if s["stub"]]
    assert stub and min(stub) >= 1e4 * blade
    assert of._lift_sections(model.elements, NU)[[e.family for e in model.elements].index("rigid_stub")]["Iop"] < blade


def test_cylinder_and_rigid_body_mass_terms():
    m = 0.32e-3
    I = op.cylinder_inertia(m, 34.0, 80.0, axis=1)
    assert I[1, 1] == pytest.approx(m * 34.0 ** 2 / 8.0)
    assert I[0, 0] == pytest.approx(m * (3 * 17.0 ** 2 + 80.0 ** 2) / 12.0) and I[2, 2] == I[0, 0]
    M = op.rigid_body_mass(m, I, np.array([0.0, 0.0, 30.0]))
    assert M[0, 0] == pytest.approx(m) and M[3, 3] == pytest.approx(I[0, 0] + m * 30.0 ** 2)      # parallel axis
    assert M[0, 4] == pytest.approx(m * 30.0) and np.allclose(M, M.T)


def test_cg_height_lowers_the_lowest_out_of_plane_mode():
    ref = place(s6_reference_two_lever_guided())
    kw = dict(payload_kg=0.32, axis="y", depth_mm=3.0, density_kg_m3=7850.0, platform_rect=None)
    low = op.oop_payload_modes(ref, cg_above_face_mm=0.0, diameter_mm=1.0, length_mm=1.0, **kw)
    high = op.oop_payload_modes(ref, cg_above_face_mm=20.0, diameter_mm=34.0, length_mm=80.0, **kw)
    assert low.f_oop_hz is not None and low.k_centre["z"] > 0
    assert high.f_oop_hz < low.f_oop_hz


# ---- scorer wiring --------------------------------------------------------------------------------------


def test_s6_spec_declares_depth_range_and_payload_geometry_other_specs_do_not():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    assert s6.plate_depth_range_mm == (3.0, 20.0)
    assert (s6.payload_cg_above_face_mm, s6.payload_diameter_mm, s6.payload_length_mm) == (20.0, 34.0, 80.0)
    assert s6.payload_cg_along_axis_mm == 25.0
    for sid in ("S1_guide_y_1to1", "S3_reducer_10x", "S4_guide_compact"):
        r = load_pilot_spec(sid)
        assert r.plate_depth_range_mm is None and r.payload_cg_above_face_mm is None and r.payload_cg_along_axis_mm == 0.0


def test_requirements_reject_partial_or_misplaced_oop_payload_fields():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    with pytest.raises(ValueError):
        dataclasses.replace(s6, payload_diameter_mm=None)
    with pytest.raises(ValueError):
        dataclasses.replace(s6, min_f1_hz=None)
    with pytest.raises(ValueError):
        dataclasses.replace(s6, plate_depth_range_mm=(20.0, 3.0))
    assert dataclasses.replace(s6, plate_depth_range_mm=(5.0, 5.0)).plate_depth_range_mm == (5.0, 5.0)


def test_plate_depth_gate_range_and_uniformity_and_other_specs_untouched():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    comp = place(s6_reference_two_lever_guided())
    for depth, ok in ((3.0, True), (20.0, True), (2.5, False), (21.0, False)):
        acc = ev._Acc()
        d = ev._plate_depth_check(acc, op.with_plate_depth(comp, depth), s6)
        assert d == pytest.approx(depth) and acc.gate_inputs["G1.plate_depth_mm"].value == pytest.approx(depth)
        assert ("G1" not in acc.fails) is ok, (depth, acc.diags)
    mixed = dataclasses.replace(comp, modules=tuple(
        dataclasses.replace(m, parameters={**m.parameters, "out_of_plane_thickness_mm": 5.0})
        if i == 0 and "out_of_plane_thickness_mm" in (m.parameters or {}) else m for i, m in enumerate(comp.modules)))
    acc = ev._Acc()
    ev._plate_depth_check(acc, mixed, s6)
    assert any(d.metric == "plate_depth_uniform" for d in acc.diags)
    acc = ev._Acc()                              # a spec without a range: nothing checked, nothing reported
    assert ev._plate_depth_check(acc, op.with_plate_depth(comp, 40.0), load_pilot_spec("S3_reducer_10x")) is None
    assert not acc.diags and not acc.gate_inputs


def test_oop_gate_reports_keys_and_a_failing_hint_names_the_dominant_motion_and_the_remedies():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    acc = ev._Acc()
    ev._g5_oop_payload(acc, place(s6_reference_two_lever_guided(3.0)), s6)         # 3 mm deep: fails
    gi = acc.gate_inputs
    for k in ("G5.oop_f1_hz", "G5.oop_k_z_n_per_mm", "G5.oop_k_rx_nmm_per_rad", "G5.oop_k_ry_nmm_per_rad",
              "G5.oop_mode_share_uz", "G5.oop_mode_share_rx", "G5.oop_mode_share_ry", "G5.platform_mass_kg",
              "G5.oop_f1_hz_input_fully_held"):
        assert gi[k].value is not None and math.isfinite(gi[k].value), k
    d = next(x for x in acc.diags if x.gate == "G5" and x.metric == "oop_f1_hz")
    assert d.value < s6.min_f1_hz and d.margin_frac < 0
    for frag in ("plate depth", "spacing", "z translation", "N/mm"):
        assert frag in d.hint or frag in d.hint.replace("rocking", "z translation"), (frag, d.hint)


def test_oop_gate_frequency_rises_with_depth_and_inplane_gate_counts_the_platform_mass():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    ref = place(s6_reference_two_lever_guided())
    f = {}
    for depth in (3.0, 6.0, 12.0):
        acc = ev._Acc()
        ev._g5_oop_payload(acc, op.with_plate_depth(ref, depth), s6)
        f[depth] = acc.gate_inputs["G5.oop_f1_hz"].value
    assert f[3.0] < f[6.0] < f[12.0]
    acc = ev._Acc()
    ev._g5_reducer_payload(acc, op.with_plate_depth(ref, 20.0), s6)
    assert acc.gate_inputs["G5.platform_mass_kg_inplane"].value == pytest.approx(7850e-9 * 26 * 26 * 20, rel=1e-6)


def test_floating_stage_negative_example_still_fails_in_plane():
    s6 = load_pilot_spec("S6_reducer_100x_edm")
    acc = ev._Acc()
    ev._g5_reducer_payload(acc, place(s6_floating_stage_negative_example()), s6)
    assert "G5" in acc.fails


# ---- along-axis CG offset (amendment 18, 2026-11-11) -------------------------------------------------------


def _parallelogram_modes(offset, *, cg_above=20.0, depth=6.0, axis="y"):
    comp = op.with_plate_depth(recipes.build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, "y"),
                               depth)
    return comp, op.oop_payload_modes(comp, payload_kg=0.32, cg_above_face_mm=cg_above, diameter_mm=34.0,
                                      length_mm=80.0, axis=axis, depth_mm=depth, density_kg_m3=7850.0,
                                      platform_rect=None, cg_along_axis_mm=offset)


def test_zero_offset_reproduces_previous_numbers_exactly():
    comp, a = _parallelogram_modes(0.0)
    b = op.oop_payload_modes(comp, payload_kg=0.32, cg_above_face_mm=20.0, diameter_mm=34.0, length_mm=80.0,
                             axis="y", depth_mm=6.0, density_kg_m3=7850.0, platform_rect=None)
    assert [m["hz"] for m in a.modes] == [m["hz"] for m in b.modes]
    assert a.r_node_to_cg == b.r_node_to_cg


def test_along_axis_offset_matches_rigid_body_formula_on_parallelogram():
    """Rigid-body check. Hub node at the CG's in-plane position; the CG sits d along the motion axis (y) from it.
    The out-of-plane DOFs are (uz, rx, ry) with the payload mass block (CG offset r = (0, d, h)):
      M = [[m, m d, 0], [m d, Ixx + m (d^2 + h^2), 0], [0, 0, Iyy + m h^2]]   (rx rotates about x: z += rx * d)
    (the rx-ry product term is m*r_x*r_y = 0 as r_x = 0). With the hub stiffness K = diag(kz, krx, kry) (the
    uncoupled terms of the condensed hub stiffness) the lowest out-of-plane mode of (kz, krx) block is the smaller root
    of det(K - w^2 M) = 0. The offset must reproduce that, for the sign both ways, and lower the mode."""
    depth = 6.0
    comp, base = _parallelogram_modes(0.0, depth=depth)
    kz, krx, _ = _hub_stiffness(depth)
    # the model's own centre-referred stiffness (rx taken with ry free, as the solver does)
    lo = lower_composition_to_model(comp)
    fixed2 = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(lo.model))))
    K, dm = op.assemble_k(lo.model, NU)
    inode, idof = lo.input_dof
    fixed = {dm[n] + d for n, d in of._fixed_dofs_3d(fixed2)} | {dm[inode] + idof}
    onode = lo.output_dof[0]
    Kn = op.condense_to_node(K, dm, onode, fixed)
    # hand mass matrix at the output node (CG 20 above the face, depth/2 above the mid-plane)
    m = 0.32e-3
    h = depth / 2.0 + 20.0
    I = op.cylinder_inertia(m, 34.0, 80.0, axis=1)
    pos = {n.name: (n.x_mm, n.y_mm) for n in lo.model.nodes}
    outs = [a for a in comp.anchors if a.role == "output"]
    dy0 = outs[0].y_mm - pos[onode][1]
    res = {}
    for off in (25.0, -25.0):
        d = dy0 + off
        idx = [2, 3, 4]
        Mh = np.array([[m, m * d, -m * 0.0], [m * d, I[0, 0] + m * (d * d + h * h), 0.0],
                       [0.0, 0.0, I[1, 1] + m * h * h]])
        # rx-uz coupling and ry-ux coupling: out-of-plane block only; the ry mode is independent
        Kb = Kn[np.ix_(idx, idx)]
        w2 = np.linalg.eigvals(np.linalg.solve(Mh, Kb)).real
        hand = math.sqrt(min(w2)) / (2 * math.pi)
        _, r = _parallelogram_modes(off, depth=depth)
        got = r.f_oop_hz
        res[off] = (hand, got)
        assert got == pytest.approx(hand, rel=0.02)
    assert all(g < base.f_oop_hz for _, g in res.values())
