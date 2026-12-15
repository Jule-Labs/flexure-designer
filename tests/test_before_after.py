"""Tests for the gen-0 vs final "before/after" comparison feature.

Fast tests verify that:
  * The new ``/api/runs/{id}/initial.svg`` endpoint returns 404 for unknown runs.
  * ``run_ga`` returns the new ``initial_candidate`` and ``initial_score`` keys
    with the expected types after a small sequential GA run.

Slow test (marked ``@pytest.mark.slow``) drives a tiny full GA via the FastAPI
server and confirms that the rendered ``initial.svg`` file is served.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer.encoding import Candidate
from flexure_designer.optimizer import run_ga
from flexure_designer.server import app
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


# Re-use the small inline YAML from test_server so the slow test runs in CI time.
TINY_YAML = """\
project:
  name: test-tiny-before-after
  description: Tiny spec for before/after server tests

units: mm

plate:
  outline: [[0,0],[80,0],[80,80],[0,80]]
  thickness: 5
  material:
    name: PETG
    young_modulus_gpa: 2.0
    poisson_ratio: 0.41
    yield_mpa: 50

regions:
  fixed_mount:
    shape: rectangle
    xy: [10, 0]
    size: [60, 8]
  moving_platform:
    shape: rectangle
    xy: [10, 72]
    size: [60, 8]
    payload_mass_g: 20
  actuator_pad:
    shape: circle
    center: [40, 68]
    radius: 4
  actuator_allowed_area:
    shape: rectangle
    xy: [28, 28]
    size: [24, 12]

symmetry:
  mirror_axis: y
  at_x: 40

fab:
  method: fdm_3d_print
  min_web_thickness: 1.2
  min_cut_radius: 0.4

motion:
  intended_dof: x
  target_stroke: 1.0
  max_actuator_force_n: 5

fitness:
  parasitic_ratio_min: 200
  yield_safety_factor: 2.0
  weights:
    parasitic_ratio_log: 1.0
    stroke_achievement: 1.0
    stress_margin: 0.5

optimizer:
  population: 8
  generations: 2
  seeding:
    - { template: parallel_double_blade, count: 4 }
    - { template: random, count: 4 }
  mutation_rate: 0.3
  crossover_rate: 0.6
  workers: auto
"""


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_get_initial_svg_unknown_run_returns_404(client):
    """The new endpoint mirrors /svg's not-found behaviour."""
    resp = client.get("/api/runs/deadbeef/initial.svg")
    assert resp.status_code == 404


def test_run_ga_returns_initial_candidate_and_score():
    """run_ga's return dict carries the gen-0 snapshot.

    The captured candidate must be a Candidate instance and the score a float.
    """
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    spec.optimizer.population = 4
    spec.optimizer.generations = 1
    log = run_ga(spec, target_mesh_size=3.0, workers=1)

    assert "initial_candidate" in log
    assert "initial_score" in log
    assert isinstance(log["initial_candidate"], Candidate)
    assert isinstance(log["initial_score"], float)


@pytest.mark.slow
def test_initial_svg_endpoint_after_run(client):
    """After a tiny GA finishes, GET /api/runs/{id}/initial.svg returns SVG."""
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]

    deadline = time.time() + 120
    final_status = None
    while time.time() < deadline:
        status_resp = client.get(f"/api/runs/{run_id}")
        assert status_resp.status_code == 200
        data = status_resp.json()
        if data["status"] in ("done", "error"):
            final_status = data
            break
        time.sleep(2)

    assert final_status is not None, "Run did not complete within 120 s"
    assert final_status["status"] == "done", (
        f"Run ended with error: {final_status.get('error')}"
    )

    # initial_score should be present in the done payload
    assert "initial_score" in final_status

    initial_resp = client.get(f"/api/runs/{run_id}/initial.svg")
    assert initial_resp.status_code == 200
    body = initial_resp.text.lower()
    ctype = initial_resp.headers.get("content-type", "")
    assert "<svg" in body or "svg" in ctype
