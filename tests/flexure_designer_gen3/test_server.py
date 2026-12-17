"""Tests for Gen 3 UI MVP v0 viewer server.

Fast tests — no FEA, no GA. Exercise HTTP layer and JSON shapes.
Uses a synthetic tmp_path archive for isolation; also accepts real archives
when they exist.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Minimal synthetic archive fixture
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

_MINIMAL_CONFIG = {
    "pop_size": 4,
    "n_gen": 2,
    "seed": 99,
    "families": ["compound_only"],
}

# Minimal problem_spec.json so render endpoint can load a spec
# (not actually used in render fixture test since we supply arch.png directly)
_MINIMAL_PROBLEM_SPEC = {
    "domain_height_mm": 60.0,
    "domain_width_mm": 60.0,
    "fabrication": {"material": "Ti6Al4V", "thickness_mm": 1.5, "min_feature_mm": 0.5},
    "load_cases": [{"force_n": 0.5, "dof": "y", "port": "input"}],
    "material_name": "Ti6Al4V",
    "motion_targets": [{"target_mm": 0.01, "port": "output", "dof": "y"}],
    "motion_transforms": [
        {
            "input_port": "input",
            "output_port": "output",
            "ratio_input_to_output": 10.0,
            "tolerance_pct": 30.0,
        }
    ],
    "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 5.0, "y1": 60.0}],
    "name": "test_spec",
}

# Minimal valid PNG (1x1 white pixel)
def _minimal_png() -> bytes:
    import zlib
    header = b'\x89PNG\r\n\x1a\n'
    def chunk(tag: bytes, data: bytes) -> bytes:
        length = struct.pack('>I', len(data))
        crc = struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        return length + tag + data + crc
    ihdr = chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
    raw = b'\x00\xff\xff\xff'  # filter byte + RGB
    idat_data = zlib.compress(raw)
    idat = chunk(b'IDAT', idat_data)
    iend = chunk(b'IEND', b'')
    return header + ihdr + idat + iend


@pytest.fixture
def run_dir(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal synthetic run directory under tmp_path/runs_gen3/."""
    gen3_base = tmp_path / "runs_gen3"
    spec_dir = gen3_base / "test_spec"
    ts_dir = spec_dir / "20260101T000000Z"
    cand_dir = ts_dir / "candidates" / "test_cand_0000"
    cand_dir.mkdir(parents=True)

    (ts_dir / "archive.json").write_text(json.dumps(_MINIMAL_ARCHIVE), encoding="utf-8")
    (ts_dir / "config.json").write_text(json.dumps(_MINIMAL_CONFIG), encoding="utf-8")
    (ts_dir / "summary.md").write_text("# Test run\nThis is a synthetic test archive.", encoding="utf-8")
    (ts_dir / "problem_spec.json").write_text(json.dumps(_MINIMAL_PROBLEM_SPEC), encoding="utf-8")

    # Give the candidate a pre-rendered PNG so render endpoint can serve it
    # without importing the full render stack.
    (cand_dir / "architecture.png").write_bytes(_minimal_png())
    (cand_dir / "architecture.json").write_text(json.dumps({
        "family_id": "compound_only",
        "bodies": [{"name": "mount", "role": "mount", "region_hint": None}],
        "flexures": [],
        "symmetry": "x",
        "global_params": {},
    }), encoding="utf-8")

    return tmp_path, ts_dir


@pytest.fixture
def client(run_dir: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """TestClient pointed at a synthetic runs_gen3 tree."""
    tmp_path, _ = run_dir
    import flexure_designer_gen3.server as srv
    # Redirect _GEN3_BASE to tmp_path/runs_gen3
    monkeypatch.setattr(srv, "_GEN3_BASE", tmp_path / "runs_gen3")
    from fastapi.testclient import TestClient as TC
    return TC(srv.app)


# ---------------------------------------------------------------------------
# /healthz
# ---------------------------------------------------------------------------

def test_healthz(client: TestClient) -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# GET /api/runs — listing
# ---------------------------------------------------------------------------

def test_listing_runs_returns_existing_directories(client: TestClient) -> None:
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    runs = resp.json()
    assert isinstance(runs, list)
    # The synthetic fixture contributes one run
    specs = [r["spec"] for r in runs]
    assert "test_spec" in specs
    timestamps = [r["timestamp"] for r in runs if r["spec"] == "test_spec"]
    assert "20260101T000000Z" in timestamps


def test_listing_runs_includes_config(client: TestClient) -> None:
    resp = client.get("/api/runs")
    runs = resp.json()
    test_run = next(r for r in runs if r["spec"] == "test_spec")
    assert test_run["config"]["pop_size"] == 4
    assert test_run["config"]["seed"] == 99


# ---------------------------------------------------------------------------
# GET /api/runs/{spec}/{timestamp}/archive
# ---------------------------------------------------------------------------

def test_archive_endpoint_returns_parsed_json(client: TestClient) -> None:
    resp = client.get("/api/runs/test_spec/20260101T000000Z/archive")
    assert resp.status_code == 200
    data = resp.json()
    assert "entries" in data
    assert len(data["entries"]) == 1
    entry = data["entries"][0]
    assert entry["candidate_id"] == "test_cand_0000"
    assert entry["family_id"] == "compound_only"


def test_archive_endpoint_404_on_missing_run(client: TestClient) -> None:
    resp = client.get("/api/runs/nonexistent_spec/00000000T000000Z/archive")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/runs/{spec}/{timestamp}/candidates/{cand_id}/render
# ---------------------------------------------------------------------------

def test_render_endpoint_returns_png(client: TestClient) -> None:
    resp = client.get("/api/runs/test_spec/20260101T000000Z/candidates/test_cand_0000/render")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/png")
    # Check PNG magic bytes
    body = resp.content
    assert body[:8] == b'\x89PNG\r\n\x1a\n', "Response is not a valid PNG"


# ---------------------------------------------------------------------------
# GET /api/runs/{spec}/{timestamp}/candidates/{cand_id}/trajectory
# ---------------------------------------------------------------------------

def test_trajectory_endpoint_404s_when_missing(client: TestClient) -> None:
    resp = client.get(
        "/api/runs/test_spec/20260101T000000Z/candidates/test_cand_0000/trajectory"
    )
    assert resp.status_code == 404


def test_trajectory_endpoint_returns_rows_when_present(
    client: TestClient, run_dir: tuple[Path, Path]
) -> None:
    _, ts_dir = run_dir
    cand_dir = ts_dir / "candidates" / "test_cand_0000"
    csv_text = "load_step,output_x,output_y\n0,0.0,0.0\n1,0.001,0.005\n"
    (cand_dir / "nonlinear_trajectory.csv").write_text(csv_text, encoding="utf-8")

    resp = client.get(
        "/api/runs/test_spec/20260101T000000Z/candidates/test_cand_0000/trajectory"
    )
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 2
    assert rows[1]["output_y"] == pytest.approx(0.005)


# ---------------------------------------------------------------------------
# GET /api/runs/{spec}/{timestamp}/candidates/{cand_id}/metrics
# ---------------------------------------------------------------------------

def test_metrics_endpoint_returns_raw_and_composite(client: TestClient) -> None:
    resp = client.get(
        "/api/runs/test_spec/20260101T000000Z/candidates/test_cand_0000/metrics"
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "raw_metrics" in data
    assert "composite_objectives" in data
    assert data["composite_objectives"]["kinematic_quality"] == pytest.approx(0.42)


# ---------------------------------------------------------------------------
# GET / — index.html served
# ---------------------------------------------------------------------------

def test_index_returns_html(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    ct = resp.headers["content-type"]
    assert "text/html" in ct
    assert "Gen 3 Flexure Designer Viewer" in resp.text


# ---------------------------------------------------------------------------
# Real-archive smoke (skip gracefully if no archives on disk)
# ---------------------------------------------------------------------------

_REAL_GEN3_BASE = Path(__file__).resolve().parents[2] / "runs_gen3"


def _real_run_exists() -> bool:
    if not _REAL_GEN3_BASE.is_dir():
        return False
    for spec_dir in _REAL_GEN3_BASE.iterdir():
        if not spec_dir.is_dir():
            continue
        for ts_dir in spec_dir.iterdir():
            if ts_dir.is_dir() and (ts_dir / "archive.json").exists():
                return True
    return False


@pytest.fixture
def real_client() -> TestClient:
    from flexure_designer_gen3.server import app
    from fastapi.testclient import TestClient as TC
    return TC(app)


@pytest.mark.skipif(not _real_run_exists(), reason="No real runs_gen3 archives on disk")
def test_real_runs_listing_nonempty(real_client: TestClient) -> None:
    resp = real_client.get("/api/runs")
    assert resp.status_code == 200
    runs = resp.json()
    assert len(runs) > 0, "Expected at least one real run"


# ---------------------------------------------------------------------------
# POST /api/runs/.../verify archive update (portable lock)
# ---------------------------------------------------------------------------

def test_verify_on_demand_updates_archive(
    client: TestClient, run_dir: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive rewrite works where an open file cannot be replaced (Windows)."""
    import flexure_designer_gen3.nonlinear_verify as nv

    def fake_verify(entry, spec, *, run_dir, n_steps=None):
        return nv.VerificationResult(
            candidate_id=entry.candidate_id,
            source_verdict=entry.verdict,
            new_verdict=entry.verdict,
            nonlinear_source="verified",
            metrics={"nonlinear_test_metric": 1.0},
            finite_stroke_result=None,
            compile_mode="test",
            failure_reason="stubbed solver",
        )

    import flexure_designer_gen3.server as srv

    monkeypatch.setattr(nv, "_verify_single", fake_verify)
    monkeypatch.setattr(srv, "_load_spec_from_run", lambda run_path: None)
    _, ts_dir = run_dir
    resp = client.post("/api/runs/test_spec/20260101T000000Z/candidates/test_cand_0000/verify")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "failed"
    entry = json.loads((ts_dir / "archive.json").read_text(encoding="utf-8"))["entries"][0]
    assert entry["verdict"] == "LINEAR_EVALUATED"
    assert entry["raw_metrics"]["nonlinear_test_metric"] == 1.0
    assert entry["raw_metrics"]["nonlinear_failure_reason"] == "stubbed solver"
    assert entry["raw_metrics"]["output_y_mean"] == 0.005


def test_exclusive_lock_blocks_second_holder(tmp_path: Path) -> None:
    import threading

    from flexure_designer_gen3.server import _exclusive_lock

    lock_path = tmp_path / "archive.json.lock"
    order: list[str] = []
    holding = threading.Event()

    def second() -> None:
        holding.wait()
        with _exclusive_lock(lock_path):
            order.append("second")

    worker = threading.Thread(target=second)
    worker.start()
    with _exclusive_lock(lock_path):
        holding.set()
        worker.join(timeout=0.5)
        assert worker.is_alive(), "second holder entered while the lock was held"
        order.append("first")
    worker.join(timeout=30)
    assert order == ["first", "second"]
