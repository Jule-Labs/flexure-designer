"""Tests for the builder architecture-catalog endpoints.

GET /api/builder/architectures (the composable, validated architecture registry the
workbench generates) + POST /api/builder/build_architecture (build one by name, loadable
onto the canvas). These surface the "many architectures" registry — incl. the Option-A
precision_xy — in the builder UI.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from flexure_designer_gen3.server import app

client = TestClient(app)


def test_architectures_list_includes_precision_xy():
    r = client.get("/api/builder/architectures")
    assert r.status_code == 200
    archs = r.json()["architectures"]
    names = {a["name"] for a in archs}
    assert {"xy_stage", "precision_xy"} <= names
    # each entry carries the catalog metadata (no builder callable leaks through)
    for a in archs:
        assert {"name", "kind", "dof", "validator", "validated_metric"} <= set(a)
        assert "builder" not in a


def test_build_each_registered_architecture():
    archs = client.get("/api/builder/architectures").json()["architectures"]
    for a in archs:
        rb = client.post("/api/builder/build_architecture", json={"name": a["name"]})
        assert rb.status_code == 200, (a["name"], rb.text)
        comp = rb.json()
        assert comp.get("modules"), (a["name"], "no modules")
        assert comp.get("anchors"), (a["name"], "no anchors")


def test_build_unknown_architecture_404():
    r = client.post("/api/builder/build_architecture", json={"name": "does_not_exist"})
    assert r.status_code == 404


def test_build_precision_xy_is_a_2dof_stage():
    comp = client.post("/api/builder/build_architecture",
                       json={"name": "precision_xy"}).json()
    roles = [a["role"] for a in comp["anchors"]]
    assert roles.count("input") == 2 and roles.count("output") == 1
