"""Browser plate results are provisional and kept apart from recorded desktop proofs.

The browser mesher gives different peak stresses from desktop gmsh (web/README.md),
so in the browser build:

* a fresh browser solve and a recorded desktop (gmsh) proof never share a
  signature or a cache entry;
* every plate result names its mesher, and a browser result is ``provisional``;
* workshop files (``/pack``) need a desktop result;
* the unverified outline (``/unverified``) is only for a check that was not run or did
  not finish. A provisional pass and a completed miss are both refused.

``flexure_web.patches.apply`` replaces functions process-wide, so the check runs in
a fresh interpreter. The plate solve itself is replaced by a stand-in that returns
the recorded "wave" meshes under the request's browser signature, so the test
exercises the bookkeeping, not the mesher, in seconds. ``STRESS`` scales the
second mesh's peak stress, as the browser mesher does on the real fixtures. ``STOP``
ends the second mesh at the time limit.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT= Path(__file__).resolve().parents[2]

SCRIPT = r"""
import asyncio, io, json, sys, zipfile
sys.path.insert(0, sys.argv[1])
from flexure_designer_gen3.builder import indexer, indexer_plate

STRESS = {"factor": 1.0}
STOP = {"on": False}
WAVE = json.loads((indexer_plate.EXAMPLES / "wave.json").read_text())

def solve_like_the_browser(req, level):
    raw = dict(WAVE[level - 1])
    raw["signature"] = indexer_plate.inputs(req)[2]  # what compute() would write
    if level == 2:
        raw["samples"] = [{**p, "peak_stress_mpa": p["peak_stress_mpa"] * STRESS["factor"]}
                          for p in raw["samples"]]
        if STOP["on"]:
            raw.update(resolved=False, reason="time_limit", samples=[])
    return raw

indexer_plate.compute = solve_like_the_browser  # wrapped by patches.apply below
from flexure_web import bridge, patches
bridge.app()

async def call(method, path, body):
    out = {"chunks": []}
    def emit(kind, value):
        if kind == "start":
            out["status"] = value["status"]
        elif kind == "chunk":
            out["chunks"].append(bytes(value))
    async def install(name):
        raise AssertionError(f"unexpected install of {name}")
    await bridge.handle(method, path, json.dumps([["content-type", "application/json"]]),
                        json.dumps(body).encode(), emit, install)
    return out["status"], b"".join(out["chunks"])

async def compare(body):
    status, data = await call("POST", "/api/builder/indexer", body)
    assert status == 200, data
    return json.loads(data)["plate"]

async def verify(body):
    status, data = await call("POST", "/api/builder/indexer/plate", body)
    assert status == 200, data
    return json.loads(data.decode().splitlines()[-1])["plate"]

async def pack(body):
    status, data = await call("POST", "/api/builder/indexer/pack", body)
    return status, (json.loads(data)["detail"] if status != 200 else "")

async def outline(body):
    status, data = await call("POST", "/api/builder/indexer/unverified", body)
    if status != 200:
        return status, json.loads(data)["detail"]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        recipe = json.loads(archive.read("recipe.json"))
        return status, {"files": sorted(archive.namelist()), "status": recipe["status"],
                        "notice": archive.read("UNVERIFIED.txt").decode(),
                        "plate": recipe["plate_check"] and keep(recipe["plate_check"])}

def keep(plate):
    return {k: plate.get(k) for k in ("source", "mesher", "evidence", "provisional", "label",
                                       "passed", "resolved", "finished", "reason", "signature",
                                       "desktop_signature")}

async def main():
    wave, wide = {}, {"family": "wide"}
    out = {}
    out["wave_recorded"] = keep(await compare(wave))
    out["wave_pack_recorded"] = await pack(wave)
    out["wave_outline_recorded"] = await outline(wave)
    cell = indexer.size(indexer.Request()).model_copy(update={"camber": 0.0249})
    unchecked = {"geometry": cell.model_dump()}
    assert await compare(unchecked) is None
    out["outline_not_run"] = await outline(unchecked)
    out["pack_not_run"] = await pack(unchecked)
    out["wide_recorded"] = keep(await compare(wide))
    out["wave_fresh"] = keep(await verify(wave))
    out["wave_after_fresh"] = keep(await compare(wave))
    out["wave_pack_fresh"] = await pack(wave)
    out["wave_outline_fresh"] = await outline(wave)
    out["wide_after_wave_fresh"] = keep(await compare(wide))
    out["wide_pack"] = await pack(wide)
    STRESS["factor"] = 1.3
    out["wave_fresh_stricter"] = keep(await verify(wave))
    out["wave_outline_miss"] = await outline(wave)
    out["wave_pack_miss"] = await pack(wave)
    STOP["on"] = True
    out["wave_stopped"] = keep(await verify(wave))
    out["wave_outline_stopped"] = await outline(wave)
    out["wave_pack_stopped"] = await pack(wave)
    try:
        indexer_plate.assess(indexer.Request(), WAVE, "fresh")
        out["desktop_records_as_fresh"] = "accepted"
    except ValueError as exc:
        out["desktop_records_as_fresh"] = str(exc)
    print(json.dumps(out))

asyncio.run(main())
"""


@pytest.fixture(scope="module")
def results():
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(ROOT / "web" / "py")],
        capture_output=True, text=True, timeout=600, check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_browser_and_desktop_plate_results_stay_apart(results):
    r = results
    desktop = r["wave_recorded"]
    assert desktop["source"] == "recorded" and desktop["mesher"] == "gmsh"
    assert desktop["evidence"] == "desktop" and desktop["provisional"] is False
    assert desktop["label"].startswith("Recorded desktop result") and desktop["passed"]
    assert r["wave_pack_recorded"] == [200, ""]
    assert r["wide_recorded"]["mesher"] == "gmsh" and r["wide_recorded"]["passed"]

    # A fresh browser solve of the same cut: its own signature, provisional.
    fresh = r["wave_fresh"]
    assert fresh["source"] == "fresh" and fresh["mesher"] == "flexure_web.mesher"
    assert fresh["evidence"] == "browser" and fresh["provisional"] is True
    assert fresh["label"].startswith("Fresh browser solve")
    assert fresh["signature"] != desktop["signature"]
    assert fresh["desktop_signature"] == desktop["signature"]
    assert fresh["passed"] and "Browser mesh" in fresh["reason"]
    # Switching back to the design shows the browser result, still labelled so,
    # and it cannot release workshop files.
    assert r["wave_after_fresh"] == fresh
    status, detail = r["wave_pack_fresh"]
    assert status == 409 and "desktop app" in detail and "provisional" in detail

    # Another design keeps its recorded desktop proof and its workshop files.
    assert r["wide_after_wave_fresh"] == r["wide_recorded"]
    assert r["wide_pack"] == [200, ""]

    # The browser mesher's higher peak stress fails the refinement check; the
    # verdict is still marked as the browser's.
    stricter = r["wave_fresh_stricter"]
    assert stricter["mesher"] == "flexure_web.mesher" and stricter["provisional"]
    assert not stricter["passed"] and "stress estimate" in stricter["reason"]

    # Desktop records cannot pass as a fresh browser solve.
    assert "does not match" in r["desktop_records_as_fresh"]


OUTLINE_FILES = ["UNVERIFIED.txt", "recipe.json", "unverified-nominal-mm.dxf"]


def test_provisional_pass_releases_no_outline(results):
    assert results["wave_fresh"]["passed"] and results["wave_fresh"]["provisional"]
    status, detail = results["wave_outline_fresh"]
    assert status == 409 and "provisional" in detail and "desktop app" in detail
    assert "ZIP instead" not in detail  # /pack refuses this result as well
    # A recorded desktop pass keeps the desktop's own answer: use the workshop ZIP.
    status, detail = results["wave_outline_recorded"]
    assert status == 409 and "workshop ZIP instead" in detail


def test_incomplete_browser_check_allows_only_the_unverified_outline(results):
    stopped = results["wave_stopped"]
    assert not stopped["finished"] and not stopped["passed"] and stopped["provisional"]
    status, released = results["wave_outline_stopped"]
    assert status == 200 and released["files"] == OUTLINE_FILES
    assert released["status"] == "unverified"
    assert released["notice"].startswith("UNVERIFIED") and "did not finish" in released["notice"]
    assert released["plate"] == stopped  # the recipe names the browser mesher
    assert results["wave_pack_stopped"][0] == 409
    # The same holds when no plate check was run.
    status, released = results["outline_not_run"]
    assert status == 200 and released["files"] == OUTLINE_FILES
    assert "was not run" in released["notice"] and released["plate"] is None
    assert results["pack_not_run"][0] == 409


def test_completed_browser_miss_releases_nothing(results):
    missed = results["wave_fresh_stricter"]
    assert missed["finished"] and not missed["passed"] and missed["provisional"]
    status, detail = results["wave_outline_miss"]
    assert status == 409 and "missed the brief" in detail
    assert results["wave_pack_miss"][0] == 409
