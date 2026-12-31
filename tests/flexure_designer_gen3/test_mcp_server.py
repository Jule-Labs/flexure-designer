"""MCP tools over the local routes. Use a slow test for the real verification."""

import json
import subprocess
import sys
import threading
import typing
from io import StringIO
from pathlib import Path

import anyio
import ezdxf
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from flexure_designer_gen3 import mcp_server, studio_routes  # noqa: E402
from flexure_designer_gen3.builder import studio  # noqa: E402
from flexure_designer_gen3.builder.design_bench import DesignScorecard, Num  # noqa: E402
from flexure_designer_gen3.builder.stage_layout import StageSpec  # noqa: E402
from flexure_designer_gen3.cli import build_parser  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = json.loads((ROOT / "examples/guide-6061-laser.flexure.json").read_text())
BRIEF, SIZE = EXAMPLE["spec"], EXAMPLE["size"]
TOOLS = {
    "list_families",
    "describe_brief",
    "search_point_design",
    "verify_point_design",
    "export_plate",
    "check_indexer",
    "moving_stage_plan",
    "moving_stage_search",
    "moving_stage_check",
    "freeform_example",
    "freeform_new",
    "freeform_get",
    "freeform_force_curve",
    "freeform_compare",
    "freeform_bistable_states",
    "freeform_add_module",
    "freeform_update_module",
    "freeform_remove_module",
    "freeform_connect",
    "freeform_disconnect",
    "validate_freeform",
    "model_limits",
}


@pytest.fixture(autouse=True)
def clear_export_cache():
    studio_routes._plates.clear()
    yield
    studio_routes._plates.clear()


def _passing_card():
    # The same stand-in as test_studio_routes: a full-tier pass of the benchmark.
    values = {
        "G3.actuation_force_n": 1.1,
        "G2.k_realized_over_beam": 1.01,
        "G2.finite_stroke_parasitic": 0.00001,
        "G2.realized_parasitic_ratio": 0.00002,
        "G2.realized_ratio_in_over_out": 0.998,
        "G3.corrected_stress_mpa": 68,
        "G2.audit_signed_ratio": 0.999,
    }
    inputs = {k: Num(v, "", "closed-form") for k, v in values.items()}
    return DesignScorecard("studio", "full", "pass", inputs)


def session(script):
    """Run script(client) against a fresh in-process MCP server."""

    async def main():
        async with Client(mcp_server.build_server()) as client:
            return await script(client)

    return anyio.run(main)


def _ok(result):
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["caveat"] == mcp_server.CAVEAT
    assert {"tier", "status", "label", "detail"} <= set(data["validation"])
    return data


def _error(result):
    assert result.is_error
    text = result.content[0].text
    assert "Traceback" not in text
    return text


def test_tools_and_resources_are_listed():
    async def script(client):
        tools = (await client.list_tools()).tools
        resources = (await client.list_resources()).resources
        guide = await client.read_resource("flexure://docs/guide")
        return tools, resources, guide

    tools, resources, guide = session(script)
    assert {t.name for t in tools} == TOOLS
    curve = next(t for t in tools if t.name == "freeform_force_curve")
    assert curve.annotations.read_only_hint is True
    states = next(t for t in tools if t.name == "freeform_bistable_states")
    assert states.annotations.read_only_hint is True
    assert "-Y" in states.description and "max_path_stress_mpa" in states.description
    assert all(t.description for t in tools)
    assert {str(r.uri) for r in resources} == {
        "flexure://docs/guide",
        "flexure://docs/model-limits",
    }
    assert "## Script the local server" in guide.contents[0].text


def test_describe_brief_names_every_field_with_its_unit():
    assert set(mcp_server.POINT_UNITS) == set(studio.Brief.model_fields)
    assert set(mcp_server.SIZE_UNITS) == set(studio.Size.model_fields)
    data = _ok(session(lambda c: c.call_tool("describe_brief", {})))
    fields = {f["name"]: f for f in data["point_design"]["brief"]}
    assert set(fields) == set(studio.Brief.model_fields)
    assert fields["max_force"]["unit"].startswith("N")
    assert fields["stroke"]["maximum"] == 3
    assert fields["process"]["options"] == ["wire_edm", "laser", "fdm"]
    indexer = {f["name"]: f["unit"] for f in data["indexer"]["brief"]}
    assert indexer["pitch_mm"] == "mm" and indexer["effort_n"] == "N"
    families = _ok(session(lambda c: c.call_tool("list_families", {})))
    assert families["point_design"]["kinds"] == ["guide", "reducer", "auto"]
    assert set(families["indexer"]["families"]) == {"wave", "soft", "arch", "open", "wide"}
    stage_families = typing.get_args(StageSpec.model_fields["family"].annotation)
    assert set(mcp_server._STAGE_FAMILIES) == set(stage_families)
    assert set(families["moving_stage"]["families"]) == set(stage_families)
    assert families["freeform"]["processes"] == ["wire_edm", "fdm", "laser"]


def test_optional_numbers_keep_their_bounds():
    """An optional number's limits sit in the numeric branch of anyOf."""
    data = _ok(session(lambda c: c.call_tool("describe_brief", {})))
    size = {f["name"]: f for f in data["point_design"]["size"]}
    brief = {f["name"]: f for f in data["point_design"]["brief"]}
    assert (size["arm"]["minimum"], size["arm"]["maximum"]) == (3, 150)
    assert size["arm"]["default"] is None and size["arm"]["required"] is False
    assert (size["coupler"]["minimum"], size["coupler"]["maximum"]) == (0.2, 2)
    assert (brief["stock_depth_mm"]["minimum"], brief["stock_depth_mm"]["maximum"]) == (1, 15)
    assert brief["stock_depth_mm"]["default"] is None
    assert (size["thickness"]["minimum"], size["thickness"]["maximum"]) == (0.35, 2)


def test_describe_brief_names_every_stage_setting():
    assert set(mcp_server.STAGE_UNITS) == set(StageSpec.model_fields)
    data = _ok(session(lambda c: c.call_tool("describe_brief", {})))
    fields = {f["name"]: f for f in data["moving_stage"]["settings"]}
    assert set(fields) == set(StageSpec.model_fields)
    assert fields["width"] | {"unit": ""} == {
        "name": "width",
        "unit": "",
        "required": False,
        "default": 130,
        "minimum": 35,
        "maximum": 250,
    }
    assert fields["max_force"]["exclusiveMinimum"] == 0
    assert fields["drive"]["options"] == ["external", "piezo"]
    assert data["json_schema"]["moving_stage_settings"]["additionalProperties"] is False


def test_model_limits_quote_the_guide():
    data = _ok(session(lambda c: c.call_tool("model_limits", {})))
    assert data["model_limits"].startswith("## Model limits\n")
    assert "Results are uncalibrated against physical parts." in data["model_limits"]
    assert data["model_limits"].strip() in mcp_server.guide_text()


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("search_point_design", {"brief": {**BRIEF, "widht": 150}}, "widht: Extra inputs"),
        ("search_point_design", {"brief": {**BRIEF, "stroke": "1"}}, "stroke: Input should be"),
        ("verify_point_design", {"brief": BRIEF, "size": {**SIZE, "depth": 6}}, "Selected depth"),
        (
            "verify_point_design",
            {"brief": {**BRIEF, "max_force": -1}, "size": SIZE},
            "brief.max_force: Input should be greater than 0",
        ),
        ("check_indexer", {"brief": {"pitch_mm": 99}}, "brief.pitch_mm: Input should be"),
        ("moving_stage_plan", {"spec": {"width": 10}}, "width: Input should be greater"),
        ("moving_stage_search", {"spec": {"widht": 130}}, "widht: Extra inputs"),
        ("moving_stage_check", {"spec": {"ratio": "15"}, "id": "x"}, "ratio: Input should be"),
    ],
)
def test_bad_field_is_a_clear_error(tool, arguments, message):
    text = _error(session(lambda c: c.call_tool(tool, arguments)))
    assert message in text and "(HTTP 422)" in text


def test_export_is_refused_before_verification(tmp_path):
    target = tmp_path / "plate.dxf"
    arguments = {"brief": BRIEF, "size": SIZE, "format": "dxf", "path": str(target)}
    text = _error(session(lambda c: c.call_tool("export_plate", arguments)))
    assert "Verify this exact design before exporting it. (HTTP 409)" in text
    assert not target.exists()


def _search_verify_export(tmp_path):
    progress = []

    async def record(value, total, message):
        progress.append((value, message))

    async def script(client):
        found = _ok(await client.call_tool("search_point_design", {"brief": BRIEF}))
        size = next(c["size"] for c in found["candidates"] if c["size"] == SIZE)
        checked = _ok(
            await client.call_tool(
                "verify_point_design", {"brief": BRIEF, "size": size}, progress_callback=record
            )
        )
        files = {}
        for fmt in ("dxf", "svg"):
            arguments = {"brief": BRIEF, "size": size, "format": fmt}
            path = tmp_path / f"plate.{fmt}"
            files[fmt] = _ok(
                await client.call_tool("export_plate", {**arguments, "path": str(path)})
            )
        changed = {"brief": BRIEF, "size": {**size, "thickness": 0.8}, "format": "svg"}
        refused = await client.call_tool("export_plate", changed)
        return found, checked, files, refused

    found, checked, files, refused = session(script)
    assert found["validation"]["tier"] == "Beam estimate"
    assert all(c["validation"]["tier"] == "Beam estimate" for c in found["candidates"])
    assert not any("path" in c or "composition" in c for c in found["candidates"])
    assert checked["validation"]["tier"] == "Simulation"
    assert checked["validation"]["status"] == "pass", checked["design"]["notes"]
    assert checked["export_allowed"] is True
    assert progress and progress[0][0] == 0
    for fmt, result in files.items():
        assert result["validation"]["status"] == "pass"
        assert Path(result["path"]) == (tmp_path / f"plate.{fmt}").resolve()
    doc = ezdxf.read(StringIO((tmp_path / "plate.dxf").read_text()))
    assert doc.units == ezdxf.units.MM
    assert 'fill-rule="evenodd"' in (tmp_path / "plate.svg").read_text()
    assert "(HTTP 409)" in _error(refused)
    return checked


def test_scripted_session_with_stand_in_verification(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _passing_card())
    _search_verify_export(tmp_path)


@pytest.mark.slow
def test_scripted_session_on_the_guide_example(tmp_path):
    checked = _search_verify_export(tmp_path)
    measured = {c["key"]: c["value"] for c in checked["design"]["checks"]}
    # The same values as test_studio_routes.test_aluminum_guide_full_plate.
    assert measured["force"] == pytest.approx(1.145, rel=0.02)
    assert measured["stress"] == pytest.approx(67.58, rel=0.02)


def test_export_does_not_overwrite_or_change_format(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "bounded_evaluate", lambda *a, **kw: _passing_card())
    existing = tmp_path / "plate.svg"
    existing.write_text("keep")

    async def script(client):
        _ok(await client.call_tool("verify_point_design", {"brief": BRIEF, "size": SIZE}))
        base = {"brief": BRIEF, "size": SIZE, "format": "svg"}
        return [
            await client.call_tool("export_plate", {**base, "path": str(existing)}),
            await client.call_tool("export_plate", {**base, "path": str(tmp_path / "a.dxf")}),
        ]

    exists, suffix = session(script)
    assert "exists" in _error(exists) and existing.read_text() == "keep"
    assert "Use a .svg file name" in _error(suffix)


def test_indexer_beam_check_reports_the_workspace_verdict():
    data = _ok(session(lambda c: c.call_tool("check_indexer", {"family": "wave"})))
    assert data["report"]["resolved"] and data["report"]["family"] == "wave"
    assert "frames" not in data["report"] and "curve" not in data["report"]
    assert data["validation"]["status"] in {"pass", "fails", "incomplete"}
    if data["report"]["plate"] is None and data["report"]["passed"]:
        assert data["validation"]["label"] == "Beam only"


def test_moving_stage_plan_search_and_plate_check():
    """The default stage: plan, search, then the plate check of the top candidate."""
    progress = []

    async def record(value, total, message):
        progress.append((value, message))

    async def script(client):
        plan = _ok(await client.call_tool("moving_stage_plan", {"spec": {}}))
        found = _ok(
            await client.call_tool("moving_stage_search", {"spec": {}}, progress_callback=record)
        )
        first = found["candidates"][0]["id"]
        checked = _ok(
            await client.call_tool(
                "moving_stage_check", {"spec": {}, "id": first}, progress_callback=record
            )
        )
        # The id belongs to the settings that produced it, as in the workspace.
        changed = await client.call_tool(
            "moving_stage_check", {"spec": {"width": 131}, "id": first}
        )
        unknown = await client.call_tool("moving_stage_check", {"spec": {}, "id": "nope"})
        return plan, found, checked, changed, unknown

    plan, found, checked, changed, unknown = session(script)
    assert plan["validation"]["tier"] == "Reference" and plan["families"]
    assert set(plan["families"]) <= set(mcp_server._STAGE_FAMILIES)

    assert found["validation"]["tier"] == "Beam estimate" and found["tried"] > 0
    for c in found["candidates"]:
        assert not set(mcp_server._STAGE_BULK) & set(c)
        assert c["validation"]["status"] == ("fails" if c["failed"] else "candidate")
        assert len(c["failed_labels"]) == len(c["failed"])
    assert found["validation"]["status"] == found["candidates"][0]["validation"]["status"]

    assert checked["validation"]["tier"] == "Plate cross-check"
    check = checked["check"]
    expected = (
        "Plate cross-check incomplete"
        if not check["converged"]
        else "Plate estimate outside limits"
        if check["failed"]
        else "Within available plate limits"
    )
    assert checked["validation"]["label"] == expected
    assert check["plate"]["travel_mm"] > 0 and check["notes"]
    assert not set(mcp_server._STAGE_MESH_BULK) & set(check["plate"]["convergence"])
    assert progress and progress[0][0] == 0

    for refused in (changed, unknown):
        assert "Regenerate the stage before using this design. (HTTP 409)" in _error(refused)


@pytest.mark.parametrize(
    ("checked", "status", "label"),
    [
        ({"converged": False, "failed": []}, "incomplete", "Plate cross-check incomplete"),
        ({"converged": True, "failed": ["spread"]}, "fails", "Plate estimate outside limits"),
        ({"converged": True, "failed": []}, "pass", "Within available plate limits"),
    ],
)
def test_stage_plate_status_follows_the_workspace(checked, status, label):
    assert mcp_server._stage_plate(checked)[:2] == (status, label)


def test_freeform_example_validates_as_in_the_builder():
    async def script(client):
        listed = _ok(await client.call_tool("freeform_example", {}))
        ids = [e["id"] for e in listed["examples"]]
        composition = _ok(
            await client.call_tool("freeform_example", {"example_id": "parallel_guide"})
        )["composition"]
        checked = _ok(await client.call_tool("validate_freeform", {"composition": composition}))
        laser = _ok(
            await client.call_tool(
                "validate_freeform", {"composition": composition, "process": "laser"}
            )
        )
        missing = await client.call_tool("freeform_example", {"example_id": "no_such"})
        broken = await client.call_tool("validate_freeform", {"composition": {"modules": []}})
        return ids, checked, laser, missing, broken

    ids, checked, laser, missing, broken = session(script)
    assert "parallel_guide" in ids
    # The example list promises that every example is audit-valid (wire EDM by default).
    assert checked["audit"]["badge"] == "audit-valid"
    assert checked["validation"]["label"] == "Verified"
    assert checked["validation"]["status"] == "pass"
    assert checked["validation"]["detail"] == checked["audit"]["audit_tier"]
    assert checked["process"] == "wire_edm"
    assert checked["precision"]["ok"] and checked["buckling"]["ok"]
    assert checked["audit"]["manufacturing_ready"] is True
    # Its blades are below the laser minimum. Issue #40: a process limit does not change
    # the mechanical result; the gate fails with the width and the limit instead.
    assert laser["audit"]["badge"] == "audit-valid", laser["audit"].get("audit_tier")
    assert laser["validation"]["label"] == "Verified"
    assert laser["audit"]["manufacturing_ready"] is False
    gate = laser["audit"]["manufacturability_gate"]
    assert gate["process"] == "laser" and not gate["passed"]
    assert any(f["limit_mm"] == 0.6 and f["measured_mm"] < 0.6 for f in gate["failures"]), gate
    assert "not found (HTTP 404)" in _error(missing)
    assert "invalid composition" in _error(broken) and "(HTTP 400)" in _error(broken)


@pytest.mark.parametrize(
    ("audit", "precision", "key", "detail"),
    [
        ({"badge": "audit-valid", "audit_tier": "V1"}, None, "verified", "V1"),
        (
            {"badge": "placement-only", "composition_issues": ["anchor a is loose"]},
            None,
            "placement-only",
            "Connect all anchors before validating. — anchor a is loose",
        ),
        (
            {"badge": "audit-failed"},
            {"ok": True, "reduction_ratio": 20.0},
            "precision",
            "linear regime · nonlinear N/A at this stroke · 20.00:1 reduction.",
        ),
        (
            {"badge": "failed", "composition_issues": ["arm out of band"]},
            {"ok": True, "reduction_ratio": 0.5},
            "precision",
            "linear regime · 2.00× amplify.",
        ),
        ({"badge": "failed", "composition_issues": ["bad"]}, {"ok": False}, "invalid", "bad"),
        (
            {"badge": "audit-failed", "max_sum_stress_mpa": 900.4, "stress_ceiling_mpa": 500},
            None,
            "invalid",
            "stress 900 MPa exceeds yield ceiling 500 MPa",
        ),
        ({"badge": "preview-valid"}, None, "unchecked", "preview-valid"),
    ],
)
def test_freeform_status_mirrors_the_validation_card(audit, precision, key, detail):
    got_key, got_detail = mcp_server._freeform_status(audit, precision)
    assert got_key == key and got_detail.startswith(detail)
    status, _ = mcp_server._FREEFORM_WORDS[key]
    # PRECISION is never a pass: the coupled audit did not clear.
    assert status != "pass" or key == "verified"


def test_cli_registers_mcp():
    assert build_parser().parse_args(["mcp"]).cmd == "mcp"


def test_stdio_process_answers_json_rpc():
    """The real command over stdio: solver output must never reach stdout."""
    code = "from flexure_designer_gen3.cli import main; raise SystemExit(main(['mcp']))"
    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_point_design", "arguments": {"brief": BRIEF}},
        },
    ]
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",  # MCP stdio uses UTF-8 even on Windows.
    )
    timer = threading.Timer(300, proc.kill)
    timer.start()
    try:
        for message in messages:
            proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        replies = {}
        while len(replies) < 3:
            line = proc.stdout.readline()
            assert line, "the server closed stdout early"
            reply = json.loads(line)  # anything else on stdout would break the protocol
            replies[reply["id"]] = reply
        proc.stdin.close()
        assert proc.wait() == 0
    finally:
        timer.cancel()
        proc.kill()
    assert set(replies) == {1, 2, 3}
    assert replies[1]["result"]["serverInfo"]["name"] == "flexure-designer"
    assert {t["name"] for t in replies[2]["result"]["tools"]} == TOOLS
    found = replies[3]["result"]["structuredContent"]
    assert found["caveat"] == mcp_server.CAVEAT and found["candidates"]


def test_freeform_bistable_states_matches_route_and_preserves_validation():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app

    async def script(client):
        families = _ok(await client.call_tool("list_families", {}))
        assert "freeform_bistable_states" in families["freeform"]["tools"]
        seed = _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"}))
        design = {"design_id": seed["design_id"]}
        _ok(await client.call_tool("validate_freeform", design))
        before = _ok(await client.call_tool("freeform_get", design))
        args = {**design, "revision": before["revision"], "max_arc_steps": 20}
        result = _ok(await client.call_tool("freeform_bistable_states", args))
        assert _ok(await client.call_tool("freeform_get", design)) == before
        return before, result

    before, result = session(script)
    assert before["builder_validation"]["verified"]
    assert result["design_id"] == before["design_id"]
    assert result["revision"] == before["revision"]
    expected = TestClient(app).post(
        "/api/builder/bistable_states?max_arc_steps=20", json=before["composition"]
    ).json()
    assert expected["metrics"]["solver_steps"] == 20
    assert result["states"] == expected
    assert result["validation"]["status"] == "info"


def test_freeform_bistable_states_reports_unresolved_without_input():
    async def script(client):
        seed = _ok(await client.call_tool("freeform_new", {"width_mm": 80, "height_mm": 60}))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        return _ok(await client.call_tool("freeform_bistable_states", args))

    result = session(script)
    assert result["validation"]["status"] == "incomplete"
    assert result["states"]["metrics"]["bistable_result"] == "unresolved"
    assert result["states"]["snapped"] is None
    assert result["states"]["note"]


def test_freeform_bistable_states_rejects_stale_revision_and_invalid_budgets():
    async def script(client):
        seed = _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"}))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        tool = "freeform_bistable_states"
        for budget in (19, 2001, "20", 20.5):
            _error(await client.call_tool(tool, {**args, "max_arc_steps": budget}))
        edit = {**args, "instance_id": "left_blade", "parameters": {"thickness_mm": 0.45}}
        _ok(await client.call_tool("freeform_update_module", edit))
        assert "revision" in _error(await client.call_tool(tool, args))

    session(script)


def test_freeform_force_curve_matches_route_and_preserves_validation():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app

    target = json.loads((ROOT / "examples/guide-linear.target.json").read_text())
    target["direction"] = -1
    options = {"target": target, "stroke_mm": 0.1, "n_points": 10}

    async def script(client):
        families = _ok(await client.call_tool("list_families", {}))
        assert "freeform_force_curve" in families["freeform"]["tools"]
        seed = _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"}))
        design = {"design_id": seed["design_id"]}
        _ok(await client.call_tool("validate_freeform", design))
        before = _ok(await client.call_tool("freeform_get", design))
        args = {**design, "revision": before["revision"], **options}
        result = _ok(await client.call_tool("freeform_force_curve", args))
        assert _ok(await client.call_tool("freeform_get", design)) == before
        return before, result

    before, result = session(script)
    assert before["builder_validation"]["verified"]
    assert result["design_id"] == before["design_id"]
    assert result["revision"] == before["revision"]
    assert result["validation"]["status"] == "info"
    assert result["validation"]["tier"] == "Beam estimate"
    trace = result["trace"]
    assert trace["direction"] == -1 and trace["ended"] == "stroke"
    assert trace["target_score"]["rms_error_n"] is not None
    expected = TestClient(app).post(
        "/api/builder/force_curve", json={"composition": before["composition"], **options}
    ).json()
    assert trace == expected


def test_freeform_force_curve_rejects_stale_or_invalid_requests():
    async def script(client):
        seed = _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"}))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        for change in (
            {"n_points": 401}, {"n_points": 1}, {"direction": 0}, {"stroke_mm": -1},
            {"target": {"force_unit": "lbf"}}, {"design_id": "unknown"},
        ):
            _error(await client.call_tool("freeform_force_curve", {**args, **change}))
        edit = {**args, "instance_id": "left_blade", "parameters": {"thickness_mm": 0.45}}
        _ok(await client.call_tool("freeform_update_module", edit))
        assert "revision" in _error(await client.call_tool("freeform_force_curve", args))

    session(script)


def test_freeform_force_curve_returns_untraceable_reason():
    async def script(client):
        seed = _ok(await client.call_tool("freeform_new", {"width_mm": 80, "height_mm": 60}))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        return _ok(await client.call_tool("freeform_force_curve", args))

    result = session(script)
    assert result["validation"]["status"] == "incomplete"
    assert not result["trace"]["ok"]
    assert result["trace"]["points"] == []
    assert "no input anchor" in result["trace"]["reason"]


def _proposal_brief():
    return {
        "stroke": 0.1,
        "ratio": 1.0,
        "tolerance": 5.0,
        "direction": "same",
        "max_force": 1.0,
        "max_stress": 150.0,
        "input_id": "drive",
        "output_id": "readout",
        "mounts": ["baseA", "baseB"],
        "input_axis": "x",
        "output_axis": "x",
    }


async def _guide_pair(client, example="parallel_guide"):
    designs = []
    for _ in range(2):
        seed = _ok(await client.call_tool("freeform_new", {"example_id": example}))
        designs.append(
            {
                "design_id": seed["design_id"],
                "revision": seed["revision"],
                "process": "wire_edm",
            }
        )
    return designs


def test_freeform_compare_matches_route_and_preserves_saved_validation():
    from fastapi.testclient import TestClient

    from flexure_designer_gen3.server import app

    brief = _proposal_brief()
    objective = "force"

    async def script(client):
        families = _ok(await client.call_tool("list_families", {}))
        assert "freeform_compare" in families["freeform"]["tools"]
        designs = await _guide_pair(client)
        _ok(await client.call_tool("validate_freeform", {"design_id": designs[0]["design_id"]}))
        edited = _ok(
            await client.call_tool(
                "freeform_update_module",
                {
                    "design_id": designs[1]["design_id"],
                    "revision": designs[1]["revision"],
                    "instance_id": "left_blade",
                    "parameters": {"thickness_mm": 0.45},
                },
            )
        )
        designs[1]["revision"] = edited["revision"]
        before = [
            _ok(await client.call_tool("freeform_get", {"design_id": item["design_id"]}))
            for item in designs
        ]
        result = _ok(
            await client.call_tool(
                "freeform_compare", {"brief": brief, "designs": designs, "objective": objective}
            )
        )
        after = [
            _ok(await client.call_tool("freeform_get", {"design_id": item["design_id"]}))
            for item in designs
        ]
        return before, designs, result, after

    before, selected, result, after = session(script)
    assert before[0]["builder_validation"]["verified"]
    assert before == after
    assert result["validation"]["status"] == "info"
    assert result["comparison"]["ranking"] is not None
    expected_body = {
        "brief": brief,
        "objective": objective,
        "designs": [
            {
                "label": item["design_id"],
                "revision": str(item["revision"]),
                "composition": saved["composition"],
                "process": item["process"],
            }
            for item, saved in zip(selected, before, strict=True)
        ],
    }
    expected = TestClient(app).post("/api/builder/brief-compare", json=expected_body)
    assert expected.status_code == 200, expected.text
    assert result["comparison"] == expected.json()
    assert all(row["brief"] is None for row in result["comparison"]["designs"])


def test_freeform_compare_mixed_processes_withholds_ranking():
    brief = _proposal_brief()

    async def script(client):
        designs = await _guide_pair(client)
        designs[1]["process"] = "laser"
        return _ok(await client.call_tool("freeform_compare", {"brief": brief, "designs": designs}))

    result = session(script)
    assert result["validation"]["status"] == "incomplete"
    assert result["comparison"]["ranking"] is None
    assert any(flag["category"] == "stock" for flag in result["comparison"]["flags"])


def test_freeform_compare_rejects_stale_duplicate_malformed_and_unknown_designs():
    brief = _proposal_brief()

    async def script(client):
        designs = await _guide_pair(client)
        args = {"brief": brief, "designs": designs}
        duplicate = {**args, "designs": [designs[0], designs[0]]}
        stale = {
            **args,
            "designs": [designs[0], {**designs[1], "revision": designs[1]["revision"] + 1}],
        }
        malformed = {**args, "designs": [designs[0], {**designs[1], "process": "steel"}]}
        unknown = {
            **args,
            "designs": [designs[0], {**designs[1], "design_id": "unknown-design"}],
        }
        return [
            _error(await client.call_tool("freeform_compare", candidate))
            for candidate in (duplicate, stale, malformed, unknown)
        ]

    errors = session(script)
    assert any(word in errors[0].lower() for word in ("distinct", "duplicate", "unique"))
    assert "revision" in errors[1].lower()
    assert "process" in errors[2].lower()
    assert "unknown-design" in errors[3]


def test_freeform_compare_drift_percentage_and_amplification():
    async def script(client):
        async def compare(designs, **targets):
            brief = {
                **_proposal_brief(),
                "max_force": None,
                "max_stress": None,
                "direction": "unchecked",
                **targets,
            }
            return _ok(
                await client.call_tool("freeform_compare", {"brief": brief, "designs": designs})
            )

        guides = await _guide_pair(client)
        strict = await compare(guides, max_drift=0.002)
        relaxed = await compare(guides, max_drift=2)
        levers = await _guide_pair(client, "lever_amplifier")
        lever = await compare(
            levers,
            mounts=["base"],
            input_axis="y",
            output_axis="y",
            stroke=0.05,
            ratio=1 / 3,
            tolerance=10,
        )
        return strict, relaxed, lever

    strict, relaxed, lever = session(script)
    assert "No design meets all limits" in strict["validation"]["detail"]
    assert strict["comparison"]["designs"][0]["metrics"]["failed"] == ["drift"]
    assert not relaxed["comparison"]["designs"][0]["metrics"]["failed"]
    metrics = lever["comparison"]["designs"][0]["metrics"]
    assert metrics["travel_mm"] == pytest.approx(0.15, rel=0.01)
    assert not metrics["failed"]


def test_freeform_compare_lists_described_beam_brief_fields_and_units():
    from flexure_designer_gen3.builder.beam_brief import BeamBrief

    async def script(client):
        tool = next(
            item for item in (await client.list_tools()).tools if item.name == "freeform_compare"
        )
        return tool.input_schema

    schema = session(script)
    brief_schema = schema["$defs"]["BeamBrief"]["properties"]
    assert set(BeamBrief.model_fields) <= set(brief_schema)
    assert all(brief_schema[name].get("description") for name in BeamBrief.model_fields)

    ratio = brief_schema["ratio"]["description"].lower()
    assert "input" in ratio and "output" in ratio
    assert "below 1 amplifies motion" in ratio
    drift = brief_schema["max_drift"]["description"].lower()
    assert "%" in drift and "output travel" in drift and "transverse" in drift


def test_force_curve_keeps_partial_samples_without_claiming_completion(monkeypatch):
    from flexure_designer_gen3.builder import force_curve

    def stopped(comp, **options):
        return {
            "ok": True,
            "ended": "step_budget",
            "reached_stroke": False,
            "step_check": {"status": "inconclusive"},
            "points": [{"input_mm": 0, "force_n": 0}, {"input_mm": 0.01, "force_n": 1}],
        }

    monkeypatch.setattr(force_curve, "force_displacement_curve", stopped)

    async def script(client):
        seed = _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"}))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        result = _ok(await client.call_tool("freeform_force_curve", args))
        after = _ok(await client.call_tool("freeform_get", {"design_id": seed["design_id"]}))
        assert after["builder_validation"] == seed["builder_validation"]
        return result

    result = session(script)
    assert result["validation"]["status"] == "incomplete"
    assert result["trace"] == stopped(None)


@pytest.mark.slow
@pytest.mark.parametrize("guided,expected", [
    (False, "not_found_within_limits"), (True, "bistable"),
])
def test_freeform_snapped_shape_alone_does_not_establish_stability(guided, expected):
    from dataclasses import replace

    from flexure_designer_gen3.builder.bistable_toggle import build_bistable_toggle
    from flexure_designer_gen3.builder.composition import Anchor, composition_to_dict

    toggle = build_bistable_toggle()
    if guided:
        drive = next(a for a in toggle.anchors if a.role == "input")
        pin = Anchor("apex_rotation", "mount", drive.x_mm, drive.y_mm, pin_dofs=("rz",))
        toggle = replace(toggle, anchors=(*toggle.anchors, pin))

    async def script(client):
        body = {"composition": composition_to_dict(toggle)}
        seed = _ok(await client.call_tool("freeform_new", body))
        args = {"design_id": seed["design_id"], "revision": seed["revision"]}
        return _ok(await client.call_tool("freeform_bistable_states", args))

    result = session(script)
    assert result["states"]["has_snap"]
    assert result["states"]["metrics"]["bistable_result"] == expected
    assert result["validation"]["status"] == "info"
    assert result["validation"]["label"].startswith("Locally stable") == guided
    assert "-Y" in result["validation"]["detail"]
    if guided:
        metrics = result["states"]["metrics"]
        assert metrics["max_path_stress_mpa"] > metrics["path_stress_limit_mpa"]
        assert "exceeds the 1500 MPa limit" in result["validation"]["detail"]
