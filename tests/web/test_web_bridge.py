"""The browser build's request bridge and patches, run on desktop CPython.

``flexure_web.patches.apply`` replaces functions process-wide (meshers, thread
pools, child-process solves), so each check runs in a fresh interpreter.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = r"""
import asyncio, json, sys
sys.path.insert(0, sys.argv[1])
from flexure_web import bridge

async def call(method, path, body=None):
    out = {"chunks": []}
    def emit(kind, value):
        if kind == "start":
            out["status"] = value["status"]
        elif kind == "chunk":
            out["chunks"].append(bytes(value).decode())
    async def install(name):
        raise AssertionError(f"unexpected install of {name}")
    data = json.dumps(body).encode() if body is not None else b""
    await bridge.handle(method, path, json.dumps([["content-type", "application/json"]]),
                        data, emit, install)
    return out["status"], "".join(out["chunks"])

async def main():
    project = json.load(open(sys.argv[2]))
    study = project["designs"][project["active"]]["data"]["forceStudy"]["indexer"]
    payload = {k: study[k] for k in ("brief", "geometry", "family")}
    results = {
        "library": await call("GET", "/api/library"),
        "beam": await call("POST", "/api/builder/indexer", payload),
        "plate": await call("POST", "/api/builder/indexer/plate", payload),
        "runs": await call("POST", "/api/runs", {}),
    }
    from flexure_designer import analysis
    from flexure_designer_gen3.builder import realized_mesh, stage_check
    from flexure_designer_gen3.builder import studio
    from flexure_web import mesher
    results["patched"] = [
        analysis._mesh_polygon_with_gmsh is mesher.mesh_polygon,
        realized_mesh._graded_mesh_once is mesher.graded_mesh_once,
        stage_check.isolated_check.__module__ == "flexure_web.patches",
        studio.bounded_evaluate.__module__ == "flexure_web.patches",
    ]
    # The server sends Freeform's plate solves to a child process; a worker has none.
    import os
    from flexure_designer_gen3 import server
    results["solver_in_process"] = (
        await server._run_solver(lambda: {"pid": os.getpid()}))["pid"] == os.getpid()
    print(json.dumps(results))

asyncio.run(main())
"""


def test_bridge_serves_the_app_with_the_browser_patches():
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(ROOT / "web" / "py"),
         str(ROOT / "examples" / "indexer-2-3mm-6061.flexure.json")],
        capture_output=True, text=True, timeout=600, check=False,
        # The example (3253 mm) fits the default limit since #86. The earlier limit stops
        # its check before meshing, which keeps this test short.
        env={**os.environ, "FLEXURE_PLATE_MAX_PERIMETER_MM": "2200"},
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    results = json.loads(proc.stdout.strip().splitlines()[-1])
    assert results["patched"] == [True, True, True, True]
    assert results["solver_in_process"]
    assert results["library"][0] == 200
    status, body = results["beam"]
    assert status == 200 and json.loads(body)["passed"]
    status, body = results["plate"]
    lines = [json.loads(line) for line in body.splitlines()]
    assert status == 200 and lines[0]["status"].startswith("Waiting")
    plate = lines[-1]["plate"]
    assert plate["source"] == "fresh" and not plate["resolved"] and not plate["finished"]
    assert "geometry limit" in plate["reason"] and "Browser mesh" in plate["reason"]
    status, body = results["runs"]
    assert status == 501 and "desktop" in json.loads(body)["detail"]
