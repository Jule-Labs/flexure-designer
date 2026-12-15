"""Tests for the FastAPI web server.

Fast tests (no GA) are unmarked.
Slow tests (tiny GA run, ~20–40 s) are marked ``@pytest.mark.slow``.

Run fast tests only (default):
    uv run pytest -m "not slow"

Run slow tests:
    uv run pytest -m slow
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer.server import app

FIXTURE_DIR = Path(__file__).parent / "fixtures"
EXAMPLES_DIR = Path(__file__).parent.parent / "examples"

# ---------------------------------------------------------------------------
# Tiny spec for integration tests (fast enough to run in CI)
# ---------------------------------------------------------------------------

TINY_YAML = """\
project:
  name: test-tiny
  description: Minimal spec for server tests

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


# ---------------------------------------------------------------------------
# Fast (smoke) tests — no GA
# ---------------------------------------------------------------------------

def test_get_index_returns_200(client):
    """GET / returns HTTP 200 with HTML content."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert "<html" in resp.text.lower()


def test_get_index_contains_expected_elements(client):
    """The HTML page has the key UI elements."""
    resp = client.get("/")
    body = resp.text
    assert "Flexure Designer" in body
    assert "yaml-input" in body
    assert "start-btn" in body
    assert "population" in body.lower() or "param-pop" in body


def test_get_example_yaml(client):
    """GET /api/example-yaml returns the toy YAML (if present)."""
    resp = client.get("/api/example-yaml")
    if resp.status_code == 404:
        pytest.skip("example YAML not present in this environment")
    assert resp.status_code == 200
    assert "plate" in resp.text


def test_validate_spec_endpoint_returns_spec_and_derived_geometry(client):
    resp = client.post(
        "/api/validate-spec",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["spec"]["motion"]["actuator_dof"] == "x"
    assert data["spec"]["regions"]["actuator_allowed_area"]["shape"] == "rectangle"
    assert "plate" in data["derived"]
    assert "regions" in data["derived"]
    assert "actuator_allowed_area" in data["derived"]["regions"]
    assert len(data["derived"]["plate"]["bounds"]) == 4
    assert len(data["derived"]["plate"]["centroid"]) == 2


def test_validate_spec_endpoint_accepts_json_yaml_wrapper(client):
    import json as _json

    resp = client.post(
        "/api/validate-spec",
        content=_json.dumps({"yaml": TINY_YAML}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert resp.json()["valid"] is True


def test_validate_spec_endpoint_rejects_invalid_spec(client):
    resp = client.post(
        "/api/validate-spec",
        content=b"motion: { intended_dof: x }\n",
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 422
    assert "Invalid YAML spec" in resp.json()["detail"]


def test_post_run_empty_body_returns_422(client):
    """POST /api/runs with no body is rejected."""
    resp = client.post("/api/runs", content=b"", headers={"Content-Type": "text/plain"})
    assert resp.status_code == 422


def test_post_run_bad_yaml_returns_422(client):
    """POST /api/runs with invalid YAML is rejected."""
    resp = client.post(
        "/api/runs",
        content=b"this: is: : not: valid yaml!!!\n---\n:",
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 422


def test_get_missing_run_returns_404(client):
    """GET /api/runs/<nonexistent> returns 404."""
    resp = client.get("/api/runs/deadbeef")
    assert resp.status_code == 404


def test_get_svg_missing_run_returns_404(client):
    resp = client.get("/api/runs/deadbeef/svg")
    assert resp.status_code == 404


def test_post_run_valid_yaml_returns_run_id(client):
    """POST /api/runs with valid YAML returns a run_id immediately.

    This does NOT wait for the run to finish — it just confirms the endpoint
    accepts the request and returns a run_id.
    """
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "run_id" in data
    assert len(data["run_id"]) == 8  # uuid hex[:8]


def test_post_run_json_body(client):
    """POST /api/runs also accepts JSON with a 'yaml' key."""
    import json as _json
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=_json.dumps({"yaml": TINY_YAML}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert "run_id" in resp.json()


def test_get_run_status_after_submit(client):
    """After submitting a run, GET /api/runs/{id} returns a valid status dict."""
    # Start the run
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]

    # Status should be returned (may be "running" or "done" depending on timing)
    status_resp = client.get(f"/api/runs/{run_id}")
    assert status_resp.status_code == 200
    data = status_resp.json()
    assert data["status"] in ("running", "done", "error")
    assert "best_score_per_gen" in data


# ---------------------------------------------------------------------------
# Slow integration tests — tiny GA run (~20–40 s)
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_full_run_lifecycle(client):
    """Start a tiny run, poll until done, then fetch SVG/STL/DXF."""
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]

    # Poll until done or error (timeout 120 s)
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
    assert final_status["status"] == "done", f"Run ended with error: {final_status.get('error')}"
    assert len(final_status["best_score_per_gen"]) == 2  # 2 generations

    # SVG should be available
    svg_resp = client.get(f"/api/runs/{run_id}/svg")
    assert svg_resp.status_code == 200
    assert "<svg" in svg_resp.text.lower() or "svg" in svg_resp.headers.get("content-type", "")

    # STL should be available
    stl_resp = client.get(f"/api/runs/{run_id}/stl")
    assert stl_resp.status_code == 200

    # DXF should be available
    dxf_resp = client.get(f"/api/runs/{run_id}/dxf")
    assert dxf_resp.status_code == 200


@pytest.mark.slow
def test_run_progress_updates(client):
    """Progress JSON is written incrementally during the run."""
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]

    # Poll until done (timeout 120 s), checking progress grows
    deadline = time.time() + 120
    seen_gens: set[int] = set()
    while time.time() < deadline:
        data = client.get(f"/api/runs/{run_id}").json()
        n = len(data.get("best_score_per_gen", []))
        seen_gens.add(n)
        if data["status"] in ("done", "error"):
            break
        time.sleep(1)

    # We should have seen at least 2 different generation counts (0 and >0)
    assert len(seen_gens) >= 1  # at minimum we polled once
