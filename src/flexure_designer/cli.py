"""CLI entry point: `flexure-designer evolve <yaml> --out <dir>`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from flexure_designer._json_strict import dumps_strict
from flexure_designer.exporters.dxf import export_candidate_dxf
from flexure_designer.exporters.png import export_candidate_png
from flexure_designer.exporters.stl import export_candidate_stl
from flexure_designer.exporters.svg import render_candidate_svg
from flexure_designer.optimizer import run_ga
from flexure_designer.spec import load_spec


# === drag-to-deform export (Item 3) ===
def _write_deformation_json(cand, spec, mesh_size: float, out_path: Path) -> None:
    """Re-evaluate the best candidate with ``is_top_n=True`` and write the
    drag-to-deform payload (point_coords, triangle_indices, displacement_field,
    stress_field_mpa, unit_force_n, actuator_dof, intended_dof, plate_outline).

    The viewer at ``static/result-viewer.html`` consumes this JSON to render
    the undeformed mesh and scale the displacement field by user drag input.
    Linear elasticity makes that scaling physically meaningful in the small-
    deflection regime.
    """
    from flexure_designer.analysis import evaluate_candidate

    ar = evaluate_candidate(cand, spec, target_mesh_size=mesh_size, is_top_n=True)
    payload: dict = {
        "point_coords":
            ar.point_coords.tolist() if ar.point_coords is not None else None,
        "triangle_indices":
            ar.triangle_indices.tolist() if ar.triangle_indices is not None else None,
        "displacement_field":
            ar.displacement_field.tolist() if ar.displacement_field is not None else None,
        "stress_field_mpa":
            ar.stress_field_mpa.tolist() if ar.stress_field_mpa is not None else None,
        "unit_force_n": float(spec.motion.max_actuator_force_n),
        "actuator_dof": spec.motion.actuator_dof,
        "intended_dof": spec.motion.intended_dof,
        "plate_outline": [list(p) for p in spec.plate.outline],
        "target_stroke": float(spec.motion.target_stroke),
        "yield_mpa": float(spec.plate.material.yield_mpa),
    }
    out_path.write_text(dumps_strict(payload))
# === end drag-to-deform export ===


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="flexure-designer")
    sub = p.add_subparsers(dest="cmd", required=True)
    ev = sub.add_parser("evolve", help="Evolve flexure candidates from a YAML spec")
    ev.add_argument("spec", type=Path)
    ev.add_argument("--out", type=Path, default=Path("runs"))
    ev.add_argument("--population", type=int, default=None)
    ev.add_argument("--generations", type=int, default=None)
    ev.add_argument("--mesh-size", type=float, default=1.5)
    ev.add_argument("--workers", default=None, help="Worker processes for parallel fitness eval. Pass an int or 'auto' for os.cpu_count(). Defaults to the spec's optimizer.workers field (typically 'auto').")
    ev.add_argument(
        "--polish-with-cmaes",
        action="store_true",
        help="Run CMA-ES polish phase on top-K candidates after GA",
    )
    ev.add_argument(
        "--multiobjective",
        action="store_true",
        help="Run NSGA-II Pareto-frontier search instead of scalarised GA",
    )

    sv = sub.add_parser("serve", help="Launch the web UI server")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)

    rd = sub.add_parser(
        "render",
        help="Re-render artifacts (DXF/STL/SVG) from a previously-saved run directory",
    )
    rd.add_argument("run_dir", type=Path, help="A directory containing best/candidate.json")
    rd.add_argument("--spec", type=Path, required=True, help="The original YAML spec")

    args = p.parse_args(argv)

    if args.cmd == "evolve":
        spec = load_spec(args.spec)
        if args.population is not None:
            spec.optimizer.population = args.population
        if args.generations is not None:
            spec.optimizer.generations = args.generations
        if getattr(args, "polish_with_cmaes", False):
            spec.optimizer.polish_with_cmaes = True
        if getattr(args, "multiobjective", False):
            spec.optimizer.multi_objective = True
        args.out.mkdir(parents=True, exist_ok=True)
        # Honor the spec's optimizer.workers field unless --workers was passed
        # explicitly on the CLI.  Wrap in try/except so a misconfigured spec
        # can't crash the run -- fall back to sequential evaluation.
        if args.workers is None:
            try:
                workers_arg: int | str = spec.optimizer.workers
            except Exception:
                workers_arg = 1
        else:
            workers_arg = args.workers if args.workers == "auto" else int(args.workers)
        log = run_ga(spec, target_mesh_size=args.mesh_size, workers=workers_arg)
        # Write best
        best_dir = args.out / "best"
        best_dir.mkdir(parents=True, exist_ok=True)
        cand = log["best_candidate"]
        cand.to_json(best_dir / "candidate.json")
        export_candidate_dxf(cand, spec, best_dir / "candidate.dxf")
        export_candidate_stl(cand, spec, best_dir / "candidate.stl")
        render_candidate_svg(cand, spec, best_dir / "candidate.svg")
        export_candidate_png(cand, spec, best_dir / "candidate.png")
        # === drag-to-deform export (Item 3) ===
        _write_deformation_json(cand, spec, args.mesh_size, best_dir / "deformation.json")
        # === end drag-to-deform export ===
        # Strip non-JSON-serializable Candidate from the log we save
        log_to_save = {
            "best_score_per_gen": log["best_score_per_gen"],
            "mean_score_per_gen": log["mean_score_per_gen"],
            "best_score": log["best_score"],
            "n_cuts_in_best": len(cand.cuts),
        }
        (args.out / "evolution-log.json").write_text(dumps_strict(log_to_save, indent=2))
        print(f"OK — best_score={log['best_score']:.3f}; outputs in {args.out}")
        return 0

    if args.cmd == "render":
        from flexure_designer.encoding import Candidate

        spec = load_spec(args.spec)
        best_dir = args.run_dir / "best"
        cand_json = best_dir / "candidate.json"
        if not cand_json.exists():
            print(f"error: {cand_json} not found", file=sys.stderr)
            return 1
        cand = Candidate.from_json(cand_json)
        export_candidate_dxf(cand, spec, best_dir / "candidate.dxf")
        export_candidate_stl(cand, spec, best_dir / "candidate.stl")
        render_candidate_svg(cand, spec, best_dir / "candidate.svg")
        export_candidate_png(cand, spec, best_dir / "candidate.png")
        print(f"OK — re-rendered artifacts in {best_dir}")
        return 0

    if args.cmd == "serve":
        import uvicorn
        print(f"Starting Flexure Designer web UI at http://{args.host}:{args.port}")
        uvicorn.run(
            "flexure_designer.server:app",
            host=args.host,
            port=args.port,
            reload=False,
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
