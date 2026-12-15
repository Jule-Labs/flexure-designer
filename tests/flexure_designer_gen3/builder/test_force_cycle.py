"""Finite-drive branch selection, energy accounting and API regressions."""

from itertools import pairwise
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder.force_cycle import CycleRequest, _sweep
from flexure_designer_gen3.builder.force_design import Trace
from flexure_designer_gen3.server import app

client = TestClient(app)
URL = "/api/builder/force-cycle"
EXAMPLE = {
    "geometry": {
        "span_mm": 60.4247951,
        "rise_mm": 2.1126761,
        "blade_t_mm": 0.7545272,
        "spring_n_mm": 0,
    },
    "drive_n_mm": 20,
    "maximum_mm": 4.5,
    "load_n": 0,
}


class Cubic:
    """Independent analytic command law y=(x-2.5)^3 - 3(x-2.5) + 8.125."""

    root = Trace.root

    def __init__(self):
        self.samples = {}

    def at(self, x):
        if x not in self.samples:
            z = x - 2.5
            self.samples[x] = SimpleNamespace(
                x=x, force=z**3 - 3 * z + 8.125 - x, slope=3 * z * z - 4, held=True
            )
        return self.samples[x]


def analytic(maximum):
    req = CycleRequest.model_validate({**EXAMPLE, "drive_n_mm": 1, "maximum_mm": maximum})
    return _sweep(req, Cubic(), 120)


def test_known_folds_jumps_and_loop_area():
    # Turning points at z = -1,+1. Opposite roots at the same commands
    # are +2,-2. Area is 2 * integral_1^2 z*(3*z^2-3) dz = 13.5.
    r = analytic(11)
    assert r["metrics"]["switch_mm"] == pytest.approx(10.125)
    assert r["metrics"]["release_mm"] == pytest.approx(6.125)
    assert r["metrics"]["work_mj"] == pytest.approx(13.5, abs=0.002)
    for name, expected in [("loading", (1.5, 4.5)), ("unloading", (3.5, 0.5))]:
        jumps = [(a[2], b[2]) for a, b in pairwise(r[name]) if a[0] == b[0]]
        assert len(jumps) == 1 and jumps[0] == pytest.approx(expected)


def test_reversal_just_before_first_fold_stays_on_first_branch():
    d = analytic(10.125 - 1e-5)
    assert d["loading"] == d["unloading"][::-1]
    assert d["loading"][-1][2] < 1.5
    with pytest.raises(ValueError, match="marginal"):
        analytic(10.125)


def run(**kwargs):
    response = client.post(URL, json={**EXAMPLE, **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(scope="module")
def switched():
    return run()


def test_simulation_and_import_agree_for_matching_drive_coordinates(switched):
    assert switched["resolved"] and switched["capture_validated"] is False
    m = switched["metrics"]
    assert m["switch_mm"] == pytest.approx(3.917, abs=0.01)
    assert m["release_mm"] == pytest.approx(2.762, abs=0.01)
    assert m["work_mj"] == pytest.approx(49.74, abs=0.1)
    assert switched["coarse_metrics"]["work_mj"] == pytest.approx(m["work_mj"], rel=0.02)
    assert switched["loading"][0] == switched["unloading"][-1]
    assert switched["loading"][-1] == switched["unloading"][0]
    rows = ["direction,displacement_mm,force_n,event"]
    for branch, event in [("loading", "switch"), ("unloading", "release")]:
        marked = False
        for y, f, x in switched[branch]:
            assert f == pytest.approx(20 * (y - x))
            label = ""
            if y == m[event + "_mm"] and not marked:
                label = event
                marked = True
            rows.append(f"{branch},{y},{f},{label}")
    response = client.post("/api/builder/cycle-import", json={"csv": "\n".join(rows)})
    assert response.status_code == 200, response.text
    for key, value in m.items():
        assert response.json()["metrics"][key] == pytest.approx(value)


def test_constant_load_shifts_both_thresholds_by_load_over_stiffness(switched):
    result = run(load_n=5)
    assert result["resolved"] and result["loading"][0][2] < 0
    for key in ["switch_mm", "release_mm"]:
        assert result["metrics"][key] == pytest.approx(switched["metrics"][key] + 0.25)
    assert result["metrics"]["work_mj"] == pytest.approx(switched["metrics"]["work_mj"])


@pytest.mark.parametrize(
    "changes", [{"drive_n_mm": 80}, {"maximum_mm": 3}, {"maximum_mm": 0.05, "load_n": 5}]
)
def test_elastic_control_and_short_sweep_retrace(changes):
    result = run(**changes)
    assert result["resolved"] and len(result["loading"]) > 2
    assert result["loading"] == result["unloading"][::-1]
    assert result["metrics"] == {"switch_mm": None, "release_mm": None, "work_mj": 0}


@pytest.mark.parametrize(
    "changes",
    [
        {
            "geometry": {"span_mm": 60, "rise_mm": 4, "blade_t_mm": 0.5, "spring_n_mm": 0},
            "maximum_mm": 12,
        },
        {"drive_n_mm": 5000, "maximum_mm": 60},
        {"maximum_mm": 3.92},  # The two meshes disagree about crossing the first limit.
    ],
)
def test_incomplete_or_mesh_dependent_cycle_withholds_thresholds_and_work(changes):
    result = run(**changes)
    assert not result["resolved"] and result["reason"]
    assert not result["loading"] and not result["unloading"]
    assert all(value is None for value in result["metrics"].values())


@pytest.mark.parametrize(
    "changes", [{"drive_n_mm": 0}, {"maximum_mm": 0}, {"load_n": -1}, {"x": 12}]
)
def test_bad_request(changes):
    assert client.post(URL, json={**EXAMPLE, **changes}).status_code == 422


def test_import_rejects_missing_return_or_extra_metadata():
    url = "/api/builder/cycle-import"
    csv = "direction,displacement_mm,force_n\nloading,0,0\nloading,1,1"
    for body in [{"csv": csv}, {"csv": None}, {"csv": csv, "work_mj": 0}]:
        assert client.post(url, json=body).status_code == 422
