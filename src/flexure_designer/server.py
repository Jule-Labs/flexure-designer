"""FastAPI server for the rudimentary Flexure Designer web UI.

Endpoints
---------
GET  /                          — Serve index.html
GET  /static/{filename}         — Serve other static files
GET  /api/example-yaml          — Return the toy example YAML
GET  /api/templates             — List seeder template names + parameters
GET  /api/evaluators            — List available evaluator methods + knobs
POST /api/validate-spec         — Validate YAML / return spec model dump + geometry summary
POST /api/runs                  — Start a GA run (body = raw YAML text)
GET  /api/runs/{run_id}         — Poll run status / progress
GET  /api/runs/{run_id}/svg     — Return best candidate SVG (when done)
GET  /api/runs/{run_id}/initial.svg — Return generation-0 candidate SVG (when done)
GET  /api/runs/{run_id}/stl     — Return best candidate STL (when done)
GET  /api/runs/{run_id}/dxf     — Return best candidate DXF (when done)
GET  /api/runs/{run_id}/deformation — Return deformation.json (when done)
GET  /api/runs/{run_id}/heatmap — Return stress heatmap SVG (when done)
"""

from __future__ import annotations

import json
import multiprocessing
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

from flexure_designer.feasibility_advisor import estimate_feasibility
from flexure_designer.geometry import fixed_hole_polygons, plate_polygon, region_polygon
from flexure_designer.page_policy import DataPolicyMiddleware, page_response
from flexure_designer.spec import load_spec

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_HERE = Path(__file__).parent
_STATIC_DIR = _HERE / "static"
# Walk up: server.py -> flexure_designer/ -> src/ -> project root
_PROJECT_ROOT = Path(__file__).parent.parent.parent
_EXAMPLE_YAML = _PROJECT_ROOT / "examples" / "toy-z-flexure.yaml"
_PRESETS_DIR = _PROJECT_ROOT / "examples" / "presets"

# Curated preset library — each entry maps a slug to its on-disk YAML file
# plus a short tagline for the UI dropdown. Order here is the order shown
# in the UI.
_PRESETS: list[dict[str, str]] = [
    {
        "name": "parallel-blade-toy",
        "file": "parallel-blade-toy.yaml",
        "tagline": "Z-stage flexure: 1 mm stroke at 5 N, parallel blades.",
    },
    {
        "name": "compound-z-stage",
        "file": "compound-z-stage.yaml",
        "tagline": "Higher-stroke Z stage: 2 mm at 10 N.",
    },
    {
        "name": "mid-plate-actuator",
        "file": "mid-plate-actuator.yaml",
        "tagline": "Mid-plate actuator pad — auto-uses compound flexure.",
    },
    {
        "name": "bridge-amplifier-3x",
        "file": "bridge-amplifier-3x.yaml",
        "tagline": "Bridge amplifier: 3x displacement amplification.",
    },
]

# Runs land in a sibling `runs/` directory next to the project root.
# We resolve lazily so the server can be imported without the directory
# existing yet.
def _runs_base() -> Path:
    # Walk up: server.py -> flexure_designer/ -> src/ -> project root
    runs = _PROJECT_ROOT / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    return runs


def _plain_id(value: str) -> bool:
    """One path segment: not empty, not ``.`` or ``..``, and no slash."""
    return bool(value) and value not in {".", ".."} and "/" not in value and "\\" not in value


def _path_inside(root: Path, name: str) -> Path | None:
    """Join ``name`` onto ``root``. None if it is not a plain id or leaves ``root``.

    Resolved so ``..`` and a symlink cannot leave ``root``.
    """
    if not _plain_id(name):
        return None
    try:
        joined = root / name
        inside = joined.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):  # RuntimeError: symlink loop on Python 3.12
        return None
    return joined if inside else None


def _run_dir(run_id: str) -> Path:
    run_dir = _path_inside(_runs_base(), run_id)
    if run_dir is None or not run_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    return run_dir


async def _request_yaml_text(request: Request) -> str:
    content_type = request.headers.get("content-type", "")
    body_bytes = await request.body()

    if "application/json" in content_type:
        try:
            data = json.loads(body_bytes)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid JSON body: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("yaml"), str):
            raise HTTPException(
                status_code=422,
                detail="JSON body must be an object with a string 'yaml' field",
            )
        return data["yaml"]

    try:
        return body_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail=f"Body is not valid UTF-8 text: {exc}") from exc


def _load_spec_from_yaml_text(yaml_text: str):
    if not yaml_text.strip():
        raise HTTPException(status_code=422, detail="Empty YAML body")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            f.write(yaml_text)
            tmp_path = Path(f.name)
        return load_spec(tmp_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid YAML spec: {exc}") from exc
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _geom_summary(geom) -> dict[str, list[float]]:
    centroid = geom.centroid
    minx, miny, maxx, maxy = geom.bounds
    return {
        "bounds": [float(minx), float(miny), float(maxx), float(maxy)],
        "centroid": [float(centroid.x), float(centroid.y)],
    }


def _spec_derived_geometry(spec) -> dict[str, Any]:
    regions = {
        "fixed_mount": _geom_summary(region_polygon(spec, "fixed_mount")),
        "moving_platform": _geom_summary(region_polygon(spec, "moving_platform")),
        "actuator_pad": _geom_summary(region_polygon(spec, "actuator_pad")),
    }
    if spec.regions.actuator_allowed_area is not None:
        regions["actuator_allowed_area"] = _geom_summary(
            region_polygon(spec, "actuator_allowed_area")
        )

    return {
        "plate": _geom_summary(plate_polygon(spec)),
        "regions": regions,
        "fixed_holes": [_geom_summary(hole) for hole in fixed_hole_polygons(spec)],
    }


# /docs and /redoc stay off: FastAPI builds them around unpinned CDN scripts (issue #95).
# /openapi.json still describes the API.
app = FastAPI(title="Flexure Designer", version="1.1.0", docs_url=None, redoc_url=None)
app.add_middleware(DataPolicyMiddleware)

# Gen 2 router (density-based topology optimizer, synchronous endpoint)
from flexure_designer.server_gen2 import router as gen2_router  # noqa: E402
app.include_router(gen2_router)

# Gen 3 router (research archive browser + docs)
from flexure_designer.server_gen3 import router as gen3_router  # noqa: E402
app.include_router(gen3_router)


# ---------------------------------------------------------------------------
# Static / HTML
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def get_index() -> HTMLResponse:
    html_path = _STATIC_DIR / "index.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="index.html not found")
    return page_response(html_path)


@app.get("/static/{filename}")
def get_static(filename: str) -> Response:
    path = _STATIC_DIR / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail=f"Static file not found: {filename}")
    if path.suffix == ".html":
        return page_response(path)
    return FileResponse(str(path))


@app.get("/api/example-yaml")
def get_example_yaml() -> Response:
    if not _EXAMPLE_YAML.exists():
        raise HTTPException(status_code=404, detail="Example YAML not found")
    return Response(content=_EXAMPLE_YAML.read_text(encoding="utf-8"), media_type="text/plain")


def _preset_description(yaml_text: str) -> str:
    """Best-effort extraction of project.description from a preset YAML."""
    try:
        import yaml as _yaml
        data = _yaml.safe_load(yaml_text)
        if isinstance(data, dict):
            proj = data.get("project")
            if isinstance(proj, dict):
                desc = proj.get("description")
                if isinstance(desc, str):
                    return desc.strip()
    except Exception:
        pass
    return ""


@app.get("/api/presets")
def list_presets() -> dict[str, Any]:
    """Return the curated preset library.

    Each entry: {name, file, tagline, description}.
    """
    items: list[dict[str, str]] = []
    for entry in _PRESETS:
        path = _PRESETS_DIR / entry["file"]
        description = ""
        if path.exists():
            try:
                description = _preset_description(path.read_text(encoding="utf-8"))
            except Exception:
                description = ""
        items.append({
            "name": entry["name"],
            "file": entry["file"],
            "tagline": entry["tagline"],
            "description": description,
        })
    return {"presets": items}


@app.get("/api/presets/{name}")
def get_preset(name: str) -> Response:
    """Return the raw YAML for a named preset (404 if unknown)."""
    for entry in _PRESETS:
        if entry["name"] == name:
            path = _PRESETS_DIR / entry["file"]
            if not path.exists():
                raise HTTPException(
                    status_code=404,
                    detail=f"Preset YAML missing on disk: {entry['file']}",
                )
            return Response(
                content=path.read_text(encoding="utf-8"),
                media_type="text/plain",
            )
    raise HTTPException(status_code=404, detail=f"Unknown preset: {name}")


@app.get("/api/templates")
def get_templates() -> dict[str, Any]:
    """Return registered seeder template names and their configurable parameters."""
    from flexure_designer.optimizer import _SEEDER_REGISTRY

    templates = []
    for name in _SEEDER_REGISTRY:
        entry: dict[str, Any] = {"name": name, "parameters": {}}
        # bridge_amplifier_fixed accepts v_angle_deg
        if name == "bridge_amplifier_fixed":
            entry["parameters"]["v_angle_deg"] = {
                "type": "float",
                "default": 30.0,
                "min": 5.0,
                "max": 85.0,
                "description": "V-angle in degrees for the bridge amplifier diagonal necks",
            }
        templates.append(entry)
    return {"templates": templates}


@app.get("/api/materials")
def get_materials() -> dict[str, Any]:
    """Return the named material presets so the UI can populate a dropdown.

    Each entry mirrors :class:`MaterialPreset` plus the canonical key.
    """
    from flexure_designer.materials import MATERIAL_PRESETS

    presets = []
    for key in sorted(MATERIAL_PRESETS):
        p = MATERIAL_PRESETS[key]
        presets.append({
            "key": key,
            "name": p.name,
            "young_modulus_gpa": p.young_modulus_gpa,
            "poisson_ratio": p.poisson_ratio,
            "yield_mpa": p.yield_mpa,
            "density_kg_m3": p.density_kg_m3,
            "fatigue_endurance_mpa": p.fatigue_endurance_mpa,
            "notes": p.notes,
        })
    return {"presets": presets}


@app.get("/api/evaluators")
def get_evaluators() -> dict[str, Any]:
    """Return available evaluator methods and their configurable knobs."""
    evaluators = [
        {
            "method": "fea",
            "description": "Finite Element Analysis — accurate but slow",
            "knobs": {
                "score_weight": {"type": "float", "default": 1.0, "min": 0.0, "max": 5.0},
                "validation_only": {"type": "bool", "default": False},
                "promote_top_n": {"type": "int", "default": None, "min": 1},
                "target_mesh_size": {"type": "float", "default": None, "min": 0.5, "max": 10.0},
            },
        },
        {
            "method": "prbm",
            "description": "Pseudo-Rigid-Body Model — fast screening approximation",
            "knobs": {
                "score_weight": {"type": "float", "default": 1.0, "min": 0.0, "max": 5.0},
                "validation_only": {"type": "bool", "default": False},
                "promote_top_n": {"type": "int", "default": None, "min": 1},
            },
        },
    ]
    return {"evaluators": evaluators}


# ---------------------------------------------------------------------------
# Run worker (executed in a separate Process)
# ---------------------------------------------------------------------------

def _effective_pop_gens(
    population: int, generations: int, exploration_mode: str
) -> tuple[int, int]:
    """Mirror the exploration_mode scaling that ``optimizer.run_ga`` applies.

    Kept in lock-step with ``optimizer.run_ga`` (Path A v0, Phase 5 #18). We
    duplicate it here only so the run-status JSON can advertise the effective
    pop/gens *before* the GA starts emitting progress callbacks — otherwise
    the UI's "Generation: N / TOTAL" display shows the raw form value while
    the GA actually runs against the inflated/clamped budget.
    """
    if exploration_mode == "deep" and population <= 100:
        return max(population, 300), max(generations, 100)
    if exploration_mode == "fast":
        return min(population, 30), min(generations, 15)
    return population, generations


def _run_worker(
    run_dir: str,
    yaml_text: str,
    population: int,
    generations: int,
    mesh_size: float,
) -> None:
    """Entry point for the child process that executes the GA."""
    from pathlib import Path as _Path

    from flexure_designer._json_strict import dump_strict, dumps_strict

    rd = _Path(run_dir)
    progress_file = rd / "progress.json"

    # Write initial status. ``total_gens`` is overwritten below once we've
    # loaded the spec and can mirror exploration_mode scaling.
    dump_strict(
        {"status": "running", "current_gen": 0, "total_gens": generations,
         "best_score_per_gen": [], "mean_score_per_gen": []},
        open(progress_file, "w"),
    )

    try:
        # Load spec from YAML text (write to temp file so load_spec gets a Path)
        import tempfile as _tmp
        with _tmp.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            f.write(yaml_text)
            tmp_path = _Path(f.name)

        from flexure_designer.spec import load_spec as _load_spec
        spec = _load_spec(tmp_path)
        tmp_path.unlink(missing_ok=True)

        # Apply overrides
        spec.optimizer.population = population
        spec.optimizer.generations = generations

        # Phase 5 #18 fix: mirror optimizer.run_ga's exploration_mode scaling
        # so the UI can display the actual pop/gens the GA will run against.
        _expl_mode = getattr(spec.optimizer, "exploration_mode", "standard")
        eff_pop, eff_gens = _effective_pop_gens(population, generations, _expl_mode)

        best_per_gen: list[float] = []
        mean_per_gen: list[float] = []

        def on_progress(gen_idx: int, info: dict[str, float]) -> None:
            best_per_gen.append(info["best"])
            mean_per_gen.append(info["mean"])
            dump_strict(
                {
                    "status": "running",
                    "current_gen": gen_idx + 1,
                    "total_gens": eff_gens,
                    "effective_population": eff_pop,
                    "effective_generations": eff_gens,
                    "exploration_mode": _expl_mode,
                    "best_score_per_gen": list(best_per_gen),
                    "mean_score_per_gen": list(mean_per_gen),
                },
                open(progress_file, "w"),
            )

        from flexure_designer.optimizer import run_ga as _run_ga
        # Use the spec's configured worker count (defaults to "auto" =
        # os.cpu_count()).  Wrap in try/except so a misconfigured spec can't
        # crash the run -- fall back to sequential evaluation.
        try:
            _workers: int | str = spec.optimizer.workers
        except Exception:
            _workers = 1
        log = _run_ga(spec, target_mesh_size=mesh_size, workers=_workers,
                      progress_callback=on_progress)

        # If AP-search-inside-AA was active, use the spec with the best AP
        # centre baked in for all downstream rendering / re-eval — otherwise
        # SVG / heatmap / deformation / before-after would all show the
        # original (stale) AP location while the score reflects the chosen
        # AP. This keeps the result UI in sync with the GA's search variable.
        best_ap_centre = log.get("best_actuator_pad_center")
        if best_ap_centre is not None:
            from flexure_designer.optimizer import _spec_with_ap_centre
            render_spec = _spec_with_ap_centre(spec, tuple(best_ap_centre))
        else:
            render_spec = spec

        # Export best candidate
        cand = log["best_candidate"]
        from flexure_designer.exporters.dxf import export_candidate_dxf as _dxf
        from flexure_designer.exporters.stl import export_candidate_stl as _stl
        from flexure_designer.exporters.svg import render_candidate_svg as _svg
        _svg(cand, render_spec, rd / "candidate.svg")
        _stl(cand, render_spec, rd / "candidate.stl")
        _dxf(cand, render_spec, rd / "candidate.dxf")
        try:
            from flexure_designer.exporters.png import export_candidate_png as _png
            _png(cand, render_spec, rd / "candidate.png")
        except Exception:
            pass

        # === gen-0 "before" snapshot for the side-by-side comparison panel ===
        # Render the initial-population best candidate so the UI can show the
        # GA's starting point next to the optimised winner.
        initial_cand = log.get("initial_candidate")
        if initial_cand is not None:
            try:
                _svg(initial_cand, render_spec, rd / "initial.svg")
            except Exception:
                # Best-effort: never fail a run because the gen-0 snapshot
                # couldn't be rendered.
                pass
        # === end gen-0 snapshot ===

        # === drag-to-deform export (Item 3) ===
        # Re-evaluate the best candidate with is_top_n=True so the FEA solve
        # populates per-element stress + per-node displacement fields, then
        # write deformation.json for the inline result viewer.
        oracle_payload = None
        cand_ar = None
        try:
            from flexure_designer.analysis import evaluate_candidate as _eval
            cand_ar = _eval(cand, render_spec, target_mesh_size=mesh_size, is_top_n=True)
            # Centroid of the actuator pad and moving platform — sent so the
            # viewer can place the drag handle at the actuator pad (where the
            # user pushes) and an output marker on the platform (where the
            # response is measured). Previously the viewer guessed the handle
            # position from "highest-displacement nodes", which always landed
            # on the platform regardless of where the actuator was — confusing
            # for any spec that doesn't have AP adjacent to MP.
            try:
                _ap_poly = region_polygon(render_spec, "actuator_pad")
                actuator_centroid = [float(_ap_poly.centroid.x), float(_ap_poly.centroid.y)]
            except Exception:
                actuator_centroid = None
            try:
                _mp_poly = region_polygon(render_spec, "moving_platform")
                platform_centroid = [float(_mp_poly.centroid.x), float(_mp_poly.centroid.y)]
            except Exception:
                platform_centroid = None
            deform_data = {
                "point_coords": cand_ar.point_coords.tolist() if cand_ar.point_coords is not None else None,
                "triangle_indices": cand_ar.triangle_indices.tolist() if cand_ar.triangle_indices is not None else None,
                "displacement_field": cand_ar.displacement_field.tolist() if cand_ar.displacement_field is not None else None,
                "stress_field_mpa": cand_ar.stress_field_mpa.tolist() if cand_ar.stress_field_mpa is not None else None,
                "unit_force_n": float(render_spec.motion.max_actuator_force_n),
                "actuator_dof": render_spec.motion.actuator_dof,
                "intended_dof": render_spec.motion.intended_dof,
                "actuator_centroid": actuator_centroid,
                "platform_centroid": platform_centroid,
                "plate_outline": [list(p) for p in render_spec.plate.outline],
            }
            (rd / "deformation.json").write_text(dumps_strict(deform_data))
        except Exception:
            # Don't fail the whole run if FEA re-eval misbehaves; the viewer
            # will simply 404 and the user can still download artifacts.
            pass
        # === end drag-to-deform export ===

        # === stress-heatmap overlay SVG export ===
        # If the FEA re-eval above produced a stress field, render a
        # viridis-coloured heatmap SVG so the result panel can show *where*
        # stress concentrates (typically at flexure necks).
        try:
            if (
                cand_ar is not None
                and cand_ar.stress_field_mpa is not None
                and cand_ar.triangle_indices is not None
                and cand_ar.point_coords is not None
            ):
                from flexure_designer.exporters.heatmap_svg import (
                    render_candidate_with_stress_svg as _heatmap,
                )
                _heatmap(
                    candidate=cand,
                    spec=render_spec,
                    stress_field_mpa=cand_ar.stress_field_mpa,
                    triangle_indices=cand_ar.triangle_indices,
                    point_coords=cand_ar.point_coords,
                    output_path=rd / "heatmap.svg",
                )
        except Exception:
            # Best-effort: heatmap is decorative, never block the run.
            pass
        # === end stress-heatmap overlay SVG export ===

        # === oracle verdict for the result panel ===
        try:
            from flexure_designer.oracle import is_good_flexure as _oracle
            verdict = _oracle(cand, render_spec, ar=cand_ar)
            oracle_payload = verdict.as_dict()
        except Exception as exc:  # noqa: BLE001 — oracle is best-effort
            oracle_payload = {
                "is_feasible": False,
                "is_good": False,
                "summary": f"oracle failed: {exc}",
                "checks": [],
            }
        # === end oracle verdict ===

        # === engineering metrics for the result panel ===
        engineering_metrics: dict | None = None
        if cand_ar is not None:
            try:
                from flexure_designer.result_metrics import compute_engineering_metrics
                engineering_metrics = compute_engineering_metrics(cand, cand_ar, render_spec)
            except Exception:
                engineering_metrics = None
        # === end engineering metrics ===

        dump_strict(
            {
                "status": "done",
                "current_gen": eff_gens,
                "total_gens": eff_gens,
                "effective_population": eff_pop,
                "effective_generations": eff_gens,
                "exploration_mode": _expl_mode,
                "best_score_per_gen": log["best_score_per_gen"],
                "mean_score_per_gen": log["mean_score_per_gen"],
                "best_score": log["best_score"],
                "initial_score": log.get("initial_score"),
                "best_feasible": log.get("best_feasible", False),
                "oracle": oracle_payload,
                "engineering_metrics": engineering_metrics,
                "pipeline_summary": log.get("pipeline_summary", []),
                "best_actuator_pad_center": log.get("best_actuator_pad_center"),
            },
            open(progress_file, "w"),
        )

    except Exception as exc:
        dump_strict(
            {"status": "error", "error": str(exc),
             "best_score_per_gen": [], "current_gen": 0, "total_gens": generations},
            open(progress_file, "w"),
        )
        raise


# ---------------------------------------------------------------------------
# Run management
# ---------------------------------------------------------------------------

# In-memory map of run_id -> Process (so we can check liveness)
_active_runs: dict[str, multiprocessing.Process] = {}


@app.post("/api/runs")
async def start_run(
    request: Request,
    population: int = Query(default=16, ge=2, le=500),
    generations: int = Query(default=8, ge=1, le=500),
    mesh_size: float = Query(default=3.0, ge=0.5, le=20.0),
) -> dict[str, Any]:
    """Accept raw YAML text (text/plain) or JSON with {"yaml": "..."}.

    Returns {"run_id": "<8-char hex>"}.
    """
    yaml_text = await _request_yaml_text(request)
    _load_spec_from_yaml_text(yaml_text)

    run_id = uuid.uuid4().hex[:8]
    run_dir = _runs_base() / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Save the submitted YAML for reference
    (run_dir / "spec.yaml").write_text(yaml_text, encoding="utf-8")

    # daemon=False so the run worker can itself spawn a ProcessPoolExecutor
    # for parallel FEA evaluation — Python forbids daemon processes from
    # having children. We track the process in ``_active_runs`` and the
    # worker writes its result to ``progress.json`` before exiting, so the
    # non-daemonic state doesn't leak across the server's lifetime.
    proc = multiprocessing.Process(
        target=_run_worker,
        args=(str(run_dir), yaml_text, population, generations, mesh_size),
        daemon=False,
    )
    proc.start()
    _active_runs[run_id] = proc

    return {"run_id": run_id}


@app.post("/api/validate-spec")
async def validate_spec(request: Request) -> dict[str, Any]:
    yaml_text = await _request_yaml_text(request)
    spec = _load_spec_from_yaml_text(yaml_text)
    try:
        feasibility = estimate_feasibility(spec)
    except Exception as exc:  # never break validation on advisor failure
        feasibility = {
            "estimated_max_stroke_mm": None,
            "verdict": "unknown",
            "suggestions": [f"advisor error: {exc}"],
        }
    return {
        "valid": True,
        "spec": spec.model_dump(),
        "derived": _spec_derived_geometry(spec),
        "feasibility": feasibility,
    }


@app.get("/api/runs/{run_id}")
def get_run_status(run_id: str) -> dict[str, Any]:
    run_dir = _run_dir(run_id)
    progress_file = run_dir / "progress.json"

    if not progress_file.exists():
        # Process started but hasn't written yet
        return {"status": "running", "current_gen": 0, "best_score_per_gen": []}

    try:
        data: dict[str, Any] = json.loads(progress_file.read_text(encoding="utf-8"))
    except Exception:
        return {"status": "running", "current_gen": 0, "best_score_per_gen": []}

    # If the process died unexpectedly and status is still "running", mark error
    proc = _active_runs.get(run_id)
    if proc is not None and not proc.is_alive() and data.get("status") == "running":
        data["status"] = "error"
        data["error"] = f"Worker process exited unexpectedly (code {proc.exitcode})"

    return data


def _run_file(run_id: str, filename: str) -> Path:
    path = _run_dir(run_id) / filename
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"{filename} not ready yet — wait until status is 'done'",
        )
    return path


@app.get("/api/runs/{run_id}/svg")
def get_run_svg(run_id: str) -> FileResponse:
    path = _run_file(run_id, "candidate.svg")
    return FileResponse(str(path), media_type="image/svg+xml")


@app.get("/api/runs/{run_id}/initial.svg")
def get_run_initial_svg(run_id: str) -> FileResponse:
    """Return the generation-0 candidate SVG for the before/after comparison."""
    path = _run_file(run_id, "initial.svg")
    return FileResponse(str(path), media_type="image/svg+xml")


@app.get("/api/runs/{run_id}/stl")
def get_run_stl(run_id: str) -> FileResponse:
    path = _run_file(run_id, "candidate.stl")
    return FileResponse(
        str(path),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="flexure.stl"'},
    )


@app.get("/api/runs/{run_id}/dxf")
def get_run_dxf(run_id: str) -> FileResponse:
    path = _run_file(run_id, "candidate.dxf")
    return FileResponse(
        str(path),
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="flexure.dxf"'},
    )


@app.get("/api/runs/{run_id}/deformation")
def get_run_deformation(run_id: str) -> FileResponse:
    path = _run_file(run_id, "deformation.json")
    return FileResponse(str(path), media_type="application/json")


@app.get("/api/runs/{run_id}/heatmap")
def get_run_heatmap(run_id: str) -> FileResponse:
    path = _run_file(run_id, "heatmap.svg")
    return FileResponse(str(path), media_type="image/svg+xml")
