"""Released states and controlled bidirectional reachability of the opposed pair."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder.force_design import Geometry, Trace
from flexure_designer_gen3.server import app

client = TestClient(app)
URL = "/api/builder/detent"
GOAL = {
    "pitch_mm": 1.25,
    "pitch_tol_mm": 0.05,
    "peak_n": 20,
    "force_tol_n": 2,
    "capacity_n": 25,
    "travel_mm": 1.5,
}


def run(geometry=None, **changes):
    response = client.post(URL, json={"goal": {**GOAL, **changes}, "geometry": geometry})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(scope="module")
def result():
    return run()


def test_nominal_three_positions_and_two_unstable_crossings(result):
    assert result["resolved"] and result["passed"]
    assert [s["position_mm"] for s in result["states"]] == pytest.approx(
        [-1.249, 0, 1.249], abs=0.002
    )
    for metrics in (result["coarse"], result["metrics"]):
        assert metrics["centre_n_mm"] > 0 and metrics["outer_n_mm"] > 0
        assert metrics["barrier_n_mm"] < 0
        assert 0 < metrics["barrier_mm"] < metrics["pitch_mm"]
        assert metrics["min_spring_n"] > 20
    y, f, m = np.array(result["curve"]).T
    assert np.all(np.diff(y) > 0)
    assert np.max(np.abs(f + f[::-1])) < 1e-8
    assert m == pytest.approx(m[::-1])
    roots = y[np.abs(f) < 1e-5]
    assert roots == pytest.approx([-1.249, -0.621, 0, 0.621, 1.249], abs=0.002)
    assert {(t["start"], t["end"]) for t in result["transitions"] if t["reachable"]} == {
        (0, 1),
        (1, 2),
        (2, 1),
        (1, 0),
    }
    for t in result["transitions"]:
        assert sorted([t["drive_n"], t["brake_n"]]) == pytest.approx([19.71, 19.94], abs=0.01)


def test_independent_beam_force_balance_and_stiffness_signs(result):
    # Check tabulated coupling against the actual beam reactions and the
    # two-coordinate tangent in q1,q2, independently of the Schur reduction.
    g = result["geometry"]
    law = Trace(
        Geometry(
            span_mm=g["span_mm"], rise_mm=g["rise_mm"], blade_t_mm=g["blade_t_mm"], spring_n_mm=0
        ),
        32,
    )
    k = g["spring_n_mm"]
    depth = g["depth_mm"] / 3
    for q in np.linspace(0, 1.6 * g["rise_mm"], 100):
        law.at(q)
    for i, (y, force, m) in enumerate(result["curve"]):
        if i % 17 != 0 and abs(force) > 1e-5:
            continue
        a, b = law.at(m + y), law.at(m - y)
        assert a.held and b.held
        bias = g["preload_n"] - 2 * k * m
        assert bias > 0
        assert depth * a.force == pytest.approx(bias + force / 2, abs=0.0001)
        assert depth * b.force == pytest.approx(bias - force / 2, abs=0.0001)
        if abs(force) < 1e-5:
            stiffness = np.diag([a.slope, b.slope]) * depth + k * np.ones((2, 2))
            stable = np.linalg.eigvalsh(stiffness)[0] > 0
            assert stable == (abs(y) < 0.01 or abs(y) > 1)


def test_replay_preserves_positions_when_drive_cannot_reach_them(result):
    copy = run(result["geometry"], capacity_n=20, travel_mm=1.2)
    assert copy["resolved"] and not copy["passed"]
    assert copy["curve"] == result["curve"]
    assert all(not t["reachable"] for t in copy["transitions"])
    # The fine mesh alone would pass 20 N. Both meshes are required.
    assert copy["metrics"]["out_n"] < 20 < copy["coarse"]["out_n"]
    assert "cannot reach" in copy["reason"] and "capacity" in copy["reason"]


@pytest.mark.parametrize("change", [{"preload_n": 0}, {"spring_n_mm": 1}, {"preload_n": 60}])
def test_preload_and_separation_fail_closed(result, change):
    failed = run({**result["geometry"], **change})
    assert not failed["resolved"] and not failed["passed"] and failed["reason"]
    assert not failed["states"] and not failed["transitions"]


def test_resize_uses_pitch_and_effort_independently(result):
    sized = run(pitch_mm=2, peak_n=15, travel_mm=2.2)
    assert sized["passed"]
    assert sized["geometry"]["depth_mm"] < result["geometry"]["depth_mm"]
    assert sized["metrics"]["pitch_mm"] == pytest.approx(2, abs=0.01)
    assert sized["metrics"]["out_n"] == pytest.approx(15, abs=0.1)


@pytest.mark.parametrize(
    "change",
    [
        {"pitch_mm": 0},
        {"capacity_n": -1},
        {"peak_n": 500},
        {"pitch_tol_mm": 0},
        {"travel_mm": True},
        {"unknown": 4},
    ],
)
def test_invalid_or_out_of_family_targets(change):
    assert client.post(URL, json={"goal": {**GOAL, **change}}).status_code == 422


def test_stored_energy_change_agrees_with_force_travel_integral(result):
    y, f, _ = np.array(result["curve"]).T
    energy = np.array(result["energy_mj"])
    assert energy == pytest.approx(energy[::-1])
    assert energy[len(energy) // 2] == pytest.approx(0)
    assert np.max(energy) == pytest.approx(result["metrics"]["centre_barrier_mj"])
    assert np.max(energy) - energy[0] == pytest.approx(result["metrics"]["outer_barrier_mj"])
    integrated = np.cumsum(np.diff(y) * (f[1:] + f[:-1]) / 2)
    assert np.max(np.abs(integrated - (energy[1:] - energy[0]))) < 0.005
