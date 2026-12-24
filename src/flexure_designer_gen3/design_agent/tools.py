"""Design-agent tool CLI.

    python -m flexure_designer_gen3.design_agent.tools <build|evaluate|render|submit> ...

Run from INSIDE a run directory (or set FD_RUN_DIR). The run directory holds:
    requirements.json  budget.json  PRIMER.md   (written by the runner)
    design.py          (written by the agent)
    composition.json   (written by `build`)
    evaluations/       (full scorecard JSON per evaluate call), render_*.png
    ledger.jsonl       (one line per tool call; tool-side accounting is authoritative)
    submitted.json + submitted_design.py   (written by `submit`)
Every call except `submit` is refused once a budget is exhausted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from flexure_designer._json_strict import dumps_strict

DEFAULT_BUDGET = {"max_full_evaluates": 12, "max_fast_evaluates": 60, "max_builds": 80,
                  "max_wall_s": 2700.0}
BUILD_TIMEOUT_S = 60.0
EXHAUSTED_MSG = "budget exhausted — submit"


# --------------------------------------------------------------------------- run-dir plumbing
def run_dir() -> Path:
    return Path(os.environ.get("FD_RUN_DIR") or os.getcwd()).resolve()


def load_budget(rd: Path) -> dict:
    b = dict(DEFAULT_BUDGET)
    p = rd / "budget.json"
    if p.exists():
        b.update(json.loads(p.read_text()))
    return b


def read_ledger(rd: Path) -> list[dict]:
    p = rd / "ledger.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def append_ledger(rd: Path, sub: str, wall_s: float, outcome: str, **extra) -> None:
    rec = {"t": time.time(), "subcommand": sub, "wall_s": round(wall_s, 3), "outcome": outcome}
    rec.update(extra)
    with open(rd / "ledger.jsonl", "a") as f:
        f.write(dumps_strict(rec) + "\n")


def usage_counts(ledger: list[dict]) -> dict[str, int]:
    c = {"full": 0, "fast": 0, "build": 0, "render": 0}
    for r in ledger:
        if r.get("outcome") == "budget_exhausted":
            continue
        s = r.get("subcommand")
        if s == "evaluate":
            c["fast" if r.get("tier") == "fast" else "full"] += 1
        elif s in c:
            c[s] += 1
    return c


def started_at(rd: Path, ledger: list[dict], budget: dict) -> float:
    if budget.get("started_at"):
        return float(budget["started_at"])
    return float(ledger[0]["t"]) if ledger else time.time()


def budget_line(rd: Path) -> str:
    b, led = load_budget(rd), read_ledger(rd)
    c = usage_counts(led)
    left = b["max_wall_s"] - (time.time() - started_at(rd, led, b))
    return (f"budget: full {c['full']}/{b['max_full_evaluates']}, fast {c['fast']}/"
            f"{b['max_fast_evaluates']}, builds {c['build']}/{b['max_builds']}, "
            f"wall left {max(0, left) / 60:.1f} min")


def exhausted_reason(rd: Path, sub: str, tier: str | None) -> str | None:
    b, led = load_budget(rd), read_ledger(rd)
    c = usage_counts(led)
    if time.time() - started_at(rd, led, b) > b["max_wall_s"]:
        return "wall time"
    if sub == "evaluate" and tier == "full" and c["full"] >= b["max_full_evaluates"]:
        return "full evaluates"
    if sub == "evaluate" and tier == "fast" and c["fast"] >= b["max_fast_evaluates"]:
        return "fast evaluates"
    if sub == "build" and c["build"] >= b["max_builds"]:
        return "builds"
    return None


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else None


# --------------------------------------------------------------------------- build
def _format_design_exc(design: str, exc: BaseException) -> str:
    if isinstance(exc, SyntaxError):
        loc = f"line {exc.lineno}" if exc.lineno else "unknown line"
        out = [f"SyntaxError in {design} ({loc}): {exc.msg}"]
        if exc.text:
            out.append("    " + exc.text.rstrip())
            if exc.offset:
                out.append("    " + " " * max(0, exc.offset - 1) + "^")
        return "\n".join(out)
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename.endswith(design)]
    lines = [f"{type(exc).__name__}: {exc}"]
    for f in frames[-4:]:
        lines.append(f"    {design} line {f.lineno} in {f.name}: {(f.line or '').strip()}")
    return "\n".join(lines)


def validate_composition(comp, material_id: str | None = None) -> tuple[list[str], list[str]]:
    """Plain-text (errors, warnings) for a built Composition."""
    from flexure_designer_gen3.builder.composition import Composition
    from flexure_designer_gen3.builder.connectivity import (build_connectivity_graph,
                                                            check_port_connectivity)
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, MATERIALS
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY

    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(comp, Composition):
        return [f"build() must return a Composition, got {type(comp).__name__}"], warnings
    seen: set[str] = set()
    for a in comp.anchors:
        if a.id in seen:
            errors.append(f"duplicate id {a.id!r} (anchor)")
        seen.add(a.id)
    if not any(a.role == "mount" for a in comp.anchors):
        errors.append("no mount anchor: add Anchor(id=..., role='mount', x_mm=..., y_mm=...)")
    if not any(a.role == "input" for a in comp.anchors):
        errors.append("no input anchor: add Anchor(role='input', ..., max_stroke_mm=...)")
    if not any(a.role == "output" for a in comp.anchors):
        warnings.append("no output anchor: the output (what ratio/parasitic are measured on) is undefined")
    if not comp.modules:
        errors.append("composition has no modules")
    inst_ids: set[str] = set()
    for m in comp.modules:
        if m.instance_id in seen or m.instance_id in inst_ids:
            errors.append(f"duplicate id {m.instance_id!r} (module instance / anchor)")
        inst_ids.add(m.instance_id)
        entry = MODULE_REGISTRY.get(m.module_id)
        if entry is None:
            errors.append(f"{m.instance_id}: unknown module_id {m.module_id!r}; valid ids: "
                          f"{sorted(MODULE_REGISTRY)}")
            continue
        specs = {p.name: p for p in entry.parameters}
        for k, v in (m.parameters or {}).items():
            if k == "material":
                if v not in MATERIALS:
                    errors.append(f"{m.instance_id}.material = {v!r}: unknown; valid: {sorted(MATERIALS)}")
                elif material_id and v != material_id:
                    warnings.append(f"{m.instance_id}.material = {v!r} differs from the spec material "
                                    f"{material_id!r}")
            elif k not in specs:
                errors.append(f"{m.instance_id} ({m.module_id}): unknown parameter {k!r}; valid: "
                              f"{sorted(specs)}")
            elif not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                errors.append(f"{m.instance_id}.{k} = {v!r} is not a finite number")
            elif not (specs[k].min <= v <= specs[k].max):
                errors.append(f"{m.instance_id}.{k} = {v:g} is outside the hard range "
                              f"[{specs[k].min:g}, {specs[k].max:g}] {specs[k].units}")
            elif not (specs[k].validated_band[0] <= v <= specs[k].validated_band[1]):
                warnings.append(f"{m.instance_id}.{k} = {v:g} is outside the validated band "
                                f"{specs[k].validated_band} (allowed, but unvalidated)")
        if (material_id and material_id != "spring_steel" and m.module_id in COMPLIANT_MODULE_IDS
                and "material" not in (m.parameters or {})):
            warnings.append(f"{m.instance_id}: no 'material' parameter, so spring_steel is assumed; the "
                            f"spec material is {material_id!r} -> set parameters['material']='{material_id}'")
        for k in specs:
            if k not in (m.parameters or {}):
                warnings.append(f"{m.instance_id}: parameter {k!r} not given; default "
                                f"{specs[k].default:g} is used")
    ref_ok = seen | inst_ids
    for c in comp.connections:
        for ep in (c.from_endpoint, c.to_endpoint):
            head = ep.split(".")[0]
            if head not in ref_ok:
                errors.append(f"connection endpoint {ep!r}: no anchor/instance named {head!r}")
        if c.via_connector_instance and c.via_connector_instance not in inst_ids:
            errors.append(f"connection via {c.via_connector_instance!r}: no such instance")
    if errors:
        return errors, warnings
    try:
        g = build_connectivity_graph(comp)
        issues, warns = check_port_connectivity(comp, g)
        errors += [f"connectivity: {i}" for i in issues]
        warnings += [f"connectivity: {w}" for w in warns]
    except Exception as e:  # noqa: BLE001
        errors.append(f"connectivity check crashed: {type(e).__name__}: {e}")
    return errors, warnings


def port_table(comp) -> list[str]:
    from flexure_designer_gen3.builder.connectivity import (build_connectivity_graph,
                                                            resolve_all_port_worlds)
    try:
        worlds = resolve_all_port_worlds(comp)
        g = build_connectivity_graph(comp)
    except Exception:  # noqa: BLE001
        return []
    lines = ["port world positions (mm) and coincidence groups:"]
    seen: set[str] = set()
    for ref in worlds:
        if ref in seen:
            continue
        group = sorted(g.reachable_from({ref}) & {r for r in worlds
                                                  if math.dist(worlds[r], worlds[ref]) < 0.05})
        seen.update(group or [ref])
        x, y = worlds[ref]
        lines.append(f"  ({x:8.3f}, {y:8.3f})  " + " = ".join(group or [ref]))
    return lines


def _build_worker(out_path: str, design: str = "design.py") -> int:
    import runpy

    from flexure_designer_gen3.builder.composition import composition_to_json
    res: dict = {"ok": False, "errors": [], "warnings": [], "table": []}
    try:
        ns = runpy.run_path(design)
        if not callable(ns.get("build")):
            res["errors"].append(f"{design} must define build() -> Composition (not found)")
        else:
            comp = ns["build"]()
            mid = None
            try:
                mid = json.loads(Path("requirements.json").read_text()).get("material_id")
            except Exception:  # noqa: BLE001
                pass
            errors, warnings = validate_composition(comp, mid)
            res["errors"], res["warnings"] = errors, warnings
            if not errors:
                res["composition_json"] = composition_to_json(comp)
                res["table"] = port_table(comp)
                res["ok"] = True
    except BaseException as e:  # noqa: BLE001 (SyntaxError/SystemExit included)
        res["errors"].append(_format_design_exc(design, e))
    Path(out_path).write_text(dumps_strict(res))
    return 0


def run_build_child(rd: Path, timeout_s: float = BUILD_TIMEOUT_S, design: str = "design.py") -> dict:
    """Run design.py in a child process; return the worker result dict (never raises)."""
    out = rd / ".build_result.json"
    if out.exists():
        out.unlink()
    if not (rd / design).exists():
        return {"ok": False, "errors": [f"{design} not found in run directory"], "warnings": [],
                "table": []}
    code = ("import sys; from flexure_designer_gen3.design_agent.tools import _build_worker; "
            f"sys.exit(_build_worker({str(out)!r}, {design!r}))")
    try:
        proc = subprocess.run([sys.executable, "-c", code], cwd=rd, timeout=timeout_s,
                              capture_output=True, text=True, start_new_session=os.name == "posix")
    except subprocess.TimeoutExpired:
        return {"ok": False, "errors": [f"build timed out after {timeout_s:g} s (infinite loop?)"],
                "warnings": [], "table": []}
    if not out.exists():
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        return {"ok": False, "errors": ["build child crashed: " + " | ".join(tail)[:400]],
                "warnings": [], "table": []}
    return json.loads(out.read_text())


def cmd_build(rd: Path, args) -> tuple[int, str, dict]:
    res = run_build_child(rd)
    comp_p = rd / "composition.json"
    if res["ok"]:
        comp_p.write_text(res["composition_json"])
        print("BUILD OK -> composition.json")
    else:
        if comp_p.exists():
            comp_p.unlink()  # never leave a composition that does not match design.py
        print("BUILD FAILED (composition.json removed):")
    for e in res["errors"]:
        print("  ERROR:", e.replace("\n", "\n         "))
    for w in res["warnings"]:
        print("  warning:", w)
    for line in res.get("table", []):
        print(line)
    return (0 if res["ok"] else 1), ("ok" if res["ok"] else "build_failed"), {
        "design_sha": sha_file(rd / "design.py"), "n_errors": len(res["errors"])}


# --------------------------------------------------------------------------- evaluate
def _fmt(x) -> str:
    return "n/a" if x is None else f"{x:.6g}"


def summarize_scorecard(card) -> str:
    lines = [f"VERDICT: {card.verdict.upper()}   (tier={card.tier}, spec={card.spec_id})"]
    if card.tier == "fast":
        reducer_fast = "G2.realized_ratio_in_over_out" in card.gate_inputs
        lines.append("  (fast tier never yields pass/fail: it only checks cheap geometry + beam audit"
                     + (" + one realized solve at 8 across for the ratio, not convergence-checked)"
                        if reducer_fast else ")"))
    gates: dict[str, str] = {}
    for k in card.gate_inputs:
        gates.setdefault(k.split(".")[0], "ok")
    for d in card.diagnostics:
        cur = gates.get(d.gate, "ok")
        if d.margin_frac is None or d.margin_frac < 0:
            gates[d.gate] = "FAIL"
        else:
            gates[d.gate] = cur
    if gates:
        lines.append("gates: " + ", ".join(f"{g}={s}" for g, s in sorted(gates.items())))
    if card.gate_inputs:
        lines.append("measured:")
        for k, n in card.gate_inputs.items():
            lines.append(f"  {k} = {_fmt(n.value)} {n.unit}  [{n.fidelity}]")
    if card.diagnostics:
        lines.append("diagnostics (margin = signed fraction of the limit; negative = failing):")
        for d in card.diagnostics:
            mark = "FAIL" if (d.margin_frac is None or d.margin_frac < 0) else "ok  "
            off = ",".join(d.offending_ids) or "-"
            lines.append(f"  [{d.gate}] {mark} {d.metric}: value={_fmt(d.value)} limit={_fmt(d.limit)} "
                         f"margin={_fmt(d.margin_frac)} offending={off} [{d.fidelity}]")
            lines.append(f"        hint: {d.hint}")
    if card.not_checked:
        lines.append("not checked: " + ", ".join(card.not_checked))
    for n in card.notes:
        if not n.startswith("wall_s:"):
            lines.append("note: " + n)
    if card.verdict == "pass" and card.graded:
        lines.append("graded: " + ", ".join(f"{k}={_fmt(n.value)} {n.unit}" for k, n in card.graded.items()))
    return "\n".join(lines)


def cmd_evaluate(rd: Path, args) -> tuple[int, str, dict]:
    from flexure_designer_gen3.builder.design_bench.requirements import Requirements
    from flexure_designer_gen3.design_agent.bounded import bounded_evaluate
    comp_p = rd / "composition.json"
    if not comp_p.exists():
        print("no composition.json: run `build` successfully first")
        return 1, "no_composition", {"tier": "fast" if args.fast else "full"}
    req = Requirements.from_json((rd / "requirements.json").read_text())
    tier = "fast" if args.fast else "full"
    card = bounded_evaluate(comp_p, req, tier=tier)
    ev_dir = rd / "evaluations"
    ev_dir.mkdir(exist_ok=True)
    n = len(list(ev_dir.glob("*.json"))) + 1
    (ev_dir / f"{n:03d}_{tier}.json").write_text(card.to_json())
    (rd / "last_evaluate.json").write_text(card.to_json())
    print(summarize_scorecard(card))
    return 0, card.verdict, {"tier": tier, "composition_sha": sha_file(comp_p),
                             "design_sha": sha_file(rd / "design.py")}


# --------------------------------------------------------------------------- render
def cmd_render(rd: Path, args) -> tuple[int, str, dict]:
    from flexure_designer_gen3.builder.composition import composition_from_json
    from flexure_designer_gen3.builder.design_bench.requirements import Requirements
    from flexure_designer_gen3.design_agent.render import render_composition_png
    comp_p = rd / "composition.json"
    if not comp_p.exists():
        print("no composition.json: run `build` successfully first")
        return 1, "no_composition", {}
    comp = composition_from_json(comp_p.read_text())
    req = Requirements.from_json((rd / "requirements.json").read_text())
    hl = [s for s in (args.highlight or "").split(",") if s]
    n = len(list(rd.glob("render_*.png"))) + 1
    out = rd / f"render_{n:03d}_{args.zoom}.png"
    stroke = req.stroke_mm if req.axis != "theta" else None
    render_composition_png(comp, out, highlight_ids=hl, stroke_mm=stroke, process=req.process,
                           title=f"{req.spec_id} ({args.zoom} view)",
                           view="mechanism" if args.zoom == "mechanism" else "plate")
    print(f"PNG written: {out}")
    print("Read it with the image-reading tool to look at it.")
    return 0, "ok", {"zoom": args.zoom}


# --------------------------------------------------------------------------- submit
def cmd_submit(rd: Path, args) -> tuple[int, str, dict]:
    d = rd / "design.py"
    if not d.exists():
        print("nothing to submit: design.py not found")
        return 1, "no_design", {}
    (rd / "submitted_design.py").write_text(d.read_text())
    sub = {"t": time.time(), "design_sha": sha_file(d), "composition_sha": sha_file(rd / "composition.json")}
    (rd / "submitted.json").write_text(dumps_strict(sub))
    print("SUBMITTED design.py as the final answer. Stop now; only the independent re-evaluation counts.")
    return 0, "submitted", {"design_sha": sub["design_sha"]}


# --------------------------------------------------------------------------- entry
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools", description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("build", help="run design.py -> composition.json")
    e = sp.add_parser("evaluate", help="score composition.json against requirements.json")
    e.add_argument("--fast", action="store_true", help="cheap tier (no verdict, seconds)")
    r = sp.add_parser("render", help="write a PNG of composition.json")
    r.add_argument("--highlight", default="", help="comma-separated module instance ids")
    r.add_argument("--zoom", choices=("mechanism", "plate"), default="plate")
    sp.add_parser("submit", help="declare design.py the final answer")
    args = ap.parse_args(argv)
    rd = run_dir()
    if not (rd / "requirements.json").exists():
        print(f"{rd} is not a run directory (no requirements.json)")
        return 2
    tier = ("fast" if getattr(args, "fast", False) else "full") if args.cmd == "evaluate" else None
    t0 = time.perf_counter()
    if args.cmd != "submit":
        why = exhausted_reason(rd, args.cmd, tier)
        if why:
            print(EXHAUSTED_MSG + f" ({why})")
            append_ledger(rd, args.cmd, 0.0, "budget_exhausted", tier=tier, reason=why)
            return 3
    fn = {"build": cmd_build, "evaluate": cmd_evaluate, "render": cmd_render, "submit": cmd_submit}[args.cmd]
    try:
        code, outcome, extra = fn(rd, args)
    except Exception as ex:  # noqa: BLE001
        print(f"tool error: {type(ex).__name__}: {ex}")
        code, outcome, extra = 1, "tool_error", {"tier": tier}
    if tier and "tier" not in extra:
        extra["tier"] = tier
    append_ledger(rd, args.cmd, time.perf_counter() - t0, outcome, **extra)
    if args.cmd != "submit":
        print(budget_line(rd))
    return code


if __name__ == "__main__":
    sys.exit(main())
