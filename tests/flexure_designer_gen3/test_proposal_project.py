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


@pytest.mark.parametrize("fault", ["missing", "status", "process", "wrong_design", "flag", "edit"])
def test_bad_evidence_rejects_one_trial_and_continues(monkeypatch, fault):
    call = loop._call
    first = None

    async def altered(client, tool, **args):
        nonlocal first
        data = await call(client, tool, **args)
        if tool == "freeform_new" and first is None:
            first = data["design_id"]
        if args.get("design_id") == first:
            if tool == "freeform_update_module" and fault == "edit":
                del data["revision"]
            if tool == "validate_freeform":
                if fault == "missing":
                    del data["validation"]
                elif fault == "process":
                    data["process"] = "laser"
                elif fault == "flag":
                    data["builder_validation"]["current"] = "false"
            if tool == "freeform_get" and fault == "status":
                data["builder_validation"]["last"]["status"] = "fail"
            if tool in ("validate_freeform", "freeform_get") and fault == "wrong_design":
                data["design_id"] = "different"
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 2)
    rejected, valid = report["trials"]
    assert rejected["failed"] == ["stale or incomplete builder validation"]
    assert "force_n" not in rejected
    assert report["selected"] == valid["design_id"]
    assert project is not None


@pytest.mark.parametrize("fault", ["missing", "geometry", "label", "state", "last_label"])
def test_changed_final_readback_withholds_project(monkeypatch, fault):
    call = loop._call
    reads = 0

    async def altered(client, tool, **args):
        nonlocal reads
        data = await call(client, tool, **args)
        if tool == "freeform_get":
            reads += 1
            if reads == 3:
                if fault == "missing":
                    data["builder_validation"]["last"] = None
                elif fault == "label":
                    data["validation"]["label"] = "Invalid"
                elif fault == "state":
                    data["builder_validation"]["state"] = "Historical · rerun validation"
                elif fault == "last_label":
                    data["builder_validation"]["last"]["label"] = "Invalid"
                else:
                    data["composition"]["modules"].pop()
        return data

    monkeypatch.setattr(loop, "_call", altered)

    async def check():
        async with loop.Client(loop.build_server()) as client:
            with pytest.raises(ValueError, match="Run the comparison again"):
                await loop.propose(client, 5.0, 2)

    anyio.run(check)


@pytest.mark.parametrize("fault", ["badge", "width", "locked"])
def test_unexpected_edit_or_incomplete_audit_is_not_scored(monkeypatch, fault):
    call = loop._call

    async def altered(client, tool, **args):
        if tool == "freeform_update_module":
            if fault == "width":
                args["parameters"] = {"thickness_mm": 0.4}
            if fault == "locked":
                args["instance_id"] = "right_blade"
        data = await call(client, tool, **args)
        if tool == "validate_freeform" and fault == "badge":
            data["audit"]["badge"] = "placement-only"
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 2)
    assert project is report["selected"] is None
    assert all(row["failed"] and "force_n" not in row for row in report["trials"])


@pytest.mark.parametrize(
    "fault", ["missing", "composition", "modules", "parameters", "left", "right",
              "id", "revision", "response"]
)
def test_bad_seed_rejects_one_trial_without_editing_or_scoring(monkeypatch, fault):
    call = loop._call
    first = None
    edits = []

    async def altered(client, tool, **args):
        nonlocal first
        data = await call(client, tool, **args)
        if tool == "freeform_update_module":
            edits.append(args["design_id"])
        if tool == "freeform_new" and first is None:
            first = data["design_id"]
            if fault == "missing":
                del data["composition"]
            elif fault == "composition":
                data["composition"] = None
            elif fault == "modules":
                data["composition"]["modules"] = None
            elif fault == "parameters":
                del data["composition"]["modules"][0]["parameters"]
            elif fault in ("left", "right"):
                data["composition"]["modules"] = [
                    m for m in data["composition"]["modules"]
                    if m["instance_id"] != f"{fault}_blade"
                ]
            elif fault == "id":
                del data["design_id"]
            elif fault == "revision":
                data["revision"] = True
            elif fault == "response":
                return None
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 2)
    rejected, valid = report["trials"]
    assert rejected["failed"] == ["missing or malformed seed geometry or identity"]
    assert "force_n" not in rejected
    assert edits == [valid["design_id"]]
    assert valid["left_width_mm"] == 0.45
    assert report["selected"] == valid["design_id"]
    assert project is not None


@pytest.mark.parametrize("reported", [1, 3, 2.0, None])
def test_one_edit_requires_exactly_one_revision_step(monkeypatch, reported):
    call = loop._call
    validated = []

    async def altered(client, tool, **args):
        data = await call(client, tool, **args)
        if tool == "validate_freeform":
            validated.append(args["design_id"])
        if tool != "freeform_new":
            # Consistent downstream evidence cannot repair a missing revision step.
            if reported is None:
                return None
            data["revision"] = reported
            if data.get("builder_validation", {}).get("last"):
                data["builder_validation"]["last"]["revision"] = reported
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 2)
    assert project is report["selected"] is None
    assert validated == []
    assert len(report["trials"]) == 2
    assert all(row["failed"] and "force_n" not in row for row in report["trials"])


def test_reused_seed_is_not_edited_and_next_trial_can_win(monkeypatch):
    call = loop._call
    seeds, edits = [], []

    async def altered(client, tool, **args):
        if tool == "freeform_update_module":
            edits.append(args["design_id"])
        data = await call(client, tool, **args)
        if tool == "freeform_new":
            seeds.append(data["design_id"])
            if len(seeds) == 2:
                data["design_id"] = seeds[0]
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 3)
    assert edits == [seeds[0], seeds[2]]
    duplicate = report["trials"][1]
    assert duplicate["failed"] and "force_n" not in duplicate
    assert report["selected"] == seeds[2] and project is not None


def test_rejected_no_op_edit_consumes_one_trial(monkeypatch):
    call = loop._call

    async def no_op(client, tool, **args):
        if tool == "freeform_update_module" and args["parameters"]["thickness_mm"] == 0.7:
            args["parameters"] = {"thickness_mm": 0.5}
        return await call(client, tool, **args)

    monkeypatch.setattr(loop, "_call", no_op)
    report, project = anyio.run(loop.replay, 5.0, 2)
    rejected, valid = report["trials"]
    assert "changes nothing" in rejected["failed"][0]
    assert rejected["revision"] is None and "force_n" not in rejected
    assert valid["revision"] == 2
    assert report["selected"] == valid["design_id"] and project is not None


def test_saved_builder_constraints_survive_project_handoff():
    from copy import deepcopy

    from flexure_designer_gen3.proposal_project import make_project

    geometry = loop.composition_to_dict(loop.get_example("parallel_guide"))
    interface = {"points": {key: {"x": 1, "y": 2} for key in ("a", "b", "input", "output")}}
    original = {
        "objective": "stress",
        "min_web": 0.35,
        "range_pct": 12,
        "locked": ["left_blade"],
        "keepouts": [{"x": 0, "y": 0, "width": 1, "height": 1}],
    }
    imported = {
        **geometry,
        "interface_brief": interface,
        "flexure_tuning": {"settings": {**original, "stroke": 1, "ratio": 2}},
    }
    before = deepcopy(imported)
    brief = {"stroke": 0.1, "ratio": 1}
    project = make_project(imported, brief, [], 1)
    data = project["designs"][0]["data"]
    for item in (data, data["source"]):
        assert item["composition"] == geometry
        assert item["interfaceBrief"] == interface
        assert item["settings"]["tuning"] == {**original, **brief}
    assert imported == before
    for invalid in (
        {"link": {}},
        {"settings": {"locked": ["gone"]}},
        {"settings": {"keepouts": [{"x": 0}]}},
    ):
        with pytest.raises(ValueError):
            make_project({**geometry, "flexure_tuning": invalid}, brief, [], 1)
