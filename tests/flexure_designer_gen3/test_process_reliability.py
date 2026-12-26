"""Regression tests for subprocess lifecycle, worker dispatch and strict artifacts."""

import asyncio
import json
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from flexure_designer_gen3 import server
from flexure_designer_gen3.archive import ArchiveEntry, Verdict


def test_reap_driver_without_polling(tmp_path):
    registry = server.RunRegistry()
    log = (tmp_path / "driver.log").open("wb")
    proc = subprocess.Popen([sys.executable, "-c", "pass"], stdout=log)
    registry.register("example", "time", proc, tmp_path / "progress.json", log)
    deadline = time.monotonic() + 10
    while not log.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert log.closed
    assert proc.returncode == 0
    assert registry.get("example", "time") is None


@pytest.mark.parametrize(("exit_code", "report", "expected"), [
    (1, True, "failed"), (0, False, "failed"), (0, True, "done"),
    (3, True, "done"), (3, False, "failed"),
])
def test_generation_exit_persists(tmp_path, monkeypatch, exit_code, report, expected):
    monkeypatch.setattr(server, "GENERATE_RUNS_ROOT", tmp_path)
    directory = tmp_path / "ui_test"
    directory.mkdir()
    if report:
        (directory / "run_report.json").write_text('{"goal":"test"}')
    log = directory / "ui_run.log"
    log.write_bytes(b"a" * 100000 + "ä".encode())
    monkeypatch.setattr(server, "_LOG_LIMIT", 24000)
    proc = Mock()
    proc.wait.return_value = exit_code
    monkeypatch.setattr(server, "_GEN_ACTIVE_RUNS", {directory.name: proc})
    server._reap_generation(directory.name, proc, directory)
    assert not server._GEN_ACTIVE_RUNS
    assert log.stat().st_size == 24000
    for _ in range(2):
        result = server.generate_status(directory.name)
        assert result["state"] == expected
        assert result["log_tail"] == "a" * 1999 + "ä"
    assert server.generate_list_runs()["runs"][0]["state"] == expected
    assert server.generate_run_log(directory.name)["truncated"]


def _blocking_solver(body):
    target = Path(body["marker"])
    target.write_text(str(os.getpid()))
    deadline = time.monotonic() + 10
    while target.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    return {"ok": not target.exists()}


def test_health_responds_while_solver_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_solve_plate_ratio", _blocking_solver)
    marker = tmp_path / "worker"

    async def probe():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            work = asyncio.create_task(
                client.post("/api/builder/plate_ratio", json={"marker": str(marker)})
            )
            async with asyncio.timeout(30):
                while not marker.exists() and not work.done():
                    await asyncio.sleep(0.02)
                if work.done():
                    pytest.fail(f"worker returned early: {work.result()}")
                try:
                    assert int(marker.read_text()) != os.getpid()
                    assert (await client.get("/healthz")).status_code == 200
                finally:
                    marker.unlink()
                assert (await work).json() == {"ok": True}

    asyncio.run(probe())


def test_archive_entry_replaces_nonfinite_metrics():
    entry = ArchiveEntry("id", "family", Verdict.LINEAR_FAIL, {},
                         {"nested": [float("inf"), float("nan")]})
    assert json.loads(entry.to_json())["raw_metrics"]["nested"] == [None, None]


def test_concurrent_starts_launch_one_driver(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi import HTTPException

    monkeypatch.setattr(server, "_GEN3_BASE", tmp_path)
    monkeypatch.setattr(server, "_SPECS_DIR", tmp_path)
    monkeypatch.setattr(server, "_run_registry", server.RunRegistry())
    for spec in ("a", "b"):
        (tmp_path / f"{spec * 12}.json").write_text(json.dumps({"name": spec}))

    def launch(cmd, **kwargs):
        progress = Path(cmd[cmd.index("--progress-json") + 1])
        progress.write_text("{}")
        time.sleep(0.1)
        return Mock(poll=lambda: None)

    start = Barrier(2)
    popen = Mock(side_effect=launch)
    monkeypatch.setattr(server.subprocess, "Popen", popen)

    def request(spec):
        start.wait(timeout=5)
        try:
            server.start_run({"spec_hash": spec * 12})
        except HTTPException as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(request, ["a", "b"])) == [200, 409]
    assert popen.call_count == 1


def test_audit_uses_one_mm_for_unspecified_input():
    from flexure_designer_gen3.builder.audit import _declared_stroke_mm
    from flexure_designer_gen3.builder.composition import Anchor

    assert _declared_stroke_mm(Anchor("drive", "input", 0.0, 0.0)) == 1.0


@pytest.mark.parametrize("constrained", [False, True])
def test_completed_generation_without_verified_candidates(tmp_path, monkeypatch, constrained):
    """Run the real local driver with one offline proposal and inspect the saved report."""
    from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer, parse_flat_proposals

    from .builder.test_proposer import _make_compound_flat_proposal

    driver = Path(__file__).resolve().parents[2] / "scripts" / "run_tree_proposer.py"
    folder = tmp_path / "ui_proposal"
    monkeypatch.setattr(server, "GENERATE_RUNS_ROOT", tmp_path)
    proposals = parse_flat_proposals(json.dumps({"proposals": [_make_compound_flat_proposal()]}))
    monkeypatch.setattr(ClaudeCodeProposer, "propose", Mock(return_value=proposals))
    args = [
        str(driver), "--goal", "motion reducer", "--n", "1", "--rounds", "1",
        "--artifacts-dir", str(folder), "--proposer", "claudecli",
    ]
    if constrained:
        args += ["--envelope-width-mm", "5", "--envelope-height-mm", "5"]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    rc = runpy.run_path(str(driver))["main"]()
    assert rc == 3
    (folder / "ui_exit_code").write_text(str(rc), encoding="ascii")
    assert server.generate_status(folder.name)["state"] == "done"
    row, = server.generate_list_runs()["runs"]
    assert row["state"] == "done" and row["n_verified"] == 0
    assert len(server.generate_run_detail(folder.name)["candidates"]) == (0 if constrained else 1)
