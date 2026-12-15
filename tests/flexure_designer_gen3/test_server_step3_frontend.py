"""Day 95 Step 3 frontend tests.

Sanity-check that the extended index.html contains the key Day 95 Step 3
additions: the New Run panel, the Live Progress placeholder, and the polling
JS code. These tests do NOT invoke real driver subprocesses — they check
the HTML/JS surface only.

Also tests the new GET /api/runs/{spec}/{timestamp}/problem_spec endpoint
added in Step 3 to support the frontend's spec-loading path.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_client(monkeypatch, tmp_path):
    """Return a TestClient wired to a tmp_path runs_gen3 directory."""
    from flexure_designer_gen3 import server as srv_module
    monkeypatch.setattr(srv_module, "_GEN3_BASE", tmp_path / "runs_gen3")
    monkeypatch.setattr(srv_module, "_SPECS_DIR", tmp_path / "runs_gen3" / ".specs")
    from flexure_designer_gen3.server import app
    return TestClient(app)


def _make_run_dir(tmp_path: Path, spec: str = "test_spec", ts: str = "20260101T000000Z") -> Path:
    """Create a minimal run directory with archive.json + problem_spec.json."""
    run_dir = tmp_path / "runs_gen3" / spec / ts
    run_dir.mkdir(parents=True)
    # Minimal archive
    archive = {"entries": [], "run_dir": f"runs_gen3/{spec}/{ts}"}
    (run_dir / "archive.json").write_text(json.dumps(archive), encoding="utf-8")
    # Minimal problem_spec.json — shape matches real archives (see parallel_guide_v0_x)
    problem_spec = {
        "name": "test_spec",
        "domain_width_mm": 60.0,
        "domain_height_mm": 60.0,
        "plate_thickness_mm": 3.0,
        "material_name": "Al6061T6",
        "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 60.0, "y1": 6.0}],
        "passive_bodies": [
            {"name": "input", "region": {"x0": 25.0, "y0": 7.0, "x1": 35.0, "y1": 17.0}, "role": "input"},
            {"name": "output", "region": {"x0": 25.0, "y0": 50.0, "x1": 35.0, "y1": 60.0}, "role": "output"},
        ],
        "load_cases": [{"name": "prod", "forces": [["input", "y", 5.0]]}],
        "motion_targets": [{"target_mm": 0.5, "port": "output", "dof": "y", "band_pct": 10.0}],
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
        "parasitic_limits": [],
        "rigid_body_limits": [],
        "fabrication": {"min_feature_mm": 0.3, "min_gap_mm": 0.5, "process": "wire_edm"},
    }
    (run_dir / "problem_spec.json").write_text(json.dumps(problem_spec), encoding="utf-8")
    return run_dir


# ---------------------------------------------------------------------------
# Test: index.html contains New Run panel
# ---------------------------------------------------------------------------

def test_index_html_contains_new_run_panel(monkeypatch, tmp_path):
    """GET / must return HTML that includes the 'Run search' button text."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    # The New Run toggle button
    assert "New Run" in body, "Expected '+ New Run' button in index.html"
    # The Run search button inside the panel
    assert "Run search" in body, "Expected 'Run search' button in the new-run panel"
    # The progress panel placeholder
    assert "Live Run Progress" in body, "Expected 'Live Run Progress' heading in index.html"
    # The progress phase badge
    assert "progress-phase-badge" in body, "Expected progress phase badge element"


def test_index_html_polls_progress_endpoint(monkeypatch, tmp_path):
    """GET / must include JS that polls the /api/runs/…/progress endpoint."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    # Check that the polling logic references the progress endpoint
    assert "progress" in body, "Expected 'progress' referenced in JS polling code"
    # Check for setInterval (the polling mechanism)
    assert "setInterval" in body, "Expected setInterval in the JS polling code"
    # Check for the progress URL pattern
    assert "/api/runs/" in body, "Expected /api/runs/ in JS fetch calls"
    # Confirm the progress endpoint is referenced in a polling context
    progress_poll = re.search(r"setInterval.*progress", body, re.DOTALL)
    assert progress_poll is not None, (
        "Expected setInterval and 'progress' to appear together in the polling logic"
    )


def test_index_html_cancel_button_present(monkeypatch, tmp_path):
    """GET / must include the Cancel run button in the live progress view."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    assert "Cancel run" in body, "Expected 'Cancel run' button in live progress panel"


def test_index_html_reconnect_button_present(monkeypatch, tmp_path):
    """GET / must include the Reconnect button for poll-error recovery."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    assert "Reconnect" in body, "Expected 'Reconnect' button in index.html"


def test_index_html_phase_badge_styles(monkeypatch, tmp_path):
    """GET / must include CSS classes for all seven progress phases."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    for phase in ["phase-init", "phase-search", "phase-rerank", "phase-audit",
                  "phase-done", "phase-error", "phase-cancelled"]:
        assert phase in body, f"Expected CSS class '{phase}' in index.html"


def test_index_html_best_so_far_card(monkeypatch, tmp_path):
    """GET / must include the best-so-far card element."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/viewer")
    assert resp.status_code == 200
    body = resp.text
    assert "best-so-far-card" in body, "Expected best-so-far card in live progress panel"
    assert "Best so far" in body, "Expected 'Best so far' heading text"


# ---------------------------------------------------------------------------
# Test: GET /api/runs/{spec}/{timestamp}/problem_spec
# ---------------------------------------------------------------------------

def test_problem_spec_endpoint_returns_json(monkeypatch, tmp_path):
    """GET problem_spec returns the JSON from problem_spec.json."""
    _make_run_dir(tmp_path, spec="test_spec", ts="20260101T000000Z")
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/api/runs/test_spec/20260101T000000Z/problem_spec")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "test_spec"
    assert data["domain_width_mm"] == 60.0


def test_problem_spec_endpoint_404_missing_file(monkeypatch, tmp_path):
    """GET problem_spec returns 404 when problem_spec.json is absent."""
    run_dir = tmp_path / "runs_gen3" / "test_spec" / "20260101T000000Z"
    run_dir.mkdir(parents=True)
    (run_dir / "archive.json").write_text('{"entries":[]}', encoding="utf-8")
    # No problem_spec.json written
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/api/runs/test_spec/20260101T000000Z/problem_spec")
    assert resp.status_code == 404


def test_problem_spec_endpoint_404_unknown_run(monkeypatch, tmp_path):
    """GET problem_spec returns 404 for a run directory that doesn't exist."""
    client = _make_client(monkeypatch, tmp_path)
    resp = client.get("/api/runs/no_such_spec/20260101T999999Z/problem_spec")
    assert resp.status_code == 404


def test_problem_spec_used_in_synthesize_roundtrip(monkeypatch, tmp_path):
    """problem_spec.json -> synthesize -> hash -> GET /api/specs/{hash} roundtrip."""
    _make_run_dir(tmp_path, spec="test_spec", ts="20260101T000000Z")
    client = _make_client(monkeypatch, tmp_path)

    # Load the spec via the new endpoint
    spec_resp = client.get("/api/runs/test_spec/20260101T000000Z/problem_spec")
    assert spec_resp.status_code == 200
    spec_data = spec_resp.json()

    # Synthesize it
    synth_resp = client.post("/api/specs/synthesize", json={"spec": spec_data})
    assert synth_resp.status_code == 200
    synth = synth_resp.json()
    assert "hash" in synth
    h = synth["hash"]
    assert len(h) == 12

    # Retrieve it
    get_resp = client.get(f"/api/specs/{h}")
    assert get_resp.status_code == 200
    retrieved = get_resp.json()
    assert retrieved["name"] == "test_spec"
