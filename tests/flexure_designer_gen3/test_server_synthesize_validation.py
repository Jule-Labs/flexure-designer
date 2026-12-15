"""Tests for canvas-state geometry bounds validation added in the Day 97
all-rejected fix.

Covers:
  - mount_region outside domain → 422
  - input_port / output_port outside domain → 422
  - motion_arrow to_y outside domain → 422
  - degenerate domain (< 10 mm) → 422
  - valid spec at domain boundary (edge-touching) → 200
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Fixture — mirrors test_server_run_trigger.py pattern
# ---------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    import flexure_designer_gen3.server as srv

    gen3_base = tmp_path / "runs_gen3"
    specs_dir = gen3_base / ".specs"
    gen3_base.mkdir(parents=True)

    monkeypatch.setattr(srv, "_GEN3_BASE", gen3_base)
    monkeypatch.setattr(srv, "_SPECS_DIR", specs_dir)
    srv._run_registry._active.clear()

    return TestClient(srv.app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _base_state(
    *,
    domain_w: float = 60.0,
    domain_h: float = 40.0,
    mount_x: float = 0.0,
    mount_y: float = 0.0,
    mount_w: float = 60.0,
    mount_h: float = 3.0,
    input_x: float = 30.0,
    input_y: float = 10.0,
    output_x: float = 30.0,
    output_y: float = 30.0,
    arrow_to_x: float = 30.0,
    arrow_to_y: float = 11.0,
) -> dict:
    return {
        "schema_version": 1,
        "domain": {"width_mm": domain_w, "height_mm": domain_h, "grid_mm": 1.0},
        "elements": [
            {
                "id": "mount_1",
                "type": "mount_region",
                "x": mount_x,
                "y": mount_y,
                "w": mount_w,
                "h": mount_h,
            },
            {"id": "input_1", "type": "input_port", "x": input_x, "y": input_y, "dof": "y"},
            {"id": "output_1", "type": "output_port", "x": output_x, "y": output_y, "dof": "y"},
            {
                "id": "arrow_1",
                "type": "motion_arrow",
                "from_id": "input_1",
                "to_x": arrow_to_x,
                "to_y": arrow_to_y,
                "magnitude_mm": 1.0,
                "sign": "same",
            },
        ],
        "label": "validation_test",
    }


def _post(client: TestClient, state: dict):
    return client.post("/api/specs/synthesize", json=state)


def _422_detail(resp) -> dict:
    """Parse the nested JSON detail from a 422 response."""
    body = resp.json()
    detail = body.get("detail", "")
    if isinstance(detail, str):
        try:
            return json.loads(detail)
        except Exception:
            return {"detail": detail}
    return detail


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_mount_region_outside_domain_y(client):
    """mount_region whose y+h exceeds domain height → 422."""
    state = _base_state(mount_h=45.0)  # y=0, h=45 → y+h=45 > domain_h=40
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "mount_region" in d["detail"]
    assert "y+h" in d["detail"] or "45" in d["detail"]


def test_output_port_outside_domain_y(client):
    """output_port at y > domain height → 422."""
    state = _base_state(output_y=45.0)  # 45 > domain_h=40
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "output_port" in d["detail"]
    assert "45" in d["detail"]


def test_motion_arrow_to_y_outside_domain(client):
    """motion_arrow to_y > domain height → 422."""
    state = _base_state(output_y=30.0, arrow_to_y=45.0)  # 45 > 40
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "motion_arrow" in d["detail"]
    assert "to_y" in d["detail"]


def test_degenerate_domain_width(client):
    """domain width < 10 mm → 422."""
    state = _base_state(domain_w=5.0, domain_h=40.0)
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "width_mm" in d.get("field", "") or "width" in d["detail"]


def test_degenerate_domain_height(client):
    """domain height < 10 mm → 422."""
    state = _base_state(domain_w=60.0, domain_h=5.0)
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "height_mm" in d.get("field", "") or "height" in d["detail"]


def test_port_too_close_to_edge_implicit_pad_overflows(client):
    """Day 98 follow-up: a port at (30, 37) in a 40-tall domain looks legal
    as a point but the synthesizer expands it into a 10×10 mm body
    (y0=32, y1=42) that overflows. Validation must catch the implicit pad.
    """
    state = _base_state(
        domain_w=60.0,
        domain_h=40.0,
        mount_x=0.0,
        mount_y=0.0,
        mount_w=60.0,
        mount_h=3.0,
        input_x=30.0,
        input_y=10.0,
        output_x=30.0,
        output_y=37.0,  # implicit pad → y1=42 > 40
        arrow_to_x=31.0,
        arrow_to_y=37.0,
    )
    resp = _post(client, state)
    assert resp.status_code == 422
    d = _422_detail(resp)
    assert d.get("field") == "output_port.position"
    assert "too close to the domain edge" in d["detail"]
    assert "valid port range" in d["detail"]


def test_valid_spec_at_domain_boundary_passes(client):
    """Elements exactly touching domain edges → 200 (not rejected)."""
    # mount_region exactly covers full domain width/height
    state = _base_state(
        domain_w=60.0,
        domain_h=40.0,
        mount_x=0.0,
        mount_y=0.0,
        mount_w=60.0,
        mount_h=3.0,
        input_x=30.0,
        input_y=10.0,
        output_x=30.0,
        output_y=30.0,
        arrow_to_x=30.0,
        arrow_to_y=11.0,
    )
    resp = _post(client, state)
    assert resp.status_code == 200, resp.text
    assert "hash" in resp.json()


# ---------------------------------------------------------------------------
# Day 98 P1-1: ratio field on motion_arrow
# ---------------------------------------------------------------------------

def _base_state_with_ratio(ratio: float) -> dict:
    """_base_state with ratio injected into the motion_arrow element."""
    state = _base_state()
    for el in state["elements"]:
        if el["type"] == "motion_arrow":
            el["ratio"] = ratio
    return state


def test_canvas_ratio_100_synthesizes_correctly(client):
    """Canvas state with ratio=100.0 → synthesized spec has ratio_input_to_output=100.0."""
    state = _base_state_with_ratio(100.0)
    resp = _post(client, state)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    spec = body["spec"]
    transforms = spec.get("motion_transforms", [])
    assert transforms, "motion_transforms must be non-empty"
    assert transforms[0]["ratio_input_to_output"] == 100.0, (
        f"Expected ratio_input_to_output=100.0, got {transforms[0]['ratio_input_to_output']}"
    )


def test_canvas_ratio_50_synthesizes_correctly(client):
    """Canvas state with ratio=50.0 → synthesized spec has ratio_input_to_output=50.0."""
    state = _base_state_with_ratio(50.0)
    resp = _post(client, state)
    assert resp.status_code == 200, resp.text
    transforms = resp.json()["spec"]["motion_transforms"]
    assert transforms[0]["ratio_input_to_output"] == 50.0


def test_canvas_ratio_missing_defaults_to_1(client):
    """Canvas state without ratio field → defaults to ratio_input_to_output=1.0."""
    state = _base_state()  # no ratio field on motion_arrow
    resp = _post(client, state)
    assert resp.status_code == 200, resp.text
    transforms = resp.json()["spec"]["motion_transforms"]
    assert transforms[0]["ratio_input_to_output"] == 1.0, (
        f"Expected backward-compat default 1.0, got {transforms[0]['ratio_input_to_output']}"
    )


def test_canvas_ratio_invalid_rejected(client):
    """Canvas state with ratio=0 → 422 (must be > 0)."""
    state = _base_state_with_ratio(0.0)
    resp = _post(client, state)
    assert resp.status_code == 422, resp.text
    d = _422_detail(resp)
    assert "ratio" in d.get("field", "") or "ratio" in d["detail"]
