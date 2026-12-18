"""Peak stress along the snap, and how the trace ended (#27)."""

import json
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder import bistable_toggle as bt
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_bistable_stroke import verify_bistable_response
from flexure_designer_gen3.nonlinear_corotational import solve_corotational
from flexure_designer_gen3.server import app


def _toggle():
    return bt.build_bistable_toggle(n_seg=8)


@pytest.fixture(scope="module")
def verdict():
    return bt.verify_bistable(_toggle())


def test_peak_stress_is_between_the_unloaded_states(verdict):
    assert verdict.converged and verdict.trace_end == "second_unloaded_state"
    assert verdict.second_stable_u_mm < verdict.max_path_stress_u_mm < 0
    assert verdict.path_stress_limit_mpa == 1500.0  # spring steel yield
    assert verdict.max_path_stress_mpa > 0
    data = verdict.to_dict()
    json.dumps(data, allow_nan=False)
    assert data["max_path_stress_mpa"] == verdict.max_path_stress_mpa


def test_path_stress_matches_load_stepping_before_the_snap(verdict):
    """The load-controlled solver is a separate continuation. It is valid below the peak."""
    lowered = lower_composition_to_model(_toggle())
    node = lowered.input_dof[0]
    trace = verify_bistable_response(
        lowered.model, loads_ref={node: (0.0, -1.0, 0.0)}, fixed_dofs=lowered.fixed_dofs,
        arc_length_ds=0.12, max_arc_steps=240, max_iter=45).arc_length_result
    loads = np.asarray(trace.lambda_trajectory)
    for fraction in (0.25, 0.5, 0.75):
        step = int(np.argmax(loads > fraction * verdict.snap_through_force_n))
        force = float(loads[step])
        assert 0 < force < 0.95 * verdict.snap_through_force_n
        stepped = solve_corotational(
            lowered.model, loads={node: (0.0, -force, 0.0)}, fixed_dofs=lowered.fixed_dofs,
            n_steps=20)
        assert stepped.converged
        direct = bt._path_stresses(lowered.model, stepped, len(stepped.trajectory) - 1)[-1]
        assert bt._path_stresses(lowered.model, trace, step)[-1] == pytest.approx(direct, rel=0.001)


def test_depth_scales_the_force_and_not_the_stress(verdict):
    """In-plane force is proportional to depth and stress does not depend on it."""
    comp = _toggle()
    deep = bt.verify_bistable(replace(comp, modules=tuple(
        replace(m, parameters={**m.parameters, "out_of_plane_thickness_mm": 6.0})
        for m in comp.modules)))
    assert deep.snap_through_force_n == pytest.approx(2 * verdict.snap_through_force_n, rel=0.01)
    assert deep.max_path_stress_mpa == pytest.approx(verdict.max_path_stress_mpa, rel=0.01)


def test_trace_length_is_the_step_budget_and_not_the_declared_stroke(verdict):
    comp = _toggle()
    small = replace(comp, anchors=tuple(
        replace(a, max_stroke_mm=0.05) if a.role == "input" else a for a in comp.anchors))
    assert bt.verify_bistable(small) == verdict
    short = bt.verify_bistable(comp, max_arc_steps=40)
    assert short.trace_end == "step_budget" and short.second_stable_u_mm is None
    assert verdict.second_stable_u_mm < short.traced_u_mm < 0
    assert any("Raise max_arc_steps" in note for note in short.notes)


def test_route_takes_the_step_budget(verdict):
    body = composition_to_dict(_toggle())
    with TestClient(app) as client:
        full = client.post("/api/builder/bistable_states", json=body).json()
        short = client.post("/api/builder/bistable_states?max_arc_steps=40", json=body).json()
        assert client.post("/api/builder/bistable_states?max_arc_steps=0", json=body).status_code == 422
    assert full["metrics"]["max_path_stress_mpa"] == pytest.approx(verdict.max_path_stress_mpa)
    assert full["metrics"]["trace_end"] == "second_unloaded_state"
    assert short["metrics"]["trace_end"] == "step_budget" and "max_arc_steps" in short["note"]


@pytest.mark.parametrize("budget", [240, 300])
def test_reported_end_is_the_second_state_not_the_solver_end(budget):
    """trace_end and traced_u_mm name the same endpoint at every step budget.

    After the second unloaded state the solver runs on to its budget. That extent
    is reported separately (solver_end_u_mm, solver_steps) and does not move the
    reported end or the stress range.
    """
    body = composition_to_dict(_toggle())
    with TestClient(app) as client:
        r = client.post(f"/api/builder/bistable_states?max_arc_steps={budget}", json=body)
    assert r.status_code == 200, r.text
    m = r.json()["metrics"]
    crossing = r.json()["second_state_provenance"]["output_u_mm"]
    assert m["trace_end"] == "second_unloaded_state"
    assert m["traced_u_mm"] == pytest.approx(crossing, abs=1e-12)
    assert m["traced_u_mm"] == pytest.approx(m["second_stable_u_mm"], abs=1e-6)
    assert m["solver_steps"] == budget
    assert m["solver_end_u_mm"] < m["traced_u_mm"] - 1.0  # the solver ran on past it
    assert m["traced_u_mm"] < m["max_path_stress_u_mm"] < 0

    ref = bt.verify_bistable(_toggle(), max_arc_steps=240)
    assert m["traced_u_mm"] == pytest.approx(ref.traced_u_mm, abs=1e-9)
    assert m["max_path_stress_mpa"] == pytest.approx(ref.max_path_stress_mpa, rel=1e-9)
    if budget != 240:
        assert m["solver_end_u_mm"] < ref.solver_end_u_mm


def test_budget_end_reports_the_solver_end(verdict):
    short = bt.verify_bistable(_toggle(), max_arc_steps=40)
    assert short.trace_end == "step_budget"
    assert short.traced_u_mm == short.solver_end_u_mm and short.solver_steps == 40


def test_no_trace_reports_no_stress():
    comp = _toggle()
    verdict = bt.verify_bistable(replace(
        comp, anchors=tuple(a for a in comp.anchors if a.role != "input")))
    assert verdict.max_path_stress_mpa is None and verdict.trace_end == ""
