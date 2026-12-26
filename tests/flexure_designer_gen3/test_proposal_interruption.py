"""A partial replay must never look like a completed design comparison."""

import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")

from flexure_designer_gen3 import proposal_loop as loop  # noqa: E402


@pytest.mark.parametrize("tool, occurrence", [("validate_freeform", 2), ("freeform_get", 4)])
def test_interrupted_replay_writes_no_outputs(monkeypatch, tmp_path, capsys, tool, occurrence):
    original = loop.Client.call_tool
    calls = 0

    async def interrupted(self, name, args):
        nonlocal calls
        if name == tool:
            calls += 1
            if calls == occurrence:
                return SimpleNamespace(is_error=True, content=[SimpleNamespace(text="unavailable")])
        return await original(self, name, args)

    output = tmp_path / "comparison"
    monkeypatch.setattr(loop.Client, "call_tool", interrupted)
    monkeypatch.setattr(sys, "argv", ["proposal_loop", str(output), "--budget", "3"])
    with pytest.raises(SystemExit) as exc:
        loop.main()
    assert exc.value.code == 1
    assert calls == occurrence
    assert not output.exists()
    captured = capsys.readouterr()
    assert f"{tool}: unavailable" in captured.err
    assert "No report or project was written." in captured.err
    assert "Selected " not in captured.out
    assert "No eligible proposal" not in captured.out
