"""Stability of the second unloaded state, and a clear result when there is none (#27).

The switch is the shuttle on four inclined blades from examples/. Its rigid shuttle
gives the tangent eigenvalues near 1e10, so the force residual of a solved state stays
near 1e-6 to 1e-5 N from rounding alone.
"""

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import flexure_designer_gen3.builder  # noqa: F401 - registers modules
from flexure_designer_gen3.builder import bistable_toggle as bt
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_bistable_stroke import verify_bistable_response
from flexure_designer_gen3.nonlinear_corotational import corotational_internal_force_and_tangent
from flexure_designer_gen3.server import app

_REPO = Path(__file__).resolve().parents[3]
_SWITCH = _REPO / "examples" / "plywood-bistable-switch-3mm.flexure.json"


def _switch():
    project = json.loads(_SWITCH.read_text(encoding="utf-8"))
    return composition_from_dict(project["designs"][0]["data"]["composition"])


def _arch(span=100.0, rise=5.0, thickness=0.8, pieces=8):
    """Clamped cosine arch from straight blades, driven at the crown."""
    margin, half = 15.0, pieces // 2
    points = [
        (margin + span * k / pieces, margin + rise * 0.5 * (1 - math.cos(2 * math.pi * k / pieces)))
        for k in range(pieces + 1)
    ]
    # Each blade starts at its mount side, so the arch is symmetric about the crown.
    pairs = [(points[k], points[k + 1]) for k in range(half)]
    pairs += [(points[k + 1], points[k]) for k in range(half, pieces)]
    blades = tuple(
        ModuleInstance(
            f"b{k}", "fixed_guided_blade", a[0], a[1],
            math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])),
            {"length_mm": math.dist(a, b), "thickness_mm": thickness,
             "out_of_plane_thickness_mm": 3.0, "n_seg": 4, "material": "Al6061T6"}, "")
        for k, (a, b) in enumerate(pairs))
    crown = points[half]
    return Composition(
        envelope=EnvelopeRect(span + 2 * margin, 60.0),
        anchors=(
            Anchor("mountL", "mount", *points[0]),
            Anchor("mountR", "mount", *points[-1]),
            Anchor("drive", "input", *crown, force_n=1.0, max_stroke_mm=1.0, force_axis="y"),
            Anchor("tip", "output", *crown, motion_axis="y"),
        ),
        modules=blades)


def _strain_energy(model, dof_map, u):
    """Beam strain energy (N·mm) from the element deformations, without the solver's tangent."""
    nodes = {n.name: n for n in model.nodes}
    total = 0.0
    for e in model.elements:
        a, b = nodes[e.node_a], nodes[e.node_b]
        ia, ib = dof_map[e.node_a], dof_map[e.node_b]
        dx, dy = b.x_mm - a.x_mm, b.y_mm - a.y_mm
        dxn, dyn = dx + u[ib[0]] - u[ia[0]], dy + u[ib[1]] - u[ia[1]]
        length = math.hypot(dx, dy)
        turn = math.atan2(dx * dyn - dy * dxn, dx * dxn + dy * dyn)
        stretch = math.hypot(dxn, dyn) - length
        ta, tb = u[ia[2]] - turn, u[ib[2]] - turn
        total += e.E_mpa * e.area_mm2 * stretch**2 / (2 * length)
        total += 2 * e.E_mpa * e.inertia_mm4 * (ta * ta + ta * tb + tb * tb) / length
    return total


def _energy_curvature(comp, steps):
    """Second difference of the strain energy along the softest mode, and its eigenvalue."""
    lowered = lower_composition_to_model(comp)
    trace = verify_bistable_response(
        lowered.model, loads_ref={lowered.input_dof[0]: (0.0, -1.0, 0.0)},
        fixed_dofs=lowered.fixed_dofs, arc_length_ds=0.12, max_arc_steps=steps, max_iter=45)
    ar = trace.arc_length_result
    axis = ar.dof_map[lowered.input_dof[0]][1]
    i = min(range(len(ar.trajectory)),
            key=lambda k: abs(ar.trajectory[k][axis] - trace.second_stable_u_mm))
    u = ar.trajectory[i].copy()
    fixed = {ar.dof_map[node][k] for node, k in lowered.fixed_dofs}
    free = np.array([k for k in range(u.size) if k not in fixed])
    for _ in range(8):
        force, tangent = corotational_internal_force_and_tangent(lowered.model, u)
        u[free] -= np.linalg.solve(tangent[np.ix_(free, free)], force[free])
    tangent = corotational_internal_force_and_tangent(lowered.model, u)[1]
    values, modes = np.linalg.eigh(tangent[np.ix_(free, free)])
    push = np.zeros_like(u)
    size = 0.01
    push[free] = size * modes[:, 0]
    energy = [_strain_energy(lowered.model, ar.dof_map, u + s * push) for s in (-1, 0, 1)]
    return (energy[0] - 2 * energy[1] + energy[2]) / size**2, float(values[0])


@pytest.fixture(scope="module")
def switch_verdict():
    return bt.verify_bistable(_switch(), max_arc_steps=600)


def test_switch_second_state_is_resolved_and_stable(switch_verdict):
    v = switch_verdict
    assert v.converged and v.second_stable_u_mm == pytest.approx(-7.147, abs=0.01)
    assert v.second_state_stability == "stable"
    assert v.second_state_min_eigenvalue > 0
    assert v.bistable_result == "bistable"
    assert v.second_stable_u_mm < v.max_path_stress_u_mm < 0
    assert v.max_path_stress_mpa > 0


def test_switch_stability_does_not_depend_on_the_arc_step(switch_verdict):
    fine = bt.verify_bistable(_switch(), arc_length_ds=0.06, max_arc_steps=800)
    assert fine.second_state_stability == "stable"
    assert fine.second_state_min_eigenvalue == pytest.approx(
        switch_verdict.second_state_min_eigenvalue, rel=1e-3)


def test_switch_second_state_on_a_coarser_mesh(switch_verdict):
    comp = _switch()
    coarse = bt.verify_bistable(replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "n_seg": 8}) if "n_seg" in m.parameters else m
        for m in comp.modules)), max_arc_steps=600)
    assert coarse.bistable_result == "bistable"
    assert coarse.second_stable_u_mm == pytest.approx(switch_verdict.second_stable_u_mm, rel=0.02)


@pytest.mark.parametrize("build, steps, stability", [
    (_switch, 600, "stable"),
    (lambda: bt.build_bistable_toggle(n_seg=8), 240, "unstable"),
])
def test_strain_energy_agrees_with_the_reported_stability(build, steps, stability):
    """A stable unloaded state is a strain-energy minimum. The free-apex toggle is not one."""
    verdict = bt.verify_bistable(build(), max_arc_steps=steps)
    assert verdict.second_state_stability == stability
    curvature, eigenvalue = _energy_curvature(build(), steps)
    assert (curvature > 0) == (stability == "stable")
    assert curvature == pytest.approx(eigenvalue, rel=0.05)
    assert verdict.second_state_min_eigenvalue == pytest.approx(eigenvalue, rel=1e-3)


def test_arch_stable_state_after_an_unstable_one_is_found():
    """The first return to zero load is unstable here. The trace passes a stable one later."""
    short = bt.verify_bistable(_arch(), max_arc_steps=600)
    assert short.second_state_stability == "unstable"
    assert short.bistable_result == "not_found_within_limits"
    assert any("does not show that the design is not bistable" in n for n in short.notes)

    full = bt.verify_bistable(_arch(), max_arc_steps=800)
    assert full.second_state_stability == "stable"
    assert full.bistable_result == "bistable"
    assert full.second_stable_u_mm < short.second_stable_u_mm
    assert full.traced_u_mm == full.second_stable_u_mm
    assert full.max_path_stress_mpa >= short.max_path_stress_mpa  # covers the longer path


def test_no_second_state_gives_a_clear_result():
    short = bt.verify_bistable(_switch())  # 240 steps end before the second state
    assert short.second_stable_u_mm is None and short.trace_end == "step_budget"
    assert short.bistable_result == "not_found_within_limits"
    assert short.max_path_stress_mpa > 0
    assert short.to_dict()["bistable_result"] == "not_found_within_limits"


def test_route_reports_the_result():
    body = composition_to_dict(_switch())
    with TestClient(app) as client:
        full = client.post("/api/builder/bistable_states?max_arc_steps=600", json=body).json()
        short = client.post("/api/builder/bistable_states", json=body).json()
    assert full["metrics"]["bistable_result"] == "bistable"
    assert full["metrics"]["second_state_stability"] == "stable" and full["note"] == "ok"
    assert short["metrics"]["bistable_result"] == "not_found_within_limits"


def test_no_trace_is_unresolved():
    comp = bt.build_bistable_toggle(n_seg=8)
    stripped = Composition(
        envelope=comp.envelope, modules=comp.modules,
        anchors=tuple(a for a in comp.anchors if a.role != "input"))
    assert bt.verify_bistable(stripped).bistable_result == "unresolved"
