"""Indexer plate trace: gmsh (desktop) vs the browser mesher, same solver, same request.

Run on a desktop install from the repository root:
    uv run python web/compare/indexer_plate.py [--mesher gmsh|web|both] [--family wide ...]

With no family, the indexer example project (examples/indexer-2-3mm-6061) is used.
Prints the stiffness at the as-cut centre and the step, effort and hold of both
directions on both meshes.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "web" / "py"))

from flexure_web import mesher  # noqa: E402

from flexure_designer_gen3.builder import indexer, indexer_plate, realized_mesh  # noqa: E402

KEYS = ("pitch_mm", "effort_n", "hold_n", "outer_n_mm")


def example_request() -> indexer.Request:
    project = json.loads((ROOT / "examples" / "indexer-2-3mm-6061.flexure.json").read_text())
    study = project["designs"][project["active"]]["data"]["forceStudy"]["indexer"]
    return indexer.Request.model_validate({k: study[k] for k in ("brief", "geometry", "family")})


def run(req: indexer.Request, which: str) -> dict:
    original = realized_mesh._graded_mesh_once
    if which == "web":
        realized_mesh._graded_mesh_once = mesher.graded_mesh_once
    try:
        records, seconds = [], []
        for level in (1, 2):
            t0 = time.perf_counter()
            records.append(indexer_plate.compute(req, level))
            seconds.append(time.perf_counter() - t0)
    finally:
        realized_mesh._graded_mesh_once = original
    result = indexer_plate.assess(req, records, "fresh")
    result["seconds"] = seconds
    for level, raw in zip(result["levels"], records, strict=False):  # levels stop early
        level["k0_n_per_mm"] = raw["samples"][0]["tangent_n_per_mm"]
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mesher", choices=("gmsh", "web", "both"), default="both")
    ap.add_argument("--family", action="append", choices=indexer_plate.FAMILIES)
    ap.add_argument("--json", type=Path, help="write the results here")
    args = ap.parse_args()
    cases = {f: indexer.Request(family=f) for f in args.family or ()} or {
        "example": example_request()
    }
    meshers = ("gmsh", "web") if args.mesher == "both" else (args.mesher,)
    out = {}
    for name, req in cases.items():
        out[name] = {m: run(req, m) for m in meshers}
        for m, r in out[name].items():
            print(f"{name} {m}: resolved={r['resolved']} passed={r['passed']} "
                  f"seconds={[round(s, 1) for s in r['seconds']]} {r.get('reason', '')}")
            for i, level in enumerate(r["levels"], 1):
                print(f"  mesh {i}: {level['nodes']} nodes, k0 {level['k0_n_per_mm']:.5g} N/mm, "
                      f"peak stress {level['peak_stress_mpa']:.4g} MPa")
                for d in ("down", "up"):
                    if d in level:
                        print(f"    {d}: " + ", ".join(f"{k} {level[d][k]:.5g}" for k in KEYS))
        if len(meshers) == 2:
            g, w = out[name]["gmsh"], out[name]["web"]
            for i, (lg, lw) in enumerate(zip(g["levels"], w["levels"], strict=False), 1):
                diff = 100 * (lw["k0_n_per_mm"] / lg["k0_n_per_mm"] - 1)
                print(f"  mesh {i} web vs gmsh: k0 {diff:+.2f} %", end="")
                for d in ("down", "up"):
                    if d in lg and d in lw:
                        print(f"; {d} " + ", ".join(
                            f"{k.split('_')[0]} {100 * (lw[d][k] / lg[d][k] - 1):+.2f} %"
                            for k in KEYS), end="")
                print()
    if args.json:
        args.json.write_text(json.dumps(out, indent=1, default=float))
    if len(meshers) == 2:
        print(markdown(out))


def markdown(out: dict) -> str:
    """One row per case and mesh: node counts and browser / gmsh - 1 for each readout."""

    def pct(a, b):
        return f"{100 * (b / a - 1):+.1f} %"

    rows = ["| Indexer | Mesh | Nodes gmsh / browser | Centre stiffness | Step | Push force "
            "| Hold force | Stress (95th pct) | Peak stress | Verdict gmsh / browser |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for name, r in out.items():
        g, w = r["gmsh"], r["web"]
        for i, (lg, lw) in enumerate(zip(g["levels"], w["levels"], strict=False), 1):
            dirs = [d for d in ("down", "up") if d in lg and d in lw]

            def worst(key, lg=lg, lw=lw, dirs=dirs):
                if not dirs:
                    return "n/a"
                diffs = [100 * (lw[d][key] / lg[d][key] - 1) for d in dirs]
                return f"{max(diffs, key=abs):+.1f} %"

            verdict = ""
            if i == 1:  # the check's verdict covers both meshes
                verdict = (f"{'pass' if g['passed'] else 'fail'} / "
                           f"{'pass' if w['passed'] else 'fail'}")
            rows.append(
                f"| {name} | {i} | {lg['nodes']} / {lw['nodes']} "
                f"| {pct(lg['k0_n_per_mm'], lw['k0_n_per_mm'])} | {worst('pitch_mm')} "
                f"| {worst('effort_n')} | {worst('hold_n')} "
                f"| {pct(lg['stress_mpa'], lw['stress_mpa'])} "
                f"| {pct(lg['peak_stress_mpa'], lw['peak_stress_mpa'])} | {verdict} |")
    return "\n".join(rows)


if __name__ == "__main__":
    main()
