"""Tests for POST /api/builder/coupling endpoint.

Contract tests (fast, no gmsh):
  - A single-input composition returns 200 with ok=False + n_drives=1
    (the UI uses this to show the "add a 2nd input" hint rather than a broken matrix).
  - A garbled payload returns 200 with ok=False and a 'note' field (fail-closed).

Slow / gmsh-path tests (marked slow):
  - A multi-input composition returns ok=True with matrix having ≥2 drive entries.
  - Each matrix entry has out_x and out_y (mm/N).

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
    """Single-lever composition — only one input anchor."""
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


def _xy_stage_composition_dict():
    """Serialised xy_stage composition: two input anchors (drive_x, drive_y)
    and one output anchor (xy_out), suitable for the coupling endpoint.
    """
    import flexure_designer_gen3.builder  # noqa: F401 — registers modules
    from flexure_designer_gen3.builder.xy_stage import build_xy_stage
    from flexure_designer_gen3.builder.composition import composition_to_dict
    comp = build_xy_stage({})
    return composition_to_dict(comp)


# ---------------------------------------------------------------------------
# Fast / contract tests (no gmsh path triggered)
# ---------------------------------------------------------------------------

def test_coupling_endpoint_single_input_returns_ok_false_with_hint():
    """POST /api/builder/coupling with a single-input composition returns
    ok=False and n_drives=1.  The UI uses this to show the "add a 2nd input"
    hint rather than a broken or empty coupling matrix."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/coupling", json=_lever_composition_dict())
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False, f"Expected ok=False for single-input, got: {data}"
    assert data.get("n_drives") == 1, f"Expected n_drives=1, got: {data}"
    # The note must mention the ≥2 requirement.
    assert "note" in data and "2" in data["note"], data


def test_coupling_endpoint_bad_payload_returns_ok_false():
    """POST /api/builder/coupling with garbled payload returns 200 with ok=False
    (fail-closed — never 500s the UI)."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/coupling", json={"modules": "garbage"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "note" in data


# ---------------------------------------------------------------------------
# Slow tests — require gmsh + realized-FEA mesh.
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_coupling_endpoint_multi_input_has_matrix():
    """POST /api/builder/coupling with an xy_stage (2 inputs) returns ok=True
    with a coupling matrix carrying ≥2 drive rows, each with out_x and out_y."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/coupling", json=_xy_stage_composition_dict())
    assert resp.status_code == 200
    data = resp.json()
    if not data.get("ok"):
        pytest.skip(
            f"coupling ok=False (gmsh unavailable or acquire_fail): {data.get('note')}"
        )
    assert "matrix" in data, data
    assert "n_drives" in data and data["n_drives"] >= 2, data
    assert "n_nodes" in data and data["n_nodes"] > 0, data
    assert "notes" in data, data
    matrix = data["matrix"]
    assert len(matrix) >= 2, f"Expected ≥2 drive rows in matrix: {matrix}"
    for key, vals in matrix.items():
        assert "out_x" in vals, f"Missing out_x in {key}: {vals}"
        assert "out_y" in vals, f"Missing out_y in {key}: {vals}"
