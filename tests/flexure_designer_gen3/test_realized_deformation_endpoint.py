"""Wiring tests for POST /api/builder/realized_deformation.

The worker process keeps gmsh on its own main thread, including under TestClient.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from flexure_designer_gen3.server import app
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.builder.composition import composition_to_dict

client = TestClient(app)


def test_endpoint_rejects_invalid_composition():
    r = client.post("/api/builder/realized_deformation",
                    json={"composition": {"not": "a composition"}})
    assert r.status_code == 400


def test_endpoint_returns_200_dict_for_valid_composition():
    g = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    r = client.post("/api/builder/realized_deformation",
                    json={"composition": composition_to_dict(g), "process": "wire_edm"})
    assert r.status_code == 200          # never a 500 — fails closed to an error field
    d = r.json()
    assert isinstance(d, dict)
    assert "points" in d and "displacement_per_mm" in d, d.get("error")
