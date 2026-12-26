"""Rejected starts spend only their own slot in the fixed offline example."""

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402

from flexure_designer_gen3 import proposal_loop as loop  # noqa: E402


@pytest.mark.parametrize("budget", [1, 2])
def test_seed_tool_error_consumes_one_trial(monkeypatch, budget):
    call = loop._call
    calls = []

    async def reject_first(client, tool, **args):
        calls.append(tool)
        if len(calls) == 1:
            raise ValueError("freeform_new: example unavailable")
        return await call(client, tool, **args)

    monkeypatch.setattr(loop, "_call", reject_first)
    report, project = anyio.run(loop.replay, 5.0, budget)
    assert len(report["trials"]) == calls.count("freeform_new") == budget
    assert report["trials"][0] == {
        "design_id": None,
        "revision": None,
        "left_width_mm": 0.7,
        "failed": ["freeform_new: example unavailable"],
    }
    if budget == 1:
        assert calls == ["freeform_new"]
        assert report["selected"] is project is None
    else:
        assert calls[:2] == ["freeform_new", "freeform_new"]
        assert report["trials"][1]["left_width_mm"] == 0.45
        assert report["selected"] == report["trials"][1]["design_id"]
        assert project is not None
