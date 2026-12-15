"""Tests for the stress-heatmap export wired into the run pipeline + HTTP endpoint.

Fast tests cover:
  - 404 when no run / no heatmap yet
  - synthetic heatmap.svg dropped into a run dir is served correctly
  - direct call to render_candidate_with_stress_svg produces a well-formed SVG

A slow test exercises the full pipeline via a tiny GA run and confirms
``/api/runs/{id}/heatmap`` serves a real, GA-generated heatmap.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from flexure_designer.exporters.heatmap_svg import render_candidate_with_stress_svg
from flexure_designer.optimizer import seed_parallel_double_blade
from flexure_designer.server import _runs_base, app
from flexure_designer.spec import load_spec

EXAMPLE_SPEC = Path(__file__).resolve().parent.parent / "examples" / "toy-z-flexure.yaml"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def spec_and_candidate():
    spec = load_spec(str(EXAMPLE_SPEC))
    cand = seed_parallel_double_blade(spec)
    return spec, cand


# Re-use the tiny YAML from the server tests for slow integration coverage.
TINY_YAML = """\
project:
  name: test-tiny-heatmap
  description: Minimal spec for heatmap test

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


# ---------------------------------------------------------------------------
# Fast tests
# ---------------------------------------------------------------------------

def test_heatmap_endpoint_404_for_unknown_run(client):
    """Unknown run id → 404."""
    resp = client.get("/api/runs/deadbeef/heatmap")
    assert resp.status_code == 404


def test_heatmap_endpoint_404_when_run_has_no_heatmap(client, tmp_path, monkeypatch):
    """Existing run dir but no heatmap.svg → 404 with a helpful detail."""
    # Create an empty run dir under the real runs base; do not write heatmap.svg.
    runs_dir = _runs_base()
    fake_id = "feedface"
    rd = runs_dir / fake_id
    rd.mkdir(parents=True, exist_ok=True)
    try:
        resp = client.get(f"/api/runs/{fake_id}/heatmap")
        assert resp.status_code == 404
        # Should be the "not ready yet" message from _run_file
        assert "heatmap.svg" in resp.json()["detail"]
    finally:
        # Cleanup
        for p in rd.iterdir():
            p.unlink()
        rd.rmdir()


def test_heatmap_endpoint_serves_svg_when_present(client):
    """If heatmap.svg exists in the run dir, the endpoint returns it as image/svg+xml."""
    runs_dir = _runs_base()
    fake_id = "cafef00d"
    rd = runs_dir / fake_id
    rd.mkdir(parents=True, exist_ok=True)
    payload = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        '<rect width="10" height="10" fill="red"/></svg>'
    )
    (rd / "heatmap.svg").write_text(payload)
    try:
        resp = client.get(f"/api/runs/{fake_id}/heatmap")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("image/svg+xml")
        body = resp.text
        assert body.startswith("<svg")
        assert body.rstrip().endswith("</svg>")
    finally:
        (rd / "heatmap.svg").unlink()
        rd.rmdir()


def test_render_candidate_with_stress_svg_smoke(spec_and_candidate, tmp_path):
    """Direct call: synthetic mesh + stress field produces a well-formed SVG."""
    spec, cand = spec_and_candidate
    point_coords = np.array(
        [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]], dtype=float
    )
    triangle_indices = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    # Non-uniform stress so different colours land in the SVG.
    stress_field_mpa = np.array([5.0, 95.0], dtype=float)

    out = tmp_path / "heatmap.svg"
    render_candidate_with_stress_svg(
        candidate=cand,
        spec=spec,
        stress_field_mpa=stress_field_mpa,
        triangle_indices=triangle_indices,
        point_coords=point_coords,
        output_path=out,
        max_stress_mpa=100.0,
    )
    text = out.read_text()
    assert text.startswith("<svg")
    assert text.rstrip().endswith("</svg>")
    # Two triangles → at least two coloured polygons.
    assert text.count("<polygon ") >= 2
    # Two distinct fill colours (low-stress vs high-stress on viridis).
    import re
    colours = set(re.findall(r'fill="rgb\(\d+,\d+,\d+\)"', text))
    assert len(colours) >= 2


# ---------------------------------------------------------------------------
# Slow integration test — full GA run, confirms the worker writes heatmap.svg
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_full_run_produces_heatmap_endpoint(client):
    resp = client.post(
        "/api/runs?population=8&generations=2&mesh_size=4.0",
        content=TINY_YAML.encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]

    deadline = time.time() + 180
    final = None
    while time.time() < deadline:
        data = client.get(f"/api/runs/{run_id}").json()
        if data["status"] in ("done", "error"):
            final = data
            break
        time.sleep(2)

    assert final is not None and final["status"] == "done", (
        f"Run did not finish cleanly: {final}"
    )

    hm = client.get(f"/api/runs/{run_id}/heatmap")
    assert hm.status_code == 200
    body = hm.text
    assert body.startswith("<svg")
    assert body.rstrip().endswith("</svg>")
    # At least one coloured triangle was emitted.
    assert "<polygon " in body
