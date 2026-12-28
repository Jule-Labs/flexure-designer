"""Tolerance / robustness analysis → manufacturing YIELD score.

`tolerance_analysis(comp, process, ...)` answers the question a nominal-only verdict can't:
**given real manufacturing tolerances, what fraction of a manufactured batch meets spec?**

It Monte-Carlo perturbs the flexure blades' dimensional parameters within the chosen process's
tolerance band, re-runs the FAST linear metrics (reduction ratio + parasitic via
`precision_report`, a member bending-stress estimate scaled to the rated input stroke) plus the
authoritative `gate_manufacturability`, checks each sample against a requirements spec, and
reports a yield fraction + per-metric distributions + a per-dimension sensitivity ranking.

Modeling decisions (see docs/experiments/2026-06-19-tool-maturation-overnight-plan.md, D1):
- LINEAR-regime per-sample physics (same regime as the validation card's PRECISION block) —
  realized-FEA/arc-length are too slow for hundreds of samples. Output is labelled as such.
- Perturbs each compliant module's in-plane flexure thickness independently and
  `out_of_plane_thickness_mm` (plate thickness, SHARED across blades). `length_mm` is NOT
  perturbed (its sensitivity is ~10× below thickness AND perturbing it breaks the snap-
  connectivity model — D2); `n_seg` is not perturbed (discretization).
- Gaussian noise, 3σ = the process dimensional tolerance (Cpk≈1), truncated at ±3σ.
- Requirements default to the nominal design and the lowest compliant material yield.
  A supplied target can tighten this limit. No batch yield is reported for unknown strength.
- Unsupported processes and legacy modules without live FE lowering (including the old
  parallel_guide_y fixture) return ok=False. Current guides expand to blade primitives.

Fail-closed: a composition with no input/output, or whose nominal linear solve fails, returns
``ok=False`` with a note; never raises.
"""
from __future__ import annotations

import dataclasses
from functools import cache
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa
from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.materials import (
    COMPLIANT_MODULE_IDS,
    find_material,
    flexure_materials,
)
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.process_limits import ProcessLimits
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, ParameterSpec
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

# 3σ dimensional tolerance per process (mm): (in_plane, out_of_plane/plate).
_PROCESS_TOLERANCE_MM: dict[str, tuple[float, float]] = {
    "wire_edm": (0.02, 0.05),
    "fdm": (0.10, 0.10),
}
_IN_PLANE_KEYS = {"thickness_mm", "notch_thickness_mm", "hinge_thickness_mm", "blade_width_mm"}


@cache
def _flexure_dimensions(module_id: str) -> tuple[ParameterSpec, ParameterSpec]:
    """Select the declared bending dimension and stock depth, including implicit defaults."""
    parameters = MODULE_REGISTRY[module_id].parameters
    width, = (p for p in parameters if p.name in _IN_PLANE_KEYS)
    depth, = (p for p in parameters if p.name == "out_of_plane_thickness_mm")
    return width, depth


def _perturb(
    comp: Composition, rng: np.random.Generator, in_tol: float, oop_delta: float
) -> tuple[Composition, list[float], float]:
    """Sample independent feature widths and one common stock variation."""
    t_deltas: list[float] = []
    min_thickness = float("inf")
    new_mods = []
    for m in comp.modules:
        if m.module_id in COMPLIANT_MODULE_IDS:
            width, depth = _flexure_dimensions(m.module_id)
            p = dict(m.parameters or {})
            dt = float(np.clip(rng.normal(0.0, in_tol / 3.0), -in_tol, in_tol))
            p[width.name] = max(1e-3, float(p.get(width.name, width.default)) + dt)
            p[depth.name] = max(1e-3, float(p.get(depth.name, depth.default)) + oop_delta)
            t_deltas.append(dt)
            min_thickness = min(min_thickness, float(p[width.name]))
            new_mods.append(dataclasses.replace(m, parameters=p))
        else:
            new_mods.append(m)
    sample_comp = dataclasses.replace(comp, modules=tuple(new_mods))
    return sample_comp, t_deltas, min_thickness


class _LinResultShim:
    """Adapt a LinearFrameResult (displacements_mm + dof_map) to the (trajectory, dof_map)
    shape sample_element_stresses expects, scaling the field to a target input stroke."""
    def __init__(self, disp: np.ndarray, dof_map, scale: float):
        self.trajectory = [disp * scale]
        self.dof_map = dof_map


def _max_bending_stress_mpa(comp: Composition, rated_stroke_mm: float) -> float | None:
    """Fast linear max member bending-stress estimate at the rated input stroke (MPa)."""
    lo = lower_composition_to_model(comp)
    if not lo.input_dof or not lo.input_dof[0]:
        return None
    res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                             moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
    in_node, in_dof = lo.input_dof
    in_u = float(res.displacements_mm[res.dof_map[in_node][in_dof]])
    if abs(in_u) < 1e-12:
        return None
    scale = rated_stroke_mm / in_u  # linear → scale the unit-load field to the rated stroke
    shim = _LinResultShim(res.displacements_mm, res.dof_map, scale)
    samples = sample_element_stresses(lo.model, shim, 0)
    bends = [s.max_bending_stress_proxy_mpa for s in samples] if samples else []
    return max(bends) if bends else None


def _eval_sample(comp: Composition, process: str, rated_stroke_mm: float,
                 require_gate: bool, limits=None, *, nominal: bool = False) -> dict[str, Any]:
    """Fast linear metrics + gate for one (perturbed) composition. Fail-closed: any
    lowering/solve exception → ok=False (a sample that can't be evaluated is not a pass)."""
    # Nominal stock already has its own diagnostic in tolerance_analysis.
    # A shared thickness draw can move a valid design outside its source range.
    if not nominal:
        from flexure_designer_gen3.builder.plywood import stock_problems

        if stock_problems(comp):
            return {"ok": False, "failure": "stock"}
    try:
        pr = precision_report(comp)
    except Exception:  # noqa: BLE001 — fail-closed per sample
        return {"ok": False}
    out: dict[str, Any] = {"ok": bool(pr.ok)}
    if not pr.ok:
        return out
    out["ratio"] = float(pr.reduction_ratio)
    out["parasitic"] = float(pr.parasitic_frac)
    try:
        out["stress_mpa"] = _max_bending_stress_mpa(comp, rated_stroke_mm)
    except Exception:  # noqa: BLE001
        out["stress_mpa"] = None
    if require_gate:
        try:
            gate = gate_manufacturability(comp, process, make_overlay=False, limits=limits)
            # A thin flexure is counted once, as "min_feature", against the spec's own limit.
            out["gate_pass"] = gate.passed_except({"min_feature_thickness"})
            out["min_thickness"] = min((f.measured_mm for f in gate.failures
                                        if f.check_id == "min_feature_thickness"), default=None)
        except Exception as exc:  # noqa: BLE001 — any gate error fails the sample
            out["gate_error"] = f"{type(exc).__name__}: {exc}"
            out["gate_pass"] = False
    else:
        out["gate_pass"] = True
    return out


def _derive_spec(
    nominal: dict[str, Any], rated_stroke_mm: float, process: str, strength: float | None,
    limits: ProcessLimits | None = None,
) -> dict[str, Any]:
    """Sensible requirements from the nominal design when the caller gives none."""
    r = nominal.get("ratio") or 1.0
    return {
        "ratio_target": r,
        "ratio_tol_frac": 0.20,                                   # ±20%
        "max_parasitic_frac": max(2.0 * (nominal.get("parasitic") or 0.0), 0.01),
        "max_stress_mpa": strength,
        "min_feature_mm": (limits.min_feature_mm if limits is not None
                           else _PROCESS_FLOOR_MM.get(process, 0.35)),   # printability floor
        "rated_input_stroke_mm": rated_stroke_mm,
        "require_gate_pass": True,
        "_auto": True,
    }


def _passes(s: dict, spec: dict) -> tuple[bool, list[str]]:
    """Does a sample meet ALL requirements? Returns (passed, list of failed-requirement keys)."""
    fails = []
    if not s.get("ok"):
        return False, ["solve"]
    lo = spec["ratio_target"] * (1.0 - spec["ratio_tol_frac"])
    hi = spec["ratio_target"] * (1.0 + spec["ratio_tol_frac"])
    if not (lo <= s["ratio"] <= hi):
        fails.append("ratio")
    if s["parasitic"] > spec["max_parasitic_frac"]:
        fails.append("parasitic")
    if spec.get("max_stress_mpa") is not None:
        if s.get("stress_mpa") is None:
            fails.append("stress")             # fail-closed: stress required but unavailable
        elif s["stress_mpa"] > spec["max_stress_mpa"]:
            fails.append("stress")
    # printability: a perturbed blade, or any other flexure, thinner than the process limit.
    if (spec.get("min_feature_mm") is not None and s.get("min_thickness") is not None
            and s["min_thickness"] < spec["min_feature_mm"]):
        fails.append("min_feature")
    if spec.get("require_gate_pass") and not s.get("gate_pass", False):
        fails.append("gate")
    return (len(fails) == 0), fails


def _dist(vals: list[float]) -> dict | None:
    a = np.array([v for v in vals if v is not None], dtype=float)
    if a.size == 0:
        return None
    return {"mean": float(a.mean()), "std": float(a.std()),
            "p5": float(np.percentile(a, 5)), "p50": float(np.percentile(a, 50)),
            "p95": float(np.percentile(a, 95))}


def tolerance_analysis(
    comp: Composition,
    process: str = "wire_edm",
    *,
    n_samples: int = 200,
    seed: int = 0,
    spec: dict | None = None,
    require_gate: bool = True,
    limits=None,
) -> dict[str, Any]:
    """Monte-Carlo manufacturing-yield analysis. See module docstring.

    Returns a JSON-safe dict::

        {"ok": bool, "process": str, "n_samples": int,
         "yield_frac": float, "fidelity": "linear-regime estimate",
         "spec": {...}, "tolerance_3sigma_mm": {"in_plane", "out_of_plane"},
         "nominal": {"ratio", "parasitic", "stress_mpa"},
         "distributions": {"ratio"|"parasitic"|"stress_mpa": {mean,std,p5,p50,p95}},
         "fail_breakdown": {requirement: count},
         "sensitivity": [{"driver", "metric", "corr"} ...],  # |corr|-ranked
         "note": str}

    Fail-closed: no input/output or a failed nominal solve → ``ok=False`` + note.
    ``limits`` (``process_limits.ProcessLimits``) replaces the built-in process limits.
    """
    out: dict[str, Any] = {"ok": False, "process": process, "n_samples": 0,
                           "fidelity": "linear-regime estimate", "note": ""}
    if process not in _PROCESS_TOLERANCE_MM:
        choices = sorted(_PROCESS_TOLERANCE_MM)
        out["note"] = f"unknown process {process!r}, expected one of {choices}"
        return out
    for material in flexure_materials(comp):
        if find_material(material) is None:
            out["note"] = f"strength unavailable for unknown material {material!r}"
            return out
    in_tol, oop_tol = _PROCESS_TOLERANCE_MM[process]
    out["tolerance_3sigma_mm"] = {"in_plane": in_tol, "out_of_plane": oop_tol}

    # nominal evaluation + rated stroke (fail-closed: unknown module / disconnected /
    # no modules all raise inside lower_composition_to_model — never let that crash the call).
    try:
        lo = lower_composition_to_model(comp)
    except Exception as exc:  # noqa: BLE001
        out["note"] = f"cannot lower composition: {exc}"
        return out
    if not lo.input_dof or not lo.input_dof[0]:
        out["note"] = "no input anchor — cannot assess tolerance"
        return out
    in_anchor = next((a for a in comp.anchors if a.role == "input"), None)
    rated = float(getattr(in_anchor, "max_stroke_mm", 0.0)) or 1.0
    nom = _eval_sample(comp, process, rated, require_gate, limits, nominal=True)
    if not nom.get("ok"):
        out["note"] = "nominal linear solve failed — cannot assess tolerance"
        return out
    out["nominal"] = {"ratio": nom["ratio"], "parasitic": nom["parasitic"],
                      "stress_mpa": nom.get("stress_mpa")}
    # Merge a caller-supplied (possibly PARTIAL) spec over the auto-derived defaults, so a
    # caller can override just one field (e.g. max_stress_mpa) without a KeyError downstream.
    strength = _stress_ceiling_mpa(comp)
    derived = _derive_spec(nom, rated, process, strength, limits)
    if spec is not None:                       # any caller-supplied spec (incl. empty) is explicit
        derived.update(spec)
        derived.pop("_auto", None)             # don't leak the internal auto-derive marker
    spec = derived
    # The requirements panel can send a steel target even for a softer material.
    if strength is None:
        from flexure_designer_gen3.builder.plywood import stock_problems
        out["spec"] = spec
        out["note"] = "strength unavailable: " + (
            " ".join(stock_problems(comp))
            or "the material has no yield stress or strain limit")
        return out
    target = spec.get("max_stress_mpa")
    spec["max_stress_mpa"] = strength if target is None else min(target, strength)
    out["spec"] = spec

    rng = np.random.default_rng(seed)
    metrics = {"ratio": [], "parasitic": [], "stress_mpa": []}
    # sensitivity predictors per sample (the perturbation summary)
    drivers = {"mean_d_thickness": [], "d_oop": [], "std_d_thickness": []}
    n_pass = 0
    fail_breakdown: dict[str, int] = {}

    gate_error = nom.get("gate_error")
    for i in range(n_samples):
        # Perturb in-plane blade THICKNESS (independent per blade) + the SHARED plate
        # out-of-plane thickness. length_mm is NOT perturbed: its tolerance sensitivity is
        # ~10× smaller (±tol on a ~22 mm length is ≪ ±tol on a ~0.5 mm thickness) AND
        # perturbing it shifts blade endpoints out of snap range, breaking the builder's
        # snap-connectivity model (an artifact — a monolithic part stays connected).
        oop_delta = float(np.clip(rng.normal(0.0, oop_tol / 3.0), -oop_tol, oop_tol))
        sample_comp, t_deltas, min_thickness = _perturb(comp, rng, in_tol, oop_delta)
        s = _eval_sample(sample_comp, process, rated, require_gate, limits)
        gate_error = gate_error or s.get("gate_error")
        thin = [t for t in (min_thickness, s.get("min_thickness")) if t is not None and t != float("inf")]
        s["min_thickness"] = min(thin, default=None)
        if not s.get("ok"):
            # Keep unevaluable draws in the denominator, separated by cause.
            reason = s.get("failure", "solve")
            fail_breakdown[reason] = fail_breakdown.get(reason, 0) + 1
            continue
        metrics["ratio"].append(s["ratio"]); metrics["parasitic"].append(s["parasitic"])
        metrics["stress_mpa"].append(s.get("stress_mpa"))
        drivers["mean_d_thickness"].append(float(np.mean(t_deltas)) if t_deltas else 0.0)
        drivers["d_oop"].append(oop_delta)
        drivers["std_d_thickness"].append(float(np.std(t_deltas)) if len(t_deltas) > 1 else 0.0)
        passed, fails = _passes(s, spec)
        if passed:
            n_pass += 1
        for f in fails:
            fail_breakdown[f] = fail_breakdown.get(f, 0) + 1

    n_solved = len(metrics["ratio"])
    out["n_samples"] = n_samples           # ALL requested samples = the yield denominator
    out["n_solved"] = n_solved             # how many produced a usable metric set
    out["fail_breakdown"] = fail_breakdown
    if n_solved == 0:
        out["note"] = "no samples solved — cannot assess tolerance"
        return out
    out["ok"] = True
    # yield over ALL requested samples: a sample that fails to solve is scrap, NOT excluded
    # from the denominator (reviewer High — excluding them inflated the yield).
    out["yield_frac"] = n_pass / n_samples
    out["distributions"] = {k: _dist(v) for k, v in metrics.items()}

    # sensitivity: |Pearson corr| of each driver vs each metric (the asymmetry driver,
    # std_d_thickness, is the one that surfaces parasitic). Ranked, top entries kept.
    sens = []
    for dname, dv in drivers.items():
        dv_a = np.array(dv)
        if dv_a.std() < 1e-15:
            continue
        for mname, mv in metrics.items():
            mv_a = np.array([x for x in mv if x is not None], dtype=float)
            if mv_a.size != dv_a.size or mv_a.std() < 1e-15:
                continue
            c = float(np.corrcoef(dv_a, mv_a)[0, 1])
            if not np.isnan(c):
                sens.append({"driver": dname, "metric": mname, "corr": c})
    sens.sort(key=lambda e: -abs(e["corr"]))
    out["sensitivity"] = sens[:8]
    out["note"] = f"manufacturability gate error: {gate_error}" if gate_error else "ok"
    return out
