"""bounded_evaluate: run design_bench.evaluate in a child process with a hard timeout.

evaluate(full)'s realized-FEA step can hang for 15+ minutes on bad geometry, so EVERY caller
(tools.py, runner.py) goes through here. On timeout the whole child process group is killed and a
fail-closed ``error`` scorecard is returned; the gate that was running is recovered (best effort)
from a faulthandler stack dump taken just before the kill.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from flexure_designer_gen3.builder.design_bench.requirements import Requirements
from flexure_designer_gen3.builder.design_bench.scorecard import DesignScorecard, Diagnostic

DEFAULT_TIMEOUT_S = {"full": 300.0, "fast": 60.0}
DEFAULT_TARGET = "flexure_designer_gen3.builder.design_bench.evaluate:evaluate"

# function name (in the evaluate module) -> gate label, for the timeout diagnostic
_FUNC_TO_GATE = (("_g2_g4_realized", "G2/G4"), ("_g5", "G5"), ("_g1", "G1"), ("_g0_g3", "G0/G3"),
                 ("_g3", "G3"), ("_axis_check", "G0"), ("_graded", "graded"))


def _error_card(req: Requirements, tier: str, note: str, gate: str = "evaluate",
                metric: str = "evaluate_error", value: float = 0.0, limit: float = 0.0,
                hint: str | None = None) -> DesignScorecard:
    diag = Diagnostic(gate, metric, float(value), float(limit), -1.0, (), "closed-form",
                      hint or note)
    return DesignScorecard(req.spec_id, tier, "error", {}, (diag,), {}, (), (note,))


def _gate_from_stack(text: str) -> str | None:
    for line in text.splitlines():
        if "design_bench/evaluate.py" not in line and "design_bench\\evaluate.py" not in line:
            continue
        # faulthandler frames: '  File "...", line N in funcname' (innermost first)
        name = line.rsplit(" in ", 1)[-1].strip()
        for prefix, g in _FUNC_TO_GATE:
            if name.startswith(prefix):
                return g
    return None


def _kill_group(proc: subprocess.Popen) -> None:
    if hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        pass


def bounded_evaluate(comp, requirements: Requirements, *, tier: str = "full",
                     timeout_s: float | None = None, target: str = DEFAULT_TARGET) -> DesignScorecard:
    """Evaluate ``comp`` (a Composition or a path to composition JSON) in a child process.

    Never raises for evaluation problems: timeout / crash / garbled output -> ``error`` card.
    ``target`` ("module:function") exists so tests can substitute a slow evaluator.
    """
    if tier not in ("fast", "full"):
        raise ValueError(f"unknown tier {tier!r}; expected 'fast' or 'full'")
    timeout = float(timeout_s if timeout_s is not None else DEFAULT_TIMEOUT_S[tier])
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="fd_bounded_") as td:
        td = Path(td)
        comp_path = td / "composition.json"
        if isinstance(comp, (str, Path)):
            comp_path.write_text(Path(comp).read_text())
        else:
            from flexure_designer_gen3.builder.composition import composition_to_json
            comp_path.write_text(composition_to_json(comp))
        req_path, out_path, stack_path = td / "req.json", td / "card.json", td / "stack.txt"
        req_path.write_text(requirements.to_json())
        cmd = [sys.executable, "-m", "flexure_designer_gen3.design_agent.bounded", "--worker",
               str(comp_path), str(req_path), tier, str(out_path), str(stack_path), target]
        env = dict(os.environ)
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                env=env, start_new_session=os.name == "posix")
        try:
            _, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            gate = None
            try:  # ask the worker where it is, then kill the whole group
                if hasattr(signal, "SIGUSR1"):
                    os.kill(proc.pid, signal.SIGUSR1)
                    time.sleep(0.5)
                if stack_path.exists():
                    gate = _gate_from_stack(stack_path.read_text())
            except Exception:  # noqa: BLE001
                pass
            _kill_group(proc)
            where = f" at gate {gate}" if gate else ""
            note = f"timeout after {timeout:g} s{where} (evaluate {tier}); child killed"
            return _error_card(requirements, tier, note, gate or "evaluate", "timeout_s",
                               time.perf_counter() - t0, timeout,
                               hint="evaluation did not finish; the geometry is likely degenerate "
                                    "(near-singular, fused or overlapping members). Simplify it.")
        if proc.returncode != 0 or not out_path.exists():
            tail = (err or "").strip().splitlines()[-3:]
            return _error_card(requirements, tier,
                               f"evaluate child exited {proc.returncode} without a scorecard: "
                               + " | ".join(tail)[:400])
        try:
            return DesignScorecard.from_json(out_path.read_text())
        except Exception as e:  # noqa: BLE001
            return _error_card(requirements, tier, f"unreadable scorecard from child: {e}")


def _worker(argv: list[str]) -> int:
    comp_p, req_p, tier, out_p, stack_p, target = argv
    import faulthandler
    if hasattr(signal, "SIGUSR1"):
        stack_f = open(stack_p, "w")
        faulthandler.register(signal.SIGUSR1, file=stack_f, all_threads=True, chain=False)
    import importlib

    from flexure_designer_gen3.builder.composition import composition_from_json
    mod, fn = target.split(":")
    evaluate = getattr(importlib.import_module(mod), fn)
    req = Requirements.from_json(Path(req_p).read_text())
    try:
        comp = composition_from_json(Path(comp_p).read_text())
        card = evaluate(comp, req, tier=tier)
    except Exception as e:  # noqa: BLE001
        card = _error_card(req, tier, f"evaluate raised {type(e).__name__}: {e}")
    Path(out_p).write_text(card.to_json())
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 8 and sys.argv[1] == "--worker":
        sys.exit(_worker(sys.argv[2:]))
    print(json.dumps({"error": "internal worker module; use bounded_evaluate()"}))
    sys.exit(2)
