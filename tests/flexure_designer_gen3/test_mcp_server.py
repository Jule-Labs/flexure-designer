"""MCP tools over the local routes. Use a slow test for the real verification."""

import json
import subprocess
import sys
import threading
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
    assert fields["process"]["options"] == ["wire_edm", "laser"]
    indexer = {f["name"]: f["unit"] for f in data["indexer"]["brief"]}
    assert indexer["pitch_mm"] == "mm" and indexer["effort_n"] == "N"
    families = _ok(session(lambda c: c.call_tool("list_families", {})))
    assert families["point_design"]["kinds"] == ["guide", "reducer", "auto"]
    assert set(families["indexer"]["families"]) == {"wave", "soft", "arch", "open", "wide"}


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
        text=True,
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
