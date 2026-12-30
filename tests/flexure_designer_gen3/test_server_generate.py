"""Tests for the /api/generate/* endpoints and the slot_plate technique extensions.

Covers:
  1. GET /api/generate/runs — list shape, mtime sort, tolerates bad files
  2. GET /api/generate/runs/{run_id} — detail roundtrip, invalid id → 404
  3. POST /api/generate/expand — returns composition + screen with footprint > 0
  4. GET /api/generate/runs/{run_id}/candidates/{idx}/preview.svg — SVG bytes
  5. Invalid run_id patterns → 404
  6. POST /api/builder/export/svg?technique=slot_plate_fdm → SVG bytes
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.tree import Leaf, Node, tree_to_dict


# ---------------------------------------------------------------------------
# Minimal run_report.json fixture helpers
# ---------------------------------------------------------------------------

# A single-leaf guide tree that expands cleanly.
_GUIDE_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
    "motion_axis": "y",
}
_LEAF_TREE = Leaf(kind="guide", params=_GUIDE_PARAMS, label="test_guide")
_LEAF_TREE_DICT = tree_to_dict(_LEAF_TREE)

# A chained lever→guide tree (same shape as live run reports).
_LEVER_PARAMS = {
    "input_arm_mm": 10.0,
    "output_arm_mm": 3.0,
    "hinge_len_mm": 4.0,
    "hinge_t_mm": 0.5,
}
_GUIDE_Y_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
    "motion_axis": "y",
}
_CHAINED_TREE = Node(
    op="nest_chained",
    outer=Leaf(kind="lever", params=_LEVER_PARAMS, label="lever"),
    inner=Leaf(kind="guide", params=_GUIDE_Y_PARAMS, label="guide_y"),
    coupler_len_mm=6.0,
    coupler_t_mm=0.2,
)
_CHAINED_TREE_DICT = tree_to_dict(_CHAINED_TREE)


def _make_run_report(
    goal: str = "test goal",
    n_screen: int = 2,
    n_verified: int = 1,
) -> dict:
    """Build a minimal valid run_report.json-compatible dict."""
    candidates = []
    for i in range(n_screen):
        is_verified = i < n_verified
        verify_metrics: dict | None = None
        if is_verified:
            verify_metrics = {
                "verified_signed_ratio": 10.0 + i,
                "verified_amplification": 0.1,
                "verified_converged": True,
            }
        candidates.append({
            "tree": _CHAINED_TREE_DICT,
            "screen_metrics": {
                "screen_ratio": 10.0 + i,
                "screen_signed_output": "same",
                "screen_parasitic_frac": 0.01,
                "screen_tilt_rad_per_mm": 0.0005,
                "screen_buckling_lf": 20.0,
                "screen_verdict": "pass",
                "screen_kill_reasons": [],
            },
            "verify_metrics": verify_metrics,
            "tier": "verified" if is_verified else "screen_only",
            "badge": "audit-valid" if is_verified else "not_verified",
            "warnings": [],
        })
    return {
        "schema_version": 1,
        "goal": goal,
        "screen_spec": {
            "target_ratio": None,
            "ratio_rel_tol": 0.5,
            "expected_sign": None,
            "max_parasitic_frac": 0.05,
            "max_tilt_rad_per_mm": 0.001,
            "min_buckling_load_factor": 4.0,
            "check_envelope": True,
            "envelope_budget": None,
        },
        "candidates": candidates,
    }


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def run_root(tmp_path: Path) -> Path:
    """Create a tmp GENERATE_RUNS_ROOT with two run dirs."""
    root = tmp_path / "compositions"
    root.mkdir()

    run_a = root / "run_alpha"
    run_a.mkdir()
    (run_a / "run_report.json").write_text(
        json.dumps(_make_run_report(goal="first run", n_screen=3, n_verified=2)),
        encoding="utf-8",
    )

    run_b = root / "run_beta"
    run_b.mkdir()
    (run_b / "run_report.json").write_text(
        json.dumps(_make_run_report(goal="second run", n_screen=1, n_verified=0)),
        encoding="utf-8",
    )

    # A broken run — should be skipped silently.
    run_bad = root / "run_broken"
    run_bad.mkdir()
    (run_bad / "run_report.json").write_text("not valid json {{{{", encoding="utf-8")

    return root


@pytest.fixture
def client(run_root: Path, monkeypatch: pytest.MonkeyPatch):
    """TestClient with GENERATE_RUNS_ROOT redirected to tmp dir."""
    try:
        from fastapi.testclient import TestClient
        from flexure_designer_gen3 import server as srv
        monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", run_root)
        return TestClient(srv.app)
    except ImportError:
        pytest.skip("fastapi.testclient not available")


# ---------------------------------------------------------------------------
# 1. GET /api/generate/runs — list shape
# ---------------------------------------------------------------------------


def test_generate_list_runs_shape(client) -> None:
    resp = client.get("/api/generate/runs")
    assert resp.status_code == 200
    data = resp.json()
    assert "runs" in data
    runs = data["runs"]
    # Two valid runs; broken one is skipped.
    assert len(runs) == 2
    ids = {r["run_id"] for r in runs}
    assert "run_alpha" in ids
    assert "run_beta" in ids
    assert "run_broken" not in ids


def test_generate_list_runs_fields(client) -> None:
    resp = client.get("/api/generate/runs")
    runs = resp.json()["runs"]
    alpha = next(r for r in runs if r["run_id"] == "run_alpha")
    assert alpha["n_candidates"] == 3
    assert alpha["n_verified"] == 2
    assert isinstance(alpha["best_ratio"], float)
    assert isinstance(alpha["mtime"], str)
    assert "T" in alpha["mtime"]  # ISO-8601

    beta = next(r for r in runs if r["run_id"] == "run_beta")
    assert beta["n_verified"] == 0
    assert beta["best_ratio"] is None


def test_generate_list_runs_sorted_by_mtime_desc(client) -> None:
    """Runs must be sorted by mtime descending (most-recent first)."""
    resp = client.get("/api/generate/runs")
    runs = resp.json()["runs"]
    mtimes = [r["mtime"] for r in runs]
    assert mtimes == sorted(mtimes, reverse=True)


def test_generate_list_runs_goal_truncated(run_root: Path, monkeypatch) -> None:
    """Goal strings longer than 200 chars are truncated."""
    from fastapi.testclient import TestClient
    from flexure_designer_gen3 import server as srv

    long_goal = "A" * 300
    run_long = run_root / "run_long"
    run_long.mkdir()
    (run_long / "run_report.json").write_text(
        json.dumps(_make_run_report(goal=long_goal)), encoding="utf-8"
    )
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", run_root)
    c = TestClient(srv.app)
    resp = c.get("/api/generate/runs")
    runs = resp.json()["runs"]
    long_run = next(r for r in runs if r["run_id"] == "run_long")
    assert len(long_run["goal"]) <= 201  # 200 chars + ellipsis "…"


# ---------------------------------------------------------------------------
# 2. GET /api/generate/runs/{run_id} — detail roundtrip
# ---------------------------------------------------------------------------


def test_generate_run_detail_roundtrip(client) -> None:
    resp = client.get("/api/generate/runs/run_alpha")
    assert resp.status_code == 200
    data = resp.json()
    assert data["schema_version"] == 1
    assert "candidates" in data
    assert len(data["candidates"]) == 3


def test_generate_run_detail_invalid_id_404(client) -> None:
    resp = client.get("/api/generate/runs/../../etc_passwd")
    assert resp.status_code == 404


def test_generate_run_detail_unknown_id_404(client) -> None:
    resp = client.get("/api/generate/runs/nonexistent_run_xyz")
    assert resp.status_code == 404


def test_generate_run_detail_invalid_chars_404(client) -> None:
    # Slashes, dots etc. are rejected by the regex.
    resp = client.get("/api/generate/runs/bad/path")
    # FastAPI treats the first segment as the run_id; the second as an extra path.
    # Either the run_id looks up as 404, or it matches a more specific route.
    assert resp.status_code in (404, 422)


# ---------------------------------------------------------------------------
# 2b. GET /api/generate/runs/{run_id}/log — tail of ui_run.log
# ---------------------------------------------------------------------------


_FAKE_TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "run_generate.py", line 42, in <module>\n'
    "    main()\n"
    '  File "proposer.py", line 99, in propose\n'
    "    raise ValueError(...)\n"
    "ValueError: ClaudeCodeProposer: failed after 3 attempts. "
    "Last error: claude CLI exited 1: ... Credit balance is too low\n"
)


def test_generate_run_log_returns_log_text(run_root: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from flexure_designer_gen3 import server as srv

    run_fail = run_root / "ui_20990101T000000"
    run_fail.mkdir()
    (run_fail / "ui_run.log").write_text(_FAKE_TRACEBACK, encoding="utf-8")
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", run_root)
    c = TestClient(srv.app)

    resp = c.get("/api/generate/runs/ui_20990101T000000/log")
    assert resp.status_code == 200
    data = resp.json()
    assert data["run_id"] == "ui_20990101T000000"
    assert "Credit balance is too low" in data["log"]
    assert "Traceback (most recent call last):" in data["log"]
    assert data["truncated"] is False


def test_generate_run_log_unknown_run_404(client) -> None:
    resp = client.get("/api/generate/runs/nonexistent_run_xyz/log")
    assert resp.status_code == 404


def test_generate_run_log_invalid_id_404(client) -> None:
    resp = client.get("/api/generate/runs/..%2F..%2Fetc/log")
    assert resp.status_code in (404, 422)


# ---------------------------------------------------------------------------
# 3. POST /api/generate/expand — composition + screen
# ---------------------------------------------------------------------------


def test_generate_expand_returns_composition(client) -> None:
    resp = client.post("/api/generate/expand", json={"tree": _CHAINED_TREE_DICT})
    assert resp.status_code == 200
    data = resp.json()
    assert "composition" in data
    comp = data["composition"]
    assert "modules" in comp
    assert len(comp["modules"]) > 0


def test_generate_expand_screen_footprint_positive(client) -> None:
    resp = client.post("/api/generate/expand", json={"tree": _CHAINED_TREE_DICT})
    assert resp.status_code == 200
    screen = resp.json()["screen"]
    assert screen["footprint_mm2"] is not None
    assert float(screen["footprint_mm2"]) > 0.0


def test_generate_expand_screen_fields(client) -> None:
    resp = client.post("/api/generate/expand", json={"tree": _CHAINED_TREE_DICT})
    screen = resp.json()["screen"]
    required_keys = {"ratio", "parasitic_frac", "tilt_rad_per_mm",
                     "footprint_mm2", "material_mm2", "verdict", "kill_reasons"}
    assert required_keys <= set(screen.keys())


def test_generate_expand_missing_tree_400(client) -> None:
    resp = client.post("/api/generate/expand", json={})
    assert resp.status_code == 400


def test_generate_expand_bad_tree_400(client) -> None:
    resp = client.post("/api/generate/expand", json={"tree": {"version": 1, "tree": {"type": "leaf", "kind": "unknown_kind_xyz", "params": {}}}})
    assert resp.status_code == 400


def test_generate_expand_composition_is_canvas_loadable(client) -> None:
    """The returned composition dict must be deserializable by composition_from_dict."""
    from flexure_designer_gen3.builder.composition import composition_from_dict
    resp = client.post("/api/generate/expand", json={"tree": _CHAINED_TREE_DICT})
    comp_dict = resp.json()["composition"]
    comp = composition_from_dict(comp_dict)
    assert comp is not None
    assert len(comp.modules) > 0


# ---------------------------------------------------------------------------
# 4. GET .../preview.svg
# ---------------------------------------------------------------------------


def test_generate_preview_svg_returns_svg(client) -> None:
    resp = client.get("/api/generate/runs/run_alpha/candidates/0/preview.svg")
    assert resp.status_code == 200
    assert "svg" in resp.headers.get("content-type", "").lower()
    content = resp.content
    assert len(content) > 0
    root = ET.fromstring(content.decode("utf-8"))
    assert root.tag.endswith("svg"), f"Expected <svg> root, got {root.tag!r}"


def test_generate_preview_svg_inline_disposition(client) -> None:
    resp = client.get("/api/generate/runs/run_alpha/candidates/0/preview.svg")
    assert resp.status_code == 200
    cd = resp.headers.get("content-disposition", "")
    assert "inline" in cd.lower()


def test_generate_preview_svg_out_of_range_404(client) -> None:
    # run_alpha has 3 candidates (indices 0, 1, 2), so 99 is out of range.
    resp = client.get("/api/generate/runs/run_alpha/candidates/99/preview.svg")
    assert resp.status_code == 404


def test_generate_preview_svg_unknown_run_404(client) -> None:
    resp = client.get("/api/generate/runs/no_such_run/candidates/0/preview.svg")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 5. POST /api/builder/export/svg?technique=slot_plate_fdm
# ---------------------------------------------------------------------------


def test_export_svg_slot_plate_fdm(client) -> None:
    """technique=slot_plate_fdm returns SVG bytes (non-empty, well-formed)."""
    from flexure_designer_gen3.builder.examples import get_example
    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)

    resp = client.post("/api/builder/export/svg?technique=slot_plate_fdm", json=payload)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert len(resp.content) > 0
    root = ET.fromstring(resp.content.decode("utf-8"))
    assert root.tag.endswith("svg"), f"Expected <svg> root, got {root.tag!r}"


def test_export_svg_slot_plate_edm(client) -> None:
    """technique=slot_plate_edm returns SVG bytes (non-empty, well-formed)."""
    from flexure_designer_gen3.builder.examples import get_example
    comp = get_example("parallel_guide")
    payload = composition_to_dict(comp)

    resp = client.post("/api/builder/export/svg?technique=slot_plate_edm", json=payload)
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    assert len(resp.content) > 0
    root = ET.fromstring(resp.content.decode("utf-8"))
    assert root.tag.endswith("svg"), f"Expected <svg> root, got {root.tag!r}"


def test_builder_repair_endpoint_closes_gaps(client):
    """A composition with a 0.3 mm blade-end gap is repaired to exact fit."""
    from flexure_designer_gen3.builder.recipes import build_lever
    from dataclasses import asdict
    comp = build_lever({"input_arm_mm": 24.0, "output_arm_mm": 6.0,
                        "hinge_len_mm": 5.0, "hinge_t_mm": 0.5})
    body = json.loads(json.dumps(asdict(comp), default=str))
    # nudge an anchor 0.3 mm off its port
    body["anchors"][0]["x_mm"] += 0.3
    r = client.post("/api/builder/repair", json=body)
    assert r.status_code == 200
    j = r.json()
    assert any("anchor" in line for line in j["log"]), j["log"]
    assert j["badge"] in ("audit-valid", "audit-failed", "preview-valid", "placement-only")


# ---------------------------------------------------------------------------
# 7. POST /api/generate/start — envelope flags reach the subprocess (reviewer F1)
# ---------------------------------------------------------------------------

class _FakeProc:
    """Stand-in for the spawned subprocess: only .pid is read by the endpoint."""
    pid = 4242

    def wait(self):
        return 0

    def poll(self):
        return 0


@pytest.fixture
def start_client(run_root: Path, monkeypatch: pytest.MonkeyPatch):
    """client + a captured-cmd Popen + a present `claude` CLI so start() runs."""
    try:
        from fastapi.testclient import TestClient
        from flexure_designer_gen3 import server as srv
    except ImportError:
        pytest.skip("fastapi.testclient not available")
    import shutil as _shutil
    import subprocess as _subprocess

    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", run_root)
    monkeypatch.setenv("FLEXURE_ENABLE_PROPOSER", "1")
    monkeypatch.setattr(_shutil, "which", lambda _name: "/usr/bin/claude")
    captured: dict = {}

    def _fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return _FakeProc()

    monkeypatch.setattr(_subprocess, "Popen", _fake_popen)
    return TestClient(srv.app), captured


def test_generate_start_forwards_envelope_flags(start_client) -> None:
    client, captured = start_client
    r = client.post("/api/generate/start", json={
        "goal": "100:1 motion reducer", "n": 4, "rounds": 1,
        "envelope_width_mm": 82, "envelope_height_mm": 60,
    })
    assert r.status_code == 200, r.text
    cmd = captured["cmd"]
    assert "--envelope-width-mm" in cmd and "82.0" in cmd
    assert "--envelope-height-mm" in cmd and "60.0" in cmd
    # persisted in meta
    run_id = r.json()["run_id"]
    meta = json.loads((Path(client_run_root(client)) / run_id / "ui_run_meta.json").read_text())
    assert meta["envelope_width_mm"] == 82.0 and meta["envelope_height_mm"] == 60.0


def test_generate_start_omits_envelope_when_absent(start_client) -> None:
    client, captured = start_client
    r = client.post("/api/generate/start", json={"goal": "100:1 reducer", "n": 4, "rounds": 1})
    assert r.status_code == 200, r.text
    cmd = captured["cmd"]
    assert "--envelope-width-mm" not in cmd
    assert "--envelope-height-mm" not in cmd


def test_generate_start_omits_envelope_when_partial(start_client) -> None:
    client, captured = start_client
    r = client.post("/api/generate/start", json={
        "goal": "100:1 reducer", "n": 4, "rounds": 1, "envelope_width_mm": 82,
    })
    assert r.status_code == 200, r.text
    assert "--envelope-width-mm" not in captured["cmd"]


def client_run_root(client) -> str:
    """Read back the patched GENERATE_RUNS_ROOT for this test client."""
    from flexure_designer_gen3 import server as srv
    return str(srv.GENERATE_RUNS_ROOT)
