"""Gen 2 minimal HTTP API.

POST /gen2/run         — synchronously runs the Gen 2 V1 pipeline (~70 s) and
                          returns metrics + images + deformation data.
GET  /gen2/             — serves the static gen2.html page.
POST /gen2/run_v2a     — synchronously runs V2(a) compound parallelogram testbed (~10 min)
                          and returns metrics + images + gate evaluation.
GET  /v2a/             — serves the static v2a.html page.

The pages live at static/gen2.html and static/v2a.html (next to this file).
"""
from __future__ import annotations

import base64
import io
from flexure_designer._json_strict import dump_strict
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from PIL import Image, ImageDraw

from flexure_designer.page_policy import page_response
from flexure_designer_next.run_v1 import run_v1_smoke

router = APIRouter()

# static/ is a sibling of this file (server_gen2.py lives in flexure_designer/,
# and static/ is flexure_designer/static/).
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Root of the project (two levels up from src/flexure_designer/)
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _png_b64(rho: np.ndarray, *, upscale: int = 8) -> str:
    """Render a (nely, nelx) density array as a base64-encoded PNG string."""
    arr = (np.clip(rho, 0, 1) * 255).astype(np.uint8)
    arr = arr[::-1, :]  # flip ej so output's row 0 = top of physical domain
    arr_up = np.repeat(np.repeat(arr, upscale, axis=0), upscale, axis=1)
    img = Image.fromarray(arr_up, mode="L")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


@router.get("/v2a/")
def v2a_index() -> HTMLResponse:
    page = STATIC_DIR / "v2a.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="v2a.html not found")
    return page_response(page)


@router.get("/gen2/")
def gen2_index() -> HTMLResponse:
    page = STATIC_DIR / "gen2.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="gen2.html not found")
    return page_response(page)


@router.post("/gen2/run")
def gen2_run(
    body: dict[str, Any] = Body(...),
) -> JSONResponse:
    """Run the Gen 2 V1 pipeline synchronously and return all data the UI needs."""
    force_n = float(body.get("force_n", 50.0))
    volume_target = float(body.get("volume_target", 0.40))
    target_stroke_mm = float(body.get("target_stroke_mm", 0.010))
    robust = bool(body.get("robust", False))
    testbed = str(body.get("testbed", "symmetric"))

    if not (5.0 <= force_n <= 500.0):
        raise HTTPException(status_code=400, detail="force_n out of range [5, 500]")
    if not (0.10 <= volume_target <= 0.80):
        raise HTTPException(status_code=400, detail="volume_target out of range [0.10, 0.80]")
    if not (0.001 <= target_stroke_mm <= 0.100):
        raise HTTPException(status_code=400, detail="target_stroke_mm out of range [0.001, 0.100]")
    if testbed not in ("symmetric", "asymmetric"):
        raise HTTPException(status_code=400, detail="testbed must be 'symmetric' or 'asymmetric'")

    result = run_v1_smoke(
        force_n=force_n,
        volume_target=volume_target,
        target_stroke_mm=target_stroke_mm,
        robust=robust,
        testbed=testbed,
    )

    # Build cell list (only solid cells, density >= 0.5)
    rho_phys = result.density_physical
    cell_size = result.config["grid_cell_size_mm"]
    cells: list[dict[str, float]] = []
    nely, nelx = rho_phys.shape
    for ej in range(nely):
        for ei in range(nelx):
            d = float(rho_phys[ej, ei])
            if d >= 0.5:
                cells.append({
                    "ej": ej, "ei": ei,
                    "x_mm": ei * cell_size,
                    "y_mm": ej * cell_size,
                    "w_mm": cell_size,
                    "h_mm": cell_size,
                    "density": d,
                })

    # Node list: undeformed positions + per-N response in BOTH x and y axes.
    # Client computes deformed positions on the fly via linear superposition:
    #   u_at_node(Fx, Fy) = Fx · disp_per_force_x + Fy · disp_per_force_y
    # See run_v1.py for the FEA solves.
    nodes: list[dict[str, float]] = []
    for k in range(result.node_positions.shape[0]):
        nodes.append({
            "x_mm": float(result.node_positions[k, 0]),
            "y_mm": float(result.node_positions[k, 1]),
            "ux_per_fx": float(result.disp_per_force_x[k, 0]),
            "uy_per_fx": float(result.disp_per_force_x[k, 1]),
            "ux_per_fy": float(result.disp_per_force_y[k, 0]),
            "uy_per_fy": float(result.disp_per_force_y[k, 1]),
        })
    max_disp = float(np.max(np.abs(result.displacement)))

    payload: dict[str, Any] = {
        "elapsed_s": result.elapsed_s,
        "metrics": {k: float(v) for k, v in result.metrics.items()},
        "stages": result.stages,
        "config": result.config,
        "images": {
            "density_png_b64": _png_b64(rho_phys, upscale=8),
            "binary_png_b64":  _png_b64((rho_phys >= 0.5).astype(float), upscale=8),
        },
        "deformation": {
            "domain_mm": [result.domain_width_mm, result.domain_height_mm],
            "cell_size_mm": cell_size,
            "nelx": int(nelx),
            "nely": int(nely),
            "cells": cells,
            "nodes": nodes,
            "input_port": {
                **result.input_port_region,
                "dof": result.input_port_dof,
            },
            "mount": result.mount_region,
            "max_disp_mm": max_disp,
            "applied_force_n": result.applied_force_n,
        },
    }
    return JSONResponse(content=payload)


# ---------------------------------------------------------------------------
# V2(a) compound parallelogram endpoint
# ---------------------------------------------------------------------------

_V2A_DEFAULT_BETA_SCHEDULE = [(1.0, 60), (2.0, 60), (4.0, 90), (8.0, 120)]
_V2A_DEFAULT_GRID_CELL_SIZE_MM = 1.0
_V2A_DEFAULT_FILTER_RADIUS_MM = 2.0
_V2A_DEFAULT_VOLUME_TARGET = 0.40
_V2A_DEFAULT_SEED = 42


def _save_png_v2a(rho: np.ndarray, path: Path, *, upscale: int = 8) -> None:
    """Save a density array as a PNG to disk."""
    arr = (np.clip(rho, 0, 1) * 255).astype(np.uint8)
    arr = arr[::-1, :]
    arr_up = np.repeat(np.repeat(arr, upscale, axis=0), upscale, axis=1)
    Image.fromarray(arr_up, mode="L").save(path)


def _passive_overlay_b64(
    rho_phys: np.ndarray,
    problem: Any,
    grid: Any,
    *,
    upscale: int = 8,
) -> str:
    """Render binary.png with passive regions outlined in red and fixed (mount) in cyan."""
    arr = (np.clip(rho_phys, 0, 1) * 255).astype(np.uint8)
    arr = arr[::-1, :]  # flip so row 0 = top of physical domain
    arr_up = np.repeat(np.repeat(arr, upscale, axis=0), upscale, axis=1)

    # Threshold to binary for clarity
    binary_up = np.where(arr_up >= 128, 255, 0).astype(np.uint8)
    img = Image.fromarray(binary_up, mode="L").convert("RGB")
    draw = ImageDraw.Draw(img)

    nely, nelx = rho_phys.shape
    # pixel dimensions after upscale: width = nelx * upscale, height = nely * upscale
    img_h = nely * upscale
    img_w = nelx * upscale

    cell_size_mm = grid.cell_size_mm if hasattr(grid, "cell_size_mm") else (grid.domain_width_mm / nelx)

    def mm_to_px_x(x_mm: float) -> int:
        return int(round(x_mm / cell_size_mm * upscale))

    def mm_to_px_y_flipped(y_mm: float) -> int:
        # Physical y=0 is at the bottom; image row 0 is the top after flip.
        # So physical y_mm corresponds to image row: img_h - (y_mm/cell_size_mm*upscale)
        return int(round(img_h - y_mm / cell_size_mm * upscale))

    # Draw passive_solid outlines in red
    for region in problem.passive_solid_regions:
        x0 = mm_to_px_x(region.x_min_mm)
        y0 = mm_to_px_y_flipped(region.y_max_mm)
        x1 = mm_to_px_x(region.x_max_mm)
        y1 = mm_to_px_y_flipped(region.y_min_mm)
        draw.rectangle([x0, y0, x1 - 1, y1 - 1], outline=(255, 0, 0), width=2)

    # Draw fixed_solid outlines in cyan
    for region in problem.fixed_solid_regions:
        x0 = mm_to_px_x(region.x_min_mm)
        y0 = mm_to_px_y_flipped(region.y_max_mm)
        x1 = mm_to_px_x(region.x_max_mm)
        y1 = mm_to_px_y_flipped(region.y_min_mm)
        draw.rectangle([x0, y0, x1 - 1, y1 - 1], outline=(0, 255, 255), width=2)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


EVAL_SCRIPT_BY_KIND = {
    "compound": "scripts/gate1_evaluate_v2a_foundation.py",
    "bridge": "scripts/gate1_evaluate_v2a_bridge.py",
    "lever": "scripts/gate1_evaluate_v2a_lever.py",
    "extras": "scripts/gate1_evaluate_v2a_extras.py",
}


def _run_gate1_evaluate(run_dir: Path, kind: str = "compound") -> dict:
    """Import and run the Gate 1 evaluator, writing gate1_evaluation.json."""
    eval_script_rel = EVAL_SCRIPT_BY_KIND.get(kind, EVAL_SCRIPT_BY_KIND["compound"])
    gate_script = _REPO_ROOT / eval_script_rel
    if not gate_script.exists():
        return {"error": f"gate1 script not found at {gate_script}", "gating_pass": False, "verdict": "FAIL"}

    import importlib.util
    spec = importlib.util.spec_from_file_location("gate1_eval", str(gate_script))
    gate1_mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(gate1_mod)  # type: ignore[union-attr]
    result = gate1_mod.evaluate(run_dir)

    # Write gate1_evaluation.json to the run dir (mirrors what the script's main() does)
    with (run_dir / "gate1_evaluation.json").open("w") as f:
        dump_strict(result, f, indent=2)

    return result


@router.post("/gen2/run_v2a")
def gen2_run_v2a(
    body: dict[str, Any] = Body(default={}),
) -> JSONResponse:
    """Run a V2(a) testbed synchronously (~10 min) and return all results.

    Dispatches on the optional ``kind`` field (default: ``"compound"``).
    Supported values: ``"compound"``, ``"bridge"``, ``"lever"``, ``"extras"``.
    """
    # --- Parse request body with defaults ---
    kind = str(body.get("kind", "compound"))
    if kind not in ("compound", "bridge", "lever", "extras"):
        raise HTTPException(status_code=400, detail=f"unknown kind: {kind!r}. Must be one of: compound, bridge, lever, extras")

    force_n = float(body.get("force_n", 75.0))
    target_stroke_mm = float(body.get("target_stroke_mm", 0.010))
    stroke_band_pct = float(body.get("stroke_band_pct", 10.0))
    intermediate_stroke_band_pct = float(body.get("intermediate_stroke_band_pct", 25.0))
    cross_coupling_max = float(body.get("cross_coupling_max", 0.01))
    volume_target = float(body.get("volume_target", _V2A_DEFAULT_VOLUME_TARGET))
    filter_radius_mm = float(body.get("filter_radius_mm", _V2A_DEFAULT_FILTER_RADIUS_MM))
    grid_cell_size_mm = float(body.get("grid_cell_size_mm", _V2A_DEFAULT_GRID_CELL_SIZE_MM))
    seed = int(body.get("seed", _V2A_DEFAULT_SEED))

    # Beta schedule: list of [beta, n_iters] pairs
    raw_schedule = body.get("beta_schedule", None)
    if raw_schedule is not None:
        try:
            beta_schedule = [(float(b), int(n)) for b, n in raw_schedule]
        except Exception:
            raise HTTPException(status_code=400, detail="beta_schedule must be list of [beta, n_iters] pairs")
    else:
        beta_schedule = list(_V2A_DEFAULT_BETA_SCHEDULE)

    # Basic validation
    if not (5.0 <= force_n <= 500.0):
        raise HTTPException(status_code=400, detail="force_n out of range [5, 500]")
    if not (0.10 <= volume_target <= 0.80):
        raise HTTPException(status_code=400, detail="volume_target out of range [0.10, 0.80]")
    if not (0.001 <= target_stroke_mm <= 0.100):
        raise HTTPException(status_code=400, detail="target_stroke_mm out of range [0.001, 0.100]")

    # --- Lazy imports (heavy; only loaded when endpoint is called) ---
    from flexure_designer_next.density import (
        apply_solid_void_masks,
        build_active_mask,
        helmholtz_filter,
        heaviside_projection,
    )
    from flexure_designer_next.grid import Grid2D
    from flexure_designer_next.objectives_v2a import compute_loss_robust
    from flexure_designer_next.optimizers import OCOptimizer

    # --- Dispatch on kind ---
    if kind == "compound":
        from flexure_designer_next.experiments_v2a import compound_parallelogram_testbed
        problem = compound_parallelogram_testbed(
            target_stroke_mm=target_stroke_mm,
            force_n=force_n,
            cross_coupling_max=cross_coupling_max,
            stroke_band_pct=stroke_band_pct,
            intermediate_band_pct=intermediate_stroke_band_pct,
        )
        run_dir_base = "v2a_foundation_compound"
    elif kind == "bridge":
        from flexure_designer_next.experiments_v2a import bridge_amplifier_testbed
        problem = bridge_amplifier_testbed(
            target_stroke_mm=target_stroke_mm,
            force_n=force_n,
            cross_coupling_max=cross_coupling_max,
            stroke_band_pct=stroke_band_pct,
            intermediate_band_pct=intermediate_stroke_band_pct,
        )
        run_dir_base = "v2a_bridge"
    elif kind == "lever":
        from flexure_designer_next.experiments_v2a import lever_amplifier_testbed
        problem = lever_amplifier_testbed(
            target_stroke_mm=target_stroke_mm,
            force_n=force_n,
            cross_coupling_max=cross_coupling_max,
            stroke_band_pct=stroke_band_pct,
            intermediate_band_pct=intermediate_stroke_band_pct,
        )
        run_dir_base = "v2a_lever"
    elif kind == "extras":
        from flexure_designer_next.experiments_v2a import free_compound_testbed
        problem = free_compound_testbed()
        run_dir_base = "v2a_extras"
    else:
        raise HTTPException(status_code=400, detail=f"unknown kind: {kind!r}")

    # --- Set up run directory ---
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = _REPO_ROOT / "runs_gen2" / run_dir_base / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    grid = Grid2D(problem.domain_width_mm, problem.domain_height_mm, grid_cell_size_mm)
    np.random.seed(seed)

    rho_design = np.full((grid.nely, grid.nelx), volume_target)
    active = build_active_mask(problem, grid)

    # Physical density closure — beta updated per stage via mutable list
    _current_beta: list[float] = [beta_schedule[0][0]]

    def physical_density_fn(rho_design_arr: np.ndarray) -> np.ndarray:
        beta = _current_beta[0]
        rho_filt = helmholtz_filter(rho_design_arr, grid, filter_radius_mm)
        if beta > 0:
            rho_proj = heaviside_projection(rho_filt, beta, 0.5)
        else:
            rho_proj = rho_filt
        return apply_solid_void_masks(
            rho_proj, grid, problem.fixed_solid_regions, problem.fixed_void_regions,
            passive_solid_regions=problem.passive_solid_regions,
        )

    optimizer = OCOptimizer()

    stage_history: list[dict] = []
    worst_field_trace: list[str] = []
    elapsed_start = time.time()
    rho_current = rho_design.copy()
    res = None

    # --- OC stage loop ---
    for stage_idx, (beta, n_iters) in enumerate(beta_schedule):
        _current_beta[0] = beta
        for _it in range(n_iters):
            res = compute_loss_robust(
                rho_current,
                problem,
                grid,
                filter_radius_mm=filter_radius_mm,
                projection_beta=beta,
            )
            worst_field_trace.append(res.components.get("worst_field", "unknown"))
            step_result = optimizer.step(
                rho_current,
                res.sensitivity,
                volume_target=volume_target,
                active_mask=active,
                physical_density_fn=physical_density_fn,
            )
            rho_current = step_result.rho_new

        rho_phys_stage = physical_density_fn(rho_current)
        stage_entry: dict[str, Any] = {
            "stage": stage_idx + 1,
            "beta": beta,
            "n_iters": n_iters,
            "loss": float(res.loss) if res is not None else None,
            "components": {k: (float(v) if isinstance(v, (int, float)) else v)
                           for k, v in res.components.items()} if res is not None else {},
            "metrics": {k: float(v) for k, v in res.metrics.items()} if res is not None else {},
        }
        stage_history.append(stage_entry)

    elapsed = time.time() - elapsed_start

    # --- Final density and artifacts ---
    _current_beta[0] = beta_schedule[-1][0]
    rho_phys_final = physical_density_fn(rho_current)

    np.save(run_dir / "density.npy", rho_phys_final)
    _save_png_v2a(rho_phys_final, run_dir / "density.png")
    _save_png_v2a((rho_phys_final >= 0.5).astype(float), run_dir / "binary.png")

    # Final metrics recompute on post-step rho
    final_res = compute_loss_robust(
        rho_current,
        problem,
        grid,
        compute_sensitivity=False,
        filter_radius_mm=filter_radius_mm,
        projection_beta=beta_schedule[-1][0],
    )
    final_metrics_dict: dict[str, Any] = {k: float(v) for k, v in final_res.metrics.items()}

    # Derived volume / material accounting metrics
    active_phys_vol = float(np.mean(rho_phys_final[active]))
    total_phys_vol = float(np.mean(rho_phys_final))

    fixed_solid_mask = np.zeros((grid.nely, grid.nelx), dtype=bool)
    for region in problem.fixed_solid_regions:
        fixed_solid_mask |= grid.region_to_element_mask(region)

    passive_solid_mask = np.zeros((grid.nely, grid.nelx), dtype=bool)
    for region in problem.passive_solid_regions:
        passive_solid_mask |= grid.region_to_element_mask(region)

    passive_phys = float(np.mean(rho_phys_final[passive_solid_mask])) if passive_solid_mask.any() else 0.0
    fixed_phys = float(np.mean(rho_phys_final[fixed_solid_mask])) if fixed_solid_mask.any() else 0.0

    final_metrics_dict["active_physical_volume_fraction"] = active_phys_vol
    final_metrics_dict["total_physical_volume_fraction"] = total_phys_vol
    final_metrics_dict["passive_physical_fraction"] = passive_phys
    final_metrics_dict["fixed_physical_fraction"] = fixed_phys
    final_metrics_dict["active_cell_count"] = int(active.sum())
    final_metrics_dict["passive_cell_count"] = int(passive_solid_mask.sum())
    final_metrics_dict["fixed_cell_count"] = int(fixed_solid_mask.sum())

    with (run_dir / "metrics.json").open("w") as f:
        dump_strict([final_metrics_dict], f, indent=2)

    # Per-η robust diagnostics
    per_eta_diagnostic: dict[str, Any] = {
        k: float(v)
        for k, v in final_res.components.items()
        if isinstance(v, (int, float)) and k.startswith(("eroded_", "nominal_", "dilated_"))
    }
    per_eta_diagnostic["worst_field"] = final_res.components.get("worst_field", "unknown")
    with (run_dir / "per_eta_metrics.json").open("w") as f:
        dump_strict(per_eta_diagnostic, f, indent=2)

    with (run_dir / "worst_field_trace.json").open("w") as f:
        dump_strict(worst_field_trace, f, indent=2)

    config_out: dict[str, Any] = {
        "experiment_name": run_dir_base,
        "timestamp_utc": timestamp,
        "force_n": force_n,
        "volume_target": volume_target,
        "target_stroke_mm": target_stroke_mm,
        "stroke_band_pct": stroke_band_pct,
        "intermediate_stroke_band_pct": intermediate_stroke_band_pct,
        "cross_coupling_max": cross_coupling_max,
        "robust": True,
        "stage_schedule": beta_schedule,
        "grid_cell_size_mm": grid_cell_size_mm,
        "filter_radius_mm": filter_radius_mm,
        "elapsed_s": elapsed,
        "seed": seed,
        "stage_history": stage_history,
    }
    with (run_dir / "config.json").open("w") as f:
        dump_strict(config_out, f, indent=2)

    # --- Gate 1 evaluation ---
    gate_evaluation = _run_gate1_evaluate(run_dir, kind=kind)

    # --- worst_field_trace summary per stage ---
    worst_field_trace_summary: dict[str, dict[str, int]] = {}
    pos = 0
    for stage_idx, (beta, n_iters) in enumerate(beta_schedule):
        stage_slice = worst_field_trace[pos: pos + n_iters]
        pos += n_iters
        worst_field_trace_summary[f"stage_{stage_idx + 1}"] = {
            "eroded": stage_slice.count("eroded"),
            "nominal": stage_slice.count("nominal"),
            "dilated": stage_slice.count("dilated"),
        }

    # --- Stage history summary for the UI ---
    stage_history_summary = []
    for s in stage_history:
        m = s.get("metrics", {})
        shim = {
            "stage": s["stage"],
            "beta": s["beta"],
            "n_iters": s["n_iters"],
            "loss": s["loss"],
            "output_y_mean_um": float(m.get("output_y_mean", 0.0)) * 1000.0,
            "intermediate_y_mean_um": float(m.get("intermediate_y_mean", 0.0)) * 1000.0,
            "grayness": m.get("grayness", None),
            "active_volume_fraction": m.get("active_physical_volume_fraction", m.get("volume_fraction", None)),
        }
        stage_history_summary.append(shim)

    # --- Build base64 images for the response ---
    density_png = _png_b64(rho_phys_final, upscale=8)
    binary_png = _png_b64((rho_phys_final >= 0.5).astype(float), upscale=8)
    passive_overlay_png = _passive_overlay_b64(rho_phys_final, problem, grid, upscale=8)

    payload: dict[str, Any] = {
        "run_dir": str(run_dir),
        "elapsed_s": elapsed,
        "density_png_b64": density_png,
        "binary_png_b64": binary_png,
        "passive_overlay_png_b64": passive_overlay_png,
        "metrics": final_metrics_dict,
        "gate_evaluation": gate_evaluation,
        "stage_history": stage_history_summary,
        "per_eta_metrics": per_eta_diagnostic,
        "worst_field_trace_summary": worst_field_trace_summary,
    }
    return JSONResponse(content=payload)
