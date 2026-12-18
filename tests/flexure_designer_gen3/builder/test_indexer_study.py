"""Cross-check evidence, changed requirements and the server-side export gate."""

import json
from collections import OrderedDict
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest
import shapely
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flexure_designer_gen3 import indexer_routes as routes
from flexure_designer_gen3.builder import indexer_plate as plate
from flexure_designer_gen3.builder.indexer import Brief, Request, size

BASE = "/api/builder/indexer"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, "_history", OrderedDict())
    monkeypatch.setattr(routes, "_superseded", set())
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("family", plate.FAMILIES)
def test_recorded_controls(family):
    proof = plate.recorded(Request(family=family))
    assert proof["source"] == "recorded"
    assert len(proof["levels"]) == 2
    assert proof["passed"] == (family in {"wave", "arch", "wide"})
    assert proof["resolved"] == (family != "open")
    if family == "open":
        assert "Mesh 1, up" in proof["reason"] and "Mesh 2, up" in proof["reason"]
    elif family == "soft":
        assert proof["levels"][-1]["up"]["hold_n"] < 1
        assert "releases" in proof["reason"]
    else:
        fine = proof["levels"][-1]
        assert fine["down"]["pitch_mm"] > fine["up"]["pitch_mm"] > 1.9


def test_reuse_only_identical_physics_and_reassess_limits():
    g = size(Request())
    assert plate.recorded(Request(geometry=g))["passed"]
    assert plate.recorded(Request(geometry=g, brief=Brief(depth_mm=4))) is None
    assert plate.recorded(Request(geometry=g.model_copy(update={"camber": 0.0249}))) is None
    strict = plate.recorded(Request(geometry=g, brief=Brief(hold_n=1.8)))
    assert not strict["passed"] and "up position" in strict["reason"]
    assert not plate.recorded(Request(brief=Brief(stress_mpa=550)))["passed"]
    band = Request(geometry=g, brief=Brief(pitch_mm=1.65, tolerance_mm=0.4))
    assert max(plate.inputs(band)[1]["targets_mm"]) > 2.05


def test_platform_rounding_keeps_a_proof_but_a_moved_outline_does_not(monkeypatch):
    # Linux puts some points one step of the 1e-8 mm cut grid away from macOS.
    # Start from the reference because local rounding may already add one step.
    reference = shapely.from_wkt(json.loads((plate.EXAMPLES / "wave.json").read_text())[0]["outline"])
    _, info = plate.profile(size(Request()))
    baseline = plate.inputs(Request())[2]

    def moved(step):
        def shift(xy):
            return xy + np.column_stack((0 * xy[:, 0], step * np.sign(np.sin(37 * xy[:, 0]))))

        def profile(g):
            return shapely.transform(reference, shift), info

        return profile

    monkeypatch.setattr(plate, "profile", moved(1e-8))
    assert plate.inputs(Request())[2] == baseline
    assert plate.recorded(Request())["passed"]
    g = size(Request())
    changed = g.model_copy(update={"blade_t_mm": g.blade_t_mm + 1e-10})
    assert plate.recorded(Request(geometry=changed)) is None
    monkeypatch.setattr(plate, "profile", moved(2e-8))
    assert plate.inputs(Request())[2] != baseline
    assert plate.recorded(Request()) is None


def test_signature_follows_only_the_mesher_code_the_trace_uses():
    text = (
        "SIZE = 2\n\ndef helper():\n    return SIZE\n\n"
        "def mesh():\n    return helper()\n\ndef other():\n    return 1\n"
    )
    used = plate.used_source(text, ["mesh"])
    assert plate.used_source(text.replace("return 1", "return 9"), ["mesh"]) == used
    assert plate.used_source(text.replace("SIZE = 2", "SIZE = 3"), ["mesh"]) != used
    source = plate.solver_source()
    for name in ("def trace_plate", "def graded_mesh", "def _densify_ring", "_LEVEL_GROWTH ="):
        assert name in source
    assert "def verify_realized_graded" not in source


def test_corrupt_or_partial_proof_never_passes():
    data = json.loads((plate.EXAMPLES / "wave.json").read_text())
    with pytest.raises(ValueError, match="Both"):
        plate.assess(Request(), data[:1], "recorded")
    with pytest.raises(ValueError, match="match"):
        plate.assess(Request(), data[::-1], "recorded")
    data[1]["samples"][12]["stress_mpa"] = float("nan")
    with pytest.raises(ValueError, match="invalid"):
        plate.assess(Request(), data, "recorded")


def test_width_bias_can_disqualify_nominal_design_without_mutating_cache(client):
    assert client.post(BASE, json={"brief": {"width_error_mm": 0.00001}}).status_code == 422
    assert client.post(BASE + "/sensitivity?error_mm=0", json={}).status_code == 422
    constrained = {"brief": {"width_error_mm": 0.015}}
    report = client.post(BASE, json=constrained).json()
    assert report["plate"]["passed"] and not report["passed"]
    assert "+0.015" in report["issues"][0]
    assert client.post(BASE + "/pack", json=constrained).status_code == 409
    nominal = client.post(BASE, json={"geometry": report["geometry"]}).json()
    assert nominal["passed"] and "width_check" not in nominal
    assert client.post(BASE + "/pack", json={"plate": nominal["plate"]}).status_code == 422
    file = client.post(BASE + "/pack", json={**constrained, "family": "wide"})
    assert file.status_code == 200
    with ZipFile(BytesIO(file.content)) as archive:
        recipe = json.loads(archive.read("recipe.json"))
        assert recipe["report"]["width_check"]["passed"]
        cases = recipe["report"]["plate_check"]["width_cases"]
        assert [c["delta_mm"] for c in cases] == [-0.015, 0.015]
        assert all(c["plate"]["passed"] for c in cases)
        assert len({c["plate"]["signature"] for c in cases}) == 2
        assert recipe["request"]["brief"]["width_error_mm"] == 0.015
        checklist = archive.read("shop-checklist.txt").decode()
        assert "Plate up" in checklist and "Width bias +0.015" in checklist


def test_fresh_unresolved_result_supersedes_recorded_pass(client, monkeypatch):
    raw = json.loads((plate.EXAMPLES / "wave.json").read_text())

    async def simulated(req, resolution):
        return raw[resolution - 1]

    monkeypatch.setattr(routes, "_run_level", simulated)

    def verify():
        response = client.post(BASE + "/plate", json={})
        assert response.status_code == 200
        return json.loads(response.text.splitlines()[-1])["plate"]

    assert verify()["passed"]
    raw[0] = {**raw[0], "resolved": False, "reason": "lost_stability"}
    result = verify()
    assert not result["resolved"] and "lost stability" in result["reason"]
    assert not client.post(BASE, json={}).json()["plate"]["passed"]
    assert client.post(BASE + "/pack", json={}).status_code == 409
    routes._history.clear()
    assert client.post(BASE + "/pack", json={}).status_code == 409


def test_missing_width_evidence_keeps_nominal_plate_but_locks_zip(client):
    req = {"family": "wide", "brief": {"width_error_mm": 0.014}}
    result = client.post(BASE, json=req).json()
    assert result["passed"] and result["plate"]["pending"]
    assert not result["plate"]["passed"]
    assert client.post(BASE + "/pack", json=req).status_code == 409


def test_geometry_limit_names_the_limit_and_the_value():
    # The wide layout resized to 0.6 mm leaves for aluminium: its outline is
    # longer than the plate solver accepts. trace_plate stops before meshing.
    req = Request(
        family="wide",
        brief=Brief(pitch_mm=3.3, effort_n=3.5, depth_mm=3, hold_n=0.5, width_mm=200,
                    height_mm=140, width_error_mm=0, tolerance_mm=0.15, tolerance_n=0.7,
                    min_leaf_mm=0.5, clearance_mm=0.5, young_gpa=69, stress_mpa=138),
        geometry={"closed": True, "span_mm": 126, "rise_mm": 1.86, "blade_t_mm": 0.6,
                  "shuttle_mm": 8, "spacing_mm": 14, "gap_mm": 6, "rail_mm": 14,
                  "frame_mm": 5, "camber": 0.015, "shoulder": 0.9},
    )
    raw = plate.compute(req, 1)
    assert not raw["resolved"] and raw["reason"] == "geometry_limit"
    result = plate.assess(req, [raw], "fresh")
    assert not result["resolved"] and not result["passed"]
    assert "geometry limit (outline perimeter 3253 mm exceeds 2200 mm)" in result["reason"]
    assert "extent" not in result["reason"] and "vertices" not in result["reason"]
    # The shipped wide example is inside every limit.
    assert plate.geometry_limit_detail(plate.inputs(Request(family="wide"))[0]) == ""
