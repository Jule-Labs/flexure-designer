"""Contract tests for connected stages, including the actual search and check routes."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from shapely import LineString, box

from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_search import families, identifier, search
from flexure_designer_gen3.server import app

client = TestClient(app)
MIRROR = Pattern("mirror", 25.44, 0.45, 2, 7.78, 15.99, 0.22, 0.2, 0.26, 0.32)


@pytest.mark.parametrize(
    ("face", "start", "end"),
    [
        ("bottom", (0, 0), (130, 52)),
        ("top", (0, 52), (130, 0)),
        ("right", (52, 0), (0, 130)),
        ("left", (0, 0), (52, 130)),
    ],
)
def test_stage_orientation_and_load_paths(face, start, end):
    width, height = (130, 52) if face in ("bottom", "top") else (52, 130)
    spec = StageSpec(fixed=face, width=width, height=height)
    assert spec.size == (130, 52)
    assert spec.world(0, 0) == start
    assert spec.world(*spec.size) == end
    layout = build(spec, MIRROR)
    assert layout.polygon.is_valid and layout.polygon.geom_type == "Polygon"
    assert layout.polygon.bounds == (0, 0, 130, 52)
    assert layout.bodies["base"].covers(LineString([(0, 0), (130, 0)]))
    assert layout.bodies["rail"].covers(LineString([(0, 52), (130, 52)]))
    assert all(n.fixed == (n.y_mm == 0) for n in layout.model.nodes)
    assert [layout.position(n) for n in layout.rail] == [(16.25 * i, 49) for i in range(9)]
    assert layout.web == spec.min_web


def test_reject_incompatible_settings_and_web():
    with pytest.raises(ValidationError):
        StageSpec(ratio=float("inf"))
    with pytest.raises(ValidationError):
        StageSpec(width=True)
    with pytest.raises(ValueError, match="thinner"):
        build(StageSpec(min_web=0.2004), MIRROR)
    with pytest.raises(ValueError, match="stack is too long"):
        build(StageSpec(drive="piezo", stack_length=18), MIRROR)
    with pytest.raises(ValueError, match="mirrored"):
        families(StageSpec(drive="piezo", family="single"))
    assert identifier(StageSpec(), MIRROR) != identifier(StageSpec(), replace(MIRROR, end_web=0))


def test_piezo_search_has_clear_pocket_and_flags_loss_of_compression():
    spec = StageSpec(ratio=1, drive="piezo", stroke=0.02, preload=0, max_spread=10)
    result, patterns = search(spec)
    assert result["candidates"]
    for candidate in result["candidates"]:
        layout = build(spec, patterns[candidate["id"]])
        assert layout.stack == tuple(candidate["stack"])
        pocket = box(*layout.stack)
        assert not pocket.intersection(layout.polygon).area
        assert pocket.touches(layout.bodies["base"]) and pocket.touches(layout.bodies["rail"])
        assert "stack contact on contraction" in candidate["failed"]
        assert candidate["contraction"]["compression"] < 0
        beam = candidate["beam"]
        assert beam["input_mm"] + beam["force"] / spec.stack_k == pytest.approx(spec.stroke)
        assert beam["input_mm"] / beam["travel_mm"] == pytest.approx(beam["ratio"])


def test_stage_routes_reject_invalid_or_unrecognized_designs():
    assert client.get("/stage").status_code == 200
    assert client.post("/api/stage/search", json={"height": 36}).status_code == 422
    assert client.post("/api/stage/search", json={"path": "M0,0"}).status_code == 422
    assert client.post("/api/stage/check", json={"id": "test", "spec": {}}).status_code == 409
    assert client.post("/api/stage/check", json={"id": []}).status_code == 422


@pytest.mark.slow
def test_end_guided_reducer_through_real_plate_check():
    spec = client.get("/api/stage/defaults").json() | {"max_spread": 25}
    response = client.post("/api/stage/search", json=spec)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["tried"] > result["evaluated"] >= len(result["candidates"])
    assert {c["family"] for c in result["candidates"]} == {"mirror", "single"}
    best = result["candidates"][0]
    assert not best["failed"] and best["body_gap_mm"] > 0
    assert "End guide web" in best["dimensions"]
    request = {"id": best["id"], "spec": spec}
    stale = request | {"spec": spec | {"max_spread": 20}}
    assert client.post("/api/stage/check", json=stale).status_code == 409
    response = client.post("/api/stage/check", json=request)
    assert response.status_code == 200, response.text
    check = response.json()
    assert not check["failed"] and check["converged"]
    plate = check["plate"]
    assert plate["stress"] is None and plate["z"] is None
    assert 13.5 < plate["ratio"] < 16.5
    assert 0 < plate["force"] <= 5
    assert plate["spread"] == max(case["spread_um"] for case in plate["loads"])
    assert 0 < plate["spread"] <= 25
    assert check["sensitivity"]["drift"] > best["beam"]["drift"]


@pytest.mark.slow
def test_plate_rechecks_piezo_compression_even_if_beam_keeps_contact():
    # The direct guide needs more input force on the plate than in the beam.
    spec = StageSpec(
        ratio=1, drive="piezo", stroke=0.02, preload=4, max_force=100, max_spread=10
    ).model_dump()
    best = client.post("/api/stage/search", json=spec).json()["candidates"][0]
    assert not best["failed"] and best["contraction"]["compression"] > 0
    response = client.post("/api/stage/check", json={"id": best["id"], "spec": spec})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["converged"]
    plate = result["plate"]
    assert plate["reverse_compression"] == pytest.approx(4 - plate["force"])
    assert plate["reverse_compression"] < 0
    assert "stack contact on contraction (linear plate)" in result["failed"]
