import copy
import json
import math
import numpy as np
import pytest

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement, NonlinearModel, NonlinearNode,
)
from flexure_designer_gen3.builder.oop_frame import (
    _fixed_dofs_3d, _lift_sections, _solve_3d, verify_out_of_plane,
)
from flexure_designer_gen3.builder.examples import get_example, list_examples
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.materials import with_material

E, T, H, L, NSEG = 200000.0, 0.6, 3.0, 24.0, 8

def _cantilever_model():
    nodes, elems = [], []
    for i in range(NSEG + 1):
        nodes.append(NonlinearNode(name=f"n{i}", x_mm=L*i/NSEG, y_mm=0.0,
                                   role="carrier", fixed=(i == 0)))
    A, Iz = T*H, H*T**3/12.0
    for i in range(NSEG):
        elems.append(CorotationalBeamElement(
            name=f"e{i}", node_a=f"n{i}", node_b=f"n{i+1}", E_mpa=E,
            area_mm2=A, inertia_mm4=Iz, length_mm=L/NSEG,
            family="blade", blade_count=1))
    return NonlinearModel(nodes=tuple(nodes), elements=tuple(elems),
                          input_port="n0", output_port=f"n{NSEG}",
                          motion_transforms=(), witness_motion_transforms=(),
                          mode="parametric", model_warnings=())

def test_cantilever_oop_tip_stiffness_matches_analytic():
    m = _cantilever_model()
    fixed = [("n0", d) for d in range(6)]
    u, dm = _solve_3d(m, fixed, {f"n{NSEG}": (0, 0, 1.0, 0, 0, 0)})
    Iop = T * H**3 / 12.0
    k_analytic = 3.0 * E * Iop / L**3
    uz = u[dm[f"n{NSEG}"] + 2]
    assert (1.0 / uz) == pytest.approx(k_analytic, rel=1e-9)

def test_cantilever_tip_fz_ry_sign_matches_analytic_convention():
    # Pure tip Fz load; pin the SIGNED tip ry rotation (not abs()).
    #
    # Element convention: local y = z_hat x x_hat (see _transform_3d), so a
    # positive rotation about local y tips a vector initially along local +x
    # toward local -z (R_y(theta) small-angle: x_hat -> (1, 0, -theta)).
    # That means the tangent's z-slope is dw/dx = -theta_y, i.e.
    # theta_y = -dw/dx along a +x element.
    #
    # For a cantilever tip-loaded in +Fz, w(x) rises monotonically to the
    # tip (same shape as the in-plane v(x) curve under +Fy: v(x) analytic =
    # F*x**2*(3L-x)/(6EI)), so dw/dx > 0 everywhere including at the tip,
    # where dw/dx = F*L**2/(2*E*Iop) (standard analytic cantilever slope).
    # Therefore theta_y(L) is NEGATIVE: theta_y = -F*L**2/(2*E*Iop).
    m = _cantilever_model()
    fixed = [("n0", d) for d in range(6)]
    u, dm = _solve_3d(m, fixed, {f"n{NSEG}": (0, 0, 1.0, 0, 0, 0)})
    Iop = T * H**3 / 12.0
    ry = u[dm[f"n{NSEG}"] + 4]
    theta_analytic = -1.0 * L**2 / (2.0 * E * Iop)
    assert ry == pytest.approx(theta_analytic, rel=1e-9)

def test_cantilever_torsion_matches_analytic():
    m = _cantilever_model()
    fixed = [("n0", d) for d in range(6)]
    u, dm = _solve_3d(m, fixed, {f"n{NSEG}": (0, 0, 0, 1.0, 0, 0)})
    G = E / 2.6
    # Rectangular series summed through odd n=9999 for a 0.6 x 3 mm section.
    J = 0.18877325671381676
    rx = u[dm[f"n{NSEG}"] + 3]
    assert (1.0 / rx) == pytest.approx(G * J / L, rel=1e-9)

def test_inplane_bending_matches_2d_convention():
    # Same cantilever loaded in-plane (Fy): k = 3*E*Iz/L^3.
    m = _cantilever_model()
    fixed = [("n0", d) for d in range(6)]
    u, dm = _solve_3d(m, fixed, {f"n{NSEG}": (0, 1.0, 0, 0, 0, 0)})
    Iz = H * T**3 / 12.0
    assert (1.0 / u[dm[f"n{NSEG}"] + 1]) == pytest.approx(3*E*Iz/L**3, rel=1e-9)

def test_section_lift_recovers_rectangle():
    m = _cantilever_model()
    s = _lift_sections(m.elements)[0]
    assert s["Iop"] == pytest.approx(T * H**3 / 12.0, rel=1e-12)

def test_rigid_stub_lift_is_rigid_everywhere():
    e = CorotationalBeamElement(name="s", node_a="a", node_b="b", E_mpa=E,
                                area_mm2=1e6, inertia_mm4=1e6, length_mm=1.0,
                                family="rigid_stub", blade_count=1)
    s = _lift_sections((e,))[0]
    assert s["Iop"] == pytest.approx(1e6) and s["GJ"] > 0

def test_verify_out_of_plane_parallel_guide():
    comp = get_example("parallel_guide")
    r = verify_out_of_plane(comp, payload_kg=0.1)
    assert r["ok"] is True
    assert r["in_plane_consistency_rel_err"] < 1e-3
    assert r["oop_stiffness_n_per_mm"] > 0
    assert r["oop_min_mode_hz"] is None or r["oop_min_mode_hz"] > 0
    assert "fidelity" in r

def test_verify_out_of_plane_fail_soft():
    class NotAComp: ...
    r = verify_out_of_plane(NotAComp())
    assert r["ok"] is False and r["error"]
    assert r["density_kg_m3_used"] is None
    assert r["modal_note"] is None


def test_verify_out_of_plane_density_inferred_from_material():
    # Review fix: verify_out_of_plane previously defaulted to spring-steel
    # density (7850) unconditionally, even for a PLA-ified composition,
    # throwing modal frequencies off by ~sqrt(7850/1240). Default (no
    # density_kg_m3 passed) must now infer from the composition's material.
    steel_comp = get_example("parallel_guide")
    r_steel = verify_out_of_plane(steel_comp, payload_kg=0.1)
    assert r_steel["ok"] is True
    assert r_steel["density_kg_m3_used"] == pytest.approx(7850.0)

    pla_comp = copy.deepcopy(get_example("parallel_guide"))
    pla_comp = with_material(pla_comp, "pla")
    r_pla = verify_out_of_plane(pla_comp, payload_kg=0.1)
    assert r_pla["ok"] is True
    assert r_pla["density_kg_m3_used"] == pytest.approx(1240.0)

    # Explicit density_kg_m3 still overrides inference.
    r_override = verify_out_of_plane(pla_comp, payload_kg=0.1, density_kg_m3=500.0)
    assert r_override["ok"] is True
    assert r_override["density_kg_m3_used"] == pytest.approx(500.0)


def test_verify_out_of_plane_modal_note_clean_for_parallel_guide():
    # modal_note must be present (key always exists) and None when the
    # modal path ran clean, without changing the `ok` self-consistency gate.
    r = verify_out_of_plane(get_example("parallel_guide"), payload_kg=0.1)
    assert "modal_note" in r
    assert r["modal_note"] is None


def test_verify_out_of_plane_result_is_json_serializable():
    # Review follow-up: proxy_comparison["rel_delta"] (and other derived
    # stiffness/ratio fields) previously leaked np.float64 out of arithmetic
    # on numpy-array-derived values. Every numeric field must be a plain
    # Python float so the dict is json.dumps-safe end to end.
    r = verify_out_of_plane(get_example("parallel_guide"), payload_kg=0.1)
    json.dumps(r)  # must not raise
    for key in (
        "oop_stiffness_n_per_mm", "tip_stiffness_nmm_per_rad",
        "density_kg_m3_used",
        "tilt_stiffness_nmm_per_rad", "in_plane_stiffness_n_per_mm",
        "in_plane_consistency_rel_err", "stiffness_ratio_in_over_oop",
    ):
        assert type(r[key]) is float, f"{key} is {type(r[key])!r}, not float"
    if r["proxy_comparison"] is not None:
        for key in ("proxy_oop_stiffness_n_per_mm", "rel_delta"):
            v = r["proxy_comparison"][key]
            assert type(v) is float, f"proxy_comparison[{key}] is {type(v)!r}, not float"


# ---------------------------------------------------------------------------
# _fixed_dofs_3d: 2D -> 3D constraint-mapping rules.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "fixed_2d, expected_3d",
    [
        # {0->0, 1->1, 2->5} direct per-dof mapping: single dof per node, so
        # none of the derived uz/rx/ry rules fire.
        ([("nA", 0)], {("nA", 0)}),
        ([("nB", 1)], {("nB", 1)}),
        ([("nC", 2)], {("nC", 5)}),
        # ux & uy fixed (no theta) => derived uz fixed too. This is exactly
        # the shape a pivot-style grounding takes: PivotGroundedDof only
        # ever emits dof_index 0/1 (theta is left free for the moment
        # spring -- see nonlinear.py:165-189), so this row also stands in
        # for "pivot node gets uz". rx/ry must NOT appear: a pivot pin is
        # not a full clamp.
        (
            [("pivot", 0), ("pivot", 1)],
            {("pivot", 0), ("pivot", 1), ("pivot", 2)},
        ),
        # Full 2D clamp (ux, uy, theta all fixed) => derived uz AND rx/ry
        # (rigid in every direction, not just the in-plane ones).
        (
            [("clamp", 0), ("clamp", 1), ("clamp", 2)],
            {("clamp", 0), ("clamp", 1), ("clamp", 5),
             ("clamp", 2), ("clamp", 3), ("clamp", 4)},
        ),
    ],
)
def test_fixed_dofs_3d_table(fixed_2d, expected_3d):
    assert set(_fixed_dofs_3d(fixed_2d)) == expected_3d

def test_fixed_dofs_3d_pivot_style_grounding_excludes_rx_ry():
    # Explicit standalone check (on top of the table's set-equality above):
    # a pivot-style (ux, uy)-only grounded node gets uz but is NEVER given
    # rx/ry -- those are only derived from a full {ux, uy, theta} 2D clamp.
    out = set(_fixed_dofs_3d([("pivot", 0), ("pivot", 1)]))
    assert ("pivot", 2) in out
    assert ("pivot", 3) not in out
    assert ("pivot", 4) not in out


# ---------------------------------------------------------------------------
# Pivot-grounded DOF union (spec-mandated fix).
# ---------------------------------------------------------------------------

def test_lever_composition_pivot_union_smoke():
    # Discover dynamically whether any registered builder example currently
    # lowers to a model with non-empty pivot_grounded_dofs. builder/lowering.py
    # does not itself populate that field (checked directly: none of the 8
    # registered examples' lowered NonlinearModel carries a non-empty
    # pivot_grounded_dofs tuple -- the field is only populated by the
    # architecture-grammar compiler in nonlinear_compiler.py, a separate
    # codepath from the builder module lowering used here). If that ever
    # changes (a builder module starts emitting PivotGroundedDof records),
    # this test starts exercising the real union end to end instead of
    # skipping, with no code change required.
    candidates = []
    for meta in list_examples():
        comp = get_example(meta["id"])
        lo = lower_composition_to_model(comp)
        if lo.model.pivot_grounded_dofs:
            candidates.append((meta["id"], comp))

    if not candidates:
        pytest.skip(
            "no registered builder example lowers to a model with non-empty "
            "pivot_grounded_dofs (builder/lowering.py never populates that "
            "field on any current module); see test docstring."
        )

    for example_id, comp in candidates:
        r = verify_out_of_plane(comp)
        assert r["ok"] is True, f"{example_id}: {r.get('error')}"
