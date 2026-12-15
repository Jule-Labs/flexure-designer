"""Generative composer — enumerate building-block stacks, keep the realized-valid.

This is the generative ENGINE layer on top of `stack_stages` (the operator). Given
a family of building blocks and a target spec, it enumerates compositions, stacks
each with `stack_stages`, and validates every candidate at REALIZED-FEA fidelity —
the keep/reject decision is grounded in physics (the response Jacobian + the
manufacturability gate), NOT in hand-picking which combo to build.

The first target is **2-DOF translation** (an XY-class stage) from two guides. The
honest test that a candidate is *actually* 2-DOF is that the two drives produce
LINEARLY INDEPENDENT output responses — a full-rank 2x2 response Jacobian. A
redundant same-axis stack (guide_x on guide_x) has both drives pushing the output
along one axis: the Jacobian is rank-deficient and the engine REJECTS it, even
though its per-drive cross-talk looks low. That rank test is what distinguishes a
genuine multi-DOF mechanism from a compliant 1-DOF series.

`independence = |det J| / (||r1|| * ||r2||) = |sin(theta)|` between the two output
response directions: ~1 for a clean orthogonal XY, ~0 for a degenerate same-axis
stack.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from typing import Optional

from .composition import Composition
from .recipes import build_guide
from .stack import stack_stages
from .realized_fea import verify_coupling
from .manufacturability_gate import gate_manufacturability

# Default thresholds for the 2-DOF-translation target.
#
# A genuine 2-DOF stage needs THREE things, not just angular independence (reviewer
# P2, 2026-06-16): the two drives' output responses must be (a) linearly independent
# (rank), AND (b) both NON-NEGLIGIBLE and reasonably BALANCED in magnitude — an
# orthogonal-but-feeble driven axis (measured independence 0.999 with output norm
# 3.5e-4 vs the other drive's 5.6e-3) is NOT a usable DOF, yet passes a pure angle
# test. The balance ratio is force-independent, so it is robust to the probe load.
INDEPENDENCE_MIN = 0.9   # |sin(theta)| between the two output-response directions
BALANCE_MIN = 0.2        # min(||r1||,||r2||) / max(||r1||,||r2||): both DOFs must move
MIN_RESPONSE_MM = 1e-6   # absolute floor rejecting a near-immobile response vector
CROSS_TALK_MAX = 0.1     # per-drive off-axis leak (axis-ALIGNMENT — reported, not gated:
                         # is_target certifies "two independent, balanced DOFs", and for
                         # guide bases these happen to be global-axis-aligned XY)


@dataclass
class GeneratedCandidate:
    """One enumerated-and-validated composition."""
    recipe: str                       # human-readable, e.g. "guide[x] (+) guide[y]"
    base_axis: str
    top_axis: str
    composition: Optional[Composition] = None
    gate_passed: bool = False
    n_gate_fail_error: int = 0
    build_error: Optional[str] = None
    independence: Optional[float] = None     # |sin theta|, the rank/2-DOF metric
    cross_talk: tuple[Optional[float], Optional[float]] = (None, None)
    response_norms: tuple[Optional[float], Optional[float]] = (None, None)  # ||r_base||,||r_top||
    balance: Optional[float] = None          # min/max of the two response norms
    is_target: bool = False                  # meets the requested spec
    reject_reason: Optional[str] = None
    detail: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {
            "recipe": self.recipe,
            "base_axis": self.base_axis,
            "top_axis": self.top_axis,
            "gate_passed": self.gate_passed,
            "n_gate_fail_error": self.n_gate_fail_error,
            "build_error": self.build_error,
            "independence": self.independence,
            "cross_talk": list(self.cross_talk),
            "response_norms": list(self.response_norms),
            "balance": self.balance,
            "is_target": self.is_target,
            "reject_reason": self.reject_reason,
            "drive_boundary_mode": self.detail.get("drive_boundary_mode"),
            "n_nodes": self.detail.get("n_nodes"),
            "patch_nodes": self.detail.get("patch_nodes"),
        }


def _independence_and_cross_talk(matrix: dict, base_key: str, top_key: str):
    """From a verify_coupling matrix, return
    (independence, (xt_base, xt_top), (norm_base, norm_top)).

    independence = |det J| / (||r1|| ||r2||), the sine of the angle between the two
    output-response directions. cross_talk_i = off-axis-leak of drive i (relative to
    its own dominant component). norm_i = ||r_i||, the magnitude of drive i's output
    response (used for the balance/magnitude floor).
    """
    r1 = matrix[base_key]
    r2 = matrix[top_key]
    a, b = r1["out_x"], r1["out_y"]
    c, d = r2["out_x"], r2["out_y"]
    n1 = math.hypot(a, b)
    n2 = math.hypot(c, d)
    if n1 == 0.0 or n2 == 0.0:
        return 0.0, (None, None), (n1, n2)
    det = abs(a * d - b * c)
    independence = det / (n1 * n2)
    xt1 = min(abs(a), abs(b)) / max(abs(a), abs(b)) if max(abs(a), abs(b)) > 0 else None
    xt2 = min(abs(c), abs(d)) / max(abs(c), abs(d)) if max(abs(c), abs(d)) > 0 else None
    return independence, (xt1, xt2), (n1, n2)


def generate_2dof_translation(
    blade_params: dict,
    *,
    process: str = "wire_edm",
    clearance_mm: float = 4.0,
    axes: tuple[str, ...] = ("x", "y"),
) -> list[GeneratedCandidate]:
    """Enumerate guide-on-guide stacks; return candidates ranked best-first.

    Tries every (base_axis, top_axis) pair, stacks via `stack_stages`, runs the
    authoritative manufacturability gate, and validates at realized-FEA fidelity.
    A candidate is_target iff it builds, the gate passes, AND the two drives'
    output responses are (1) linearly independent (independence >= INDEPENDENCE_MIN),
    (2) both non-negligible (min norm >= MIN_RESPONSE_MM), and (3) reasonably balanced
    (balance >= BALANCE_MIN). Together these certify a genuine, usable 2-DOF stage —
    not a redundant 1-DOF series (fails 1) and not an orthogonal-but-feeble pseudo-DOF
    (fails 3). cross_talk (global-axis alignment) is reported but not gated.

    Ranking: targets first, then by independence descending, then by max cross-talk
    ascending. The engine SELECTS via physics, not via which combo we hand-built.
    """
    cands: list[GeneratedCandidate] = []
    for base_axis, top_axis in itertools.product(axes, axes):
        recipe = f"guide[{base_axis}] (+) guide[{top_axis}]"
        cand = GeneratedCandidate(recipe=recipe, base_axis=base_axis, top_axis=top_axis)
        try:
            base = build_guide(dict(blade_params), motion_axis=base_axis)
            top = build_guide(dict(blade_params), motion_axis=top_axis)
            # Thread `process` so the operator's internal placement search and the
            # engine's final gate use the SAME process (reviewer P1, 2026-06-16) —
            # otherwise the search could stop on a wire-EDM-clean candidate the
            # caller's process then rejects, without trying caller-process alternatives.
            comp = stack_stages(base, top, clearance_mm=clearance_mm, process=process)
        except Exception as exc:  # noqa: BLE001 — record build failure as data
            cand.build_error = f"{type(exc).__name__}: {exc}"
            cand.reject_reason = "stack_stages raised"
            cands.append(cand)
            continue
        cand.composition = comp

        g = gate_manufacturability(comp, process, make_overlay=False)
        cand.gate_passed = bool(g.passed)
        cand.n_gate_fail_error = sum(
            1 for f in g.failures if f.to_dict().get("severity") in ("fail", "error")
        )

        res = verify_coupling(
            comp,
            drives=[("drive_base", base_axis), ("drive_top", top_axis)],
            output_id="output",
        )
        if "error" in res:
            cand.reject_reason = f"verify_coupling: {res['error']}"
            cands.append(cand)
            continue
        M = res["matrix"]
        bkey, tkey = f"drive_base/{base_axis}", f"drive_top/{top_axis}"
        indep, xt, norms = _independence_and_cross_talk(M, bkey, tkey)
        cand.independence = indep
        cand.cross_talk = xt
        cand.response_norms = norms
        nmin, nmax = min(norms), max(norms)
        cand.balance = (nmin / nmax) if nmax > 0 else 0.0
        # Boundary-condition + patch provenance (reviewer F1, 2026-06-16): the
        # response is FREE-INPUT / OPEN-LOOP compliance, not actuator-mode.
        cand.detail = {"matrix": M,
                       "drive_boundary_mode": res.get("drive_boundary_mode"),
                       "n_nodes": res.get("n_nodes"),
                       "patch_nodes": res.get("patch_nodes")}

        if not cand.gate_passed:
            cand.reject_reason = "manufacturability gate failed"
        elif indep < INDEPENDENCE_MIN:
            cand.reject_reason = (
                f"rank-deficient response (independence {indep:.3f} < "
                f"{INDEPENDENCE_MIN}): not genuinely 2-DOF"
            )
        elif nmin < MIN_RESPONSE_MM:
            cand.reject_reason = (
                f"near-immobile response (min norm {nmin:.2e} mm < "
                f"{MIN_RESPONSE_MM:.0e}): a DOF barely moves"
            )
        elif cand.balance < BALANCE_MIN:
            cand.reject_reason = (
                f"unbalanced response (balance {cand.balance:.3f} < {BALANCE_MIN}): "
                f"one DOF is feeble ({nmin:.2e} vs {nmax:.2e} mm)"
            )
        else:
            cand.is_target = True
        cands.append(cand)

    def _rank_key(c: GeneratedCandidate):
        indep = c.independence if c.independence is not None else -1.0
        xt = max((v for v in c.cross_talk if v is not None), default=1.0)
        return (not c.is_target, -indep, xt)

    cands.sort(key=_rank_key)
    return cands


def generate_xy_gallery(param_grid: list[dict], *, process: str = "wire_edm"):
    """Generate a GALLERY of validated 2-DOF XY stages across a parameter grid.

    For each `blade_params` in `param_grid`, run `generate_2dof_translation` and keep the
    best `is_target` winner (a genuine, gate-clean, balanced 2-DOF XY). Returns a list of
    dicts: the params, the winning recipe, and the measured response (independence,
    balance, per-drive output norms = effective stroke under the probe load, footprint).
    Each entry is realized-FEA-validated — this is the concrete "generate MANY validated
    flexures" capability, spanning stroke/stiffness/footprint by varying the guide params.

    Note: these are many INSTANCES of the one validated 2-DOF-XY architecture, not many
    distinct architectures (see Q-PROPOSER-DIRECTION).
    """
    gallery = []
    for params in param_grid:
        cands = generate_2dof_translation(dict(params), process=process)
        winners = [c for c in cands if c.is_target]
        if not winners:
            gallery.append({"params": params, "winner": None,
                            "reject": cands[0].reject_reason if cands else "no candidates"})
            continue
        w = winners[0]
        comp = w.composition
        # footprint from the composition envelope (mm)
        fw = getattr(comp.envelope, "width_mm", None) if comp is not None else None
        fh = getattr(comp.envelope, "height_mm", None) if comp is not None else None
        gallery.append({
            "params": params,
            "recipe": w.recipe,
            "independence": w.independence,
            "balance": w.balance,
            "response_norms": list(w.response_norms),
            "footprint_mm": [fw, fh],
        })
    return gallery


def generate_precision_xy_gallery(param_grid: list[dict], *, process: str = "wire_edm",
                                  mesh_size: float = 1.0):
    """Generate a GALLERY of validated PRECISION-carrying XY stages (the precision_xy
    architecture — a coupled mirror guide carrying a guide).

    This is the engine-level capability behind `scripts/generate_precision_xy_gallery.py`:
    for each precision-base param set it composes `coupled_mirror_guide ⊕ guide` via the
    generative `stack_stages` operator and validates with the asymmetry-aware criterion —
    gate-clean (authoritative) + independence >= 0.9 + suppression <= 5x + axis dominance
    (base-y / top-x). Unlike `generate_xy_gallery` (plain guide⊕guide), this emits a
    distinct ARCHITECTURE CLASS: one axis is a parasitic-cancelled precision stage.

    `param_grid` entries carry the mirror-guide params (`blade_len_mm`, `blade_t_mm`,
    `span_mm`, `plate_w_mm`, `plate_h_mm`) and an optional `top_span` (carried guide span).
    Returns a list of dicts (params + measured metrics + `validated`).

    Note: `mesh_size=1.0` is a fast SCREEN (conservative on suppression vs the 0.3 mm fine
    mesh); re-confirm a promoted design at the fine mesh.
    """
    from flexure_designer_gen3.builder.coupled_mirror_guide import build_coupled_mirror_guide
    from flexure_designer_gen3.builder.recipes import build_guide as _bg

    gallery = []
    for p in param_grid:
        rec = {"params": p}
        mirror = {k: p[k] for k in ("blade_len_mm", "blade_t_mm", "span_mm",
                                    "plate_w_mm", "plate_h_mm") if k in p}
        try:
            base = build_coupled_mirror_guide(mirror)
            top = _bg({"blade_len_mm": 18.0, "blade_t_mm": 0.5,
                       "span_mm": p.get("top_span", 16.0)}, motion_axis="x")
            bi = next(a for a in base.anchors if a.role == "input")
            bo = next(a for a in base.anchors if a.role == "output")
            rs = verify_coupling(base, drives=[(bi.id, "y")], output_id=bo.id, mesh_size=mesh_size)
            standalone = (math.hypot(rs["matrix"][f"{bi.id}/y"]["out_x"],
                                     rs["matrix"][f"{bi.id}/y"]["out_y"])
                          if "error" not in rs else None)
            st = stack_stages(base, top, process=process)
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"{type(exc).__name__}: {exc}"; gallery.append(rec); continue
        g = gate_manufacturability(st, process, make_overlay=False)
        rec["gate_passed"] = bool(g.passed)
        rec["n_gate_fail_error"] = sum(1 for f in g.failures
                                       if f.to_dict().get("severity") in ("fail", "error"))
        cr = verify_coupling(st, drives=[("drive_base", "y"), ("drive_top", "x")],
                             output_id="output", mesh_size=mesh_size)
        if "error" in cr:
            rec["error"] = f"coupling: {cr['error']}"; gallery.append(rec); continue
        M = cr["matrix"]; a, b = M["drive_base/y"]["out_x"], M["drive_base/y"]["out_y"]
        c, d = M["drive_top/x"]["out_x"], M["drive_top/x"]["out_y"]
        n1, n2 = math.hypot(a, b), math.hypot(c, d)
        rec["independence"] = abs(a * d - b * c) / (n1 * n2) if n1 and n2 else 0.0
        rec["balance"] = min(n1, n2) / max(n1, n2) if max(n1, n2) > 0 else 0.0
        rec["suppression"] = (standalone / n1) if (standalone and n1 > 0) else float("inf")
        rec["base_y_dominance"] = abs(b) / n1 if n1 > 0 else 0.0
        rec["top_x_dominance"] = abs(c) / n2 if n2 > 0 else 0.0
        rec["validated"] = bool(rec["gate_passed"] and rec["independence"] >= INDEPENDENCE_MIN
                                and rec["suppression"] <= 5.0
                                and rec["base_y_dominance"] > 0.9 and rec["top_x_dominance"] > 0.9)
        gallery.append(rec)
    return gallery


# Default param grids for the unified catalog (kept small — each entry is FEA-validated).
_DEFAULT_GUIDE_GRID = [
    {"blade_len_mm": 18.0, "blade_t_mm": 0.5, "span_mm": 18.0},
    {"blade_len_mm": 22.0, "blade_t_mm": 0.5, "span_mm": 22.0},
]
_DEFAULT_PRECISION_GRID = [
    {"blade_len_mm": 21.0, "blade_t_mm": 0.65, "span_mm": 24.0, "plate_w_mm": 21.0, "plate_h_mm": 7.0, "top_span": 16.0},
    {"blade_len_mm": 26.0, "blade_t_mm": 0.70, "span_mm": 30.0, "plate_w_mm": 24.0, "plate_h_mm": 8.0, "top_span": 18.0},
]


def generate_multidof_catalog(*, guide_grid=None, precision_grid=None, process="wire_edm"):
    """Generate validated 2-DOF candidates across MULTIPLE architecture CLASSES.

    The concrete "generate novel flexures of MANY architectures" capability: the proposer
    enumerates + realized-FEA-validates candidates of EACH composable 2-DOF class it knows —
    `guide_xy` (plain guide⊕guide, via `generate_xy_gallery`) and `precision_xy` (a parasitic-
    cancelled precision axis carrying a guide, via `generate_precision_xy_gallery`). Returns
    a dict keyed by architecture class, each with its validated candidates + counts. This is
    the unified view the builder Generate UI / a gallery can browse; adding a new composable
    architecture class extends the catalog with one more generator call.
    """
    guide = generate_xy_gallery(guide_grid or _DEFAULT_GUIDE_GRID, process=process)
    precision = generate_precision_xy_gallery(precision_grid or _DEFAULT_PRECISION_GRID, process=process)
    guide_ok = [g for g in guide if g.get("recipe")]            # xy_gallery marks winners by recipe
    precision_ok = [p for p in precision if p.get("validated")]
    return {
        "architecture_classes": ["guide_xy", "precision_xy"],
        # Provenance (reviewer F1): the two classes are validated at DIFFERENT meshes —
        # guide_xy at the fine default (generate_2dof_translation), precision_xy at the 1.0 mm
        # SCREEN. "validated" here is screening-grade for precision_xy; a promoted precision
        # design is separately fine-mesh-confirmed (see the precision_xy architecture entry).
        "classes": {
            "guide_xy": {"builder": "xy_stage", "candidates": guide, "n_validated": len(guide_ok),
                         "mesh_provenance": "fine 0.3mm (generate_2dof_translation default)"},
            "precision_xy": {"builder": "precision_xy", "candidates": precision,
                             "n_validated": len(precision_ok),
                             "mesh_provenance": "SCREENING 1.0mm — re-confirm a promoted "
                                                "design at the 0.3mm fine mesh"},
        },
        "n_validated_total": len(guide_ok) + len(precision_ok),
    }
