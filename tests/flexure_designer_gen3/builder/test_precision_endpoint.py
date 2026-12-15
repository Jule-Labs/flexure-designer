"""RED-first test for POST /api/builder/precision endpoint.

Verifies that:
  - A single-lever composition (drive_long=False, arms 24/8) returns HTTP 200.
  - ok=True.
  - reduction_ratio ≈ 0.33 (within 0.05 of target).
  - parasitic_frac is present in the JSON response.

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


def _lever_composition_dict(drive_long: bool = False):
    """Mirror the _lever helper from test_precision.py:
    arms 24 mm (long) / 8 mm (short), drive_long=False → 24mm input, 8mm output.
    """
    BASE = (70.0, 15.0)
    P = (70.0, 19.0)
    long_arm = 24
    short_arm = 8
    inp = long_arm if drive_long else short_arm
    out = short_arm if drive_long else long_arm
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


def test_precision_endpoint_single_lever_ok():
    """POST /api/builder/precision with a single lever returns ok=True,
    reduction_ratio ≈ 0.33, and parasitic_frac present."""
    import flexure_designer_gen3.builder  # ensure module registration
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    payload = _lever_composition_dict(drive_long=False)
    resp = client.post("/api/builder/precision", json=payload)

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()

    assert data["ok"] is True, f"Expected ok=True, got: {data}"
    rr = data["reduction_ratio"]
    assert rr is not None, "reduction_ratio must not be None when ok=True"
    assert abs(rr - 0.33) < 0.05, f"Expected reduction_ratio ≈ 0.33, got {rr}"
    assert "parasitic_frac" in data, "parasitic_frac must be present in response"


def test_precision_endpoint_bad_payload_returns_ok_false():
    """POST /api/builder/precision with garbled payload returns 200 with ok=False
    (never 500 to the UI)."""
    import flexure_designer_gen3.builder
    from flexure_designer_gen3.server import app

    client = TestClient(app)
    resp = client.post("/api/builder/precision", json={"modules": "garbage"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "note" in data
