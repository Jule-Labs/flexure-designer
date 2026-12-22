"""Request ids on the legacy server must stay inside their folder.

``GET /api/runs/{id}`` and ``GET /api/gen3/archives/{ts}`` take one path
segment. ``%2E%2E`` is not folded by the client; the server decodes it to
``..``. A plain id is rejected when it is empty, ``.``, ``..``, or contains
``/`` or ``\\``. The resolved path must stay inside the runs or archive
directory, and download names are fixed.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import flexure_designer.server as srv
import flexure_designer.server_gen3 as gen3

_RUN_FILES = [
    ("/svg", "candidate.svg", "PARENT-SVG"),
    ("/initial.svg", "initial.svg", "PARENT-INITIAL"),
    ("/stl", "candidate.stl", "PARENT-STL"),
    ("/dxf", "candidate.dxf", "PARENT-DXF"),
    ("/deformation", "deformation.json", "PARENT-DEFORM"),
    ("/heatmap", "heatmap.svg", "PARENT-HEAT"),
]


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks not available: {exc}")


def _raise_on_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``loop`` fail to resolve as a self-referential symlink does on Python 3.12.

    Python 3.13 does not raise there, so the exception is simulated.
    """
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "loop":
            raise RuntimeError(f"Symlink loop from {str(self)!r}")
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)


@pytest.fixture
def client():
    with TestClient(srv.app) as c:
        yield c


@pytest.fixture
def runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "runs"
    root.mkdir()
    monkeypatch.setattr(srv, "_runs_base", lambda: root)
    return root


@pytest.fixture
def archives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "runs_gen3" / "wli_v0"
    root.mkdir(parents=True)
    monkeypatch.setattr(gen3, "_GEN3_BASE", root)
    return root


@pytest.mark.parametrize("suffix,filename,marker", _RUN_FILES)
def test_run_file_encoded_dotdot_stays_inside(runs, client, suffix, filename, marker):
    (runs.parent / filename).write_text(marker, encoding="utf-8")
    resp = client.get(f"/api/runs/%2E%2E{suffix}")
    assert resp.status_code == 404
    assert marker not in resp.text


def test_run_status_encoded_dotdot_stays_inside(runs, client):
    (runs.parent / "progress.json").write_text(
        '{"status":"done","marker":"PARENT-PROGRESS"}', encoding="utf-8"
    )
    resp = client.get("/api/runs/%2E%2E")
    assert resp.status_code == 404
    assert "PARENT-PROGRESS" not in resp.text


def test_run_status_encoded_dotdot_without_progress_is_404(runs, client):
    # The parent directory exists. Before the guard this answered "running".
    assert runs.parent.is_dir()
    assert not (runs.parent / "progress.json").exists()
    resp = client.get("/api/runs/%2E%2E")
    assert resp.status_code == 404


def test_run_status_encoded_dot_is_not_the_runs_directory(runs, client):
    (runs / "progress.json").write_text(
        '{"status":"done","marker":"RUNS-ROOT"}', encoding="utf-8"
    )
    resp = client.get("/api/runs/%2E")
    assert resp.status_code == 404
    assert "RUNS-ROOT" not in resp.text


def test_run_symlink_stays_inside(runs, client):
    outside = runs.parent / "outside"
    outside.mkdir()
    (outside / "candidate.svg").write_text("OUTSIDE-SVG", encoding="utf-8")
    (outside / "progress.json").write_text(
        '{"status":"done","marker":"OUTSIDE-PROGRESS"}', encoding="utf-8"
    )
    _symlink_or_skip(runs / "link", outside)

    svg = client.get("/api/runs/link/svg")
    assert svg.status_code == 404
    assert "OUTSIDE-SVG" not in svg.text
    status = client.get("/api/runs/link")
    assert status.status_code == 404
    assert "OUTSIDE-PROGRESS" not in status.text


def test_run_symlink_loop_is_404(runs, client, monkeypatch):
    _raise_on_loop(monkeypatch)
    resp = client.get("/api/runs/loop")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Run not found: loop"


@pytest.mark.parametrize("run_id", ["", ".", "..", "a/b", "a\\b"])
def test_unsafe_run_id_rejected(runs, run_id):
    target = (runs / run_id) if run_id else runs
    target.mkdir(parents=True, exist_ok=True)
    (target / "progress.json").write_text(
        '{"status":"done","marker":"LEAK"}', encoding="utf-8"
    )
    with pytest.raises(HTTPException) as exc:
        srv.get_run_status(run_id)
    assert exc.value.status_code == 404


def test_plain_run_id_still_serves_files(runs, client):
    run = runs / "abcd1234"
    run.mkdir()
    (run / "progress.json").write_text(
        '{"status":"done","best_score_per_gen":[]}', encoding="utf-8"
    )
    (run / "candidate.svg").write_text("<svg>ok</svg>", encoding="utf-8")
    (run / "candidate.stl").write_bytes(b"solid")
    (run / "candidate.dxf").write_text("dxf", encoding="utf-8")

    assert client.get("/api/runs/abcd1234").status_code == 200
    assert client.get("/api/runs/abcd1234/svg").text == "<svg>ok</svg>"
    stl = client.get("/api/runs/abcd1234/stl")
    assert stl.status_code == 200
    assert stl.content == b"solid"
    assert stl.headers["content-disposition"] == 'attachment; filename="flexure.stl"'
    dxf = client.get("/api/runs/abcd1234/dxf")
    assert dxf.status_code == 200
    assert dxf.headers["content-disposition"] == 'attachment; filename="flexure.dxf"'


def test_archive_encoded_dotdot_stays_inside(archives, client):
    parent = archives.parent
    (parent / "config.json").write_text('{"seed":"PARENT-CONFIG"}', encoding="utf-8")
    (parent / "finite_stroke_rerank.json").write_text(
        '{"ranked":[{"candidate_id":"cand_0001"}]}', encoding="utf-8"
    )
    (parent / "gate1_evaluation.json").write_text('{"marker":"PARENT-GATE"}', encoding="utf-8")
    resp = client.get("/api/gen3/archives/%2E%2E")
    assert resp.status_code == 404
    assert "PARENT-CONFIG" not in resp.text
    assert "cand_0001" not in resp.text
    assert "PARENT-GATE" not in resp.text


def test_archive_candidate_encoded_dotdot_stays_inside(archives, client):
    cand = archives.parent / "candidates" / "cand_0001"
    cand.mkdir(parents=True)
    (cand / "architecture.json").write_text('{"marker":"PARENT-ARCH"}', encoding="utf-8")
    resp = client.get("/api/gen3/archives/%2E%2E/candidates/cand_0001")
    assert resp.status_code == 404
    assert "PARENT-ARCH" not in resp.text


def test_candidate_id_encoded_dotdot_stays_in_candidates(archives, client):
    ts = "20260101T000000Z"
    archive = archives / ts
    (archive / "candidates").mkdir(parents=True)
    (archive / "architecture.json").write_text('{"marker":"ARCHIVE-ROOT"}', encoding="utf-8")
    resp = client.get(f"/api/gen3/archives/{ts}/candidates/%2E%2E")
    assert resp.status_code == 404
    assert "ARCHIVE-ROOT" not in resp.text


def test_archive_symlink_stays_inside(archives, client):
    outside = archives.parent / "outside"
    outside.mkdir()
    (outside / "config.json").write_text('{"seed":"OUTSIDE-CONFIG"}', encoding="utf-8")
    _symlink_or_skip(archives / "link", outside)
    resp = client.get("/api/gen3/archives/link")
    assert resp.status_code == 404
    assert "OUTSIDE-CONFIG" not in resp.text


def test_archive_symlink_loop_is_404(archives, client, monkeypatch):
    _raise_on_loop(monkeypatch)
    resp = client.get("/api/gen3/archives/loop")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Archive not found: loop"


@pytest.mark.parametrize("ts", ["", ".", "..", "a/b", "a\\b"])
def test_unsafe_archive_id_rejected(archives, ts):
    target = (archives / ts) if ts else archives
    target.mkdir(parents=True, exist_ok=True)
    (target / "config.json").write_text('{"seed":"LEAK"}', encoding="utf-8")
    with pytest.raises(HTTPException) as exc:
        gen3.archive_detail(ts)
    assert exc.value.status_code == 404


def test_plain_archive_id_still_served(archives, client):
    ts = "20260101T000000Z"
    archive = archives / ts
    archive.mkdir()
    (archive / "config.json").write_text('{"seed":7}', encoding="utf-8")
    resp = client.get(f"/api/gen3/archives/{ts}")
    assert resp.status_code == 200
    assert resp.json()["timestamp"] == ts
    assert resp.json()["config"]["seed"] == 7


def test_plain_candidate_still_served(archives, client):
    ts = "20260101T000000Z"
    cand = archives / ts / "candidates" / "cand_0001"
    cand.mkdir(parents=True)
    (cand / "architecture.json").write_text('{"family":"guide"}', encoding="utf-8")
    resp = client.get(f"/api/gen3/archives/{ts}/candidates/cand_0001")
    assert resp.status_code == 200
    assert resp.json()["candidate_id"] == "cand_0001"
    assert resp.json()["architecture"]["family"] == "guide"
