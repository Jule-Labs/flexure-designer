"""Browser plate results outside the indexer are provisional and release no verified files.

The sequence from the review of #62: in the browser build, verify a Point design whose
full check passes, then export it. The scorecard is the Studio route tests' passing
stand-in, so this tests the release logic independently of the mesher. The Freeform
tuned-plate drawing is released on a plate check as well, so it follows the same rule.

``flexure_web.patches.apply`` replaces functions process-wide, so the bridge runs in a
fresh interpreter (see test_web_bridge.py).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = r"""
import asyncio, json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from flexure_web import bridge
bridge.app()
from flexure_designer_gen3 import server, studio_routes
from flexure_designer_gen3.builder import realized_fea, stage_check, studio
from tests.flexure_designer_gen3.builder.test_studio_routes import PAYLOAD, _card

async def call(path, body):
    out = {"chunks": []}
    def emit(kind, value):
        if kind == "start":
            out["status"] = value["status"]
        elif kind == "chunk":
            out["chunks"].append(bytes(value))
    async def install(name):
        raise AssertionError(f"unexpected install of {name}")
    await bridge.handle("POST", path, json.dumps([["content-type", "application/json"]]),
                        json.dumps(body).encode(), emit, install)
    data = b"".join(out["chunks"])
    try:
        return out["status"], json.loads(data)
    except ValueError:  # a released drawing
        return out["status"], {"file": data[:40].decode("latin-1")}

KEYS = ("status", "verified", "provisional", "mesher", "evidence", "label", "notes")

async def main():
    out = {}
    studio.bounded_evaluate = lambda *a, **kw: _card()
    status, candidate = await call("/api/studio/verify", PAYLOAD)
    out["verify"] = [status, {k: candidate.get(k) for k in KEYS}]
    out["scorecard"] = {k: candidate["scorecard"].get(k) for k in ("provisional", "mesher")}
    out["cached_for_export"] = len(studio_routes._plates)
    for fmt in ("dxf", "svg"):
        out[fmt] = await call("/api/studio/export/" + fmt, PAYLOAD)
    # Without the bridge's refusal the route itself still has no plate to export.
    refused, bridge.DESKTOP_PROOF = bridge.DESKTOP_PROOF, {}
    out["dxf_route"] = await call("/api/studio/export/dxf", PAYLOAD)
    bridge.DESKTOP_PROOF = refused

    studio.bounded_evaluate = lambda *a, **kw: _card(verdict="fail")
    _, candidate = await call("/api/studio/verify", PAYLOAD)
    out["failed"] = {k: candidate.get(k) for k in KEYS}
    out["tune_dxf"] = await call("/api/builder/tune/dxf", {})

    from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec
    from flexure_designer_gen3.builder.stage_search import search
    _, patterns = search(StageSpec())
    stage_check.check = lambda *a, **kw: {"plate": {}, "converged": True, "failed": [],
                                          "notes": ["model note"]}
    checked = stage_check.isolated_check(StageSpec(), next(iter(patterns.values())))
    out["stage"] = {k: checked.get(k) for k in KEYS}
    _, fact = await call("/api/builder/synthesize", {"method": "fact", "spec": {"kind": "bad"}})
    out["fact_no_go"] = fact["synthesized"]
    print(json.dumps(out))

asyncio.run(main())
"""


@pytest.fixture(scope="module")
def results():
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(ROOT / "web" / "py"), str(ROOT)],
        capture_output=True, text=True, timeout=600, check=False, cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_point_design_pass_is_provisional_and_cannot_be_exported(results):
    status, candidate = results["verify"]
    assert status == 200
    assert candidate["status"] == "provisional"  # every check passed, but not on gmsh
    assert candidate["provisional"] is True and candidate["evidence"] == "browser"
    assert candidate["mesher"] == "flexure_web.mesher"
    assert candidate["label"].startswith("Fresh browser solve")
    assert "desktop app" in candidate["notes"][0]
    assert results["scorecard"] == {"provisional": True, "mesher": "flexure_web.mesher"}
    assert results["cached_for_export"] == 0
    for fmt in ("dxf", "svg"):
        code, body = results[fmt]
        assert code == 409 and "desktop app" in body["detail"]
    assert results["dxf_route"][0] == 409


def test_a_failed_point_design_stays_failed(results):
    assert results["failed"]["status"] == "fails"
    assert results["failed"]["provisional"] is True


def test_tuned_plate_drawing_needs_the_desktop(results):
    code, body = results["tune_dxf"]
    assert code == 409 and "desktop app" in body["detail"]


def test_stage_plate_check_is_labelled(results):
    stage = results["stage"]
    assert stage["provisional"] is True and stage["mesher"] == "flexure_web.mesher"
    assert "desktop app" in stage["notes"][0] and stage["notes"][-1] == "model note"


def test_synthesis_no_go_is_unchanged(results):
    assert results["fact_no_go"] is False


def test_the_preview_disables_the_desktop_only_buttons():
    path = ROOT / "web" / "tools" / "build_dist.py"
    spec = importlib.util.spec_from_file_location("fd_build_dist", path)
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    table = build.desktop_only(ROOT)
    assert {e["path"]: e["controls"] for e in table} == {
        "/api/runs": "#nr-run-btn, #wiz-run, #cv-run-btn",
        "/api/generate/start": "#gnr-start-btn",
    }
    ai = next(e for e in table if e["path"] == "/api/generate/start")
    assert ai["label"] == "Available in the desktop app"
    assert ai["reason"] == "Desktop app only: AI proposals call an external service"
    static = ROOT / "src/flexure_designer_gen3/static"
    for name in ("builder.html", "index.html"):  # every page that calls a listed route
        build.check_controls(name, (static / name).read_text("utf-8"), table)
    page = build._page((static / "builder.html").read_text("utf-8"), "", table)
    assert "window.FD_DESKTOP_ONLY = " in page and "/static/fd-shim.js" in page
    shim = (ROOT / "web/src/static/fd-shim.js").read_text("utf-8")
    assert "FD_DESKTOP_ONLY" in shim and "window.FD_WEB = true" in shim
    with pytest.raises(SystemExit):  # a renamed button fails the build, not silently
        build.check_controls("builder.html", '<button id="x">fetch("/api/generate/start")', table)
