"""Importable audit helpers extracted from scripts/day71_parallel_guide_v0_audit.py.

Day 95 Step 1: these functions were previously embedded in the Day 71 audit
script. They are extracted here so the FastAPI server (Day 95 Step 2) can
import and call _audit_candidate without invoking a CLI script subprocess.

The script continues to use these functions via:
    from flexure_designer_gen3.audit import _audit_candidate

Public API: _audit_candidate (leading underscore preserved — this is an
internal helper that callers should not rely on for stable semantics, per the
Day 71 original naming convention).
"""
from __future__ import annotations

import time
from pathlib import Path

from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode,
    compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.search import _load_architecture_candidate
from flexure_designer_gen3.track_b_stress_diagnostic import (
    _resolve_input_output_dofs,
    _resolve_loads_and_fixed,
    run_stress_diagnostic,
)


def _resolve_signed_ratio(rm: dict) -> tuple[float | None, str | None]:
    """Resolve a usable signed-ratio + provenance label from raw_metrics.

    Day 89 fallback chain: linear-FEA → track-A surrogate → H3 verifier.
    The pre-Day-89 path used only `transform_input_to_output_signed_ratio`
    (the linear-FEA reading), but for the parallel_guide x-stroke template
    that field is None — the linear path can't resolve the output dof for
    the rotated mount/output geometry. Falling back to the track-A
    surrogate (`surrogate_finite_transform_signed_ratio`, default-on
    in-loop) and then to the H3 verifier (`nonlinear_transform_input_to_output_signed_ratio`,
    populated when verify ran on this candidate) lets the audit script's
    selector work on x-stroke archives without an explicit candidate-ID
    list. For lever_then_lever and parallel_guide y-stroke (where the
    linear reading is populated and consistent with the in-loop
    objective), this is a no-op — the linear value is used as before.

    Returns (signed_ratio, source) where source ∈ {"linear", "surrogate",
    "nonlinear", None}. Sign-ok is checked separately by the caller.
    """
    sr = rm.get("transform_input_to_output_signed_ratio")
    if sr is not None:
        return float(sr), "linear"
    sr = rm.get("surrogate_finite_transform_signed_ratio")
    if sr is not None:
        return float(sr), "surrogate"
    sr = rm.get("nonlinear_transform_input_to_output_signed_ratio")
    if sr is not None:
        return float(sr), "nonlinear"
    return None, None


def _resolve_sign_ok(rm: dict, source: str | None) -> bool | None:
    """Resolve sign_ok flag from raw_metrics, matching the source picked
    by `_resolve_signed_ratio`. Returns None when the matching field is
    absent."""
    if source == "linear":
        v = rm.get("transform_input_to_output_sign_ok")
        if v is None:
            return None
        # Pre-Day-89 archives stored sign_ok as 1.0/0.0 numeric; later
        # archives may use bool. Normalize.
        if isinstance(v, bool):
            return v
        return v == 1.0
    if source == "surrogate":
        v = rm.get("surrogate_finite_transform_sign_ok")
        return bool(v) if v is not None else None
    if source == "nonlinear":
        v = rm.get("nonlinear_transform_input_to_output_sign_ok")
        return bool(v) if v is not None else None
    return None


def _audit_candidate(spec, archive_dir: Path, candidate_id: str) -> dict:
    """Run refined-fidelity verify + stress diagnostic on one candidate."""
    arch_path = archive_dir / "candidates" / candidate_id / "architecture.json"
    if not arch_path.exists():
        return {"candidate_id": candidate_id, "error": f"missing {arch_path}"}

    candidate = _load_architecture_candidate(arch_path)

    # ---- Refined finite-stroke ratio (n_seg=16) -------------------------
    t_ratio_0 = time.perf_counter()
    compiled = compile_candidate(spec, candidate)
    base_model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    model = refine_nonlinear_model(base_model, 16)
    in_dof, out_dof = _resolve_input_output_dofs(model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(model, spec, in_dof)
    target = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets else 0.01
    )
    fs = verify_finite_stroke(
        model, input_dof=in_dof, output_dof=out_dof,
        target_output_stroke_mm=target,
        base_loads=base_loads, fixed_dofs=fixed_dofs, n_steps=20,
    )
    ratio_wall = time.perf_counter() - t_ratio_0

    # ---- Refined stress diagnostic --------------------------------------
    t_stress_0 = time.perf_counter()
    diag = run_stress_diagnostic(
        spec, candidate,
        candidate_metadata={"candidate_id": candidate_id},
        n_seg_levels=(1, 2, 4, 8),
        n_seg_conditional=16,
        n_steps=20,
        target_yield_mpa=1200.0,
    )
    stress_wall = time.perf_counter() - t_stress_0

    # Pick the highest-n_seg level for refined stress
    levels = {lvl.n_seg: lvl for lvl in diag.per_level_results}
    chosen = levels.get(16) or diag.per_level_results[-1]
    fs_blob = chosen.final_step
    # Day 73 reviewer F1: read axial + combined fields directly from
    # the diagnostic now that aggregate_stress_distribution emits them.
    # Pre-Day-73 the audit ran a sidecar _solve_with_cr to recompute
    # axial via sample_element_stresses; that's now redundant.
    max_bending = float(fs_blob["max_bending_stress_proxy_mpa"])
    max_axial = float(fs_blob.get("max_axial_stress_proxy_mpa", 0.0))
    max_combined = float(fs_blob.get(
        "max_combined_stress_proxy_mpa",
        max(max_bending, max_axial),  # fallback for older artifacts
    ))
    vol_frac_bending = (fs_blob.get("vol_frac_above") or {}).get("1200")
    vol_frac_axial = (fs_blob.get("vol_frac_axial_above") or {}).get("1200")
    vol_frac_combined = (fs_blob.get("vol_frac_combined_above") or {}).get("1200")
    axial_wall = 0.0  # no sidecar solve needed

    # Day 54-style 3-gate clearance check at parallel_guide_v0 tolerances:
    # ratio in [0.5, 2.0] (derived from spec ratio 1.0); stress gate uses
    # the COMBINED refined stress (Day 72 fix); 1200 MPa target_yield.
    ratio = fs.finite_transform_signed_ratio
    in_band = (
        ratio is not None and 0.5 <= abs(float(ratio)) <= 2.0
    )
    sign_ok = (
        bool(fs.finite_transform_sign_ok)
        if fs.finite_transform_sign_ok is not None else None
    )
    stress_ok = max_combined <= 1200.0
    all_gates = bool(sign_ok) and bool(in_band) and bool(stress_ok)

    return {
        "candidate_id": candidate_id,
        "audit_n_seg_used": chosen.n_seg,
        "convergence_verdict": diag.convergence_verdict,
        "refined_signed_ratio": ratio,
        "refined_ratio_magnitude": fs.finite_transform_ratio,
        "refined_sign_ok": sign_ok,
        "refined_in_band_0p5_2p0": in_band,
        # Day 73: bending + axial + combined max stress; the gate uses
        # combined. Day 73 also adds explicit per-mode vol_frac fields.
        "refined_max_bending_stress_proxy_mpa": max_bending,
        "refined_max_axial_stress_proxy_mpa": max_axial,
        "refined_max_combined_stress_proxy_mpa": max_combined,
        "refined_vol_frac_above_1200": vol_frac_bending,
        "refined_vol_frac_axial_above_1200": vol_frac_axial,
        "refined_vol_frac_combined_above_1200": vol_frac_combined,
        "stress_gate_clear": stress_ok,
        "all_3_gates_clear": all_gates,
        "ratio_wall_s": ratio_wall,
        "stress_wall_s": stress_wall,
        "axial_wall_s": axial_wall,
    }
