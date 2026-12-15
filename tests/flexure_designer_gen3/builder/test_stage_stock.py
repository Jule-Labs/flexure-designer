"""Contract between the stock conversion, drawing, and independent plate check."""

import pytest
from fastapi.testclient import TestClient
from shapely import Polygon
from shapely.affinity import scale

from flexure_designer_gen3 import studio_routes
from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_drawing import drawing_bytes, drawing_info
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build
from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon
from flexure_designer_gen3.server import app

SPEC = StageSpec(
    height=60,
    family="inclined",
    drive="piezo",
    stack_length=30,
    stroke=0.02,
    ratio=0.5,
    max_force=100,
    max_spread=25,
    max_stack_side=2,
    max_seat_skew=1,
    pair_path="crank",
    crank_direction="auto",
    pair_seats="guided",
    stack_angle=67,
    min_rotation=1500,
)
WINNER = Pattern(
    "crank",
    30,
    0.65,
    split=8.0,
    reach=4.0,
    hinge=0.25,
    link=0.25,
    coupler=0.22,
    stack_angle=67.0,
    seat_span=7.0,
    output_web=0.306,
    output_arm=16.417,
    inset=-0.5,
    outward=True,
)


def test_stock_retains_frame_and_seats():
    seed = build(SPEC, WINNER)
    layout = slotted(SPEC, seed)
    solid = layout.polygon
    assert solid.is_valid and solid.bounds == (0, 0, 130, 60)
    assert solid.area > seed.polygon.area * 1.9
    assert solid.symmetric_difference(scale(solid, xfact=-1, origin=(65, 0))).area < 1e-6
    assert seed.polygon.difference(solid).area < 0.01
    assert len(layout.web_profiles) == 14
    assert all(waist < mid and neck >= 0.8 for _, _, waist, mid, neck in layout.web_profiles)
    for seat in layout.actuators:
        assert solid.intersection(Polygon(seat.corners)).area < 1e-4
    info = drawing_info(solid, 0.25)
    assert info["eligible"] and not info["warnings"]
    assert info["hole_count"] == 9
    assert not drawing_info(solid, 1.0)["eligible"]


@pytest.mark.parametrize("face", ["top", "bottom", "left", "right"])
def test_stock_routes_use_only_the_selected_pattern(face, monkeypatch):
    width, height = (60, 130) if face in ("left", "right") else (130, 60)
    spec = SPEC.model_copy(update={"fixed": face, "width": width, "height": height})
    client = TestClient(app)
    monkeypatch.setitem(studio_routes._stage_patterns, (spec, "known"), WINNER)
    body = {"spec": spec.model_dump(), "id": "known"}
    url = "/api/stage/stock"
    preview = client.post(url, json=body).json()
    assert preview["drawing"]["eligible"]
    assert preview["profile_count"] == 14
    solid = world_polygon(spec, slotted(spec, build(spec, WINNER)).polygon)
    assert solid.bounds == (0, 0, width, height)
    x, y = solid.exterior.coords[0]
    assert preview["path"].startswith(f"M{x:.6f},{y:.6f}")
    for fmt in ("svg", "dxf"):
        response = client.post(url + "/" + fmt, json=body)
        assert (
            response.content == drawing_bytes(solid, 0.25, fmt)
            if fmt == "svg"
            else b"LWPOLYLINE" in response.content
        )
    assert client.post(url + "/svg", json=dict(body, kerf=1.0)).status_code == 422
    assert client.post(url, json=dict(body, kerf=-1.0)).status_code == 422
    assert client.post(url, json=dict(body, path="M1 1")).status_code == 422
    assert client.post(url + "/check", json=dict(body, id="unknown")).status_code == 409
    assert client.post(url + "/dxf", json=dict(body, spec={})).status_code == 409
    parts = client.post("/api/stage/primitives", json=dict(body, stock=True)).json()
    assert any("center" in m["instance_id"] for m in parts["composition"]["modules"])


def test_stock_plate_uses_profiled_outline_without_seed_beam_results():
    result = isolated_check(SPEC, WINNER, stock=True, timeout=240)
    assert result["converged"] and not result["failed"]
    assert "sensitivity" not in result and "contraction" not in result
    plate = result["plate"]
    assert plate["travel_mm"] == pytest.approx(0.04044, rel=0.02)
    assert plate["rotation"] == pytest.approx(8973, rel=0.04)
    assert plate["reverse_compression"] > 0
