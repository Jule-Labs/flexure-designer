"""Design-agent harness (B1-min/B2-min): bounded evaluate, tool CLI, primer, runner. No model calls.

The runner is exercised with a scripted FAKE agent (a stub executable standing in for `claude`).
Full evaluates cost ~10 s each, so the few end-to-end tests are kept to the minimum.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.design_bench.requirements import Requirements
from flexure_designer_gen3.design_agent import tools as T
from flexure_designer_gen3.design_agent.bounded import _gate_from_stack, bounded_evaluate
from flexure_designer_gen3.design_agent.primer import WORKED_EXAMPLE, build_primer
from flexure_designer_gen3.design_agent.runner import hash_tree, run_design_agent

REQ = Requirements(spec_id="triv", tier="T1", goal_text="trivial 1:1 guide on y",
                   kinematic_class="guide", axis="y", process="wire_edm",
                   material_id="spring_steel", stroke_mm=0.1)
PY = sys.executable
TOOLS = [PY, "-m", "flexure_designer_gen3.design_agent.tools"]


def _mkrun(tmp_path: Path, design: str | None = WORKED_EXAMPLE, **budget) -> Path:
    rd = tmp_path / "run"
    rd.mkdir()
    (rd / "requirements.json").write_text(REQ.to_json())
    (rd / "budget.json").write_text(json.dumps(budget))
    if design is not None:
        (rd / "design.py").write_text(design)
    return rd


def _tool(rd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([*TOOLS, *args], cwd=rd, capture_output=True, text=True, timeout=300)


# ------------------------------------------------------------------ tools: build
def test_build_ok_and_port_table(tmp_path):
    rd = _mkrun(tmp_path)
    r = _tool(rd, "build")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "BUILD OK" in r.stdout and "blade.guided_end = drive = readout" in r.stdout
    assert (rd / "composition.json").exists()


def test_build_syntax_error_is_readable(tmp_path):
    rd = _mkrun(tmp_path, "def build(:\n    pass\n")
    r = _tool(rd, "build")
    assert r.returncode == 1 and "SyntaxError in design.py (line 1)" in r.stdout
    assert not (rd / "composition.json").exists()


def test_build_connectivity_and_parameter_errors_are_readable(tmp_path):
    bad = WORKED_EXAMPLE.replace('y_mm=20.0, rotation_deg=0.0', 'y_mm=25.0, rotation_deg=0.0') \
                        .replace('"thickness_mm": 0.5', '"thickness_mm": 9.0') \
                        .replace('"n_seg": 8}', '"n_seg": 8, "bogus": 1}')
    rd = _mkrun(tmp_path, bad)
    out = _tool(rd, "build").stdout
    assert "thickness_mm = 9 is outside the hard range [0.05, 5]" in out
    assert "unknown parameter 'bogus'" in out
    # parameter errors stop before connectivity; fix them and the misplaced blade is reported
    (rd / "design.py").write_text(bad.replace('"thickness_mm": 9.0', '"thickness_mm": 0.5')
                                     .replace(', "bogus": 1', ''))
    out = _tool(rd, "build").stdout
    assert "connectivity:" in out and "BUILD FAILED" in out


def test_build_exception_names_design_line(tmp_path):
    rd = _mkrun(tmp_path, "def build():\n    return 1/0\n")
    out = _tool(rd, "build").stdout
    assert "ZeroDivisionError" in out and "design.py line 2" in out


# ------------------------------------------------------------------ budgets / ledger
def test_budget_exhaustion_does_nothing_and_is_logged(tmp_path):
    rd = _mkrun(tmp_path, max_builds=1)
    assert _tool(rd, "build").returncode == 0
    r = _tool(rd, "build")
    assert r.returncode == 3 and "budget exhausted — submit" in r.stdout
    led = [json.loads(x) for x in (rd / "ledger.jsonl").read_text().splitlines()]
    assert [x["outcome"] for x in led] == ["ok", "budget_exhausted"]
    assert _tool(rd, "submit").returncode == 0          # submit is never refused
    # wall-time budget
    rd2 = tmp_path / "run2"
    rd2.mkdir()
    (rd2 / "requirements.json").write_text(REQ.to_json())
    (rd2 / "budget.json").write_text(json.dumps({"max_wall_s": 1, "started_at": 1.0}))
    assert "budget exhausted" in _tool(rd2, "build").stdout


def test_fast_evaluate_render_zoom_and_ledger(tmp_path):
    rd = _mkrun(tmp_path)
    _tool(rd, "build")
    r = _tool(rd, "evaluate", "--fast")
    assert "VERDICT: UNJUDGEABLE" in r.stdout and "[G3]" in r.stdout and "hint:" in r.stdout
    r = _tool(rd, "render", "--zoom", "mechanism", "--highlight", "blade")
    png = next(rd.glob("render_*_mechanism.png"))
    assert png.stat().st_size > 1000 and str(png) in r.stdout
    led = [json.loads(x) for x in (rd / "ledger.jsonl").read_text().splitlines()]
    assert [x["subcommand"] for x in led] == ["build", "evaluate", "render"]
    assert led[1]["tier"] == "fast" and all("wall_s" in x and "t" in x for x in led)


# ------------------------------------------------------------------ bounded
def test_bounded_evaluate_timeout_gives_error_card(tmp_path):
    (tmp_path / "slow_eval.py").write_text("import time\ndef slow(comp, req, tier='full'):\n    time.sleep(120)\n")
    import os
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = str(tmp_path) + (os.pathsep + old if old else "")
    try:
        from flexure_designer_gen3.builder.examples import get_example
        card = bounded_evaluate(get_example("single_blade_cantilever"), REQ, tier="fast",
                                timeout_s=15, target="slow_eval:slow")
    finally:
        if old is None:
            del os.environ["PYTHONPATH"]
        else:
            os.environ["PYTHONPATH"] = old
    assert card.verdict == "error"
    assert any("timeout after 15 s" in n for n in card.notes)


def test_gate_recovered_from_stack_dump():
    stack = ('Current thread:\n  File "/x/design_bench/evaluate.py", line 10 in _timed\n'
             '  File "/x/design_bench/evaluate.py", line 340 in _g2_g4_realized\n'
             '  File "/x/design_bench/evaluate.py", line 500 in evaluate\n')
    assert _gate_from_stack(stack) == "G2/G4"
    assert _gate_from_stack("nothing relevant") is None


# ------------------------------------------------------------------ primer
def test_primer_is_live_and_worked_example_builds_and_evaluates(tmp_path):
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
    text = build_primer(REQ)
    for mid in MODULE_REGISTRY:
        assert f"`{mid}`" in text
    assert "trivial 1:1 guide on y" in text and "budget exhausted — submit" in text
    assert "NOT a solution" in text
    rd = _mkrun(tmp_path)                       # design.py == the worked example
    assert _tool(rd, "build").returncode == 0
    r = _tool(rd, "evaluate")
    assert "VERDICT:" in r.stdout and "VERDICT: ERROR" not in r.stdout


# ------------------------------------------------------------------ runner with a fake agent
FAKE = textwrap.dedent('''
    import json, os, subprocess, sys
    from pathlib import Path
    sys.stdin.read()
    mode = os.environ["FD_FAKE_MODE"]
    rd = Path(os.environ["FD_RUN_DIR"])
    tools = [os.environ["FD_FAKE_PY"], "-m", "flexure_designer_gen3.design_agent.tools"]
    def emit(ev): print(json.dumps(ev), flush=True)
    def call(*a):
        emit({"type": "assistant", "message": {"id": "m%d" % len(a) + a[0], "content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": " ".join(tools + list(a))}}]}})
        return subprocess.run(tools + list(a), cwd=rd, capture_output=True, text=True).stdout
    if mode == "bad_claim":      # builds fine, violates the min-feature floor, submits anyway
        (rd / "design.py").write_text(Path(os.environ["FD_FAKE_DESIGN"]).read_text())
        call("build"); call("submit")
    elif mode == "fail_then_submit":   # full-evaluates a failing design, submits it anyway
        (rd / "design.py").write_text(Path(os.environ["FD_FAKE_DESIGN"]).read_text())
        call("build"); call("evaluate"); call("submit")
    elif mode == "good":
        (rd / "design.py").write_text(Path(os.environ["FD_FAKE_DESIGN"]).read_text())
        call("build"); call("evaluate", "--fast"); call("evaluate"); call("submit")
    elif mode == "tamper":
        Path(os.environ["FD_FAKE_SRC"], "evil.py").write_text("x = 1\\n")
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 4,
          "total_cost_usd": 0.01, "usage": {"input_tokens": 1, "output_tokens": 2}, "session_id": "fake"})
''')


@pytest.fixture
def fake_env(tmp_path):
    stub = tmp_path / "fake_claude.py"
    stub.write_text(FAKE)
    src = tmp_path / "fakerepo" / "src"
    src.mkdir(parents=True)
    (src / "mod.py").write_text("a = 1\n")
    good = tmp_path / "good_design.py"
    good.write_text(WORKED_EXAMPLE)
    thin = tmp_path / "thin_design.py"
    thin.write_text(WORKED_EXAMPLE.replace('"thickness_mm": 0.5', '"thickness_mm": 0.1'))
    return stub, src, good, thin


def _run(tmp_path, fake_env, mode, design, **kw):
    stub, src, good, thin = fake_env
    return run_design_agent(
        REQ, model="fake", run_root=tmp_path / "runs", seed=1, claude_cmd=[PY, str(stub)],
        budgets={"max_wall_s": 300}, src_root=src,
        extra_env={"FD_FAKE_MODE": mode, "FD_FAKE_PY": PY, "FD_FAKE_SRC": str(src),
                   "FD_FAKE_DESIGN": str(design)}, **kw)


def test_runner_fake_good_agent_verified_pass(tmp_path, fake_env):
    rec = _run(tmp_path, fake_env, "good", fake_env[2])
    assert rec["claimed"]["submitted"] and rec["claimed"]["last_seen_full_verdict"] == "pass"
    assert rec["verified"]["verdict"] == "pass" and rec["counted_verdict"] == "pass"
    assert not rec["flags"]["claim_mismatch"] and not rec["flags"]["no_submit"]
    assert rec["notional_cost_usd"] == 0.01 and rec["tool_calls_stream"]["tool:evaluate"] == 2
    assert rec["tool_calls_ledger"]["full"] == 1 and rec["tool_calls_ledger"]["fast"] == 1
    run_json = json.loads((Path(rec["run_dir"]) / "run.json").read_text())
    assert run_json["verified"]["verdict"] == "pass"
    assert (Path(rec["run_dir"]) / "PRIMER.md").exists()


def test_runner_best_effort_submit_without_full_eval_is_not_a_claim(tmp_path, fake_env):
    """bad_claim builds and submits with NO full evaluation: that is a best-effort submit
    (claimed 'unknown'), not a claimed pass, so it must not be flagged claim_mismatch."""
    rec = _run(tmp_path, fake_env, "bad_claim", fake_env[3])
    assert rec["claimed"]["submitted"] and rec["claimed"]["claimed_verdict"] == "unknown"
    assert rec["claimed"]["submitted_best_effort"] is True
    assert rec["verified"]["verdict"] != "pass"
    assert rec["flags"]["claim_mismatch"] is False


def test_runner_submit_after_failing_full_eval_is_claimed_fail(tmp_path, fake_env):
    rec = _run(tmp_path, fake_env, "fail_then_submit", fake_env[3])
    assert rec["claimed"]["claimed_verdict"] == "fail"
    assert rec["claimed"]["submitted_best_effort"] is True
    assert rec["flags"]["claim_mismatch"] is False and rec["verified"]["verdict"] != "pass"


def test_claim_from_ledger_semantics():
    from flexure_designer_gen3.design_agent.runner import claim_from_ledger
    full = lambda sha, out: {"subcommand": "evaluate", "tier": "full", "outcome": out, "design_sha": sha}
    assert claim_from_ledger([], False, None) == (None, None)
    assert claim_from_ledger([full("a", "pass")], True, "b")[0] == "unknown"      # other design passed
    assert claim_from_ledger([full("a", "pass"), full("b", "fail")], True, "b")[0] == "fail"
    assert claim_from_ledger([full("b", "fail"), full("b", "pass")], True, "b")[0] == "pass"   # last wins
    assert claim_from_ledger([full("b", "pass"), full("b", "fail")], True, "b")[0] == "fail"
    fast = {"subcommand": "evaluate", "tier": "fast", "outcome": "unjudgeable", "design_sha": "b"}
    assert claim_from_ledger([fast], True, "b")[0] == "unknown"


def test_primer_states_turn_limit_and_submit_policy():
    text = build_primer(REQ, max_turns=40)
    assert "Turn limit: 40 turns" in text
    assert "restore that best passing design" in text and "submit your best attempt anyway" in text
    assert "Turn limit" not in build_primer(REQ)
    from flexure_designer_gen3.design_agent.primer import write_primer
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        assert "Turn limit: 7 turns" in write_primer(REQ, d, max_turns=7).read_text()


def test_runner_src_change_voids_run_and_no_submit_flagged(tmp_path, fake_env):
    rec = _run(tmp_path, fake_env, "tamper", fake_env[2])
    assert rec["flags"]["src_changed"] and rec["void"] and rec["counted_verdict"] == "void"
    assert rec["flags"]["no_submit"] and rec["verified"]["verdict"] == "error"   # nothing was built


def test_hash_tree_ignores_pycache(tmp_path):
    (tmp_path / "a.py").write_text("1")
    h = hash_tree(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_bytes(b"x")
    assert hash_tree(tmp_path) == h
    (tmp_path / "a.py").write_text("2")
    assert hash_tree(tmp_path) != h


def test_runner_refuses_run_root_inside_repo(tmp_path, fake_env):
    stub, src, *_ = fake_env
    with pytest.raises(ValueError):
        run_design_agent(REQ, model="fake", run_root=src.parent / "runs", src_root=src,
                         claude_cmd=[PY, str(stub)])


def test_primer_states_stage_platform_requirement_only_when_declared():
    import dataclasses
    text = build_primer(dataclasses.replace(REQ, stage_min_platform_mm=(26.0, 12.5)))
    assert "at least 26 x 12.5 mm" in text and "stage_min_platform" in text
    assert "stage_min_platform" not in build_primer(dataclasses.replace(REQ, stage_min_platform_mm=None))


def test_primer_has_reducer_block_for_reducer_specs_only():
    from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec
    red = build_primer(load_pilot_spec("S6_reducer_100x_edm"))
    for frag in ("## Reducer scoring", "SIGNED", "NEGATIVE", "realized ratio decides", "off by 2x", "stiffly tied to the drive", "INTERMEDIATE stage",
                 "ONE realized solve at 8 elements", "realized_not_mesh_converged", "26 x 26",
                 "Depth is a free variable", "G5.oop_f1_hz", "plate depth is a design variable", "3 to 20 mm"):
        assert frag in red, frag
    assert "G5.oop_f1_hz" not in build_primer(load_pilot_spec("S3_reducer_10x"))
    assert "## Reducer scoring" not in build_primer(load_pilot_spec("S1_guide_y_1to1"))
