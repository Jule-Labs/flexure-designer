"""A passing MCP badge must have supporting coupled audit evidence."""

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402

from flexure_designer_gen3 import proposal_loop as loop  # noqa: E402


def test_badge_alone_cannot_select_a_project(monkeypatch):
    call = loop._call

    async def badge_only(client, tool, **args):
        data = await call(client, tool, **args)
        if tool == "validate_freeform":
            data["audit"] = {"badge": "audit-valid"}
        return data

    monkeypatch.setattr(loop, "_call", badge_only)
    report, project = anyio.run(loop.replay, 5.0, 2)
    assert project is report["selected"] is None
    assert all("force_n" not in row for row in report["trials"])


@pytest.mark.parametrize("field,value", [
    ("coupled_converged", 1),
    ("declared_input_stroke_mm", 0.2),
    ("coupled_sign_ok", False),
    ("coupled_actual_input_stroke_mm", 0.02),
    ("coupled_signed_ratio", -1.0),
    ("max_sum_stress_mpa", float("nan")),
    ("stress_ceiling_mpa", 1.0),
    ("process", "laser"),
    ("passed", False),
])
def test_bad_audit_spends_one_slot_without_scoring(monkeypatch, field, value):
    call = loop._call
    first = True

    async def altered(client, tool, **args):
        nonlocal first
        data = await call(client, tool, **args)
        if tool == "validate_freeform" and first:
            first = False
            audit = data["audit"]
            if field in ("process", "passed"):
                audit = audit["manufacturability_gate"]
            audit[field] = value
        return data

    monkeypatch.setattr(loop, "_call", altered)
    report, project = anyio.run(loop.replay, 5.0, 2)
    rejected, valid = report["trials"]
    assert rejected["failed"] == ["stale or incomplete builder validation"]
    assert "force_n" not in rejected
    assert report["selected"] == valid["design_id"]
    assert project is not None
