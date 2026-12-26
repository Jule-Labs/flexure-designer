"""Composition audit — placement, connectivity, and coupled FE verification.

Three-tier contract:

1. **Placement & connectivity checks** (prerequisite): placement/envelope
   consistency, PRBM kinematic integrity (every input reachable, every
   output sinks, sign convention propagates). Produces badge="placement-only"
   when failed or geometry-only when passed but no analyze.

2. **Preview-valid** (canvas-only, no physics): exact port coincidence via
   build_connectivity_graph(snap_tol_mm=0.05); PRBM kinematic gain +
   parasitic projection. Cached per-module evidence appears as
   provenance warnings only (canonical-seed validated-band violations are
   WARNINGS, not blockers, per Q-GCS-5(c)).

3. **Coupled FE audit** (when preview-valid): lowers composition through
   each module's analysis_model into a NonlinearModel, runs
   verify_finite_stroke(n_steps=20, corotational), samples stresses.
   Produces badge="audit-valid" or "audit-failed" based on physics gates
   (stress ceiling, PRBM-vs-FE sign consistency, input-stroke consistency).
"""
from __future__ import annotations

import inspect
import math
from dataclasses import dataclass, field
from typing import Any

from flexure_designer_gen3 import composer as _composer
from flexure_designer_gen3.builder.composition import (
    Composition,
    ModuleInstance,
)
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.manufacturability_gate import PROCESS_LIMIT_CHECKS
from flexure_designer_gen3.builder.materials import (
    COMPLIANT_MODULE_IDS,
    find_material,
    print_warnings,
)
from flexure_designer_gen3.builder.plywood import (
    material_reports,
    plywood_materials,
    stock_problems,
    warning_text,
)
from flexure_designer_gen3.builder.registry import (
    MODULE_REGISTRY,
    resolve_model,
)
from flexure_designer_gen3.builder.user_materials import used_materials


@dataclass(frozen=True)
class PerModuleAuditResult:
    instance_id: str
    module_id: str
    status: str  # "module_seed_valid" | "tuned_unvalidated" | "out_of_band" | "no_audit"
    evidence: dict[str, Any] = field(default_factory=dict)
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompositionAuditResult:
    """Composition audit result.

    badge can be:
      "unchecked"      — no modules placed.
      "placement-only" — connectivity not satisfied.
      "failed"         — hard issues (out-of-band params, PRBM error).
      "audit-valid"    — coupled FE solve converged + stress below ceiling.
      "audit-failed"   — coupled FE solve failed or stress above ceiling.
    """

    badge: str  # "unchecked" | "placement-only" | "preview-valid" | "audit-valid" | "audit-failed" | "failed"
    per_module: tuple[PerModuleAuditResult, ...]
    composition_issues: tuple[str, ...]
    composition_warnings: tuple[str, ...]
    output_displacement_mm: float | None  # PRBM-predicted output at design stroke
    gain_output_over_input: float | None
    parasitic_x_mm: float | None
    parasitic_y_mm: float | None
    declared_input_stroke_mm: float | None
    audit_tier: str  # "V1-alpha: seed-cached + PRBM" | "V1: coupled FE ..." — explicit
    notes: tuple[str, ...] = ()
    # --- Coupled FE fields (None when coupled solve did not run) ---
    coupled_converged: bool | None = None
    coupled_signed_ratio: float | None = None
    coupled_sign_ok: bool | None = None
    coupled_parasitic_mm: float | None = None
    max_combined_stress_mpa: float | None = None
    max_bending_stress_mpa: float | None = None
    coupled_failure_reason: str | None = None
    coupled_n_steps: int | None = None
    coupled_amplification: float | None = None
    gain_mismatch_frac: float | None = None  # |FE amp - PRBM gain| / |PRBM gain|; warning-only
    coupled_actual_input_stroke_mm: float | None = None
    stress_ceiling_mpa: float | None = None  # yield-based stress gate used for audit-valid decision
    coupled_input_stroke_ok: bool | None = None
    # P0-B (Validation Card): output owned by a rotary primitive (notch_hinge) — the
    # card then suppresses the meaningless translation "gain" and relabels parasitic.
    output_is_rotary: bool | None = None
    # Fatigue reporting (additive; does not change badge logic).
    fatigue_ceiling_mpa: float | None = None  # min fatigue_50pct_mpa across blade materials (None if no blades)
    fatigue_margin_ok: bool | None = None  # True if max stress ≤ fatigue ceiling, False if above, None if no ceiling
    fatigue_basis: list | None = None  # per-material status and source of the fatigue value (#22)
    # Flexures whose material has no supported endurance value, which make the fatigue
    # ceiling and margin None (second review on #68). Rows from fatigue_unavailable().
    fatigue_unavailable: list | None = None
    # Issue #45: user-supplied materials in this design, with each property's status and
    # source. Empty when every material comes from the registry.
    user_materials: tuple[dict, ...] = ()
    # Manufacturability-gate result. Its geometry checks can demote the badge; its
    # process-limit checks cannot (see manufacturing_ready). None when the
    # coupled tier did not run (placement-only / preview-only / unchecked).
    # The dict is GateResult.to_dict() {passed, process, failures, checks_run,
    # deferred_checks, has_overlay}, or {"error": ..., "passed": False} on failure.
    manufacturability_gate: dict | None = None
    # True only when the mechanical audit AND the whole gate, including the selected
    # process limits, pass. None when the gate did not run.
    manufacturing_ready: bool | None = None
    # --- Stroke-matching / extreme-fibre additions (additive; defaults keep old behaviour) ---
    max_axial_stress_mpa: float | None = None       # max |N|/A over flexure elements at the audited state
    max_sum_stress_mpa: float | None = None         # max over elements of bending + |axial| (extreme fibre)
    coupled_stroke_matched: bool | None = None      # True when audit_composition(match_stroke=True) ran the solve
    coupled_load_scale_multiplier: float | None = None  # load multiplier vs the linear estimate (1.0 = unmatched)
    coupled_actuation_force_n: float | None = None  # input force actually applied at the audited state
    coupled_force_ratio_to_linear: float | None = None  # actual / linear-predicted force for the achieved stroke (>1 = stiffening)
    coupled_output_displacement_mm: tuple[float, float, float] | None = None  # (ux, uy, theta) of the output node


# ---------------------------------------------------------------------------
# Per-module audit (cached seed evidence).
# ---------------------------------------------------------------------------

def _beam_width_band(mi: ModuleInstance) -> dict[str, Any] | None:
    """Isotropic free and laterally constrained bending limits, without changing the solve."""
    params = mi.parameters or {}
    material = find_material(str(params.get("material", "spring_steel")))
    if material is None:
        return None
    dimensions = {p.name: params.get(p.name, p.default)
                  for p in MODULE_REGISTRY[mi.module_id].parameters}
    bending_keys = {"thickness_mm", "hinge_thickness_mm", "notch_thickness_mm", "blade_width_mm"}
    key, = bending_keys.intersection(dimensions)
    t = float(dimensions[key])
    w = float(dimensions["out_of_plane_thickness_mm"])
    if t <= 0 or w <= 0:
        return None
    nu = material.nu
    factor = 1 / (1 - nu**2) if nu is not None else None
    return {
        "width_over_thickness": w / t,
        "beam_E_mpa": material.E_mpa,
        "constrained_E_mpa": material.E_mpa * factor if factor is not None else None,
        "constrained_factor": factor,
    }


def _audit_module(mi: ModuleInstance) -> PerModuleAuditResult:
    if mi.module_id not in MODULE_REGISTRY:
        return PerModuleAuditResult(
            instance_id=mi.instance_id,
            module_id=mi.module_id,
            status="no_audit",
            issues=(f"module {mi.module_id!r} not in MODULE_REGISTRY",),
        )

    entry = MODULE_REGISTRY[mi.module_id]
    try:
        audit_fn = resolve_model(entry.audit_model)
    except KeyError as e:
        return PerModuleAuditResult(
            instance_id=mi.instance_id,
            module_id=mi.module_id,
            status="no_audit",
            issues=(str(e),),
        )

    try:
        evidence = audit_fn(mi.parameters or {})
        if mi.module_id in COMPLIANT_MODULE_IDS and isinstance(evidence, dict):
            evidence = {**evidence, "beam_width_band": _beam_width_band(mi)}
    except Exception as e:
        return PerModuleAuditResult(
            instance_id=mi.instance_id,
            module_id=mi.module_id,
            status="no_audit",
            issues=(f"audit fn raised: {e!r}",),
        )

    issues: list[str] = []
    status = "module_seed_valid"

    # Range checks against parameter validated_band.
    for p in entry.parameters:
        val = mi.parameters.get(p.name, p.default) if mi.parameters else p.default
        lo, hi = p.validated_band
        if not (lo <= val <= hi):
            status = "out_of_band"
            issues.append(
                f"{p.name}={val} outside validated band [{lo}, {hi}]"
            )
        else:
            # Even in-band, tuning away from a canonical-seed value
            # technically requires re-audit. Flag if no seed_ticks are
            # within ±5% of the user's value.
            if p.seed_ticks:
                close_to_seed = any(
                    abs(val - tick) / max(abs(tick), 1e-9) < 0.05 for tick in p.seed_ticks
                )
                if not close_to_seed and status == "module_seed_valid":
                    status = "tuned_unvalidated"

    return PerModuleAuditResult(
        instance_id=mi.instance_id,
        module_id=mi.module_id,
        status=status,
        evidence=evidence if isinstance(evidence, dict) else {"raw": evidence},
        issues=tuple(issues),
    )


# ---------------------------------------------------------------------------
# Composition-level PRBM forward kinematics.
# ---------------------------------------------------------------------------


# Module IDs whose kinematic function returns output_displacement_mm=0 by contract
# (rigid body: zero LOCAL-FRAME deformation; body motion comes from the upstream
# chain).  In a declaration-order fallback walk these modules are treated as
# pass-throughs: effective output = current_input.
_RIGID_PASS_THROUGH_MODULE_IDS: frozenset[str] = frozenset(
    {"rigid_island", "rigid_link_straight"}
)


def _is_mirror_twin(instance_id: str) -> bool:
    """Return True if this module instance belongs to the mirror() twin half.

    The mirror() builder namespaces the reflected twin with prefix "mir_"
    (parallel to nest's "in_" prefix).  The twin is geometry+FE-only; PRBM
    chain kinematics describe the primary half (common-mode gain = single-half
    gain, design sketch §5).

    Rule: skip if the TOP-LEVEL segment of the instance_id starts with "mir_".
    The top-level segment is everything before the first "::" separator.
    This catches:
      - "mir_lever"        → twin module at the top level
      - "mir_coupler"      → twin coupler
      - "in_mir_lever"     → a twin module nested inside an outer composition
    It does NOT skip "primary_lever" or "lever_mir_extra" — the prefix must
    appear at the start of a compound segment, i.e. the id either starts with
    "mir_" directly or contains "_mir_" (a sub-segment starting with "mir_").

    Chosen rule (single, documented): skip if the top-level segment (before "::")
    starts with "mir_" OR contains "_mir_" at a segment boundary (i.e., any
    underscore-delimited segment within the top-level part begins with "mir_").
    This ensures deeply nested twin ids like "in_mir_coupler" are also excluded.
    """
    top = instance_id.split("::")[0]
    return top.startswith("mir_") or "_mir_" in top


def _composition_kinematics(
    comp: Composition,
    input_stroke_mm: float,
) -> dict[str, Any]:
    """Propagate PRBM through the composition graph at the given input stroke.

    Walks: input anchor → first module → ... → output anchor.

    Primary path: follow explicit Connection records from each module's output
    endpoint.  This is correct whenever the composition carries Connection
    records (e.g., compound-parallelogram or any manually wired composition).

    Fallback path (no connections or chain exhausted): advance to the next
    unvisited module in declaration order.  ``_nest_chained`` constructs
    ``modules = outer.modules + (coupler,) + inner_placed.modules``, so
    declaration order is exactly the physical chain.  This makes
    declaration-order iteration the correct fallback for all chained
    compositions of any depth.

    Rigid pass-through modules (rigid_island, rigid_link_straight) return
    output_displacement_mm=0 by contract — zero LOCAL-FRAME deformation; the
    body moves as a unit driven by the upstream chain.  In the fallback walk
    these modules are treated as pass-throughs: effective output = current_input.

    Mirror-twin exclusion: modules whose instance_id belongs to the mirror()
    twin (see _is_mirror_twin) are skipped entirely — they are excluded from
    head-candidate selection, the ordered-modules fallback list, and the
    connection-following walk (a connection leading into a mir_ module ends the
    walk as if no connection existed).  The twin is geometry+FE-only; the PRBM
    chain kinematics describe the primary half only (common-mode gain =
    single-half gain, design sketch §5).
    """
    if not comp.modules:
        return {
            "ok": False,
            "reason": "no modules placed",
            "output_displacement_mm": None,
            "gain": None,
            "parasitic_x_mm": None,
            "parasitic_y_mm": None,
        }

    # Build instance lookup and ordered list for the fallback walk,
    # excluding mirror-twin modules from the PRBM walk.
    primary_modules = [m for m in comp.modules if not _is_mirror_twin(m.instance_id)]
    if not primary_modules:
        # All modules are mirror twins — degenerate composition.
        return {
            "ok": False,
            "reason": "no primary modules (all instances are mirror twins)",
            "output_displacement_mm": None,
            "gain": None,
            "parasitic_x_mm": None,
            "parasitic_y_mm": None,
        }
    by_id = {m.instance_id: m for m in primary_modules}
    ordered_modules = list(primary_modules)

    # Find the head: a module whose input is not the to_endpoint of any
    # connection (considering only primary-half connections).  Falls back to
    # primary_modules[0] for the trivial case.
    sinks = {
        c.to_endpoint.split(".", 1)[0]
        for c in comp.connections
        if not _is_mirror_twin(c.to_endpoint.split(".", 1)[0])
    }
    head_candidates = [m for m in primary_modules if m.instance_id not in sinks]
    head = head_candidates[0] if head_candidates else primary_modules[0]

    current_input = float(input_stroke_mm)
    parasitic_x = 0.0
    parasitic_y = 0.0
    visited: set[str] = set()
    current = head
    gain_declared = False

    last_output = current_input
    while True:
        if current.instance_id in visited:
            break
        visited.add(current.instance_id)

        if current.module_id not in MODULE_REGISTRY:
            return {
                "ok": False,
                "reason": f"unknown module {current.module_id}",
                "output_displacement_mm": None,
                "gain": None,
                "parasitic_x_mm": None,
                "parasitic_y_mm": None,
            }
        entry = MODULE_REGISTRY[current.module_id]
        try:
            kfn = resolve_model(entry.kinematic_model)
            kres = kfn(current_input, current.parameters or {})
        except Exception as e:
            return {
                "ok": False,
                "reason": f"kinematic fn raised on {current.instance_id}: {e!r}",
                "output_displacement_mm": None,
                "gain": None,
                "parasitic_x_mm": None,
                "parasitic_y_mm": None,
            }
        raw_out = float(kres.get("output_displacement_mm", current_input))
        # Rigid pass-through modules report zero local deformation; their body
        # motion equals the upstream displacement — treat as pass-through.
        out = (current_input
               if current.module_id in _RIGID_PASS_THROUGH_MODULE_IDS
               else raw_out)
        # A module whose PRBM output differs from its input (e.g. a lever) declares
        # a real transform.  Blades, notches and pivots report 1:1, so a chain of
        # only those yields gain +1 by default, which says nothing about the sign.
        if out != current_input:
            gain_declared = True
        parasitic_x += float(kres.get("parasitic_x_mm", 0.0))
        parasitic_y += float(kres.get("parasitic_y_mm", 0.0))
        last_output = out

        # Primary: follow an explicit Connection record from this module's output.
        # A connection leading into a mir_ twin ends the walk as if no
        # connection existed — the twin is geometry+FE-only.
        next_conn = next(
            (
                c for c in comp.connections
                if c.from_endpoint.startswith(f"{current.instance_id}.")
            ),
            None,
        )
        if next_conn is not None:
            next_inst_id = next_conn.to_endpoint.split(".", 1)[0]
            if next_inst_id in by_id and not _is_mirror_twin(next_inst_id):
                current = by_id[next_inst_id]
                current_input = out
                continue
            # Connection references an unknown instance or a mirror twin — stop.
            break

        # Fallback: no connection record. Advance to the next unvisited module
        # in declaration order.  This handles chained compositions that carry
        # no explicit Connection records (e.g., depth-2 and depth-3 nest_chained
        # trees produced by expand_tree).
        next_mod = next(
            (m for m in ordered_modules if m.instance_id not in visited),
            None,
        )
        if next_mod is None:
            break  # all modules visited
        current = next_mod
        current_input = out

    gain = (last_output / input_stroke_mm) if input_stroke_mm != 0 else None
    return {
        "ok": True,
        "output_displacement_mm": last_output,
        "gain": gain,
        "gain_declared": gain_declared,
        "parasitic_x_mm": parasitic_x,
        "parasitic_y_mm": parasitic_y,
    }


# ---------------------------------------------------------------------------
# Composition-level structural checks.
# ---------------------------------------------------------------------------

def _check_envelope_containment(comp: Composition) -> list[str]:
    """Each module's footprint should fit within the envelope. V1 alpha
    uses a coarse axis-aligned check based on the module's geometry.
    """
    issues: list[str] = []
    for mi in comp.modules:
        if mi.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[mi.module_id]
        try:
            gfn = resolve_model(entry.geometry_model)
            kwargs: dict = {"rotation_deg": float(getattr(mi, "rotation_deg", 0.0) or 0.0)}
            if "mirror_x" in inspect.signature(gfn).parameters:
                kwargs["mirror_x"] = bool(getattr(mi, "mirror_x", False))
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm, **kwargs)
        except Exception:
            continue
        for ring in (polys.get("outline", []) + polys.get("holes", [])):
            for x, y in ring:
                if not (0 <= x <= comp.envelope.width_mm and 0 <= y <= comp.envelope.height_mm):
                    issues.append(
                        f"{mi.instance_id}: point ({x:.1f}, {y:.1f}) outside "
                        f"envelope {comp.envelope.width_mm:.0f}×{comp.envelope.height_mm:.0f}"
                    )
                    break
            else:
                continue
            break
    return issues


def _check_mount_present(comp: Composition) -> list[str]:
    has_mount_anchor = any(a.role == "mount" for a in comp.anchors)
    if not has_mount_anchor:
        return ["no mount anchor placed — composition is free-floating"]
    return []


def _find_input_anchor(comp: Composition):
    for a in comp.anchors:
        if a.role == "input":
            return a
    return None


def _declared_stroke_mm(anchor) -> float:
    return anchor.max_stroke_mm if anchor.max_stroke_mm > 0 else 1.0


# ---------------------------------------------------------------------------
# Top-level audit.
# ---------------------------------------------------------------------------

_GAIN_MISMATCH_WARN_FRAC = 0.25


def _stress_ceiling_mpa(comp: Composition) -> float | None:
    """Static-failure gate = the minimum yield among the composition's
    compliant materials (rigid primitives don't bend). Defaults to
    spring-steel yield if no compliant module's material is resolvable.

    Scans every module whose module_id is in COMPLIANT_MODULE_IDS (Task 2:
    one material registry -- lever/notch_hinge/cross_spring_pivot genuinely
    take a material now, not just fixed_guided_blade), or that carries a
    "material" param directly, so a single-notch_hinge composition tagged
    with a soft material is gated against ITS yield, not spring steel's.

    Returns None if any of those materials is user-supplied without a yield
    stress or strain limit (issue #45): strength is then unavailable. The same
    applies to plywood when the design does not match the stock its limit belongs to.

    NOTE: this is a static (won't-yield) gate. Cyclic fatigue
    (fatigue_50pct_mpa, which is lower than yield) is a future refinement —
    see the review-findings note in
    docs/experiments/2026-05-28-builder-coupled-fe-compound-parallelogram.md.
    """
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, find_material
    if stock_problems(comp):
        return None
    yields: list[float] = []
    for m in comp.modules:
        params = m.parameters or {}
        if m.module_id in COMPLIANT_MODULE_IDS or "material" in params:
            info = find_material(params.get("material", "spring_steel"))
            if info:
                if info.yield_mpa is None:
                    return None
                yields.append(float(info.yield_mpa))
    return min(yields) if yields else 1500.0


def _user_material_mismatches(comp: Composition) -> list[str]:
    """Warnings for a design with a user-supplied material (issue #45): compliant parts in
    another material, or a sheet thickness outside the range the values belong to."""
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS
    out = []
    names = {(m.parameters or {}).get("material", "spring_steel")
             for m in comp.modules if m.module_id in COMPLIANT_MODULE_IDS}
    if len(names) > 1:
        out.append("Flexures use more than one material: " + ", ".join(sorted(names)) + ".")
    for user in used_materials(comp):
        if not user.thickness_mm or user.is_plywood:  # plywood: see builder/plywood.py
            continue
        low, high = user.thickness_mm
        sheets = sorted({float(m.parameters.get("out_of_plane_thickness_mm", 3.0))
                         for m in comp.modules
                         if (m.parameters or {}).get("material") == user.id})
        off = [t for t in sheets if not low - 1e-9 <= t <= high + 1e-9]
        if off:
            out.append(f"{user.name}: its values are for {user.thickness_text} sheet, but the "
                       f"design uses {', '.join(f'{t:g}' for t in off)} mm.")
    return out


def _fatigue_ceiling_mpa(comp: Composition) -> float | None:
    """Fatigue-failure ceiling = the minimum fatigue_50pct_mpa (endurance limit,
    R=-1 conservative estimate) among the composition's compliant materials.
    Returns None if no compliant module's material is resolvable (i.e., no
    compliant modules present), or if any of them is user-supplied (issue #45),
    because user fatigue data is for reference only.

    Scans every module whose module_id is in COMPLIANT_MODULE_IDS, or that
    carries a "material" param directly -- see _stress_ceiling_mpa.

    This is a reporting field only; fatigue verdict does NOT affect badge.
    Issue #22: also None when any of those materials has no supported endurance value
    (a fatigue_reference does not count), so fatigue reads as unavailable instead of
    using the other materials' value. fatigue_unavailable(comp) names those flexures.
    """
    from flexure_designer_gen3.builder.materials import find_material, flexure_materials
    if fatigue_unavailable(comp):
        return None
    fatigues = [float(info.fatigue_50pct_mpa) for name in flexure_materials(comp)
                if (info := find_material(name)) is not None]
    return min(fatigues) if fatigues else None


def fatigue_unavailable(comp: Composition) -> list[dict]:
    """The flexures whose material has no supported endurance value (second review on
    #68), one row per material; see materials.fatigue_unavailable."""
    from flexure_designer_gen3.builder.materials import fatigue_unavailable as rows
    return rows(comp)


def fatigue_basis(comp: Composition) -> list[dict]:
    """How each compliant material's fatigue value may be read (issue #22): its value and
    status (measured, published, estimated, unavailable or not recorded), source and
    conditions. One row per distinct material, sorted by name."""
    from flexure_designer_gen3.builder.materials import MATERIALS, flexure_materials
    return [MATERIALS[n].fatigue_basis() for n in sorted(flexure_materials(comp))
            if n in MATERIALS]


def _force_and_output_fields(lo, cr, summary: dict, fs) -> dict:
    """Additive reporting: actuation force applied, its ratio to the linear prediction for the
    achieved input stroke, and the output node's (ux, uy, theta). Never raises (None on failure)."""
    out: dict = {"actuation_force_n": None, "force_ratio_to_linear": None, "output_displacement_mm": None}
    try:
        node, idx = lo.output_dof
        out["output_displacement_mm"] = tuple(float(cr.trajectory[-1][i]) for i in cr.dof_map[node])
    except Exception:  # noqa: BLE001
        pass
    try:
        from flexure_designer_gen3.nonlinear_compiler import (  # noqa: PLC0415
            get_pivot_grounded_dofs, get_pivot_moment_springs)
        from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame  # noqa: PLC0415
        in_node, in_idx = lo.input_dof
        base_f = float(lo.base_loads[in_node][in_idx])
        fixed = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(lo.model))))
        h2 = solve_linear_frame(lo.model, loads=dict(lo.base_loads), fixed_dofs=fixed,
                                moment_springs=get_pivot_moment_springs(lo.model))
        u_lin_in = abs(float(h2.displacements_mm[h2.dof_map[in_node][in_idx]]))  # per unit base load
        scale = float(summary["scale_target"])
        achieved = abs(float(cr.trajectory[-1][cr.dof_map[in_node][in_idx]]))
        if cr.converged and achieved > 1e-12 and u_lin_in > 1e-15:
            out["actuation_force_n"] = scale * abs(base_f)
            out["force_ratio_to_linear"] = scale * u_lin_in / achieved
    except Exception:  # noqa: BLE001
        pass
    return out


_STROKE_MATCH_TOL_FRAC = 0.01
_STROKE_MATCH_MAX_ITERS = 12
# Upper bound on the load multiplier the matcher may try (vs the linear-estimate load). A design that
# needs >1e3x its linear-estimate force to reach the declared stroke has a degenerate linear estimate
# (immobile / locked input DOF), not membrane stiffening (real stiffening designs sit at ~1-10x).
# Without the cap the extrapolation step runs away (observed 1e132x on an immobile tree) and the
# "matched" verdict would be a statement about a load no part could carry.
_STROKE_MATCH_MAX_MULT = 1.0e3


def _input_stroke_of(cr, input_dof) -> float:
    """Signed input-DOF displacement at the final CR state (nan if the solve did not converge)."""
    if not cr.converged:
        return float("nan")
    node, idx = input_dof
    return float(cr.trajectory[-1][cr.dof_map[node][idx]])


def _match_stroke_multiplier(solve, input_dof, target_in_mm: float):
    """Find the load multiplier m so the converged CR input stroke is within 1 % of ``target_in_mm``.

    ``solve(m) -> (summary, cr)`` is the force-controlled CR solve at ``m`` x the linear-estimate
    load. m=1 is tried first and kept if already within tolerance (so a non-stiffening design is
    unchanged). Otherwise a bracketed secant (log-log, bisection fallback) on the monotone
    load -> stroke map, capped at 12 extra solves. A non-converged solve counts as "too high".
    Returns (m, summary, cr, matched); ``matched`` is False when the tolerance was not reached
    (the caller then reports the honest, unmatched stroke).
    """
    def probe(m):
        summ, cr = solve(m)
        s = abs(_input_stroke_of(cr, input_dof))
        ok = math.isfinite(s) and abs(s - target_in_mm) <= _STROKE_MATCH_TOL_FRAC * target_in_mm
        return summ, cr, s, ok

    summ, cr, s, ok = probe(1.0)
    first = (1.0, summ, cr, ok)
    if ok:
        return first
    lo = (0.0, 0.0)  # (m, stroke) known below the target
    hi = None        # (m, stroke) known above the target (stroke nan = diverged)
    best = first
    if math.isfinite(s) and s < target_in_mm:
        lo = (1.0, s)
    else:
        hi = (1.0, s)
    for _ in range(_STROKE_MATCH_MAX_ITERS):
        if hi is None:
            # still short of the target; stiffening is sublinear, so extrapolate (>= 1.1x)
            m_new = lo[0] * max(target_in_mm / max(lo[1], 1e-12), 1.1)
            if m_new > _STROKE_MATCH_MAX_MULT:
                if lo[0] >= _STROKE_MATCH_MAX_MULT:
                    break                       # already probed at the cap: cannot be matched
                m_new = _STROKE_MATCH_MAX_MULT
        elif lo[0] <= 0.0:
            m_new = hi[0] * (target_in_mm / hi[1] if math.isfinite(hi[1]) and hi[1] > 0.0 else 0.5)
            m_new = min(m_new, 0.95 * hi[0])
        elif math.isfinite(hi[1]) and hi[1] > lo[1] > 0.0:
            t = math.log(target_in_mm / lo[1]) / math.log(hi[1] / lo[1])
            t = min(max(t, 0.1), 0.9)
            m_new = math.exp(math.log(lo[0]) + t * (math.log(hi[0]) - math.log(lo[0])))
        else:
            m_new = 0.5 * (lo[0] + hi[0])   # diverged upper end: bisect
        summ, cr, s, ok = probe(m_new)
        if ok:
            return (m_new, summ, cr, True)
        if math.isfinite(s) and s < target_in_mm:
            lo = (m_new, s)
            best = (m_new, summ, cr, False)
        else:
            hi = (m_new, s)
    return best


def audit_composition(comp: Composition, *, match_stroke: bool = True, process: str = "wire_edm",
                      limits=None) -> CompositionAuditResult:
    """V1 alpha audit. See module docstring.

    ``match_stroke`` (default True since 2026-11-11, Q-AUDIT-STROKE-MATCH): iterate the load until the
    converged INPUT stroke equals the declared stroke, and report badge / stress / force from that
    solve. Membrane-stiffening designs (double-sided guides, coupled mirror / nrrr guides, fixed-fixed
    blades) otherwise stop short of the declared stroke at the linear-estimate load and report the
    stress of a partial stroke. ``match_stroke=False`` is the historical single force-controlled solve
    at the linear-estimate load (``coupled_stroke_matched`` is then None, load multiplier 1.0).
    A non-stiffening design is bit-identical in both modes (m=1 is tried first and kept).

    Stress verdict basis: the audit-valid stress gate and the fatigue check read the extreme-fibre
    ``max_sum_stress_mpa`` (bending + |axial| per element). ``max_combined_stress_mpa`` is kept
    unchanged (per-element max(bending, axial)) for backward compatibility.

    Badge logic (physical canvas contract, P1-A/P1-B 2026-05-17):
    - "unchecked"       : no modules placed.
    - "placement-only"  : modules placed but connectivity not yet satisfied
                          (no module grounded to mount anchor, or no module
                          reachable from input anchor, or orphan modules present).
    - "preview-valid"   : exact port coincidence to anchors confirmed; all
                          modules reachable from input anchor; no out-of-band
                          parameters; PRBM chain runs successfully.
    - "failed"          : out-of-band parameters or PRBM chain error.

    The badge is the mechanical result. A width below the process limits (``limits``, or the
    built-in limits of ``process``) leaves the badge alone: it fails ``manufacturability_gate``,
    adds a warning and keeps ``manufacturing_ready`` False (issue #40).
    """
    per_module: list[PerModuleAuditResult] = [_audit_module(m) for m in comp.modules]

    issues: list[str] = []
    warnings: list[str] = []

    issues.extend(_check_envelope_containment(comp))
    issues.extend(_check_mount_present(comp))

    # --- Physical connectivity check (P1-A fix) ---
    # Build the connectivity graph at exact-coincidence tolerance (0.05 mm).
    # No proximity inflation here.
    graph = build_connectivity_graph(comp, snap_tol_mm=0.05)
    connectivity_issues, connectivity_warnings = check_port_connectivity(comp, graph)
    warnings.extend(connectivity_warnings)

    input_anchor = _find_input_anchor(comp)
    declared_stroke: float | None = None
    if input_anchor is None:
        if comp.modules:
            issues.append("no input anchor placed — kinematic chain has no source")
        kin = {"ok": False, "reason": "no input anchor", "output_displacement_mm": None,
               "gain": None, "parasitic_x_mm": None, "parasitic_y_mm": None}
    else:
        declared_stroke = _declared_stroke_mm(input_anchor)
        kin = _composition_kinematics(comp, declared_stroke)
        if not kin["ok"]:
            issues.append(f"PRBM chain: {kin['reason']}")

    # Module-level status bubbles up to composition.
    # Band violations (out_of_band) are WARNINGS — they record a manufacturability
    # concern but do NOT prevent the coupled solve from running.  The badge is then
    # determined by the coupled FE result, exactly as for any in-band composition.
    # Hard issues (unknown module, connectivity failure, PRBM chain error, etc.)
    # are the only things that belong in `issues` and block the coupled solve.
    for r in per_module:
        band = r.evidence.get("beam_width_band")
        # A decade of separation is a screening heuristic, not a physical transition.
        if band and band["width_over_thickness"] >= 10:
            factor = band["constrained_factor"]
            limit = (
                f"At fixed stroke, full lateral restraint can raise local bending stiffness "
                f"and stress by {(factor - 1):.1%} in the isotropic limit."
                if factor is not None else
                "The constrained limit is unavailable without Poisson's ratio."
            )
            warnings.append(
                f"{r.instance_id}: wide flexure (width/thickness "
                f"{band['width_over_thickness']:.1f}). The beam uses uncorrected E. {limit}"
            )
        if r.status == "out_of_band":
            for msg in r.issues:
                warnings.append(f"{r.instance_id}: {msg} (outside validated band — warning only)")
        elif r.status == "tuned_unvalidated":
            warnings.append(
                f"{r.instance_id} ({r.module_id}): parameters tuned away "
                f"from canonical-seed values — re-audit recommended (V1 beta)"
            )
        elif r.status == "no_audit":
            warnings.append(f"{r.instance_id}: no audit available")

    # Caveats from module catalog.
    for mi in comp.modules:
        if mi.module_id in MODULE_REGISTRY:
            entry = MODULE_REGISTRY[mi.module_id]
            if entry.caveat_class != "none" and entry.caveat_message:
                warnings.append(f"{mi.instance_id} ({entry.id}): {entry.caveat_message}")

    # Badge decision (physical canvas contract):
    # - "placement-only" if connectivity requirements are not satisfied (but no
    #   other hard failures like out-of-band params). This is a demotion from
    #   "preview-valid", not a "failed" — the modules themselves may be valid,
    #   they're just not physically connected to the problem anchors yet.
    # - "failed" for hard errors (out-of-band params, PRBM chain error, etc.).
    # - "preview-valid" when all checks pass including connectivity (intermediate
    #   state before the coupled solve runs).
    # - "audit-valid" / "audit-failed" after the coupled FE solve.
    if not comp.modules:
        badge = "unchecked"
    elif issues:
        badge = "failed"
    elif connectivity_issues:
        badge = "placement-only"
    else:
        badge = "preview-valid"

    # --- Coupled FE solve (runs only when composition reached "preview-valid") ---
    user_materials = tuple(material_reports(comp))
    warnings.extend(print_warnings(comp))
    warnings.extend(warning_text(m) for m in user_materials)
    if user_materials:
        warnings.extend(_user_material_mismatches(comp))
    _STRESS_CEILING_MPA = _stress_ceiling_mpa(comp)   # min blade-material yield (static-failure gate)
    _FATIGUE_CEILING_MPA = _fatigue_ceiling_mpa(comp)  # min blade-material fatigue limit (reporting only)
    coupled = None
    audit_tier = "V1-alpha: canonical-seed evidence + PRBM kinematic chain"
    if badge == "preview-valid":
        try:
            from flexure_designer_gen3.builder.lowering import lower_composition_to_model
            from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke
            from flexure_designer_gen3.track_b_stress_diagnostic import _solve_with_cr
            from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses
            from flexure_designer_gen3.nonlinear_stress_distribution import aggregate_stress_distribution

            lo = lower_composition_to_model(comp)
            # The lowered model drives one input anchor. Take the stroke from that
            # anchor, and say which declared inputs this load case leaves out (#50).
            _inputs = [a for a in comp.anchors if a.role == "input"]
            _driven = next((a for a in _inputs if a.id == lo.input_anchor_id), None)
            if _driven is not None and len(_inputs) > 1:
                declared_stroke = _declared_stroke_mm(_driven)
                kin = _composition_kinematics(comp, declared_stroke)
                _others = ", ".join(repr(a.id) for a in _inputs if a is not _driven)
                warnings.append(
                    f"the coupled audit drives one input only: {_driven.id!r}, at its "
                    f"{declared_stroke:g} mm stroke. Not driven and left free: {_others}. "
                    "The badge, stress and force do not cover those inputs."
                )
            # Prescribed-input (reviewer P1b, full fix): drive the OUTPUT to the displacement
            # that corresponds to the user's DECLARED INPUT stroke (output = input × kinematic
            # gain), so the coupled audit validates the mechanism at the operating point the
            # user asked for. For a 1:1 mechanism (gain≈1) this is unchanged; for an amplifier
            # it shifts the target so the achieved input lands at the declared value (the
            # consistency gate below then confirms it).
            _declared_in = float(declared_stroke) if declared_stroke else 0.05
            _gain = kin.get("gain")
            stroke = _declared_in * abs(_gain) if (_gain and math.isfinite(_gain)) else _declared_in
            # tol_abs=1e-4: the default 1e-9 is unreachable for multi-stage
            # compositions where the effective force on the output DOF is very
            # small (e.g., 10:1 reducer with per-step f_ext ≈ 1/20 N → tol_rel
            # gives ~5e-6, still above 1e-9 but barely above the achievable
            # residual ~1e-6–8e-6 at machine precision for these geometries).
            # 1e-4 matches the physical force scale and the controller-verified
            # result (+10.016).  All existing compositions (f_norm=1) converge
            # to residuals << 1e-9 so they pass both old and new tolerance.
            _AUDIT_TOL_ABS = 1e-4
            _mult = 1.0
            _matched: bool | None = None
            if match_stroke:
                # Opt-in stroke-matched solve: find the load that actually reaches the declared
                # INPUT stroke (membrane-stiffening designs stop short at the linear-estimate
                # load), then report everything from that solve.
                def _solve(m):
                    return _solve_with_cr(
                        lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                        target_output_stroke_mm=stroke, base_loads=lo.base_loads,
                        fixed_dofs=lo.fixed_dofs, n_steps=20, tol_abs=_AUDIT_TOL_ABS,
                        scale_multiplier=m)
                _mult, _s, cr, _matched = _match_stroke_multiplier(_solve, lo.input_dof, _declared_in)
                fs = verify_finite_stroke(
                    lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                    target_output_stroke_mm=stroke, base_loads=lo.base_loads,
                    fixed_dofs=lo.fixed_dofs, n_steps=20, tol_abs=_AUDIT_TOL_ABS,
                    scale_multiplier=_mult)
            else:
                fs = verify_finite_stroke(
                    lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                    target_output_stroke_mm=stroke, base_loads=lo.base_loads,
                    fixed_dofs=lo.fixed_dofs, n_steps=20, tol_abs=_AUDIT_TOL_ABS)
                _s, cr = _solve_with_cr(
                    lo.model, input_dof=lo.input_dof, output_dof=lo.output_dof,
                    target_output_stroke_mm=stroke, base_loads=lo.base_loads,
                    fixed_dofs=lo.fixed_dofs, n_steps=20, tol_abs=_AUDIT_TOL_ABS)
            blob = aggregate_stress_distribution(
                sample_element_stresses(lo.model, cr, len(cr.trajectory) - 1))
            # off-axis column for parasitic: if output is y (dof_idx=1), off-axis is x (col 0)
            off = 0 if lo.output_dof[1] == 1 else 1
            # P0-B: is the output owned by a rotary primitive? (same cheap module-id
            # check fe_preview uses — single source of truth.) The card then drops the
            # meaningless translation gain + relabels parasitic for a hinge.
            from flexure_designer_gen3.builder.fe_preview import ROTARY_MODULE_IDS
            _out_inst = lo.output_dof[0].split("::")[0] if lo.output_dof[0] else None
            _is_rotary = any(m.instance_id == _out_inst and m.module_id in ROTARY_MODULE_IDS
                             for m in comp.modules)
            # Sign-consistency: when the PRBM chain gain is available and finite,
            # use PRBM-vs-FE sign agreement as the authoritative sign check.
            # The synthetic "same"-sign witness that lowering.py inserts as a fallback
            # for chained compositions (where no single fragment covers the resolved
            # input→output pair) incorrectly reports sign_ok=False for any inverting
            # chain such as lever→guide.  The PRBM chain propagates per-module
            # declared signs through the whole composition, so it is the correct
            # expectation source when available.
            # Convention: signed_ratio = input/output; gain = output/input — they
            # carry the SAME sign, so agreement means their product is positive.
            # Rotary outputs are excluded: the PRBM chain gain is translation-only,
            # while the FE signed_ratio is translation/rotation (physically different).
            # Linear-chain assumption: _composition_kinematics walks a single connection
            # path, so for future branching compositions the gain may not correspond to
            # the resolved output.
            # No sign expectation at all (issue #20): no module on the PRBM walk
            # declares a transform (gain is the 1:1 default) AND lowering had to
            # insert the synthetic same-sign witness.  An inverting FE result then
            # contradicts only an assumption, so report the sign as unchecked
            # (None) with a warning instead of failing the audit.  A same-sign FE
            # result keeps sign_ok=True exactly as before.
            _signed_ratio_raw = float(fs.finite_transform_signed_ratio)
            _sign_unchecked = (
                not kin.get("gain_declared", False)
                and getattr(lo, "synthetic_sign_witness", False)
                and math.isfinite(_signed_ratio_raw)
                and _signed_ratio_raw < 0.0
                and not _is_rotary
            )
            if _sign_unchecked:
                _sign_ok = None
                warnings.append(
                    "the output moves opposite to the input (coupled-FE ratio "
                    f"{1.0 / _signed_ratio_raw:.3g}); no module in this composition "
                    "declares the expected input→output sign, so the sign check was "
                    "not applied — confirm the direction is intended."
                )
            elif (
                _gain is not None
                and math.isfinite(_gain)
                and _gain != 0.0
                and math.isfinite(_signed_ratio_raw)
                and _signed_ratio_raw != 0.0
                and not _is_rotary
            ):
                _sign_ok = (_signed_ratio_raw * _gain) > 0
            else:
                _sign_ok = fs.finite_transform_sign_ok
            coupled = dict(
                converged=bool(fs.converged),
                signed_ratio=_signed_ratio_raw,
                sign_ok=_sign_ok,
                parasitic_mm=float(fs.output_trajectory_mm[-1][off]),
                combined_mpa=float(blob["max_combined_stress_proxy_mpa"]),
                bending_mpa=float(blob["max_bending_stress_proxy_mpa"]),
                failure_reason=fs.failure_reason, n_steps=int(fs.n_steps),
                actual_input_stroke_mm=float(fs.final_input_stroke_mm),
                output_is_rotary=_is_rotary,
                axial_mpa=float(blob["max_axial_stress_proxy_mpa"]),
                sum_mpa=float(blob["max_sum_stress_proxy_mpa"]),
                stroke_matched=_matched,
                scale_multiplier=float(_mult),
            )
            coupled.update(_force_and_output_fields(lo, cr, _s, fs))
        except Exception as e:
            coupled = dict(converged=False,
                           failure_reason=f"{type(e).__name__}: {e}",
                           signed_ratio=None, sign_ok=None, parasitic_mm=None,
                           combined_mpa=None, bending_mpa=None, n_steps=None)

        # Compute amplification = output/input = 1 / signed_ratio.
        # Preserve sign: negative signed_ratio → negative amplification (inverting).
        _sr = coupled.get("signed_ratio")
        if coupled.get("converged") and _sr is not None and math.isfinite(_sr) and _sr != 0.0:
            coupled["amplification"] = 1.0 / _sr
        else:
            coupled["amplification"] = None

        # PRBM-vs-coupled-FE gain disagreement (Q-AUDIT-GAIN-MISMATCH, option a, 2026-11-11):
        # NON-GATING warning only; the badge below never reads this.
        _gain_mismatch = None
        _kg = kin.get("gain")
        _fa = coupled.get("amplification")
        if (_fa is not None and _kg is not None and math.isfinite(_kg) and _kg != 0.0
                and math.isfinite(_fa) and not coupled.get("output_is_rotary")):
            _gain_mismatch = abs(abs(_fa) - abs(_kg)) / abs(_kg)
            if _gain_mismatch > _GAIN_MISMATCH_WARN_FRAC:
                warnings.append(
                    f"coupled-FE gain {abs(_fa):.3g} differs from the PRBM chain gain "
                    f"{abs(_kg):.3g} by {100 * _gain_mismatch:.0f}% (> "
                    f"{100 * _GAIN_MISMATCH_WARN_FRAC:.0f}%) — the PRBM model may not describe "
                    "this composition; warning only, the badge does not gate on it."
                )
        coupled["gain_mismatch_frac"] = _gain_mismatch

        # Input-stroke consistency (reviewer P1b): the coupled solve targeted
        # output = declared_input × gain, so the achieved INPUT should land at the user's
        # declared stroke. Confirm it did; if gain-targeting missed (strong nonlinearity),
        # surface the residual so the badge stays honest.
        _ain = coupled.get("actual_input_stroke_mm")
        _ref = declared_stroke if declared_stroke else 0.05
        if _ain is not None and _ref:
            coupled["input_stroke_ok"] = abs(_ain - _ref) <= comp.input_stroke_tolerance_frac * _ref
            if not coupled["input_stroke_ok"]:
                warnings.append(
                    f"coupled FE achieved input stroke {_ain:.4f} mm vs the declared "
                    f"{_ref:.4f} mm — gain-targeting did not reach the declared input "
                    "(strong nonlinearity); the validated operating point differs."
                )
        else:
            coupled["input_stroke_ok"] = None

        # Fatigue margin check (reporting only; does NOT change badge).
        # Compute fatigue_margin_ok: True if max stress ≤ fatigue ceiling, False if above, None if no ceiling.
        # Stress verdict basis = extreme-fibre bending + |axial| (sum); falls back to the legacy
        # max(b, a) field only when the sum is unavailable (e.g. solve raised before aggregation).
        _verdict_stress = coupled.get("sum_mpa")
        if _verdict_stress is None:
            _verdict_stress = coupled.get("combined_mpa")
        _fatigue_margin_ok = None
        if _FATIGUE_CEILING_MPA is not None and coupled.get("converged"):
            _max_stress = _verdict_stress or 0.0
            _fatigue_margin_ok = _max_stress <= _FATIGUE_CEILING_MPA
            # If fatigue margin is violated BUT static badge passes, add a warning.
            if not _fatigue_margin_ok and (_verdict_stress or 0.0) <= _STRESS_CEILING_MPA:
                warnings.append(
                    f"max stress {_max_stress:.1f} MPa exceeds fatigue strength "
                    f"{_FATIGUE_CEILING_MPA:.1f} MPa — static-yield pass only; "
                    "not rated for high-cycle use."
                )
        coupled["fatigue_margin_ok"] = _fatigue_margin_ok

        if coupled["converged"] \
                and (_STRESS_CEILING_MPA is None
                     or (_verdict_stress or 0.0) <= _STRESS_CEILING_MPA) \
                and coupled["sign_ok"] is not False \
                and coupled.get("input_stroke_ok") is not False:
            # Issue #45: without a strength value the motion and force stand, but the
            # design cannot be audit-valid.
            badge = "audit-valid" if _STRESS_CEILING_MPA is not None else "preview-valid"
        else:
            badge = "audit-failed"

        audit_tier = "V1: coupled FE (verify_finite_stroke on merged model)"

        # Surface coupled failure reason in warnings so it's visible to the user.
        if not coupled["converged"] and coupled.get("failure_reason"):
            warnings.append(f"coupled FE: {coupled['failure_reason']}")

    # --- Manufacturability gate (Phase 3b: AUTHORITATIVE). The gate runs on the
    # RENDERED export geometry. A candidate the analytical coupled-FE audit would
    # call "audit-valid" but whose rendered part fails the gate — members
    # crossing, a blade fused/embedded in a body, no room to ground a mount,
    # collisions through the rated stroke — is NOT audit-valid. Fail closed: a
    # would-be audit-valid part that does NOT pass the gate (a real defect, OR a
    # gate that could not run) is downgraded to audit-failed; the rendered part is
    # the product. Runs only at the coupled tier (cost control); placement-only/
    # preview-only states are not gated. ---
    mfg_gate_dict = None
    if badge in ("audit-valid", "audit-failed") and comp is not None:
        try:
            from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: PLC0415
                gate_manufacturability,
            )
            mfg_gate_dict = gate_manufacturability(
                comp, process=process, make_overlay=False, limits=limits
            ).to_dict()
        except Exception as exc:
            mfg_gate_dict = {"error": str(exc), "passed": False}
        # A width below the process limits does not change the mechanics of the drawn part.
        # Report it next to the badge and keep the part from being manufacturing-ready.
        for f in mfg_gate_dict.get("failures", []):
            if f["check_id"] in PROCESS_LIMIT_CHECKS and f["severity"] in ("fail", "error"):
                ids = ", ".join(i for i in f["offending_ids"] if i)
                warnings.append("not manufacturing-ready: " + (f"{ids}: " if ids else "") + f["message"])
        if badge == "audit-valid" and not mfg_gate_dict.get(
                "geometry_passed", mfg_gate_dict.get("passed")):
            badge = "audit-failed"
            if "error" in mfg_gate_dict:
                issues.append(
                    f"manufacturability gate could not run ({mfg_gate_dict['error']}) "
                    "— rendered-geometry validity unverified; not audit-valid")
            else:
                _mfg_checks = sorted({
                    f["check_id"] for f in mfg_gate_dict.get("failures", [])
                    if f["severity"] in ("fail", "error") and f["check_id"] not in PROCESS_LIMIT_CHECKS})
                issues.append(
                    "manufacturability gate failed (" + ", ".join(_mfg_checks) + ") "
                    "— the rendered part is not buildable as drawn; not audit-valid")

    # Issue #45, stage 2: plywood is an experimental approximation. The stress and
    # manufacturability results stand, but the design cannot be audit-valid.
    coupled_verdict = badge in ("audit-valid", "audit-failed")
    if badge == "audit-valid" and plywood_materials(comp):
        badge = "preview-valid"

    # Connectivity issues appear in composition_issues for placement-only state
    # so the frontend can surface them to the user.
    all_issues = list(issues) + list(connectivity_issues) if badge == "placement-only" else list(issues)

    return CompositionAuditResult(
        badge=badge,
        per_module=tuple(per_module),
        composition_issues=tuple(all_issues),
        composition_warnings=tuple(warnings),
        output_displacement_mm=kin.get("output_displacement_mm"),
        gain_output_over_input=kin.get("gain"),
        parasitic_x_mm=kin.get("parasitic_x_mm"),
        parasitic_y_mm=kin.get("parasitic_y_mm"),
        declared_input_stroke_mm=declared_stroke,
        audit_tier=audit_tier,
        notes=(),
        coupled_converged=(coupled or {}).get("converged"),
        coupled_signed_ratio=(coupled or {}).get("signed_ratio"),
        coupled_sign_ok=(coupled or {}).get("sign_ok"),
        coupled_parasitic_mm=(coupled or {}).get("parasitic_mm"),
        max_combined_stress_mpa=(coupled or {}).get("combined_mpa"),
        max_bending_stress_mpa=(coupled or {}).get("bending_mpa"),
        coupled_failure_reason=(coupled or {}).get("failure_reason"),
        coupled_n_steps=(coupled or {}).get("n_steps"),
        coupled_amplification=(coupled or {}).get("amplification"),
        gain_mismatch_frac=(coupled or {}).get("gain_mismatch_frac"),
        coupled_actual_input_stroke_mm=(coupled or {}).get("actual_input_stroke_mm"),
        coupled_input_stroke_ok=(coupled or {}).get("input_stroke_ok"),
        max_axial_stress_mpa=(coupled or {}).get("axial_mpa"),
        max_sum_stress_mpa=(coupled or {}).get("sum_mpa"),
        coupled_stroke_matched=(coupled or {}).get("stroke_matched"),
        coupled_load_scale_multiplier=(coupled or {}).get("scale_multiplier"),
        coupled_actuation_force_n=(coupled or {}).get("actuation_force_n"),
        coupled_force_ratio_to_linear=(coupled or {}).get("force_ratio_to_linear"),
        coupled_output_displacement_mm=(coupled or {}).get("output_displacement_mm"),
        stress_ceiling_mpa=_STRESS_CEILING_MPA if coupled_verdict else None,
        output_is_rotary=(coupled or {}).get("output_is_rotary"),
        fatigue_ceiling_mpa=_FATIGUE_CEILING_MPA if coupled_verdict else None,
        fatigue_margin_ok=(coupled or {}).get("fatigue_margin_ok"),
        fatigue_basis=fatigue_basis(comp) if badge in ("audit-valid", "audit-failed") else None,
        fatigue_unavailable=(fatigue_unavailable(comp)
                             if badge in ("audit-valid", "audit-failed") else None),
        manufacturability_gate=mfg_gate_dict,
        manufacturing_ready=(None if mfg_gate_dict is None
                             else badge == "audit-valid" and bool(mfg_gate_dict.get("passed"))),
        user_materials=user_materials,
    )


def audit_to_dict(r: CompositionAuditResult) -> dict[str, Any]:
    return {
        "badge": r.badge,
        "audit_tier": r.audit_tier,
        "output_displacement_mm": r.output_displacement_mm,
        "gain_output_over_input": r.gain_output_over_input,
        "parasitic_x_mm": r.parasitic_x_mm,
        "parasitic_y_mm": r.parasitic_y_mm,
        "declared_input_stroke_mm": r.declared_input_stroke_mm,
        "composition_issues": list(r.composition_issues),
        "composition_warnings": list(r.composition_warnings),
        "notes": list(r.notes),
        # --- Coupled FE fields ---
        "coupled_converged": r.coupled_converged,
        "coupled_signed_ratio": r.coupled_signed_ratio,
        "coupled_sign_ok": r.coupled_sign_ok,
        "coupled_parasitic_mm": r.coupled_parasitic_mm,
        "max_combined_stress_mpa": r.max_combined_stress_mpa,
        "max_bending_stress_mpa": r.max_bending_stress_mpa,
        "coupled_failure_reason": r.coupled_failure_reason,
        "coupled_n_steps": r.coupled_n_steps,
        "coupled_amplification": r.coupled_amplification,
        "gain_mismatch_frac": r.gain_mismatch_frac,
        "coupled_actual_input_stroke_mm": r.coupled_actual_input_stroke_mm,
        "coupled_input_stroke_ok": r.coupled_input_stroke_ok,
        "stress_ceiling_mpa": r.stress_ceiling_mpa,
        "output_is_rotary": r.output_is_rotary,
        "max_axial_stress_mpa": r.max_axial_stress_mpa,
        "max_sum_stress_mpa": r.max_sum_stress_mpa,
        "coupled_stroke_matched": r.coupled_stroke_matched,
        "coupled_load_scale_multiplier": r.coupled_load_scale_multiplier,
        "coupled_actuation_force_n": r.coupled_actuation_force_n,
        "coupled_force_ratio_to_linear": r.coupled_force_ratio_to_linear,
        "coupled_output_displacement_mm": (
            list(r.coupled_output_displacement_mm)
            if r.coupled_output_displacement_mm is not None else None),
        # Fatigue reporting fields (additive; do not change badge logic).
        "fatigue_ceiling_mpa": r.fatigue_ceiling_mpa,
        "fatigue_margin_ok": r.fatigue_margin_ok,
        "fatigue_basis": r.fatigue_basis,
        "fatigue_unavailable": r.fatigue_unavailable,
        # User-supplied materials with their sources (issue #45).
        "user_materials": [dict(m) for m in r.user_materials],
        "manufacturability_gate": r.manufacturability_gate,
        "manufacturing_ready": r.manufacturing_ready,
        "per_module": [
            {
                "instance_id": m.instance_id,
                "module_id": m.module_id,
                "status": m.status,
                "evidence": m.evidence,
                "issues": list(m.issues),
            }
            for m in r.per_module
        ],
    }
