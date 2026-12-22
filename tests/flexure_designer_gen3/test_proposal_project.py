"""Offline proposal replay against the in-process MCP server."""

import json

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402

from flexure_designer_gen3 import proposal_loop as loop  # noqa: E402


def test_replay_opens_as_editable_geometry_with_brief_and_locks():
    report, project = anyio.run(loop.replay, 5.0, 3)
    rejected, runner_up, chosen = report["trials"]
    assert rejected["failed"] == ["force", "stress"]
    assert chosen["force_n"] < runner_up["force_n"] < 5
    assert report["selected"] == chosen["design_id"]
    assert project["format"] == "flexure-designer-project" and project["units"] == "mm"
    (item,) = project["designs"]
    assert project["active"] == item["id"] and item["route"] == "/builder"
    assert item["label"].endswith(f"revision {chosen['revision']}")
    data = item["data"]
    assert data["source"]["beamBrief"] == report["brief"]
    assert data["settings"]["tuning"]["locked"] == ["right_blade"]
    assert data["settings"]["analysis"]["realizedProcess"] == "wire_edm"
    assert "analysis" not in data and "verified" not in json.dumps(project)
    modules = {m["instance_id"]: m for m in data["composition"]["modules"]}
    assert modules["left_blade"]["parameters"]["thickness_mm"] == 0.4
    assert modules["right_blade"]["parameters"]["thickness_mm"] == 0.5


def test_changed_brief_and_budget():
    report, project = anyio.run(loop.replay, 3.0, 3)
    assert project is None and report["selected"] is None
    assert all("force" in row["failed"] for row in report["trials"])
    short, winner = anyio.run(loop.replay, 5.0, 1)
    assert len(short["trials"]) == 1 and winner is None


@pytest.mark.parametrize("failure", ["stale", "incomplete", "process"])
def test_withhold_project_on_unusable_evidence(monkeypatch, failure):
    call = loop._call

    async def altered(client, tool, **args):
        data = await call(client, tool, **args)
        if tool == "freeform_get":
            state = data["builder_validation"]
            if failure == "stale":
                data["revision"] += 1
            if failure == "incomplete":
                state["verified"] = False
            if failure == "process":
                state["last"]["process"] = "laser"
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 20.0, 2)
    assert all(
        "stale or incomplete builder validation" in row["failed"] for row in report["trials"]
    )
    assert report["selected"] is project is None
