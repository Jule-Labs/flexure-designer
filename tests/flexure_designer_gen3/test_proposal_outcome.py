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

    async def replay(max_force, budget, widths):
        assert widths == loop.WIDTHS_MM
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


@pytest.mark.parametrize("options, count, winner", [
    (["--budget", "2"], 2, 0.42),
    ([], 4, 0.40),
    (["--max-force", "3"], 4, None),
])
def test_custom_widths(monkeypatch, tmp_path, options, count, winner):
    output = tmp_path / "run"
    widths = [0.45, 0.42, 0.50, 0.40]
    flags = [arg for width in widths for arg in ("--width-mm", str(width))]
    monkeypatch.setattr(sys, "argv", ["proposal_loop", str(output), *flags, *options])
    loop.main()
    report = json.loads((output / "comparison.json").read_text())
    assert report["widths_mm"] == widths
    assert report["budget"] == count
    assert [row["left_width_mm"] for row in report["trials"]] == widths[:count]
    if count > 2:
        unchanged = report["trials"][2]
        assert unchanged["failed"] and "force_n" not in unchanged
    project = output / "selected.flexure.json"
    if winner is None:
        assert report["selected"] is None and not project.exists()
        return
    data = json.loads(project.read_text())["designs"][0]["data"]
    assert data["settings"]["tuning"]["locked"] == ["right_blade"]
    modules = {m["instance_id"]: m for m in data["composition"]["modules"]}
    assert modules["left_blade"]["parameters"]["thickness_mm"] == winner
    assert modules["right_blade"]["parameters"]["thickness_mm"] == 0.5


@pytest.mark.parametrize("options", [
    "--width-mm nan", "--width-mm inf", "--width-mm 0", "--width-mm -1",
    "--width-mm 0.4 --width-mm 0.40", "--budget 0", "--width-mm 0.4 --budget 2",
])
def test_invalid_plan_stops_before_replay(monkeypatch, tmp_path, options):
    output = tmp_path / "run"
    monkeypatch.setattr(loop, "build_server", lambda: pytest.fail("unexpected server start"))
    monkeypatch.setattr(sys, "argv", ["proposal_loop", str(output), *options.split()])
    with pytest.raises(SystemExit) as exc:
        loop.main()
    assert exc.value.code == 2
    assert not output.exists()
