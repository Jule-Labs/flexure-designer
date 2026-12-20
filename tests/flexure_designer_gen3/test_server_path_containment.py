"""Paths built from request data must stay inside their folder (#92, #93).

GET /static/{path} must not return files outside the static folder, and
POST /api/runs must not create run folders or read spec files outside
runs_gen3/. Each case covers `..` parts, absolute paths and symlinks.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as exc:  # Windows without symlink rights
        pytest.skip(f"symlinks not available: {exc}")


# ---------------------------------------------------------------------------
# #92: GET /static
# ---------------------------------------------------------------------------

@pytest.fixture
def static_dir(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "pkg" / "static"
    root.mkdir(parents=True)
    (root / "app.js").write_text("ok", encoding="utf-8")
    (tmp_path / "pkg" / "secret.txt").write_text("TOP-SECRET-CONTENT", encoding="utf-8")
    monkeypatch.setattr(srv, "_STATIC_DIR", root)
    return root


def test_static_serves_file_inside_folder(static_dir):
    resp = TestClient(srv.app).get("/static/app.js")
    assert resp.status_code == 200
    assert resp.text == "ok"


def test_static_rejects_dotdot_over_http(static_dir):
    # %2F keeps the client from folding the `..` away; the server decodes it.
    resp = TestClient(srv.app).get("/static/..%2Fsecret.txt")
    assert resp.status_code == 404
    assert "TOP-SECRET-CONTENT" not in resp.text


def test_static_rejects_package_source_over_http():
    # The case from the issue: static/../server.py exists in the real package.
    assert (srv._STATIC_DIR / ".." / "server.py").is_file()
    resp = TestClient(srv.app).get("/static/..%2Fserver.py")
    assert resp.status_code == 404


def test_static_rejects_dotdot(static_dir):
    with pytest.raises(HTTPException) as exc:
        srv.get_static("../secret.txt")
    assert exc.value.status_code == 404


def test_static_rejects_absolute_path(static_dir):
    outside = static_dir.parent / "secret.txt"
    with pytest.raises(HTTPException) as exc:
        srv.get_static(str(outside.resolve()))
    assert exc.value.status_code == 404


def test_static_rejects_symlink_escape(static_dir):
    _symlink_or_skip(static_dir / "link.txt", static_dir.parent / "secret.txt")
    with pytest.raises(HTTPException) as exc:
        srv.get_static("link.txt")
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Same join in the run and candidate lookups (#92)
# ---------------------------------------------------------------------------

@pytest.fixture
def runs(tmp_path: Path, monkeypatch):
    gen3_base = tmp_path / "root" / "runs_gen3"
    specs_dir = gen3_base / ".specs"
    specs_dir.mkdir(parents=True)
    monkeypatch.setattr(srv, "_GEN3_BASE", gen3_base)
    monkeypatch.setattr(srv, "_SPECS_DIR", specs_dir)
    srv._run_registry._active.clear()
    yield gen3_base, specs_dir
    for key in list(srv._run_registry._active):
        srv._run_registry.remove(*key)  # closes driver.log (Windows cleanup)


def test_run_dir_rejects_dotdot(runs, tmp_path):
    (tmp_path / "root" / "elsewhere").mkdir()
    with pytest.raises(HTTPException) as exc:
        srv._run_dir("..", "elsewhere")
    assert exc.value.status_code == 404


def test_candidate_dir_rejects_dotdot(runs):
    gen3_base, _ = runs
    run_path = gen3_base / "spec_a" / "20260101T000000Z"
    (run_path / "candidates").mkdir(parents=True)
    (run_path / "other").mkdir()
    with pytest.raises(HTTPException) as exc:
        srv._candidate_dir(run_path, "../other")
    assert exc.value.status_code == 404


def test_candidate_dir_accepts_normal_id(runs):
    gen3_base, _ = runs
    run_path = gen3_base / "spec_a" / "20260101T000000Z"
    (run_path / "candidates" / "cand_0001").mkdir(parents=True)
    assert srv._candidate_dir(run_path, "cand_0001").is_dir()


# ---------------------------------------------------------------------------
# #93: POST /api/runs
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_popen(monkeypatch):
    mock = MagicMock()
    mock.return_value.pid = 12345
    mock.return_value.poll.return_value = None
    mock.return_value.returncode = None
    monkeypatch.setattr("subprocess.Popen", mock)
    return mock


def _store_spec(specs_dir: Path, spec_hash: str, name) -> None:
    (specs_dir / f"{spec_hash}.json").write_text(
        json.dumps({"name": name}), encoding="utf-8")


def _tree(root: Path) -> set[Path]:
    return {p for p in root.rglob("*")}


@pytest.mark.parametrize("bad_name", [
    "../../escape",
    "../escape",
    "..",
    ".",
    ".specs",
    "a/b",
    "a\\b",
    "",
])
def test_start_run_rejects_unsafe_spec_name(runs, tmp_path, mock_popen, bad_name):
    gen3_base, specs_dir = runs
    _store_spec(specs_dir, "abcdef012345", bad_name)
    before = _tree(tmp_path)

    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": "abcdef012345"})

    assert resp.status_code == 400, resp.text
    assert "name" in resp.json()["detail"]
    assert _tree(tmp_path) == before, "no folder or file may be created"
    mock_popen.assert_not_called()


def test_start_run_rejects_absolute_spec_name(runs, tmp_path, mock_popen):
    _, specs_dir = runs
    target = tmp_path / "abs_target"
    _store_spec(specs_dir, "abcdef012345", str(target))

    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": "abcdef012345"})

    assert resp.status_code == 400, resp.text
    assert not target.exists()
    mock_popen.assert_not_called()


def test_start_run_rejects_non_string_spec_name(runs, mock_popen):
    _, specs_dir = runs
    _store_spec(specs_dir, "abcdef012345", ["x"])
    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": "abcdef012345"})
    assert resp.status_code == 400, resp.text
    mock_popen.assert_not_called()


def test_start_run_rejects_symlinked_spec_folder(runs, tmp_path, mock_popen):
    gen3_base, specs_dir = runs
    outside = tmp_path / "outside"
    outside.mkdir()
    _symlink_or_skip(gen3_base / "linked", outside)
    _store_spec(specs_dir, "abcdef012345", "linked")

    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": "abcdef012345"})

    assert resp.status_code == 400, resp.text
    assert list(outside.iterdir()) == []
    mock_popen.assert_not_called()


@pytest.mark.parametrize("bad_hash", ["../outside", "../../root/outside", "a/b"])
def test_start_run_rejects_spec_hash_outside_specs(runs, tmp_path, mock_popen, bad_hash):
    gen3_base, specs_dir = runs
    # Plant valid spec JSON at the places these hashes would reach.
    for target in (gen3_base / "outside.json", tmp_path / "root" / "outside.json"):
        target.write_text(json.dumps({"name": "planted"}), encoding="utf-8")
    before = _tree(tmp_path)

    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": bad_hash})

    assert resp.status_code == 400, resp.text
    assert "spec_hash" in resp.json()["detail"]
    assert _tree(tmp_path) == before
    mock_popen.assert_not_called()


def test_get_spec_rejects_hash_outside_specs(runs):
    gen3_base, _ = runs
    (gen3_base / "outside.json").write_text(json.dumps({"name": "x"}), encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        srv.get_spec("../outside")
    assert exc.value.status_code == 400


def test_start_run_accepts_normal_spec_name(runs, mock_popen, monkeypatch):
    gen3_base, specs_dir = runs
    _store_spec(specs_dir, "abcdef012345", "parallel_guide-1")
    # The mocked driver never writes progress.json; skip the 10 s wait.
    real_open = Path.open

    def fake_open(self, mode="r", *args, **kwargs):
        handle = real_open(self, mode, *args, **kwargs)
        if self.name == "driver.log":
            (self.parent / "progress.json").write_text("{}", encoding="utf-8")
        return handle

    monkeypatch.setattr(Path, "open", fake_open)
    resp = TestClient(srv.app).post("/api/runs", json={"spec_hash": "abcdef012345"})

    assert resp.status_code == 200, resp.text
    spec, timestamp = resp.json()["run_id"].split("/")
    assert spec == "parallel_guide-1"
    assert (gen3_base / spec / timestamp / "driver.log").exists()
