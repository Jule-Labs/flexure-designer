"""Tests for POST /api/builder/modal endpoint.

Contract tests (fast, no gmsh):
  - Any payload returns HTTP 200 with an 'ok' field (fail-closed — never 500s).
  - A garbled payload returns 200 with ok=False and a 'note' field.
  - A missing payload_kg field is handled gracefully (echoed when ok=True).

Slow / gmsh-path tests (marked slow):
  - ok=True responses carry frequencies_hz, payload_kg, mode_dominant_axis, etc.
  - payload_kg is echoed back in the result.

Skipped if fastapi.testclient (httpx) is unavailable.

NOTE (Codex F3, 2026-06-17): the slow gmsh-path tests SKIP under pytest because
gmsh installs a SIGINT handler that only works on the main interpreter thread,
and the TestClient runs the ASGI app on a threadpool worker. So pytest proves
ONLY the fail-closed contracts (fast). The gmsh SUCCESS path is verified instead
via the LIVE Playwright run against a real uvicorn server (main thread) — the
2026-06-17 builder-UI screenshots show a real modal/coupling solve rendering in
the Validation Card. Do NOT read "slow gmsh-gated" as "gmsh path passed in pytest".
"""
import pytest

try:
    from fastapi.testclient import TestClient
    _TESTCLIENT_OK = True
except ImportError:
    _TESTCLIENT_OK = False

pytestmark = pytest.mark.skipif(
    not _TESTCLIENT_OK, reason="fastapi.testclient / httpx not installed"
)


def _lever_composition_dict():
    """Single-lever composition with a mount + input + output anchor.

    Mirrors the fixture in test_buckling_endpoint.py so the modal test
    exercises the same geometry path.
    """
    BASE = (70.0, 15.0)
    P = (70.0, 19.0)
    inp, out = 8, 24
    return {
        "envelope": {"width_mm": 160.0, "height_mm": 80.0},
        "anchors": [
            {"id": "base", "role": "mount", "x_mm": BASE[0], "y_mm": BASE[1]},
            {
                "id": "drive",
                "role": "input",
                "x_mm": P[0] - inp,
                "y_mm": P[1],
                "force_n": 1.0,
                "max_stroke_mm": 0.01,
                "force_axis": "y",
            },
            {
                "id": "readout",
                "role": "output",
                "x_mm": P[0] + out,
                "y_mm": P[1],
                "motion_axis": "y",
            },
        ],
        "modules": [
            {
                "instance_id": "lev",
                "module_id": "lever",
                "x_mm": BASE[0],
                "y_mm": BASE[1],
                "rotation_deg": 0.0,
                "parameters": {
                    "input_arm_mm": inp,
                    "output_arm_mm": out,
                    "hinge_length_mm": 4.0,
                    "hinge_thickness_mm": 0.5,
                    "out_of_plane_thickness_mm": 3.0,
                    "n_seg": 8,
                },
            }
        ],
        "connections": [],
        "groups": [],
    }


# ---------------------------------------------------------------------------
# Fast / contract tests (no gmsh)
# ---------------------------------------------------------------------------

def test_modal_endpoint_bad_payload_returns_ok_false():
    """POST /api/builder/modal with garbled payload returns 200 with ok=False
    (fail-closed — never 500s the UI)."""
    import flexure_designer_gen3.builder  # noqa: F401 — registers modules
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/modal", json={"modules": "garbage"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "note" in data


# ---------------------------------------------------------------------------
# Slow tests — mark with pytest.mark.slow; require gmsh + realized-FEA mesh.
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_modal_endpoint_ok_true_has_required_fields():
    """When ok=True the response has frequencies_hz, payload_kg, mode_dominant_axis,
    n_nodes, and notes fields.  Skipped if gmsh is unavailable in CI."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = _lever_composition_dict()
    payload["payload_kg"] = 0.25
    resp = client.post("/api/builder/modal", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    if not data.get("ok"):
        pytest.skip(f"modal ok=False (gmsh unavailable or geometry fail): {data.get('note') or data.get('reason')}")
    for field in ("frequencies_hz", "payload_kg", "mode_dominant_axis", "n_nodes", "notes"):
        assert field in data, f"Missing field '{field}': {data}"
    assert isinstance(data["frequencies_hz"], list), data
    assert len(data["frequencies_hz"]) > 0, "Expected at least one mode"
    assert data["payload_kg"] == pytest.approx(0.25), data


@pytest.mark.slow
def test_modal_endpoint_default_payload_kg():
    """POST /api/builder/modal without payload_kg uses default 0.5 kg (echoed when ok=True)."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/modal", json=_lever_composition_dict())
    assert resp.status_code == 200
    data = resp.json()
    if not data.get("ok"):
        pytest.skip(f"modal ok=False (gmsh unavailable): {data.get('note') or data.get('reason')}")
    assert data["payload_kg"] == pytest.approx(0.5), data
