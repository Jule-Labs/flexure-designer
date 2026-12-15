"""Tests for Day 95 Step 2 server endpoints (spec persistence + run trigger).

All tests use FastAPI's TestClient. Subprocess spawning is mocked so no
real driver runs occur — each test should complete in well under 1s.

Endpoint coverage:
  POST /api/specs/synthesize
  GET  /api/specs
  GET  /api/specs/{hash}
  POST /api/runs
  GET  /api/runs/{spec}/{timestamp}/progress
  DELETE /api/runs/{spec}/{timestamp}

The existing Day 94 viewer endpoints are covered by test_server.py.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

# Minimal canvas-state JSON for a parallel_guide y-stroke spec.
_CANVAS_STATE = {
    "schema_version": 1,
    "domain": {"width_mm": 60.0, "height_mm": 60.0, "grid_mm": 1.0},
    "elements": [
        {"id": "mount_1", "type": "mount_region", "x": 0, "y": 0, "w": 60, "h": 6},
        {"id": "input_1", "type": "input_port", "x": 30, "y": 12, "dof": "y"},
        {"id": "output_1", "type": "output_port", "x": 30, "y": 50, "dof": "y"},
        {
            "id": "arrow_1",
            "type": "motion_arrow",
            "from_id": "input_1",
            "to_x": 30,
            "to_y": 13.0,
            "magnitude_mm": 0.5,
            "sign": "same",
        },
        {
            "id": "para_1",
            "type": "parasitic_limit",
            "port_id": "output_1",
            "forbidden_dof": "x",
        },
    ],
    "label": "test canvas spec",
}

_DIRECT_SPEC = {
    "spec": {
        "name": "direct_test_spec",
        "domain_width_mm": 60.0,
        "domain_height_mm": 60.0,
        "plate_thickness_mm": 3.0,
        "material_name": "Al6061T6",
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 60.0, "y1": 6.0}],
        "passive_bodies": [
            {
                "name": "input",
                "region": {"x0": 25.0, "y0": 6.0, "x1": 35.0, "y1": 12.0},
                "role": "input",
            },
            {
                "name": "output",
                "region": {"x0": 0.0, "y0": 50.0, "x1": 60.0, "y1": 60.0},
                "role": "output",
            },
        ],
        "load_cases": [{"name": "prod", "forces": [["input", "y", 5.0]]}],
        "motion_targets": [
            {"port": "output", "dof": "y", "target_mm": 0.5, "band_pct": 10.0}
        ],
        "motion_transforms": [
            {
                "input_port": "input",
                "input_dof": "y",
                "output_port": "output",
                "output_dof": "y",
                "ratio_input_to_output": 1.0,
                "sign": "same",
                "tolerance_pct": 5.0,
            }
        ],
        "parasitic_limits": [
            {
                "port": "output",
                "intended_dof": "y",
                "forbidden_dof": "x",
                "max_ratio": 0.01,
            }
        ],
        "rigid_body_limits": [
            {"port": "output", "max_tilt_to_stroke_rms": 0.5}
        ],
        "fabrication": {
            "min_feature_mm": 0.3,
            "min_gap_mm": 0.5,
            "process": "wire_edm",
        },
    }
}

# Synthetic progress.json written by driver.
_PROGRESS_PAYLOAD = {
    "schema_version": 1,
    "phase": "search",
    "generation": 3,
    "n_gen_total": 8,
    "best_so_far": None,
    "started_at": "2026-05-10T22:00:00Z",
    "elapsed_seconds": 42.0,
    "error": None,
}


@pytest.fixture
def mock_popen(monkeypatch):
    """Mock subprocess.Popen so no real driver is spawned."""
    mock = MagicMock()
    mock.return_value.pid = 12345
    mock.return_value.poll.return_value = None  # still running
    mock.return_value.returncode = None
    mock.return_value.stdout = MagicMock()
    mock.return_value.stderr = MagicMock()
    monkeypatch.setattr("subprocess.Popen", mock)
    return mock


@pytest.fixture
def server(tmp_path: Path, monkeypatch):
    """Return a TestClient with _GEN3_BASE and _SPECS_DIR redirected to tmp_path."""
    import flexure_designer_gen3.server as srv

    gen3_base = tmp_path / "runs_gen3"
    specs_dir = gen3_base / ".specs"
    gen3_base.mkdir(parents=True)

    monkeypatch.setattr(srv, "_GEN3_BASE", gen3_base)
    monkeypatch.setattr(srv, "_SPECS_DIR", specs_dir)

    # Reset the registry to empty state for each test.
    srv._run_registry._active.clear()

    return TestClient(srv.app), gen3_base, specs_dir


# ---------------------------------------------------------------------------
# POST /api/specs/synthesize
# ---------------------------------------------------------------------------

def test_specs_synthesize_round_trip(server, tmp_path):
    """POST canvas-state JSON → 200 with hash; second POST returns same hash."""
    client, gen3_base, specs_dir = server

    # First POST.
    resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    assert resp.status_code == 200, f"Unexpected status: {resp.status_code}\n{resp.text}"
    data = resp.json()
    assert "hash" in data
    assert len(data["hash"]) == 12
    assert "spec" in data
    assert "warnings" in data
    assert isinstance(data["warnings"], list)
    h = data["hash"]

    # Check persisted file.
    spec_file = specs_dir / f"{h}.json"
    assert spec_file.exists(), f"Spec file not persisted: {spec_file}"
    persisted = json.loads(spec_file.read_text())
    assert persisted == data["spec"]

    # Second POST with identical payload → same hash, no duplicate file.
    mtime_before = spec_file.stat().st_mtime
    resp2 = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    assert resp2.status_code == 200
    assert resp2.json()["hash"] == h
    # File not rewritten (idempotent).
    mtime_after = spec_file.stat().st_mtime
    assert mtime_before == mtime_after


def test_specs_synthesize_invalid_returns_422(server):
    """POST malformed canvas-state → 422 with field pointer."""
    client, *_ = server

    # Missing motion_arrow.
    bad_payload = {
        "schema_version": 1,
        "domain": {"width_mm": 60.0, "height_mm": 60.0},
        "elements": [
            {"id": "mount_1", "type": "mount_region", "x": 0, "y": 0, "w": 60, "h": 6},
            {"id": "input_1", "type": "input_port", "x": 30, "y": 12, "dof": "y"},
            {"id": "output_1", "type": "output_port", "x": 30, "y": 50, "dof": "y"},
            # No motion_arrow — should fail validation.
        ],
    }
    resp = client.post("/api/specs/synthesize", json=bad_payload)
    assert resp.status_code == 422
    # The detail body must contain a "field" pointer.
    body = resp.json()
    # FastAPI wraps HTTPException detail in {"detail": ...}
    detail_str = body.get("detail", "")
    if isinstance(detail_str, str):
        try:
            inner = json.loads(detail_str)
            assert "field" in inner, f"Expected 'field' in detail: {inner}"
        except json.JSONDecodeError:
            assert "field" in detail_str or "motion_arrow" in detail_str


def test_specs_synthesize_invalid_missing_mount(server):
    """Missing mount_region → 422 with field=mount_regions."""
    client, *_ = server
    bad = {
        "schema_version": 1,
        "domain": {"width_mm": 60.0, "height_mm": 60.0},
        "elements": [
            {"id": "input_1", "type": "input_port", "x": 30, "y": 12, "dof": "y"},
            {"id": "output_1", "type": "output_port", "x": 30, "y": 50, "dof": "y"},
        ],
    }
    resp = client.post("/api/specs/synthesize", json=bad)
    assert resp.status_code == 422


def test_specs_synthesize_direct_spec(server):
    """POST with {"spec": ...} form → 200 with hash."""
    client, _, specs_dir = server
    resp = client.post("/api/specs/synthesize", json=_DIRECT_SPEC)
    assert resp.status_code == 200, f"Unexpected: {resp.status_code}\n{resp.text}"
    data = resp.json()
    assert "hash" in data
    assert data["spec"]["name"] == "direct_test_spec"
    h = data["hash"]
    assert (specs_dir / f"{h}.json").exists()


def test_specs_synthesize_wrong_schema_version(server):
    """schema_version != 1 in canvas-state → 422."""
    client, *_ = server
    bad = dict(_CANVAS_STATE)
    bad["schema_version"] = 2
    resp = client.post("/api/specs/synthesize", json=bad)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /api/specs
# ---------------------------------------------------------------------------

def test_specs_list_endpoint(server):
    """GET /api/specs returns index.json contents after a POST."""
    client, _, specs_dir = server

    # Empty to start.
    resp = client.get("/api/specs")
    assert resp.status_code == 200
    assert resp.json() == {}

    # POST to create one.
    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    h = post_resp.json()["hash"]

    resp2 = client.get("/api/specs")
    assert resp2.status_code == 200
    index = resp2.json()
    assert h in index
    assert "label" in index[h]
    assert "created_at" in index[h]


# ---------------------------------------------------------------------------
# GET /api/specs/{hash}
# ---------------------------------------------------------------------------

def test_specs_get_single(server):
    """POST then GET by hash; assert spec dataclass round-trip."""
    client, *_ = server

    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    assert post_resp.status_code == 200
    h = post_resp.json()["hash"]
    spec_from_post = post_resp.json()["spec"]

    get_resp = client.get(f"/api/specs/{h}")
    assert get_resp.status_code == 200
    spec_from_get = get_resp.json()
    assert spec_from_get == spec_from_post


def test_specs_get_404_on_missing(server):
    """GET /api/specs/nonexistent → 404."""
    client, *_ = server
    resp = client.get("/api/specs/aabbccddeeff")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/runs
# ---------------------------------------------------------------------------

def test_runs_post_starts_subprocess(server, mock_popen, tmp_path):
    """POST /api/runs with mocked Popen; assert Popen called with right args."""
    client, gen3_base, specs_dir = server
    import flexure_designer_gen3.server as srv

    # POST a spec first.
    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    h = post_resp.json()["hash"]

    # Make the progress.json appear so the endpoint doesn't time out.
    spec_name = post_resp.json()["spec"]["name"]

    # We need to intercept Popen and write the progress file.
    real_popen_init = mock_popen.return_value
    progress_written = {"done": False}

    def side_effect(cmd, **kwargs):
        # Write progress.json to the expected path before returning.
        # The path is the last --progress-json argument.
        try:
            idx = cmd.index("--progress-json")
            progress_path = Path(cmd[idx + 1])
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text(
                json.dumps(_PROGRESS_PAYLOAD), encoding="utf-8"
            )
        except (ValueError, IndexError):
            pass
        progress_written["done"] = True
        return real_popen_init

    mock_popen.side_effect = side_effect

    resp = client.post(
        "/api/runs",
        json={"spec_hash": h, "config": {"pop_size": 4, "n_gen": 1, "seed": 7}},
    )
    assert resp.status_code == 200, f"Unexpected: {resp.status_code}\n{resp.text}"
    assert progress_written["done"], "Popen was never called"
    assert mock_popen.called

    # Verify command-line args include expected flags.
    call_args = mock_popen.call_args[0][0]  # cmd list
    assert "--spec-from-json" in call_args
    assert "--progress-json" in call_args
    assert "--pop-size" in call_args
    assert "4" in call_args
    assert "--n-gen" in call_args
    assert "1" in call_args


def test_runs_post_returns_run_id(server, mock_popen):
    """POST /api/runs → response shape is {"run_id": "<spec>/<timestamp>"}."""
    client, gen3_base, specs_dir = server

    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    h = post_resp.json()["hash"]
    spec_name = post_resp.json()["spec"]["name"]

    def side_effect(cmd, **kwargs):
        try:
            idx = cmd.index("--progress-json")
            progress_path = Path(cmd[idx + 1])
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text(json.dumps(_PROGRESS_PAYLOAD), encoding="utf-8")
        except (ValueError, IndexError):
            pass
        return mock_popen.return_value

    mock_popen.side_effect = side_effect

    resp = client.post("/api/runs", json={"spec_hash": h})
    assert resp.status_code == 200
    data = resp.json()
    assert "run_id" in data
    run_id = data["run_id"]
    # run_id shape: "<spec_name>/<timestamp>"
    parts = run_id.split("/")
    assert len(parts) == 2
    assert parts[0] == spec_name
    # Timestamp looks like YYYYMMDDTHHMMSSz
    assert parts[1][:4].isdigit()


def test_runs_post_rejects_concurrent_run(server, mock_popen):
    """Set up an active entry in RunRegistry; POST second → 409."""
    client, gen3_base, specs_dir = server
    import flexure_designer_gen3.server as srv

    # Manually inject a fake active entry.
    fake_popen = MagicMock()
    fake_popen.poll.return_value = None  # still running
    (gen3_base / "fake_spec" / "20260510T000000Z").mkdir(parents=True, exist_ok=True)
    srv._run_registry.register(
        "fake_spec",
        "20260510T000000Z",
        fake_popen,
        gen3_base / "fake_spec" / "20260510T000000Z" / "progress.json",
    )

    # POST a spec.
    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    h = post_resp.json()["hash"]

    resp = client.post("/api/runs", json={"spec_hash": h})
    assert resp.status_code == 409


def test_runs_post_404_on_missing_spec_hash(server, mock_popen):
    """POST /api/runs with unknown spec_hash → 404."""
    client, *_ = server
    resp = client.post("/api/runs", json={"spec_hash": "aabbccddeeff"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/runs/{spec}/{timestamp}/progress
# ---------------------------------------------------------------------------

def test_runs_progress_passthrough(server, tmp_path):
    """Pre-write a synthetic progress.json; GET → response matches file contents."""
    client, gen3_base, specs_dir = server

    spec = "test_spec_prog"
    timestamp = "20260510T123456Z"
    run_dir = gen3_base / spec / timestamp
    run_dir.mkdir(parents=True)
    progress_path = run_dir / "progress.json"
    progress_path.write_text(json.dumps(_PROGRESS_PAYLOAD), encoding="utf-8")

    resp = client.get(f"/api/runs/{spec}/{timestamp}/progress")
    assert resp.status_code == 200
    data = resp.json()
    assert data["schema_version"] == 1
    assert data["phase"] == "search"
    assert data["generation"] == 3
    assert data["n_gen_total"] == 8
    # best_so_far null during search — passes through as-is (F3 semantic).
    assert data["best_so_far"] is None
    # error null — passes through as-is (F2 semantic).
    assert data["error"] is None


def test_runs_progress_404_on_missing(server):
    """GET /api/runs/.../progress for non-existent timestamp → 404."""
    client, *_ = server
    resp = client.get("/api/runs/no_spec/00000000T000000Z/progress")
    assert resp.status_code == 404


def test_runs_progress_500_on_schema_mismatch(server):
    """progress.json with schema_version=2 → 500 with helpful detail."""
    client, gen3_base, specs_dir = server

    spec = "bad_schema_spec"
    timestamp = "20260510T999999Z"
    run_dir = gen3_base / spec / timestamp
    run_dir.mkdir(parents=True)
    bad_progress = dict(_PROGRESS_PAYLOAD)
    bad_progress["schema_version"] = 2
    (run_dir / "progress.json").write_text(json.dumps(bad_progress), encoding="utf-8")

    resp = client.get(f"/api/runs/{spec}/{timestamp}/progress")
    assert resp.status_code == 500
    body = resp.json()
    assert "schema_version" in body.get("detail", "")


# ---------------------------------------------------------------------------
# DELETE /api/runs/{spec}/{timestamp}
# ---------------------------------------------------------------------------

def test_runs_cancel_terminates_subprocess(server, mock_popen):
    """POST then DELETE; assert mock subprocess.terminate called."""
    client, gen3_base, specs_dir = server
    import flexure_designer_gen3.server as srv

    post_resp = client.post("/api/specs/synthesize", json=_CANVAS_STATE)
    h = post_resp.json()["hash"]
    spec_name = post_resp.json()["spec"]["name"]

    progress_written_paths = []

    def side_effect(cmd, **kwargs):
        try:
            idx = cmd.index("--progress-json")
            progress_path = Path(cmd[idx + 1])
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text(json.dumps(_PROGRESS_PAYLOAD), encoding="utf-8")
            progress_written_paths.append(progress_path)
        except (ValueError, IndexError):
            pass
        return mock_popen.return_value

    mock_popen.side_effect = side_effect

    # Start run.
    run_resp = client.post("/api/runs", json={"spec_hash": h})
    assert run_resp.status_code == 200
    run_id = run_resp.json()["run_id"]
    ts = run_id.split("/")[1]

    # Make process look like it terminates on terminate().
    # Use a counter-based callable to avoid StopIteration propagation.
    _poll_calls = [0]

    def _poll_side_effect():
        _poll_calls[0] += 1
        if _poll_calls[0] >= 3:
            return 0  # process exited
        return None  # still running

    mock_popen.return_value.poll.side_effect = _poll_side_effect

    del_resp = client.delete(f"/api/runs/{spec_name}/{ts}")
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "cancelled"

    # terminate() was called.
    assert mock_popen.return_value.terminate.called

    # progress.json now has phase=cancelled.
    if progress_written_paths:
        progress_data = json.loads(progress_written_paths[0].read_text())
        assert progress_data["phase"] == "cancelled"


def test_runs_cancel_404_on_missing(server):
    """DELETE on non-existent run → 404."""
    client, *_ = server
    resp = client.delete("/api/runs/nonexistent_spec/00000000T000000Z")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Regression: existing Day 94 viewer endpoints still work
# ---------------------------------------------------------------------------

_MINIMAL_ARCHIVE = {
    "entries": [
        {
            "candidate_id": "test_cand_0000",
            "candidate_dir": "candidates/test_cand_0000",
            "family_id": "compound_only",
            "verdict": "LINEAR_EVALUATED",
            "composite_objectives": {
                "kinematic_quality": 0.42,
                "structural_risk_linear": 0.15,
                "structural_risk": 0.15,
            },
            "raw_metrics": {
                "output_y_mean": 0.005,
                "transform_input_to_output_ratio": 12.3,
            },
            "reason": None,
        }
    ],
    "run_dir": "runs_gen3/test_spec/20260101T000000Z",
}


@pytest.fixture
def viewer_server(tmp_path: Path, monkeypatch):
    """Day 94 viewer fixture for regression tests."""
    import flexure_designer_gen3.server as srv

    gen3_base = tmp_path / "runs_gen3"
    spec_dir = gen3_base / "test_spec"
    ts_dir = spec_dir / "20260101T000000Z"
    cand_dir = ts_dir / "candidates" / "test_cand_0000"
    cand_dir.mkdir(parents=True)

    (ts_dir / "archive.json").write_text(json.dumps(_MINIMAL_ARCHIVE), encoding="utf-8")
    (ts_dir / "config.json").write_text(json.dumps({"pop_size": 4}), encoding="utf-8")

    monkeypatch.setattr(srv, "_GEN3_BASE", gen3_base)
    monkeypatch.setattr(srv, "_SPECS_DIR", gen3_base / ".specs")
    srv._run_registry._active.clear()

    return TestClient(srv.app)


def test_healthz_still_works(viewer_server):
    resp = viewer_server.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_list_runs_still_works(viewer_server):
    resp = viewer_server.get("/api/runs")
    assert resp.status_code == 200
    runs = resp.json()
    assert any(r["spec"] == "test_spec" for r in runs)


def test_archive_endpoint_still_works(viewer_server):
    resp = viewer_server.get("/api/runs/test_spec/20260101T000000Z/archive")
    assert resp.status_code == 200
    assert "entries" in resp.json()
