"""Configurable plate-check limits, cost warnings and the unverified outline export (#8)."""

import json
from collections import OrderedDict
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flexure_designer_gen3 import indexer_routes as routes
from flexure_designer_gen3.builder import indexer_plate as plate
from flexure_designer_gen3.builder.indexer import Brief, Request, size
from flexure_designer_gen3.builder.plate_limits import ENVIRONMENT, PlateLimits

BASE = "/api/builder/indexer"
# The wide layout resized to 0.6 mm leaves for aluminium, from #7 and #8.
ALUMINIUM = Request(
    family="wide",
    brief=Brief(pitch_mm=3.3, effort_n=3.5, depth_mm=3, hold_n=0.5, width_mm=200,
                height_mm=140, width_error_mm=0, tolerance_mm=0.15, tolerance_n=0.7,
                min_leaf_mm=0.5, clearance_mm=0.5, young_gpa=69, stress_mpa=138),
    geometry={"closed": True, "span_mm": 126, "rise_mm": 1.86, "blade_t_mm": 0.6,
              "shuttle_mm": 8, "spacing_mm": 14, "gap_mm": 6, "rail_mm": 14,
              "frame_mm": 5, "camber": 0.015, "shoulder": 0.9},
)


# Nodes, peak sampled stress (MPa) and (step mm, push N, return N) down and up, per mesh,
# from the traces recorded before #8. Moving the limits out of plane_motion.py changed
# the signature, so the examples were re-recorded. Same meshes, same results.
BEFORE = {
    "arch": [(12242, 524.043417, (1.987479, 7.769397, 1.829565), (1.923132, 7.093275, 1.124681)),
             (25611, 525.866471, (1.987862, 7.755949, 1.834306), (1.924006, 7.099338, 1.140217))],
    "open": [(12382, 531.830592, (1.99123, 7.799434, 2.033366), None),
             (28561, 569.554969, (1.992099, 7.798866, 2.042866), None)],
    "soft": [(12426, 442.062538, (1.987743, 7.795025, 1.333263), (1.921906, 7.216481, 0.803709)),
             (26899, 467.855244, (1.988875, 7.793565, 1.341122), (1.922587, 7.220837, 0.809265))],
    "wave": [(12819, 531.388791, (1.991262, 7.800477, 2.030915), (1.947543, 7.302063, 1.548565)),
             (28971, 572.794286, (1.992231, 7.803477, 2.043122), (1.947946, 7.308257, 1.559633))],
    "wide+0.015": [
        (13501, 446.942191, (1.96166, 8.707413, 1.711268), (1.924574, 8.269747, 1.296392)),
        (27983, 461.4368, (1.962288, 8.698812, 1.718446), (1.924692, 8.265778, 1.296026))],
    "wide-0.015": [
        (14673, 427.636843, (2.009204, 7.257514, 1.800543), (1.984341, 6.992144, 1.549387)),
        (33513, 445.640869, (2.009194, 7.259759, 1.804461), (1.984631, 6.990032, 1.551153))],
    "wide": [(14101, 438.111339, (1.986649, 7.980587, 1.786214), (1.956929, 7.640201, 1.465815)),
             (30813, 453.109707, (1.987195, 7.974064, 1.789993), (1.956879, 7.637035, 1.46429))],
}


@pytest.mark.parametrize("name", sorted(BEFORE))
def test_rerecorded_examples_match_the_earlier_traces(name):
    family, bias = name[:4], name[4:]  # every family name has four letters
    req = Request(family=family)
    if bias:
        req = plate.width_case(req, float(bias))
    proof = plate.recorded(req)
    assert proof is not None, "the re-recorded trace must match the current signature"
    data = json.loads((plate.EXAMPLES / f"{name}.json").read_text())
    for raw, (nodes, peak, down, up) in zip(data, BEFORE[name], strict=True):
        assert raw["nodes"] == nodes
        assert max(p["peak_stress_mpa"] for p in raw["samples"]) == pytest.approx(peak, abs=1e-5)
        for sign, part, expected in ((1, raw["samples"][:23], down), (-1, raw["samples"][23:], up)):
            if expected is None:
                with pytest.raises(ValueError):
                    plate.direction(part, sign)
                continue
            m = plate.direction(part, sign)
            got = (m["pitch_mm"], m["effort_n"], m["hold_n"])
            assert got == pytest.approx(expected, abs=1e-5)


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for env in ENVIRONMENT.values():
        monkeypatch.delenv(env, raising=False)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, "_history", OrderedDict())
    monkeypatch.setattr(routes, "_superseded", set())
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        yield client


def test_limits_come_from_the_environment():
    assert PlateLimits.from_env({}) == PlateLimits()
    custom = PlateLimits.from_env(
        {"FLEXURE_PLATE_MAX_PERIMETER_MM": "2200", "FLEXURE_PLATE_MAX_NODES": " 50000 ",
         "FLEXURE_PLATE_MAX_SECONDS": ""}
    )
    assert custom.max_perimeter_mm == 2200.0 and custom.max_nodes == 50000
    assert custom.max_seconds == PlateLimits().max_seconds
    for env, text in [("FLEXURE_PLATE_MAX_NODES", "many"), ("FLEXURE_PLATE_MAX_NODES", "1.5"),
                      ("FLEXURE_PLATE_MAX_SECONDS", "-1"), ("FLEXURE_PLATE_MAX_SECONDS", "inf"),
                      ("FLEXURE_PLATE_MAX_EXTENT_MM", "nan")]:
        with pytest.raises(ValueError, match=env):
            PlateLimits.from_env({env: text})


def test_limits_stay_out_of_the_signature(monkeypatch):
    # A limit only decides whether a trace runs, so changing one keeps the recorded proofs.
    before = plate.inputs(Request())[2]
    assert "max_perimeter_mm" not in plate.solver_source()
    monkeypatch.setenv("FLEXURE_PLATE_MAX_PERIMETER_MM", "100")
    assert plate.inputs(Request())[2] == before
    assert plate.recorded(Request())["passed"]


def test_aluminium_layout_fits_the_default_limits():
    outline = plate.inputs(ALUMINIUM)[0]
    assert outline.length == pytest.approx(3253, abs=1)
    assert plate.geometry_limit_detail(outline) == ""
    assert PlateLimits().outline_excess(outline) == []


def test_geometry_limit_names_the_limit_the_value_and_the_variable(monkeypatch):
    monkeypatch.setenv("FLEXURE_PLATE_MAX_PERIMETER_MM", "2200")
    raw = plate.compute(ALUMINIUM, 1)
    assert not raw["resolved"] and raw["reason"] == "geometry_limit"
    result = plate.assess(ALUMINIUM, [raw], "fresh")
    assert not result["resolved"] and not result["passed"]
    assert (
        "geometry limit (outline perimeter 3253 mm exceeds 2200 mm "
        "(FLEXURE_PLATE_MAX_PERIMETER_MM))" in result["reason"]
    )
    assert "extent" not in result["reason"] and "vertices" not in result["reason"]
    assert plate.geometry_limit_detail(plate.inputs(Request(family="wide"))[0]) == ""


def test_mesh_size_limit_names_the_count_and_the_variable():
    raw = plate.compute(Request(), 1, PlateLimits(max_nodes=5000))
    assert raw["reason"] == "mesh_size_limit" and raw["nodes"] > 5000
    assert not raw["samples"]
    detail = PlateLimits(max_nodes=5000).stop_detail(raw)
    assert f"{raw['nodes']} nodes, more than 5000 (FLEXURE_PLATE_MAX_NODES)" == detail


def test_time_limit_detail_and_usage_warnings():
    limits = PlateLimits(max_seconds=60, max_nodes=20000)
    assert limits.stop_detail({"reason": "time_limit"}) == (
        "more than 60 s (FLEXURE_PLATE_MAX_SECONDS)"
    )
    assert limits.stop_detail({"reason": "lost_stability"}) == ""
    raw = {"nodes": 19000, "elements": 100, "wall_seconds": 45}
    warnings = limits.usage_warnings(raw, "Mesh 2")
    assert len(warnings) == 2
    assert warnings[0].startswith("Mesh 2 used 19000 of 20000 nodes (95%)")
    assert "45 s of 60 s solve time" in warnings[1]
    # 85% of the nodes and under half the time is normal for the shipped examples.
    assert limits.usage_warnings({"nodes": 17000, "elements": 100, "wall_seconds": 29}, "x") == []


def test_warnings_never_change_the_verdict(monkeypatch):
    data = json.loads((plate.EXAMPLES / "wave.json").read_text())
    quiet = plate.assess(Request(), data, "recorded")
    assert quiet["passed"] and quiet["warnings"] == []
    monkeypatch.setenv("FLEXURE_PLATE_MAX_NODES", "30000")
    loud = plate.assess(Request(), data, "recorded")
    assert loud["passed"] and loud["reason"] == quiet["reason"]
    assert loud["warnings"] and "Mesh 2 used" in loud["warnings"][0]


def test_worker_timeout_follows_the_time_limit(monkeypatch):
    seen = {}

    async def fake_wait_for(awaitable, timeout):
        seen["timeout"] = timeout
        awaitable.close()
        raise TimeoutError

    class Proc:
        returncode = 0

        async def communicate(self, data):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        return Proc()

    monkeypatch.setenv("FLEXURE_PLATE_MAX_SECONDS", "600")
    monkeypatch.setattr(routes.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(routes.asyncio, "wait_for", fake_wait_for)
    import asyncio

    with pytest.raises(routes.HTTPException) as caught:
        asyncio.run(routes._run_level(Request(), 1))
    assert caught.value.status_code == 504 and seen["timeout"] == 635


def _zip(response):
    assert response.status_code == 200, response.text
    with ZipFile(BytesIO(response.content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_unverified_outline_after_an_incomplete_plate_check(client, monkeypatch):
    raw = json.loads((plate.EXAMPLES / "wave.json").read_text())
    raw[1] = {**raw[1], "resolved": False, "reason": "time_limit", "samples": []}

    async def simulated(req, resolution):
        return raw[resolution - 1]

    monkeypatch.setattr(routes, "_run_level", simulated)
    # A passing plate gets the workshop ZIP, never the unverified outline.
    assert client.post(BASE + "/unverified", json={}).status_code == 409
    result = json.loads(client.post(BASE + "/plate", json={}).text.splitlines()[-1])["plate"]
    assert not result["resolved"] and not result["finished"]
    assert "time limit (more than 150 s" in result["reason"]
    assert client.post(BASE + "/pack", json={}).status_code == 409
    files = _zip(client.post(BASE + "/unverified", json={}))
    assert set(files) == {"UNVERIFIED.txt", "unverified-nominal-mm.dxf", "recipe.json"}
    notice = files["UNVERIFIED.txt"].decode()
    assert notice.startswith("UNVERIFIED") and "did not finish" in notice
    recipe = json.loads(files["recipe.json"])
    assert recipe["status"] == "unverified" and not recipe["plate_check"]["passed"]
    assert b"LWPOLYLINE" in files["unverified-nominal-mm.dxf"]


def test_unverified_outline_without_a_plate_check(client):
    g = size(Request()).model_copy(update={"camber": 0.0249})
    body = {"geometry": g.model_dump()}
    report = client.post(BASE, json=body).json()
    assert report["passed"] and report["plate"] is None
    assert client.post(BASE + "/pack", json=body).status_code == 409
    notice = _zip(client.post(BASE + "/unverified", json=body))["UNVERIFIED.txt"].decode()
    assert "was not run" in notice


@pytest.mark.parametrize("family", ["soft", "open"])
def test_no_outline_for_a_finished_plate_miss(client, family):
    # Soft releases below the hold load. Open finishes both meshes without an outer
    # rest, so it is unresolved, but the solve did finish and that is a miss too.
    report = client.post(BASE, json={"family": family}).json()
    assert report["passed"] and report["plate"]["finished"] and not report["plate"]["passed"]
    assert report["plate"]["resolved"] == (family == "soft")
    response = client.post(BASE + "/unverified", json={"family": family})
    assert response.status_code == 409 and "missed the brief" in response.text


def test_no_outline_for_a_beam_miss(client):
    beam_miss = {"brief": {"width_error_mm": 0.015}}
    assert not client.post(BASE, json=beam_miss).json()["passed"]
    assert client.post(BASE + "/unverified", json=beam_miss).status_code == 409


def test_plate_missed_reads_width_cases():
    passed = {"finished": True, "passed": True}
    failed = {"finished": True, "passed": False}
    open_ = {"finished": False, "passed": False}
    assert not routes.plate_missed(None)
    assert routes.plate_missed(failed) and not routes.plate_missed(open_)
    wide = {**passed, "passed": False, "width_cases": [{"plate": passed}, {"plate": None}]}
    assert not routes.plate_missed(wide)
    wide["width_cases"][1]["plate"] = open_
    assert not routes.plate_missed(wide)
    wide["width_cases"][1]["plate"] = failed
    assert routes.plate_missed(wide)
