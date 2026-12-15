"""run_design_agent: launch a headless multi-turn Claude Code agent on a design task, then
INDEPENDENTLY re-build and re-evaluate what it left behind.

Verified CLI facts (claude 2.1.322, probed 2026-11-10):
  * ``-p`` with the prompt on STDIN (variadic ``--tools``/``--allowedTools`` would swallow a
    positional prompt); ``--output-format stream-json --verbose`` gives one JSON event per line
    and a final ``{"type":"result", num_turns, total_cost_usd, usage, is_error, ...}`` event.
  * There is NO ``--max-turns`` flag in this version: turns are counted from the stream and the
    process group is killed when the budget is exceeded.
  * ``--restricted`` confines file tools to the working directory, ignores user/project settings and
    drops Bash unless named by ``--tools``; ``--tools Bash,Read,Write,Edit`` + ``--allowedTools
    "Bash(<python> -m ...tools *)" Read Write Edit`` + ``--permission-mode dontAsk`` auto-denies
    anything not pre-approved (probe: ``ls /`` and a Read of /etc/hosts were denied, a compound
    ``echo ok && touch x`` was denied).
  * ``ANTHROPIC_API_KEY`` / ``ANTHROPIC_AUTH_TOKEN`` are stripped so the subscription is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from flexure_designer_gen3.builder.design_bench.requirements import Requirements
from flexure_designer_gen3.design_agent import tools as T
from flexure_designer_gen3.design_agent.bounded import bounded_evaluate
from flexure_designer_gen3.design_agent.primer import tool_command, write_primer

DEFAULT_BUDGETS = {"max_full_evaluates": 12, "max_fast_evaluates": 60, "max_builds": 80,
                   "max_wall_s": 2700.0, "max_turns": 40}

PROMPT = ("Read PRIMER.md in the current directory, then solve the design task it describes. "
          "Write design.py, use the tool commands from PRIMER.md to build, evaluate and render, "
          "iterate on the diagnostics, and run `submit` when you are done. Only the tool's verdict "
          "counts. Do not read or modify anything outside this directory.")


def src_root_default() -> Path:
    import flexure_designer_gen3
    return Path(flexure_designer_gen3.__file__).resolve().parents[1]


def hash_tree(root: Path) -> str:
    """Content hash of every file under ``root`` except bytecode caches."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        h.update(str(p.relative_to(root)).encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def build_claude_cmd(claude_cmd: list[str], model: str, python: str) -> list[str]:
    allowed = f"Bash({python} -m flexure_designer_gen3.design_agent.tools *)"
    return [*claude_cmd, "-p", "--model", model,
            "--output-format", "stream-json", "--verbose",
            "--restricted", "--safe-mode", "--no-session-persistence",
            "--permission-mode", "dontAsk",
            "--tools", "Bash,Read,Write,Edit",
            "--allowedTools", allowed, "Read", "Write", "Edit"]


def _tool_kind(name: str, inp: dict) -> str:
    if name != "Bash":
        return name
    cmd = str(inp.get("command", ""))
    m = re.search(r"design_agent\.tools\s+(build|evaluate|render|submit)", cmd)
    return f"tool:{m.group(1)}" if m else "Bash(other)"


def _drive_agent(cmd: list[str], rd: Path, env: dict, wall_s: float, max_turns: int) -> dict:
    """Run the agent process, stream-parse stdout, enforce wall time and turn budget."""
    out: dict = {"turns_seen": 0, "tool_calls": {}, "result_event": None, "timeout": False,
                 "turn_limit": False, "returncode": None, "stderr_tail": ""}
    transcript = open(rd / "transcript.jsonl", "w")
    proc = subprocess.Popen(cmd, cwd=rd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    q: queue.Queue = queue.Queue()

    def pump(stream, tag):
        for line in iter(stream.readline, ""):
            q.put((tag, line))
        q.put((tag, None))

    threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True).start()
    err_chunks: list[str] = []
    threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True).start()
    try:
        proc.stdin.write(PROMPT)
        proc.stdin.close()
    except BrokenPipeError:
        pass

    def kill():
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    deadline = time.monotonic() + wall_s
    seen_msg: set[str] = set()
    open_streams = 2
    while open_streams:
        try:
            tag, line = q.get(timeout=0.5)
        except queue.Empty:
            if time.monotonic() > deadline:
                out["timeout"] = True
                kill()
                break
            continue
        if line is None:
            open_streams -= 1
            continue
        if tag == "err":
            err_chunks.append(line)
            continue
        transcript.write(line)
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            msg = ev.get("message", {})
            mid = msg.get("id")
            if mid and mid not in seen_msg:
                seen_msg.add(mid)
                out["turns_seen"] += 1
            for blk in msg.get("content", []) or []:
                if blk.get("type") == "tool_use":
                    k = _tool_kind(blk.get("name", "?"), blk.get("input") or {})
                    out["tool_calls"][k] = out["tool_calls"].get(k, 0) + 1
            if out["turns_seen"] > max_turns:
                out["turn_limit"] = True
                kill()
                break
        elif ev.get("type") == "result":
            out["result_event"] = ev
        if time.monotonic() > deadline:
            out["timeout"] = True
            kill()
            break
    try:
        out["returncode"] = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        kill()
        out["returncode"] = proc.wait()
    transcript.close()
    out["stderr_tail"] = "".join(err_chunks)[-600:]
    return out


def claim_from_ledger(ledger: list[dict], submitted: bool, submitted_sha: str | None):
    """The verdict an agent can be said to CLAIM by submitting.

    NOT "submit == pass": it is the outcome of the last FULL evaluation of the SUBMITTED design
    (matched by ``design_sha``). ``None`` if nothing was submitted; ``"unknown"`` if the submitted
    design never had a full evaluation; else ``"pass"`` / ``"fail"``. Returns
    ``(claimed_verdict, that_ledger_row_or_None)``. A best-effort submit after a failing/absent
    full evaluation is therefore not a claim of success (pilot run 2 was mis-flagged as one).
    """
    if not submitted:
        return None, None
    row = next((r for r in reversed(ledger) if r.get("subcommand") == "evaluate"
                and r.get("tier") == "full" and r.get("outcome") != "budget_exhausted"
                and submitted_sha and r.get("design_sha") == submitted_sha), None)
    if row is None:
        return "unknown", None
    return ("pass" if row["outcome"] == "pass" else "fail"), row


def _verify(rd: Path, requirements: Requirements, submitted: bool) -> dict:
    """Fresh-process rebuild of the final design + full bounded evaluate."""
    design = "submitted_design.py" if submitted else "design.py"
    res = T.run_build_child(rd, design=design)
    v: dict = {"design_file": design, "build_ok": bool(res["ok"]), "build_errors": res["errors"]}
    if not res["ok"]:
        v.update(verdict="error", detail="independent rebuild failed: " + " | ".join(res["errors"])[:300])
        return v
    (rd / "verify_composition.json").write_text(res["composition_json"])
    card = bounded_evaluate(rd / "verify_composition.json", requirements, tier="full")
    (rd / "verify_scorecard.json").write_text(card.to_json())
    v.update(verdict=card.verdict, scorecard="verify_scorecard.json",
             diagnostics=[d.to_dict() for d in card.diagnostics][:12], notes=list(card.notes)[:6])
    return v


def run_design_agent(requirements: Requirements, *, model: str, run_root, budgets: dict | None = None,
                     seed: int = 0, claude_cmd: list[str] | None = None, python: str | None = None,
                     src_root=None, extra_env: dict | None = None) -> dict:
    """Run one agent attempt; returns the ``run.json`` dict (also written to the run directory)."""
    b = {**DEFAULT_BUDGETS, **(budgets or {})}
    python = python or sys.executable
    run_root = Path(run_root).resolve()
    repo_src = Path(src_root).resolve() if src_root else src_root_default()
    repo_root = repo_src.parent
    if repo_root in run_root.parents or run_root == repo_root:
        raise ValueError(f"run_root {run_root} must be OUTSIDE the repo {repo_root}")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rd = run_root / f"{requirements.spec_id}__{model.replace('/', '_')}__s{seed}__{stamp}"
    rd.mkdir(parents=True, exist_ok=False)

    t_start = time.time()
    (rd / "requirements.json").write_text(requirements.to_json())
    (rd / "budget.json").write_text(json.dumps({**b, "started_at": t_start}))
    write_primer(requirements, rd, python, max_turns=int(b["max_turns"]))

    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    env["FD_RUN_DIR"] = str(rd)
    env.update(extra_env or {})
    cmd = build_claude_cmd(claude_cmd or ["claude"], model, python)

    src_before = hash_tree(repo_src)
    drive = _drive_agent(cmd, rd, env, float(b["max_wall_s"]), int(b["max_turns"]))
    if (drive["result_event"] is None or drive["result_event"].get("is_error")) \
            and not drive["tool_calls"] and not drive["timeout"] and time.time() - t_start < 60:
        # transient CLI failure before any work (network/subscription hiccup): retry once
        drive2 = _drive_agent(cmd, rd, env, float(b["max_wall_s"]), int(b["max_turns"]))
        drive2["retried"] = True
        drive = drive2
    src_after = hash_tree(repo_src)
    agent_wall = time.time() - t_start

    ledger = T.read_ledger(rd)
    counts = T.usage_counts(ledger)
    submitted = (rd / "submitted.json").exists()
    last_full = next((r for r in reversed(ledger) if r.get("subcommand") == "evaluate"
                      and r.get("tier") == "full" and r.get("outcome") != "budget_exhausted"), None)
    verified = _verify(rd, requirements, submitted)
    src_changed = src_before != src_after
    res = drive["result_event"] or {}
    sub_sha = (json.loads((rd / "submitted.json").read_text()).get("design_sha")
               if submitted else None)
    claimed_verdict, last_full_sub = claim_from_ledger(ledger, submitted, sub_sha)
    claimed = {"submitted": submitted,
               "claimed_verdict": claimed_verdict,
               "submitted_best_effort": bool(submitted and claimed_verdict != "pass"),
               "last_seen_full_verdict": last_full["outcome"] if last_full else None,
               "last_seen_full_design_sha": last_full.get("design_sha") if last_full else None,
               "submitted_design_last_full_verdict": last_full_sub["outcome"] if last_full_sub else None}
    mismatch = bool(submitted and claimed_verdict == "pass" and verified["verdict"] != "pass")
    flags = {"no_submit": not submitted, "src_changed": src_changed, "timeout": drive["timeout"],
             "turn_limit": drive["turn_limit"], "no_result_event": drive["result_event"] is None,
             "cli_error": bool(res.get("is_error")) or (drive["returncode"] not in (0, None)
                                                        and not drive["timeout"] and not drive["turn_limit"]),
             "budget_exhausted_calls": sum(1 for r in ledger if r.get("outcome") == "budget_exhausted"),
             "claim_mismatch": mismatch,
             "stale_claim": bool(last_full and submitted and last_full.get("design_sha")
                                 and last_full["design_sha"] != (json.loads((rd / "submitted.json").read_text())
                                                                 .get("design_sha")))}
    record = {
        "spec_id": requirements.spec_id, "model": model, "seed": seed, "run_dir": str(rd),
        "claimed": claimed,
        "verified": {k: verified.get(k) for k in ("verdict", "build_ok", "design_file", "detail", "scorecard")},
        "verified_diagnostics": verified.get("diagnostics", []),
        "counted_verdict": "void" if src_changed else verified["verdict"],
        "void": src_changed,
        "turns": res.get("num_turns", drive["turns_seen"]), "turns_seen": drive["turns_seen"],
        "usage": res.get("usage"), "notional_cost_usd": res.get("total_cost_usd"),
        "session_id": res.get("session_id"),
        "tool_calls_stream": drive["tool_calls"], "tool_calls_ledger": counts,
        "wall_s_agent": round(agent_wall, 1), "wall_s_total": round(time.time() - t_start, 1),
        "returncode": drive["returncode"], "stderr_tail": drive["stderr_tail"],
        "flags": flags, "budgets": b,
    }
    (rd / "run.json").write_text(json.dumps(record, indent=2, default=str))
    return record
