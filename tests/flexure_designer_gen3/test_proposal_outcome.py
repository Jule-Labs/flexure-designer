"""CLI summaries distinguish unevaluated trials from scored failures."""

import json
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")

import anyio  # noqa: E402

from flexure_designer_gen3 import proposal_loop as loop  # noqa: E402


@pytest.mark.parametrize(
    "content, reason",
    [
        ([], "tool failed without error text"),
        ([SimpleNamespace(), SimpleNamespace(text="missing example")], "missing example"),
    ],
)
def test_tool_error_uses_first_available_text(content, reason):
    async def call_tool(tool, args):
        return SimpleNamespace(is_error=True, content=content)

    with pytest.raises(ValueError, match=f"freeform_new: {reason}"):
        anyio.run(loop._call, SimpleNamespace(call_tool=call_tool), "freeform_new")


@pytest.mark.parametrize(
    "forces, selected, message",
    [
        ([None, None], None, "No proposal could be evaluated. See comparison.json."),
        ([7, 8], None, "No eligible proposal."),
        ([7, None], None, "No eligible proposal. Evaluated 1 of 2 trials. See comparison.json."),
        ([None, 4], "guide", "Selected guide. Evaluated 1 of 2 trials. See comparison.json."),
        ([4], "guide", "Selected guide"),
    ],
)
def test_cli_outcome(monkeypatch, tmp_path, capsys, forces, selected, message):
    output = tmp_path / "run"
    trials = [{"force_n": f} if f is not None else {"failed": ["missing seed"]} for f in forces]
    report = {"selected": selected, "trials": trials}

    async def replay(max_force, budget):
        return report, {"id": selected} if selected else None

    monkeypatch.setattr(loop, "replay", replay)
    monkeypatch.setattr(sys, "argv", ["proposal_loop", str(output), "--budget", str(len(trials))])
    if all(f is None for f in forces):
        with pytest.raises(SystemExit) as exc:
            loop.main()
        assert exc.value.code == 1
    else:
        loop.main()
    assert capsys.readouterr().out.strip() == message
    assert json.loads((output / "comparison.json").read_text()) == report
    assert (output / "selected.flexure.json").exists() == bool(selected)
