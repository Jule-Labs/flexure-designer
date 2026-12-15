"""Tests for POST /api/builder/buckling endpoint.

Verifies that:
  - A single-lever composition returns HTTP 200 with ok=True.
  - Required verdict fields are present (load_factor, has_buckling_root,
    stable, safe_under_declared_load, n_nodes, notes).
  - A garbled payload returns 200 with ok=False (fail-closed, never 500).

Skipped if fastapi.testclient is unavailable (e.g. httpx not installed).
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
    """Single-lever composition with a transverse load.

    Arms 24 mm (long) / 8 mm (short), drive_long=False → 24mm input arm,
    8mm output arm, 1 N transverse input load.  Mirrors the precision-endpoint
    fixture so the buckling test exercises the same geometry path.
    """
    BASE = (70.0, 15.0)
    P = (70.0, 19.0)
    long_arm = 24
    short_arm = 8
    inp = short_arm   # drive_long=False
    out = long_arm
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


def test_buckling_endpoint_single_lever_ok():
    """POST /api/builder/buckling with a single lever returns ok=True
    and the required verdict fields."""
    import flexure_designer_gen3.builder  # ensure module registration
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = _lever_composition_dict()
    resp = client.post("/api/builder/buckling", json=payload)

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()

    assert data["ok"] is True, f"Expected ok=True, got: {data}"
    # All verdict fields must be present.
    for field in ("load_factor", "has_buckling_root", "stable",
                  "safe_under_declared_load", "n_nodes", "notes"):
        assert field in data, f"Missing field '{field}' in response: {data}"
    # A lever under a small transverse load should be safe.
    assert data["safe_under_declared_load"] is True, (
        f"Expected safe_under_declared_load=True for a transversely-loaded lever, got: {data}"
    )
    # n_nodes must be a positive integer (the lowered model has at least one node).
    assert isinstance(data["n_nodes"], int) and data["n_nodes"] > 0, (
        f"Expected n_nodes > 0, got: {data['n_nodes']}"
    )


def test_buckling_endpoint_bad_payload_returns_ok_false():
    """POST /api/builder/buckling with garbled payload returns 200 with ok=False
    (fail-closed — never 500s the UI)."""
    import flexure_designer_gen3.builder
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/buckling", json={"modules": "garbage"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "note" in data
