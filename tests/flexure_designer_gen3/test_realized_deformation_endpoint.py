"""Wiring tests for POST /api/builder/realized_deformation.

The realized-FEA SUCCESS path needs gmsh on the main thread, which the FastAPI
TestClient's portal-thread cannot provide (gmsh.initialize installs signal handlers;
verified working under real uvicorn). So these pin only the wiring that IS
TestClient-safe: the route exists, rejects an invalid composition with 400, and
always returns a 200 dict (graceful error field, never a 500) for a valid one. The
numeric correctness of the field is covered by test_realized_fea.py's unit tests on
``realized_deformation`` directly (main thread).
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
    # Either the solved field (real uvicorn) or a graceful error (TestClient threadpool).
    assert ("points" in d and "displacement_per_mm" in d) or ("error" in d)
