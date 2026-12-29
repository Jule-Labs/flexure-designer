"""evaluate(): fail-closed benchmark scorer for kinematic classes ``guide`` and ``reducer`` (A2-min).

Spec 4.2 gates G0, G1, G1b, G2, G3, G4, G5 over the EXISTING verifiers (no new physics, no
verifier/threshold changes). Every other kinematic class returns ``unjudgeable``.

VERIFIER CONVENTIONS (read from the code, 2026-11-10):
  * ``Requirements.ratio_in_over_out`` = input/output, signed, reducer > 1 (100:1 reads +100).
  * ``verify_realized().realized_ratio_in_over_out_signed`` = input/output SIGNED (input load +, so
    inverting levers read negative), same convention -> compared DIRECTLY (no inversion). The older
    ``realized_signed_ratio_input_over_output`` is a MAGNITUDE and is only a fallback. ``realized_gain_output_over_input`` is the
    reciprocal and is never used. NOTE verify_realized's own ``target_ratio`` band is
    ``target*(0.7, 1.3)`` and is EMPTY for a negative target (lo > hi), so it is NOT used; the
    band is resolved here from ``Requirements.resolved_ratio_band`` (ordered lo < hi).
  * ``audit_composition().coupled_signed_ratio`` = input/output too (lever_amplifier reads
    -0.333, precision_reducer -100); recorded as a cross-check input, not gated.
  * ``audit_composition`` stress is evaluated at the INPUT ANCHOR's ``max_stroke_mm`` (1.0 mm if
    unset!). evaluate() therefore audits a copy whose first input anchor carries
    ``Requirements.stroke_mm`` so stress is at the RATED stroke; the gate's motion-clearance
    check reads the same anchor field.
  * Stroke matching (2026-11-10): evaluate() calls ``audit_composition(..., match_stroke=True)``, which
    iterates the load until the achieved INPUT stroke is within 1 % of the required stroke, and reads
    stress, ratios and parasitics from THAT solve. If the required stroke is not reached (membrane
    stiffening: double-sided guides) G3 FAILS CLOSED with ``stress_not_measured_at_stroke``.
  * FINITE-STROKE PARASITIC (2026-11-10, pilot run 5): the realized FEA parasitic is a LINEAR solve and
    cannot see arc/foreshortening error (a blade deflected by d shortens ~0.6 d^2/L, so an unfolded
    parallelogram guide moves ~1.7e-2 of its stroke sideways). ``G2.finite_stroke_parasitic`` =
    |cross-axis| / |along-axis| output displacement at the output node of the stroke-matched
    nonlinear beam solve, gated on the same ``parasitic_max`` as a separate check.
  * G3 gates on yield(Requirements.material_id) * stress_fraction_max using the extreme-fibre
    ``max_sum_stress_mpa`` (bending + |axial|) for stress_gate "combined", or bending for "bending";
    bending, max(b,a) combined and the sum are all recorded.
"""
from __future__ import annotations

import dataclasses
import math
import time
from typing import Any

from flexure_designer_gen3.builder.design_bench.requirements import Requirements
from flexure_designer_gen3.builder.design_bench.scorecard import DesignScorecard, Diagnostic, Num
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
from flexure_designer_gen3.builder.materials import MATERIALS

JUDGED_CLASSES = ("guide", "reducer")
_DOMINANT_AXIAL_FACTOR = 2.0          # spec 4.2 G3: combined > 2x bending => name axial as dominant
_UNTRUSTED_FLAGS = ("host_body_not_rigid", "host_body_unresolved_nearest_nodes_used")
_MESH_LEVELS = (8, 16)               # elements_across of the converged mode (docs/experiments/2026-11-10-realized-fea-mesh-convergence.md)
# Mesh-agreement rule (2026-11-10, "the spread cannot change the verdict"): a realized quantity that is
# compared with a limit is JUDGED, on the finer level, whenever the spread d = |q8 - q16| between the two
# levels cannot move the verdict; only a spread that straddles a limit gives ``*_not_mesh_converged``.
# The spread is reported beside the finer value (``..._spread``). A relative-agreement test is NOT used:
# the realized parasitic ratio is a ~1e-5 cross-axis reading whose realization noise is as large as its
# value (docs/experiments/2026-11-10-design-agent-v0.md, parasitic-resolution section).
_STROKE_REACHED_FRAC = 0.99          # achieved input stroke must be >= this x required, else stress is unmeasured
_STIFF_AXES = ("x", "y", "z", "rx", "ry", "rz")

_GATE_HINTS = {
    "crossing": "two members cross; reroute or shift one so they do not intersect",
    "overlap": "illegal member overlap; separate the members or attach them through a connector",
    "min_gap": "interior gap is below the process floor and fuses shut; widen the gap or lengthen the member",
    "min_feature_thickness": "flexure thinner than the process minimum feature; thicken it or use a finer process",
    "dropped_piece": "a plate piece with structure was dropped; widen spacing or add a connection",
    "grounding_topo": "a member is not grounded to a mount; connect it or add a mount anchor",
    "mount_tab_blocked": "a mount has no tab route to the frame; clear its path",
    "bolted_ground": "a mount set to a bolted ground island fails its hole checks; move or resize its holes or give the island more room",
    "ground_contact": "a moving member is welded to ground outside its root features (it bypasses its flexures); each message names the member, the mount pad that fused it and the fused length - move that mount or its ground link away, or put the mount on the member's own clamped end",
    "motion_clearance": "members collide at rated stroke; increase clearance or reduce stroke",
    "envelope": "geometry exceeds the declared envelope; shrink the design or enlarge the envelope",
    "plate": "the process slot-plate could not be built for this geometry",
    "missing_member": "a module rendered no geometry (unknown module id / empty outline)",
}
_REASON_HINTS = {
    "not_articulating": "realized part does not articulate along its DOF (rigid carry or no directionality); add compliance along the travel axis",
    "realized_geometry_unrealizable": "the as-built solid for this process is not realizable (usually a sub-floor flexure fusing); thicken flexures",
    "realized_geometry_failed": "realized geometry could not be built for this process",
    "realized_mesh_under_resolved": "the realized mesh has fewer elements across a flexure than requested (gmsh left a thin flexure coarse); the ratio is not mesh-converged, so no realized number is judged",
    "anchor_patch_unresolved": "an anchor does not resolve on the realized mesh; move it onto the geometry",
    "solve_diverged": "realized FE solve diverged; geometry is degenerate or near-singular",
    "mechanism_dropped_from_plate": "the process slot-plate dropped part of the mechanism (arms/hinge closer to the root than one slot width); lengthen the hinge, reduce the stroke or widen the arm-root spacing - no realized number is trustworthy",
    "bolted_ground_island_not_modelled": "the mechanism hangs off a bolted ground island, which the realized solve does not model yet",
    "frame_fallback_fixed_area": "frame had to grow beyond the declared envelope; shrink the mechanism or enlarge the envelope",
}


def _frame_hint(prov) -> str:
    """Actionable G4 frame_fell_back message: envelope, measured mechanism bbox, required frame margin per side,
    largest mechanism that fits, overshoot per axis (from ``frame_fallback_provenance``)."""
    base = _REASON_HINTS["frame_fallback_fixed_area"]
    try:
        w, h = prov["envelope_mm"]
        m = float(prov["margin_mm"])
        b = prov["mechanism_bounds"]
        if b is None:
            return base
        bw, bh = b[2] - b[0], b[3] - b[1]
        mw, mh = w - 2 * m, h - 2 * m
        parts = [f"the {w:g} x {h:g} mm envelope must contain the mechanism plus a frame margin of {m:.2f} mm on "
                 f"each side (frame width + clearance + safety), so the mechanism (all moving and fixed members, "
                 f"mounts included) can be at most {mw:.2f} x {mh:.2f} mm; yours measures {bw:.2f} x {bh:.2f} mm "
                 f"(x {b[0]:.2f}..{b[2]:.2f}, y {b[1]:.2f}..{b[3]:.2f})"]
        over = [f"{ax} by {d:.2f} mm" for ax, d in (("x", bw - mw), ("y", bh - mh)) if d > 1e-9]
        if over:
            parts.append("overshoot: " + ", ".join(over) + " in total; shrink that extent, and keep the mechanism "
                         f"inside x {m:.2f}..{w - m:.2f}, y {m:.2f}..{h - m:.2f}")
        else:
            parts.append(f"the size fits but it is not inside x {m:.2f}..{w - m:.2f}, y {m:.2f}..{h - m:.2f}: "
                         "centre it or move the mount anchors inside that window")
        if prov.get("expanded_for_mounts"):
            parts.append("a mount anchor also lies outside the frame boundary")
        return "frame grew beyond the declared envelope: " + "; ".join(parts)
    except Exception:  # noqa: BLE001
        return base


class _Acc:
    """Accumulates scorecard parts."""

    def __init__(self) -> None:
        self.gate_inputs: dict[str, Num] = {}
        self.diags: list[Diagnostic] = []
        self.graded: dict[str, Num] = {}
        self.not_checked: list[str] = []
        self.notes: list[str] = []
        self.errors: list[str] = []
        self.fails: list[str] = []          # gate names that failed
        self.walls: dict[str, float] = {}
        self.realized_k: float | None = None  # converged-mode realized input stiffness (N/mm)
        self.realized_k_fid: str | None = None
        self.audit: Any = None              # the stroke-matched audit result (parasitics read from it)

    # inputs ------------------------------------------------------------------
    def put(self, key: str, value: Any, unit: str, fid: str) -> float | None:
        v = _real(value)
        self.gate_inputs[key] = Num(v, unit, fid)
        if v is None:
            self.errors.append(f"{key} missing or non-finite ({value!r})")
        return v

    def error(self, key: str, msg: str, unit: str = "-", fid: str = "closed-form") -> None:
        """Record a gate failure to MEASURE. Forces verdict 'error' (Num(None) is non-finite)."""
        self.gate_inputs[key] = Num(None, unit, fid)
        self.errors.append(f"{key}: {msg}")

    # diagnostics -------------------------------------------------------------
    def fail(self, gate: str, metric: str, value: float, limit: float, margin: float,
             ids: tuple[str, ...], fid: str, hint: str) -> None:
        self.diags.append(Diagnostic(gate, metric, float(value), float(limit), float(margin),
                                     tuple(ids), fid, hint))
        if gate not in self.fails:
            self.fails.append(gate)

    def info(self, gate: str, metric: str, value: float, limit: float, fid: str, hint: str,
             ids: tuple[str, ...] = ()) -> None:
        """Non-failing diagnostic (margin_frac fixed at 0.0 so it can coexist with a pass)."""
        self.diags.append(Diagnostic(gate, metric, float(value), float(limit), 0.0, tuple(ids), fid, hint))


def _real(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        try:
            import numpy as np  # noqa: PLC0415
            if isinstance(x, np.generic) and not isinstance(x, np.bool_):
                x = float(x)
            else:
                return None
        except Exception:  # noqa: BLE001
            return None
    return float(x) if math.isfinite(x) else None


def _timed(acc: _Acc, gate: str, fn, *a, **kw):
    t = time.perf_counter()
    try:
        return fn(*a, **kw)
    finally:
        acc.walls[gate] = acc.walls.get(gate, 0.0) + time.perf_counter() - t


def _n_seg(comp) -> int:
    ns = [int(m.parameters["n_seg"]) for m in comp.modules
          if isinstance((m.parameters or {}).get("n_seg"), (int, float)) and m.parameters["n_seg"] > 0]
    return max(ns) if ns else 8


def _at_rated_stroke(comp, req: Requirements, acc: _Acc):
    """Copy of comp whose first input anchor carries the REQUIRED stroke (see module doc)."""
    anchors = list(comp.anchors)
    for i, a in enumerate(anchors):
        if a.role == "input":
            if abs(a.max_stroke_mm - req.stroke_mm) > 1e-12:
                acc.notes.append(f"input anchor {a.id!r} max_stroke_mm {a.max_stroke_mm} overridden to "
                                 f"required stroke {req.stroke_mm} mm for stress/clearance")
                anchors[i] = dataclasses.replace(a, max_stroke_mm=float(req.stroke_mm))
            break
    return dataclasses.replace(comp, anchors=tuple(anchors))


def _subfloor_values(comp, offending: tuple[str, ...]) -> float | None:
    from flexure_designer_gen3.builder.manufacturability_gate import _FLEXURE_THICKNESS_KEYS  # noqa: PLC0415
    vals = []
    for m in comp.modules:
        if m.instance_id in offending:
            for k, v in (m.parameters or {}).items():
                if k in _FLEXURE_THICKNESS_KEYS and "out_of_plane" not in k and _real(v) is not None:
                    vals.append(float(v))
    return min(vals) if vals else None


def _scan_subfloor(comp, floor: float):
    from flexure_designer_gen3.builder.manufacturability_gate import _FLEXURE_THICKNESS_KEYS  # noqa: PLC0415
    out = []
    for m in comp.modules:
        for k, v in (m.parameters or {}).items():
            if k in _FLEXURE_THICKNESS_KEYS and "out_of_plane" not in k and _real(v) is not None and v < floor:
                out.append((m.instance_id, float(v)))
    return out


def _g1b(acc: _Acc, comp, req: Requirements, offenders: list[tuple[str, float]]) -> None:
    floor = _PROCESS_FLOOR_MM[req.process]
    for iid, v in offenders:
        acc.fail("G1b", "min_feature_thickness_mm", v, floor, (v - floor) / floor, (iid,),
                 "gate-geometry", _GATE_HINTS["min_feature_thickness"] + f" ({req.process} floor {floor} mm)")


def _gate_failures_to_diags(acc: _Acc, comp, req: Requirements, failures, *, budget) -> None:
    """Partition gate failures: envelope -> G4; min_feature -> G1b; other fail/error -> G1."""
    by_check: dict[str, list] = {}
    for f in failures:
        by_check.setdefault(f.check_id, []).append(f)
    for check, fs in by_check.items():
        if check == "min_feature_thickness":
            offs = []
            for f in fs:
                v = _subfloor_values(comp, tuple(f.offending_ids))
                if v is None:
                    acc.error("G1b.min_feature", f"gate flagged {f.offending_ids} but no thickness param found",
                              "mm", "gate-geometry")
                else:
                    offs.append((f.offending_ids[0], v))
            _g1b(acc, comp, req, offs)
            continue
        blocking = [f for f in fs if f.severity in ("fail", "error")]
        if not blocking:
            for f in fs:
                acc.notes.append(f"G1 warn {check}: {f.message}")
            continue
        if check == "envelope":
            f = blocking[0]
            w, h = budget
            b = f.bbox_mm
            if b is None:
                acc.error("G4.envelope_overshoot", "envelope failure without bbox", "mm", "gate-geometry")
                continue
            over = max(b[2] - w, b[3] - h, -b[0], -b[1], 0.0)
            acc.fail("G4", "envelope_overshoot_mm", over, 0.0, -over / max(w, h), (), "gate-geometry",
                     _GATE_HINTS["envelope"] + f" ({f.message})")
            continue
        ids = tuple(dict.fromkeys(i for f in blocking for i in f.offending_ids if i))
        if check == "ground_contact":
            # one message per offending member (member, fusing mount pad, fused length)
            # (the generic "Fix:" advice is already in the hint above; keep the facts)
            detail = " | ".join(f.message.split(" Fix:")[0] for f in blocking)[:1400]
        else:
            detail = blocking[0].message[:160]
        acc.fail("G1", f"check:{check}", float(len(blocking)), 0.0, -1.0, ids, "gate-geometry",
                 _GATE_HINTS.get(check, "see gate message") + f" [{detail}]")


def _g1_full(acc: _Acc, comp, req: Requirements) -> None:
    from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability  # noqa: PLC0415
    try:
        g = _timed(acc, "G1", gate_manufacturability, comp, req.process, make_overlay=False,
                   budget_wh=req.envelope_wh_mm)
    except Exception as e:  # noqa: BLE001
        acc.error("G1.gate_manufacturability", f"raised {type(e).__name__}: {e}", fid="gate-geometry")
        return
    if not isinstance(getattr(g, "passed", None), bool) or getattr(g, "failures", None) is None:
        acc.error("G1.gate_manufacturability", "result lacks passed/failures", fid="gate-geometry")
        return
    acc.put("G1.gate_passed", 1.0 if g.passed else 0.0, "bool", "gate-geometry")
    for d in (g.deferred_checks or ()):
        acc.not_checked.append(f"G1:{d}")
    _gate_failures_to_diags(acc, comp, req, g.failures, budget=req.envelope_wh_mm)
    if not g.passed and not {"G1", "G1b", "G4"} & set(acc.fails):
        acc.fail("G1", "gate_passed", 0.0, 1.0, -1.0, (), "gate-geometry",
                 "manufacturability gate rejected the design without a listed blocking failure")
    if req.process != g.process:
        acc.error("G1.process", f"gate ran process {g.process!r}, spec wants {req.process!r}")


def _g1_fast(acc: _Acc, comp, req: Requirements) -> None:
    from flexure_designer_gen3.builder.manufacturability_gate import gate_cheap_geometry  # noqa: PLC0415
    try:
        fs = _timed(acc, "G1", gate_cheap_geometry, comp, budget_wh=req.envelope_wh_mm)
    except Exception as e:  # noqa: BLE001
        acc.error("G1.gate_cheap_geometry", f"raised {type(e).__name__}: {e}", fid="gate-geometry")
        return
    _gate_failures_to_diags(acc, comp, req, list(fs), budget=req.envelope_wh_mm)
    _g1b(acc, comp, req, _scan_subfloor(comp, _PROCESS_FLOOR_MM[req.process]))
    acc.put("G1.cheap_geometry_failures", float(len(list(fs))), "count", "gate-geometry")


def _finite_stroke_parasitic(acc: _Acc, a, req: Requirements, fid: str) -> None:
    """Cross-axis / along-axis output displacement at the stroke-matched nonlinear solve (arc error).

    Only called once the required stroke was reached. Fails closed: a declared ``parasitic_max`` with an
    unavailable reading is an evaluation error (verdict cannot be pass)."""
    ffid = fid          # beam-coupled-CR(n_seg=N): the stroke-matched nonlinear solve
    out = getattr(a, "coupled_output_displacement_mm", None)
    vals = None
    if out is not None:
        try:
            ux, uy = _real(out[0]), _real(out[1])
            vals = (ux, uy) if ux is not None and uy is not None else None
        except Exception:  # noqa: BLE001
            vals = None
    along, cross = (None, None)
    if vals is not None:
        along, cross = (vals[0], vals[1]) if req.axis == "x" else (vals[1], vals[0])
    if along is None or abs(along) < 1e-9:
        if req.parasitic_max is not None:
            acc.not_checked.append("G2:finite_stroke_parasitic not checked (output displacement from the "
                                   "stroke-matched nonlinear solve unavailable or zero)")
            acc.error("G2.finite_stroke_parasitic", "parasitic_max declared but the nonlinear output "
                      "displacement at stroke is unavailable", "ratio", ffid)
        return
    p = abs(cross) / abs(along)
    acc.gate_inputs["G2.finite_stroke_parasitic"] = Num(p, "ratio", ffid)
    if req.parasitic_max is not None and p > req.parasitic_max:
        acc.fail("G2", "finite_stroke_parasitic", p, req.parasitic_max,
                 (req.parasitic_max - p) / req.parasitic_max, (), ffid,
                 f"cross-axis output motion at the full {req.stroke_mm:g} mm stroke is {p:.3g} of the travel "
                 f"(limit {req.parasitic_max:g}), from the nonlinear beam solve: arc/foreshortening error. "
                 "Blades that deflect sideways shorten (about 0.6 d^2/L), and in an unfolded series chain the "
                 "shortenings add. Use a folded compound arrangement with EQUAL blade lengths in the two "
                 "stages so they cancel, or longer blades.")


def _g0_g3(acc: _Acc, comp_r, req: Requirements) -> bool:
    """Audit once; G0 (badge) + G3 (stress). Returns True if G0 passed (coupled numbers meaningful)."""
    from flexure_designer_gen3.builder.audit import audit_composition  # noqa: PLC0415
    try:
        a = _timed(acc, "G0", audit_composition, comp_r, match_stroke=True, process=req.process)
    except Exception as e:  # noqa: BLE001
        acc.error("G0.audit_composition", f"raised {type(e).__name__}: {e}", fid="beam-coupled-CR(n_seg=%d)" % _n_seg(comp_r))
        return False
    acc.audit = a
    fid = f"beam-coupled-CR(n_seg={_n_seg(comp_r)})"
    badge = getattr(a, "badge", None)
    if not isinstance(badge, str):
        acc.error("G0.badge", "audit result has no badge", fid=fid)
        return False
    if badge in ("unchecked", "placement-only", "failed"):
        issues = "; ".join(str(i) for i in (getattr(a, "composition_issues", ()) or ())[:3])
        acc.fail("G0", "audit_badge_ok", 0.0, 1.0, -1.0, (), fid,
                 f"composition is not buildable/connected (badge {badge!r}): {issues[:200]}")
        acc.notes.append("G2/G3 skipped: G0 failed so kinematic/stress numbers would be meaningless")
        return False
    acc.put("G0.badge_ok", 1.0, "bool", fid)
    if badge == "audit-failed":
        # The audit badge folds several independent causes (non-convergence, stroke not reached, sign,
        # stress above its own yield ceiling, manufacturability gate run for wire_edm). Each is gated
        # separately below / in G1-G3 with the SPEC's own process, limits and material, so the badge itself
        # does not decide G0; the stroke shortfall (the cause that used to be silently dropped) is
        # now a hard G3 failure.
        acc.notes.append("audit badge 'audit-failed' (stroke-matched solve): causes are gated separately "
                         "(G1 geometry, G2 sign/ratio, G3 stroke+stress)")

    # ---- G3 ---------------------------------------------------------------------
    conv = getattr(a, "coupled_converged", None)
    if conv is None:
        acc.error("G3.coupled_converged", "audit did not run the coupled solve", fid=fid)
        return True
    if conv is False:
        acc.fail("G3", "coupled_converged", 0.0, 1.0, -1.0, (), fid,
                 "coupled finite-stroke solve did not converge at the rated stroke (design too soft/stiff "
                 "or near-mechanism); stress could not be measured")
        return True
    comb = acc.put("G3.max_combined_mpa", getattr(a, "max_combined_stress_mpa", None), "MPa", fid)
    bend = acc.put("G3.max_bending_mpa", getattr(a, "max_bending_stress_mpa", None), "MPa", fid)
    sumv = acc.put("G3.max_sum_mpa", getattr(a, "max_sum_stress_mpa", None), "MPa", fid)
    axial = _real(getattr(a, "max_axial_stress_mpa", None))
    if axial is not None:
        acc.gate_inputs["G3.max_axial_mpa"] = Num(axial, "MPa", fid)
    acc.put("G2.audit_signed_ratio", getattr(a, "coupled_signed_ratio", None), "ratio_in_over_out", fid)
    achieved = _real(getattr(a, "coupled_actual_input_stroke_mm", None))
    fratio = _real(getattr(a, "coupled_force_ratio_to_linear", None))
    if fratio is not None:
        # actual / linear-predicted actuation force for the achieved stroke; well above 1 = membrane stiffening
        acc.gate_inputs["G3.force_ratio_to_linear"] = Num(fratio, "ratio", fid)
    fnewton = _real(getattr(a, "coupled_actuation_force_n", None))
    if fnewton is not None:
        acc.gate_inputs["G3.actuation_force_n"] = Num(fnewton, "N", fid)
    # ---- FAIL CLOSED: stress is only meaningful at the required stroke --------------------------
    stroke_ok = getattr(a, "coupled_input_stroke_ok", None)
    if achieved is None or stroke_ok is not True or achieved < _STROKE_REACHED_FRAC * req.stroke_mm:
        acc.gate_inputs["G3.achieved_input_stroke_mm"] = Num(achieved, "mm", fid)
        acc.fail("G3", "stress_not_measured_at_stroke", achieved if achieved is not None else 0.0,
                 float(req.stroke_mm),
                 (-max(abs(achieved - req.stroke_mm) / req.stroke_mm, 1e-3) if achieved is not None else -1.0), (), fid,
                 f"the stroke-matched beam solve reached only {achieved if achieved is not None else float('nan'):.4g} mm "
                 f"of the required {req.stroke_mm:g} mm input stroke, so stress at the required stroke was NOT "
                 "measured (no stress pass is reported). Typical cause: membrane stiffening / over-constraint - "
                 "the stage is held from both sides. Release one side, fold the blades, or lengthen them.")
        acc.notes.append("G3 stress NOT gated: required stroke not reached by the stroke-matched solve")
        if req.parasitic_max is not None:
            acc.not_checked.append("G2:finite_stroke_parasitic not checked (required stroke not reached by the "
                                   "stroke-matched nonlinear solve)")
        return True
    acc.put("G3.achieved_input_stroke_mm", achieved, "mm", fid)
    _finite_stroke_parasitic(acc, a, req, fid)
    lim_f = req.force_ratio_to_linear_max
    if lim_f is not None:
        if fratio is None:
            acc.error("G2.force_ratio_to_linear", "force_ratio_to_linear_max declared but the audit did not "
                      "report a finite actuation-force ratio", "ratio", fid)
        elif fratio > lim_f:
            acc.fail("G2", "force_ratio_to_linear", fratio, lim_f, (lim_f - fratio) / lim_f, (), fid,
                     f"actuation force at full stroke is {fratio:.2f}x the linear-spring prediction (limit "
                     f"{lim_f:g}x): the guide stiffens as it moves, so it is not behaving as a linear guide. "
                     "The stage is over-constrained along the blade axes (the blades must stretch as it "
                     "moves): release one side, use a folded/compound arrangement so blade shortening is "
                     "taken up by an intermediate body, or make the constraint statically determinate.")
    mat = MATERIALS[req.material_id]
    limit = mat.yield_mpa * req.stress_fraction_max
    acc.put("G3.stress_limit_mpa", limit, "MPa", "closed-form")
    mats = {(m.parameters or {}).get("material") for m in comp_r.modules} - {None}
    if mats and mats != {req.material_id}:
        acc.notes.append(f"module material params {sorted(mats)} differ from spec material "
                         f"{req.material_id!r}; audit used the modules' materials for stress")
    if comb is not None and bend is not None and sumv is not None:
        gated_val, gated_name = (bend, "max_bending_stress_mpa") if req.stress_gate == "bending" \
            else (sumv, "max_sum_stress_mpa")
        acc.put("G3.gated_stress_mpa", gated_val, "MPa", fid)
        acc.notes.append(f"G3 stress gate: {req.stress_gate} (bending {bend:.1f} MPa, max(b,a) combined "
                         f"{comb:.1f} MPa, extreme-fibre sum b+a {sumv:.1f} MPa all reported; gated {gated_name}; "
                         f"stress at achieved input stroke {achieved:.4g} mm)")
        if gated_val > limit:
            what = "bending + axial (extreme fibre)" if req.stress_gate != "bending" else "bending"
            acc.fail("G3", gated_name, gated_val, limit, (limit - gated_val) / limit, (), fid,
                     f"peak {what} stress {gated_val:.1f} MPa exceeds {req.stress_fraction_max:g} x "
                     f"yield of {req.material_id}; thicken/lengthen flexures or reduce stroke")
        if comb > _DOMINANT_AXIAL_FACTOR * bend:
            acc.info("G3", "dominant_stress_mode_axial", comb, bend, fid,
                     f"axial-dominated: combined {comb:.1f} MPa > {_DOMINANT_AXIAL_FACTOR:g}x bending "
                     f"{bend:.1f} MPa (rigid-coupler axial load in lever trains is by-design; Q4)")
        else:
            acc.info("G3", "dominant_stress_mode_bending", comb, bend, fid,
                     f"bending-dominated: combined {comb:.1f} MPa vs bending {bend:.1f} MPa")
    return True


def _output_body_rect(comp):
    """(w_x, h_y, instance_id) of the rigid body carrying the output anchor, or None if undeterminable.

    v1 measure: the declared rigid module's OWN rectangle (rigid_island, or rigid_link_straight), taken
    axis-aligned (rotations that are not multiples of 90 deg -> None). Slots, holes or flexure roots that
    cut into the body are NOT checked. If several rigid modules contain the output point, the largest wins.
    """
    outs = [a for a in comp.anchors if a.role == "output"]
    if len(outs) != 1:
        return None
    ox, oy = outs[0].x_mm, outs[0].y_mm
    tol = 0.05
    best = None
    for m in comp.modules:
        p = m.parameters or {}
        rot = (m.rotation_deg or 0.0) % 360.0
        quarter = round(rot / 90.0) % 4
        if abs(rot - round(rot / 90.0) * 90.0) > 1e-6:
            continue
        try:
            if m.module_id == "rigid_island":
                w, h = float(p["width_mm"]), float(p["height_mm"])
                x0, x1, y0, y1 = -w / 2, w / 2, -h / 2, h / 2
            elif m.module_id == "rigid_link_straight":
                w, h = float(p["length_mm"]), float(p["link_width_mm"])
                x0, x1, y0, y1 = 0.0, w, -h / 2, h / 2
            else:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(w) and math.isfinite(h)):
            continue
        # rotate local rect corners by quarter turns about the local origin, translate to world
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[quarter]
        xs, ys = [], []
        for lx in (x0, x1):
            for ly in (y0, y1):
                xs.append(m.x_mm + c * lx - s * ly)
                ys.append(m.y_mm + s * lx + c * ly)
        if not (min(xs) - tol <= ox <= max(xs) + tol and min(ys) - tol <= oy <= max(ys) + tol):
            continue
        dims = (max(xs) - min(xs), max(ys) - min(ys), m.instance_id)
        if best is None or dims[0] * dims[1] > best[0] * best[1]:
            best = dims
    return best


def _platform_check(acc: _Acc, comp, req: Requirements) -> None:
    """G2: the moving output stage must be a rigid body at least ``stage_min_platform_mm`` in x and y."""
    need = req.stage_min_platform_mm
    if need is None:
        return
    r = _output_body_rect(comp)
    if r is None:
        acc.not_checked.append("G2:stage_min_platform_mm declared but the output rigid body (rigid_island / "
                               "rigid_link_straight containing the output anchor) could not be determined")
        return
    w, h, iid = r
    acc.gate_inputs["G2.stage_platform_w_mm"] = Num(w, "mm", "closed-form")
    acc.gate_inputs["G2.stage_platform_h_mm"] = Num(h, "mm", "closed-form")
    nw, nh = float(need[0]), float(need[1])
    # worst axis margin decides the headline numbers
    mw, mh = (w - nw) / nw, (h - nh) / nh
    if mw < 0 or mh < 0:
        val, lim, m = (w, nw, mw) if mw <= mh else (h, nh, mh)
        acc.fail("G2", "stage_min_platform", val, lim, m, (iid,), "closed-form",
                 f"output stage body {iid!r} is {w:.3g} x {h:.3g} mm; the spec needs a rigid platform of at "
                 f"least {nw:g} x {nh:g} mm (x by y) to carry the payload. Enlarge the stage body (the "
                 "rectangle itself; slots or flexure roots cutting into it are not checked).")


def _axis_check(acc: _Acc, comp, req: Requirements) -> None:
    bad = []
    for a in comp.anchors:
        if a.role == "output" and a.motion_axis != req.axis:
            bad.append(a.id)
        if a.role == "input" and a.force_axis != req.axis:
            bad.append(a.id)
    if bad:
        acc.fail("G2", "anchor_axis_matches_spec", 0.0, 1.0, -1.0, tuple(bad), "closed-form",
                 f"input force_axis / output motion_axis must be {req.axis!r} to match the spec axis")


def _ratio_margin(r: float, lo: float, hi: float, target: float) -> float:
    half = (hi - lo) / 2.0
    if lo <= r <= hi:
        return min(r - lo, hi - r) / half
    dist = lo - r if r < lo else r - hi
    return -dist / abs(target)


def _mesh_fid(n: int) -> str:
    return f"realized-T6-graded(across={n})"


def _solve_realized(acc: _Acc, rf, comp_r, req: Requirements, fixed: bool, n: int, gate: str):
    """One converged-mode realized solve at ``elements_across=n`` through the timed path. Returns the
    verdict, or ``None`` after recording an ERROR (a failed / unmeasured solve is never a pass)."""
    from flexure_designer_gen3.builder.realized_mesh import FlexureMeshSpec  # noqa: PLC0415
    fid = _mesh_fid(n)
    try:
        # Keep the reference depth for the existing linear depth correction below.
        options = {}
        if req.material_id != "spring_steel":
            mat = MATERIALS[req.material_id]
            options["material"] = rf.PlaneStressMaterial(
                young_modulus_gpa=mat.E_mpa / 1000, poisson_ratio=mat.nu,
                thickness=rf._DEFAULT_MATERIAL.thickness,
            )
        return _timed(acc, gate, rf.verify_realized, comp_r, req.process, fixed_area=fixed,
                      flexure_mesh=FlexureMeshSpec(elements_across=n), **options)
    except Exception as e:  # noqa: BLE001
        acc.error(f"G2.verify_realized_n{n}", f"raised {type(e).__name__}: {e}", fid=fid)
        return None


def _signed_ratio(v) -> float | None:
    r = _real(getattr(v, "realized_ratio_in_over_out_signed", None))
    return r if r is not None else _real(getattr(v, "realized_signed_ratio_input_over_output", None))


def _spread_verdict_stable(a: float, b: float, *, upper: float | None = None,
                           band: tuple[float, float] | None = None) -> tuple[bool, float]:
    """Can the spread between the coarse (a) and fine (b) values change the verdict? Returns
    (stable, spread). Interval I = [min(a, b) - d, max(a, b) + d], d = |a - b|. Against an upper limit:
    stable iff I is wholly <= limit (pass) or wholly > limit (fail). Against a [lo, hi] band: stable iff
    I is wholly inside it or wholly on one side outside it."""
    d = abs(a - b)
    lo_i, hi_i = min(a, b) - d, max(a, b) + d
    if upper is not None:
        return (hi_i <= upper or lo_i > upper), d
    assert band is not None
    lo, hi = band
    return (lo <= lo_i and hi_i <= hi) or hi_i < lo or lo_i > hi, d


def _g2_reducer_fast(acc: _Acc, comp_r, req: Requirements) -> None:
    """FAST tier, reducers only: ONE realized solve at the coarse level (8 elements across, ~1-4 s), so the
    fast report carries a realized ratio. The beam-model ratio is NOT a design value for multi-hinge
    reducers (the compact 100:1 reducer reads 100.5 in the beam model and ~+221 realized), so the fast tier
    must not leave the beam ratio as the only number. NOT convergence-checked (that is the full tier's
    two-level check) and never a gate: the figure and its in-band reading are REPORTED (gate input
    ``G2.realized_ratio_in_over_out`` with fidelity ``realized-T6-graded(across=8)`` plus an info
    diagnostic ``realized_ratio_fast_single_mesh``); a solve that fails only adds a note."""
    from flexure_designer_gen3.builder import realized_fea as rf  # noqa: PLC0415
    from flexure_designer_gen3.builder.realized_mesh import FlexureMeshSpec  # noqa: PLC0415
    n = _MESH_LEVELS[0]
    fid = _mesh_fid(n)
    try:
        v = _timed(acc, "G2_fast_realized", rf.verify_realized, comp_r, req.process,
                   fixed_area=req.envelope_wh_mm is not None, flexure_mesh=FlexureMeshSpec(elements_across=n))
    except Exception as e:  # noqa: BLE001
        acc.notes.append(f"fast tier: realized ratio not available ({type(e).__name__}: {e}); the beam ratio "
                         "is not a design value for multi-hinge reducers")
        return
    if not _untrusted_flags(v):
        _record_realized_stiffness(acc, v, fid)
    r = _signed_ratio(v)
    flags = tuple(getattr(v, "realized_readout_flags", ()) or ())
    if flags:
        acc.info("G2", "realized_readout_flags", 1.0, 0.0, fid,
                 f"Realized displacement readout flagged: {', '.join(flags)}")
    if r is None:
        acc.notes.append(f"fast tier: realized solve gave no finite ratio (reason {getattr(v, 'reason', None)!r})")
        return
    acc.gate_inputs["G2.realized_ratio_in_over_out"] = Num(r, "ratio_in_over_out", fid)
    band, tgt = req.resolved_ratio_band, req.ratio_in_over_out
    if band is not None and band[0] <= r <= band[1]:
        verdict = f"inside the required band [{band[0]:g}, {band[1]:g}]"
    elif band is not None:
        verdict = f"OUTSIDE the required band [{band[0]:g}, {band[1]:g}] (target {tgt:g})"
        if r * tgt < 0:
            verdict += " with the WRONG SIGN (output moves opposite to the required sense)"
    else:
        verdict = "no band declared"
    if flags:
        verdict += f"; readout flagged {', '.join(flags)} (less trustworthy)"
    acc.info("G2", "realized_ratio_fast_single_mesh", r, float(tgt) if tgt is not None else 0.0, fid,
             f"realized signed ratio {r:.4g} from ONE solve at elements_across={n} (fast tier, not "
             f"convergence-checked); {verdict}. The beam ratio can be off by 2x for multi-hinge chains; "
             "the full tier re-solves at 16 across and decides.")


def _untrusted_flags(verdict):
    flags = getattr(verdict, "realized_readout_flags", ()) or ()
    return [flag for flag in flags if flag in _UNTRUSTED_FLAGS]


def _g2_g4_realized(acc: _Acc, comp_r, req: Requirements) -> None:
    from flexure_designer_gen3.builder import realized_fea as rf  # noqa: PLC0415
    n_coarse, n_fine = _MESH_LEVELS
    fid = _mesh_fid(n_fine)
    fixed = req.envelope_wh_mm is not None
    v_coarse = _solve_realized(acc, rf, comp_r, req, fixed, n_coarse, "G2_coarse_mesh")
    if v_coarse is None:
        return
    v = _solve_realized(acc, rf, comp_r, req, fixed, n_fine, "G2")
    if v is None:
        return
    acc.notes.append(f"realized FEA: mesh-converged mode (T6, thickness-graded), solved at elements_across="
                     f"{n_coarse} and {n_fine}; the {n_fine} values are used (spread reported) unless "
                     "the spread straddles a limit")
    # The flag does not distinguish an unreliable input fit from an output fit.
    flagged = _untrusted_flags(v)
    cflagged = _untrusted_flags(v_coarse)
    if not flagged and not cflagged:
        _record_realized_stiffness(acc, v, fid)
    ok, reason = getattr(v, "ok", None), getattr(v, "reason", None)
    if not isinstance(ok, bool):
        acc.error("G2.verify_realized.ok", "verdict lacks boolean ok", fid=fid)
        return
    if reason == rf.REASON_GMSH_UNAVAILABLE:
        acc.error("G2.verify_realized", "gmsh unavailable (evaluator environment problem)", fid=fid)
        return
    # SIGNED realized ratio (anchor-point rigid-fit readout, 2026-11-10 fix): input load positive, so an
    # inverting mechanism reads negative. The older ``realized_signed_ratio_input_over_output`` field is a
    # MAGNITUDE (name is historical) and is only a fallback for a verdict lacking the signed field.
    mag = _real(getattr(v, "realized_signed_ratio_input_over_output", None))
    r_signed = _real(getattr(v, "realized_ratio_in_over_out_signed", None))
    ratio_present = mag is not None
    ratio_val = r_signed if r_signed is not None else mag
    if ratio_present:
        acc.put("G2.realized_ratio_in_over_out", ratio_val, "ratio_in_over_out", fid)
        if r_signed is None:
            acc.notes.append("realized verdict carries no signed ratio; magnitude used, sign NOT checked")
        rflags = tuple(getattr(v, "realized_readout_flags", ()) or ())
        if rflags:
            acc.info("G2", "realized_readout_flags", 1.0, 0.0, fid,
                     f"realized displacement readout flagged: {', '.join(rflags)}; "
                     f"ratio is less trustworthy ({getattr(v, 'realized_readout_method', None)})")
    if _real(getattr(v, "realized_parasitic_ratio", None)) is not None:
        acc.put("G2.realized_parasitic_ratio", v.realized_parasitic_ratio, "ratio", fid)

    is_reducer = req.kinematic_class == "reducer"
    # REDUCER: articulation/directionality (dof_ok) were calibrated on translation guides and false-fail
    # levers, so for reducers they are REPORTED but do not decide G2 (ratio band, declared parasitic /
    # cross-translation / rotation / stiffness limits and readout trust decide it). Guides keep the gate.
    art_nondeciding = is_reducer and reason == "not_articulating"
    if is_reducer:
        dof = getattr(v, "dof_ok", None)
        if isinstance(dof, bool):
            acc.put("G2.dof_ok_reported", 1.0 if dof else 0.0, "bool", fid)
        nsm = _real(getattr(v, "n_soft_modes", None))
        if nsm is not None:
            acc.put("G2.n_soft_modes_reported", nsm, "count", fid)
        if art_nondeciding:
            acc.info("G2", "articulation_not_gated_for_reducer", 0.0, 0.0, fid,
                     "realized articulation/directionality check reads not_articulating; reported only "
                     "(reducer G2 is decided by ratio band, declared limits and readout trust)")
    if not ok and not art_nondeciding:
        if reason == rf.REASON_FRAME_FALLBACK:
            acc.fail("G4", "frame_fell_back", 1.0, 0.0, -1.0, (), fid,
                     _frame_hint(getattr(v, "geometry_provenance", None)))
        elif reason in _REASON_HINTS:
            extra = ""
            if reason == "not_articulating":
                extra = f" (n_soft_modes={getattr(v, 'n_soft_modes', None)})"
            acc.fail("G2", f"realized:{reason}", 0.0, 1.0, -1.0, (), fid, _REASON_HINTS[reason] + extra)
        else:
            acc.error("G2.verify_realized.reason", f"unknown failure reason {reason!r}", fid=fid)
        # numbers measured despite failure (not_articulating) are still band-checked below
        if reason != "not_articulating":
            return
    elif ok and getattr(v, "dof_ok", None) is not True:
        acc.error("G2.dof_ok", f"dof_ok not measured True (got {getattr(v, 'dof_ok', None)!r})", fid=fid)
        return
    # Readout trust applies to EVERY class (review 2026-11-10 finding 6): a flagged host body means the
    # ratio is a fit artefact, whatever the kinematic class.
    if flagged:
        acc.fail("G2", "realized_readout_untrusted", 1.0, 0.0, -1.0, (), fid,
                 f"realized displacement readout flagged {', '.join(flagged)} "
                 f"(method {getattr(v, 'realized_readout_method', None)}); the realized ratio cannot be "
                 "trusted so the design cannot be judged - make the host body rigid / resolve the anchor "
                 "on the geometry. This is NOT a wrong-ratio verdict.")
    if v.frame_fell_back is None and fixed:
        acc.error("G4.frame_fell_back", "frame provenance not measured with a declared envelope", fid=fid)

    band = req.resolved_ratio_band
    band_declared = band is not None
    r = ratio_val if ratio_present else None
    # An unresolved ratio must not suppress a clear drift miss, or vice versa.
    unresolved: set[str] = set()
    if not flagged:
        okc, reasonc = getattr(v_coarse, "ok", None), getattr(v_coarse, "reason", None)
        cfid = _mesh_fid(n_coarse)
        if not isinstance(okc, bool) or (not okc and reasonc != "not_articulating"):
            acc.error(f"G2.verify_realized_n{n_coarse}", f"coarse-level run failed ({reasonc!r}); mesh "
                      "convergence could not be checked", fid=cfid)
            return
        if cflagged:
            acc.fail("G2", "realized_readout_untrusted", 1.0, 0.0, -1.0, (), cfid,
                     f"coarse-level realized displacement readout flagged {', '.join(cflagged)}; the ratio "
                     "cannot be trusted. This is NOT a wrong-ratio verdict.")
            return
        checks: list[tuple[str, str, float | None, float | None]] = []
        if ratio_present and band_declared:
            checks.append(("ratio_in_over_out", "G2.realized_ratio_in_over_out", _signed_ratio(v_coarse),
                           ratio_val))
        if req.parasitic_max is not None:
            checks.append(("parasitic_ratio", "G2.realized_parasitic_ratio",
                           _real(getattr(v_coarse, "realized_parasitic_ratio", None)),
                           _real(getattr(v, "realized_parasitic_ratio", None))))
        for name, key, a_val, b_val in checks:
            if a_val is None or b_val is None:
                if name == "ratio_in_over_out":
                    acc.error(f"G2.verify_realized_n{n_coarse}", f"coarse-level run produced no finite {name}",
                              fid=cfid)
                    return
                continue          # parasitic missing is reported by the declared-limit check below
            acc.put(f"{key}_n{n_coarse}", a_val, name, cfid)
            acc.put(f"{key}_n{n_fine}", b_val, name, fid)
            if name == "ratio_in_over_out":
                stable, spread = _spread_verdict_stable(a_val, b_val, band=band)
                limit_txt = f"band [{band[0]:.6g}, {band[1]:.6g}]"
            else:
                stable, spread = _spread_verdict_stable(a_val, b_val, upper=req.parasitic_max)
                limit_txt = f"limit {req.parasitic_max:.6g}"
            acc.put(f"{key}_spread", spread, name, fid)
            if not stable:
                unresolved.add(name)
                metric = "realized_not_mesh_converged" if name == "ratio_in_over_out" \
                    else "realized_parasitic_not_mesh_converged"
                acc.fail("G2", metric, spread, 0.0, -1.0, (), fid,
                         f"realized {name} {a_val:.6g} at elements_across={n_coarse} vs {b_val:.6g} at "
                         f"{n_fine} (spread {spread:.3g}). The reading is still mesh-dependent. "
                         f"The spread leaves the verdict for {limit_txt} unresolved. "
                         "Try changing the design to give this quantity more margin. "
                         "Other limits are checked independently.")
    if flagged or "ratio_in_over_out" in unresolved:
        pass  # readout untrusted / not mesh-converged: ratio band not judged (reported above)
    elif band is not None and r is not None:
        lo, hi = band
        tgt = req.ratio_in_over_out
        m = _ratio_margin(r, lo, hi, tgt)
        if m < 0:
            near = lo if r < lo else hi
            sign_note = (" (SIGN INVERTED: the output moves opposite to the required sense; a reducer "
                         "requirement with the wrong sign fails even when |ratio| is right)") \
                if r * tgt < 0 else ""
            acc.fail("G2", "realized_ratio_in_over_out", r, near, m, (), fid,
                     f"realized input/output ratio {r:.3f} outside required band [{lo:.3f}, {hi:.3f}] "
                     f"(target {tgt:g}); retune lever arms / stage ratio{sign_note}")
    elif band is not None and r is None and (reason != "not_articulating" or is_reducer):
        acc.error("G2.realized_ratio_in_over_out", "ratio required by spec but not measured", fid=fid)
    p = _real(getattr(v, "realized_parasitic_ratio", None))
    if req.parasitic_max is None and is_reducer:
        # Articulation is not gated for reducers, so an undeclared parasitic limit leaves output
        # quality unjudged — say so instead of letting a pass look complete.
        acc.not_checked.append("G2:parasitic_max not declared (realized parasitic reported, not gated)")
    if not flagged and req.parasitic_max is not None and "parasitic_ratio" not in unresolved:
        if p is None:
            acc.error("G2.realized_parasitic_ratio", "parasitic_max declared but not measured", fid=fid)
        elif p > req.parasitic_max:
            acc.fail("G2", "realized_parasitic_ratio", p, req.parasitic_max,
                     (req.parasitic_max - p) / req.parasitic_max, (), fid,
                     "off-axis output motion above the ceiling; add guide compliance symmetry / stiffen cross axis")


def _record_realized_stiffness(acc: _Acc, v, fid: str | None = None) -> None:
    det = getattr(v, "realized_readout_detail", None)
    k = _real(det.get("input_stiffness_n_per_mm")) if isinstance(det, dict) else None
    acc.realized_k = k
    acc.realized_k_fid = fid


# Stress trust factor (design-bench amendment 15, 2026-11-11). The beam model clamps blade ends buried in a
# rigid island but NOT flexure ends overlapped by lever bodies, so for such designs the plate is stiffer than
# the beam model (S3 agent design: input stiffness 8.46 N/mm realized against 3.88 beam, hinges 3.0-3.2 mm free
# of 5 mm modelled; scored beam stress 438 MPa, 590-639 MPa with the plate free lengths). For a flexure whose
# free length is shorter than modelled, stiffness goes as 1/L^3 and stress at fixed displacement as 1/L^2, so
# stress scales as r^(2/3) with r = k_realized / k_beam at the input. The 1.10 is a deadband for ordinary
# beam-versus-continuum disagreement (the S1 reference reads r = 0.925, a passing agent design 1.07). This is an
# interim conservative heuristic, not physics for every topology (Q-BEAM-FLEXURE-OVERLAP).
_TRUST_DEADBAND = 1.10


def stress_trust_factor(r: float) -> float:
    return max(1.0, r / _TRUST_DEADBAND) ** (2.0 / 3.0)


def _flexure_depth_mm(comp_r) -> tuple[float | None, bool]:
    """Out-of-plane depth the beam model uses: the ``out_of_plane_thickness_mm`` of the flexure modules (default
    3.0 where a flexure module omits it). Returns (median depth or None, True when the flexures disagree)."""
    from flexure_designer_gen3.builder.manufacturability_gate import _FLEXURE_THICKNESS_KEYS  # noqa: PLC0415
    vals = []
    for m in comp_r.modules:
        p = m.parameters or {}
        if any(k in p for k in _FLEXURE_THICKNESS_KEYS if "out_of_plane" not in k):
            v = _real(p.get("out_of_plane_thickness_mm", 3.0))
            if v:
                vals.append(float(v))
    if not vals:
        return None, False
    vals.sort()
    return vals[len(vals) // 2], (max(vals) - min(vals)) > 1e-9


def _realized_vs_beam_stiffness(acc: _Acc, comp_r, req: Requirements) -> None:
    """Realized input stiffness / beam-model input stiffness along the input axis, every class that gets a
    realized solve. Reported as ``G2.k_realized_over_beam`` and used (only) by the stress trust factor.
    The plate uses the requested material at the reference depth. The beam uses module properties."""
    if acc.realized_k is None:
        return
    from flexure_designer_gen3.builder.stiffness_map import stiffness_map  # noqa: PLC0415
    fid = acc.realized_k_fid or _mesh_fid(_MESH_LEVELS[1])
    axis = req.axis if req.kinematic_class == "guide" else None     # reducers: the input anchor's force axis
    try:
        sm = _timed(acc, "G5_beam_k_input", stiffness_map, comp_r, reference="input", travel_axis=axis)
        kb = _real(sm.k.get(axis or req.axis))
        if not kb:
            raise RuntimeError("beam stiffness along the input axis is zero or non-finite")
    except Exception as e:  # noqa: BLE001
        acc.notes.append(f"realized/beam stiffness ratio unavailable: {type(e).__name__}: {e}")
        return
    # The realized solve is plane stress at the realized module's fixed depth; the beam model uses the design's own
    # out-of-plane depth. Plane-stress stiffness is linear in depth, so scale the realized k to the design depth
    # before comparing (2026-11-11: a 6 mm design read 0.42 against the 3 mm solve, 0.84 like for like).
    from flexure_designer_gen3.builder import realized_fea as _rf  # noqa: PLC0415
    depth, mixed = _flexure_depth_mm(comp_r)
    solve_depth = float(_rf._DEFAULT_MATERIAL.thickness)
    k_real = acc.realized_k
    depth_note = ""
    if depth is not None:
        k_real = acc.realized_k * depth / solve_depth
        depth_note = (f"; realized k scaled from the {solve_depth:g} mm solve depth to the design depth {depth:g} mm"
                      + (" (flexure depths differ across modules, median used)" if mixed else ""))
    acc.gate_inputs["G2.k_realized_over_beam"] = Num(k_real / kb, "ratio", fid)
    acc.notes.append(f"stiffness along {axis or req.axis}: realized {k_real:.4g} N/mm, beam {kb:.4g} N/mm "
                     f"(ratio reported; it scales the gated stress, see G3.stress_trust_factor){depth_note}")


def _apply_stress_trust(acc: _Acc, req: Requirements) -> None:
    """Gate the stress on beam_stress * f (see the comment above ``_TRUST_DEADBAND``). Never silent: when
    r cannot be computed the correction is listed under ``not_checked``."""
    gi = acc.gate_inputs
    raw = gi.get("G3.gated_stress_mpa")
    lim = gi.get("G3.stress_limit_mpa")
    if raw is None or raw.value is None or lim is None or lim.value is None:
        return                                  # stress was not measured (an earlier failure/error says why)
    rn = gi.get("G2.k_realized_over_beam")
    if rn is None or rn.value is None:
        acc.not_checked.append("G3:stress trust factor not applied (realized/beam input-stiffness ratio could "
                               "not be computed); scored beam stress may be optimistic where flexures are "
                               "overlapped by lever bodies")
        return
    r = rn.value
    f = stress_trust_factor(r)
    corrected = raw.value * f
    acc.put("G3.beam_gated_stress_raw_mpa", raw.value, "MPa", raw.fidelity)
    acc.put("G3.stress_trust_factor", f, "factor", rn.fidelity)
    acc.put("G3.corrected_stress_mpa", corrected, "MPa", rn.fidelity)
    acc.notes.append(f"G3 stress trust: beam {raw.value:.1f} MPa x f {f:.3f} (r = {r:.3f}) = {corrected:.1f} MPa "
                     f"corrected; limit {lim.value:.1f} MPa")
    if corrected > lim.value and raw.value <= lim.value:
        acc.fail("G3", "stress_plate_corrected", corrected, lim.value, (lim.value - corrected) / lim.value, (),
                 rn.fidelity,
                 f"beam stress {raw.value:.1f} MPa passes, but the realized plate is {r:.2f}x stiffer than the "
                 f"beam model (flexures shorter than modelled, usually overlapped by lever bodies), so the "
                 f"stress is scaled by {f:.3f} to {corrected:.1f} MPa, above the {lim.value:.1f} MPa limit; "
                 "lengthen the flexures or keep the lever bodies clear of them")


_STANDARD_GRAVITY_M_S2 = 9.80665


def _output_stiffness_input_held(comp_r, req: Requirements) -> float | None:
    """Output stiffness (N/mm) along the motion axis with the INPUT HELD FIXED along its drive axis, from a
    direct beam-model linear solve (1 N on the output body). The input of a reducer is a displacement source
    (a screw), so the payload mode that matters is the one with the input clamped; a free-input mode would
    count the whole chain swinging. Pivot moment springs are included. Raises on a missing node."""
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model  # noqa: PLC0415
    from flexure_designer_gen3.nonlinear_compiler import get_pivot_moment_springs  # noqa: PLC0415
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame  # noqa: PLC0415
    lo = lower_composition_to_model(comp_r)
    onode = lo.output_dof[0]
    inode, idof = lo.input_dof
    if not onode or not inode:
        raise RuntimeError("input or output anchor did not resolve to a model node")
    ai = {"x": 0, "y": 1}[req.axis]
    load = [0.0, 0.0, 0.0]
    load[ai] = 1.0
    res = solve_linear_frame(lo.model, loads={onode: tuple(load)}, fixed_dofs=list(lo.fixed_dofs) + [(inode, idof)],
                             moment_springs=get_pivot_moment_springs(lo.model))
    u = float(res.displacements_mm[res.dof_map[onode][ai]])
    if not math.isfinite(u) or u <= 0.0:
        raise RuntimeError(f"non-positive output compliance {u!r} (mechanism or degenerate solve)")
    return 1.0 / u


def _g5_reducer_payload(acc: _Acc, comp_r, req: Requirements) -> None:
    """Reducer payload resonance with the input held (amendment 16). Reports G5.output_stiffness_input_held_n_per_mm,
    G5.payload_f1_hz and G5.payload_sag_um (sag is reported only: the gravity direction is not specified), and
    gates payload_f1_hz >= min_f1_hz when the spec sets it. Beam model, linear, payload as a point mass on the
    output body (the output body's own mass is not added). Nothing is reported when the spec has no payload and
    no floor."""
    if req.payload_kg is None and req.min_f1_hz is None:
        return
    fid = "beam-linear-isotropic"
    try:
        k = _timed(acc, "G5_payload", _output_stiffness_input_held, comp_r, req)
    except Exception as e:  # noqa: BLE001
        if req.min_f1_hz is not None:
            acc.error("G5.payload_f1", f"raised {type(e).__name__}: {e}", "Hz", fid)
        else:
            acc.notes.append(f"G5 payload resonance unavailable: {type(e).__name__}: {e}")
        return
    acc.put("G5.output_stiffness_input_held_n_per_mm", k, "N/mm", fid)
    m = req.payload_kg if req.payload_kg is not None else 0.5
    if req.payload_kg is None:
        acc.notes.append("G5: payload_kg unset; 0.5 kg payload used for the input-held resonance")
    if req.plate_depth_range_mm is not None:
        # depth is a design variable, so the output platform's own plate mass (rho w h depth) counts too
        rect = _output_body_rect(comp_r)
        depth, _mixed = _flexure_depth_mm(comp_r)
        if rect is not None and depth is not None:
            mp = MATERIALS[req.material_id].density_kg_m3 * 1e-9 * rect[0] * rect[1] * depth
            acc.put("G5.platform_mass_kg_inplane", mp, "kg", fid)
            m += mp
    f1 = acc.put("G5.payload_f1_hz", math.sqrt(k * 1000.0 / m) / (2.0 * math.pi), "Hz", fid)
    acc.put("G5.payload_sag_um", m * _STANDARD_GRAVITY_M_S2 / k * 1000.0, "um", fid)
    if f1 is not None and req.min_f1_hz is not None and f1 < req.min_f1_hz:
        acc.fail("G5", "payload_f1_hz", f1, req.min_f1_hz, (f1 - req.min_f1_hz) / req.min_f1_hz, (), fid,
                 f"with the input held, the output stage is only {k:.4g} N/mm stiff along {req.axis} "
                 f"(payload resonance {f1:.3g} Hz, floor {req.min_f1_hz:g} Hz); tie the output platform "
                 "stiffly to the drive, do not hang it from a compliant guide stage")


def _plate_depth_check(acc: _Acc, comp_r, req: Requirements) -> float | None:
    """Amendment 17: when the spec lets the plate depth vary (``plate_depth_range_mm``), the design's flexures must
    share ONE depth inside the range. Returns that depth (the median when they disagree), or None when the spec does
    not constrain depth or no flexure module exists. Other specs: no check, behaviour unchanged."""
    rng = req.plate_depth_range_mm
    if rng is None:
        return None
    lo, hi = float(rng[0]), float(rng[1])
    depth, mixed = _flexure_depth_mm(comp_r)
    if depth is None:
        acc.error("G1.plate_depth_mm", "the design has no flexure module to carry a plate depth", "mm", "closed-form")
        return None
    acc.put("G1.plate_depth_mm", depth, "mm", "closed-form")
    if mixed:
        vals = sorted({round(float((m.parameters or {}).get("out_of_plane_thickness_mm", 3.0)), 6)
                       for m in comp_r.modules if (m.parameters or {}).get("thickness_mm") is not None
                       or (m.parameters or {}).get("hinge_thickness_mm") is not None})
        acc.fail("G1", "plate_depth_uniform", float(len(vals)), 1.0, -1.0, (), "closed-form",
                 f"the flexure modules carry different out_of_plane_thickness_mm values {vals}; the plate is one "
                 "thickness, so set the same value on every flexure module")
    if depth < lo - 1e-9 or depth > hi + 1e-9:
        lim = lo if depth < lo else hi
        acc.fail("G1", "plate_depth_mm", depth, lim, (depth - lo) / lo if depth < lo else (hi - depth) / hi, (),
                 "closed-form", f"plate depth {depth:g} mm is outside the allowed {lo:g} to {hi:g} mm; set "
                 "out_of_plane_thickness_mm on every flexure module inside that range")
    return depth


_OOP_FID = "beam-linear-isotropic"     # 3D beam frame with Timoshenko shear, rigid payload (see oop_payload)
_OOP_HINT_AXIS = {"uz": "z translation (the stage bobbing on its blades)",
                  "rx": "rocking about the x axis (resisted by flexures spread apart in y)",
                  "ry": "rocking about the y axis (resisted by flexures spread apart in x)"}


def _g5_oop_payload(acc: _Acc, comp_r, req: Requirements, depth: float | None = None) -> None:
    """Out-of-plane payload gate (amendment 17), input held, mounts grounded: lowest out-of-plane mode of the
    payload (rigid cylinder with its CG above the plate face) on the beam model's 3D stiffness of the output
    platform, gated against ``min_f1_hz``. See ``oop_payload`` for the model and what it leaves out."""
    if req.payload_cg_above_face_mm is None:
        return
    from flexure_designer_gen3.builder.design_bench import oop_payload as _op  # noqa: PLC0415
    if depth is None:
        depth, _mixed = _flexure_depth_mm(comp_r)
    if depth is None:
        acc.error("G5.oop_f1_hz", "no flexure module to take a plate depth from", "Hz", _OOP_FID)
        return
    try:
        rect = _output_body_rect(comp_r)
        kw = dict(payload_kg=req.payload_kg, cg_above_face_mm=req.payload_cg_above_face_mm,
                  diameter_mm=req.payload_diameter_mm, length_mm=req.payload_length_mm, axis=req.axis,
                  depth_mm=float(depth), density_kg_m3=MATERIALS[req.material_id].density_kg_m3, platform_rect=rect)
        off = float(req.payload_cg_along_axis_mm or 0.0)
        signs = (0.0,) if off == 0.0 else (off, -off)       # the benchmark does not know which end faces the sample
        runs = [(sg, _timed(acc, "G5_oop", _op.oop_payload_modes, comp_r, cg_along_axis_mm=sg, **kw),
                 _timed(acc, "G5_oop", _op.oop_payload_modes, comp_r, hold_input_all=True, cg_along_axis_mm=sg, **kw))
                for sg in signs]
    except Exception as e:  # noqa: BLE001
        acc.error("G5.oop_f1_hz", f"raised {type(e).__name__}: {e}", "Hz", _OOP_FID)
        return

    def _lowest(r):
        return next((m["hz"] for m in r.modes if m["oop_energy_frac"] > 0.5), math.inf)
    _sg, res, res_held = min(runs, key=lambda t: _lowest(t[1]))      # gate on the lower-frequency sign
    if len(runs) == 2:
        for (sg, r, _h), tag in zip(runs, ("plus", "minus")):
            f = _lowest(r)
            if math.isfinite(f):
                acc.put(f"G5.oop_f1_hz_cg_{tag}", f, "Hz", _OOP_FID)
    oop_modes = [m for m in res.modes if m["oop_energy_frac"] > 0.5]
    if not oop_modes:
        acc.error("G5.oop_f1_hz", "no out-of-plane mode found", "Hz", _OOP_FID)
        return
    low = oop_modes[0]
    f1 = acc.put("G5.oop_f1_hz", low["hz"], "Hz", _OOP_FID)
    if len(oop_modes) > 1:
        acc.put("G5.oop_f2_hz", oop_modes[1]["hz"], "Hz", _OOP_FID)
    acc.put("G5.oop_k_z_n_per_mm", res.k_centre["z"], "N/mm", _OOP_FID)
    acc.put("G5.oop_k_rx_nmm_per_rad", res.k_centre["rx"], "N mm/rad", _OOP_FID)
    acc.put("G5.oop_k_ry_nmm_per_rad", res.k_centre["ry"], "N mm/rad", _OOP_FID)
    for nm in ("uz", "rx", "ry"):
        acc.put(f"G5.oop_mode_share_{nm}", low["shares"][nm], "frac", _OOP_FID)
    acc.put("G5.platform_mass_kg", res.platform_mass_kg, "kg", _OOP_FID)
    held = min((h for h in (_lowest(r[2]) for r in runs) if math.isfinite(h)), default=None)
    if held is not None:
        acc.gate_inputs["G5.oop_f1_hz_input_fully_held"] = Num(held, "Hz", _OOP_FID)    # report only
    dom = low["dominant"]
    acc.notes.append(
        f"G5 out-of-plane: lowest mode {low['hz']:.4g} Hz, {_OOP_HINT_AXIS.get(dom, dom)}; platform-centre stiffness "
        f"z {res.k_centre['z']:.4g} N/mm, rx {res.k_centre['rx']:.4g}, ry {res.k_centre['ry']:.4g} N mm/rad; plate "
        f"{depth:g} mm deep, payload CG {res.r_node_to_cg[2]:.4g} mm above the mid-plane, platform own mass "
        f"{res.platform_mass_kg * 1e3:.4g} g; input fully held would read {held if held is None else round(held, 4)} Hz")
    if f1 is not None and req.min_f1_hz is not None and f1 < req.min_f1_hz:
        acc.fail("G5", "oop_f1_hz", f1, req.min_f1_hz, (f1 - req.min_f1_hz) / req.min_f1_hz, (), _OOP_FID,
                 f"with the input held the {req.payload_kg:g} kg payload (CG {req.payload_cg_above_face_mm:g} mm above "
                 f"the plate face) has an out-of-plane mode at {f1:.3g} Hz, floor {req.min_f1_hz:g} Hz: "
                 f"{_OOP_HINT_AXIS.get(dom, dom)}; platform-centre stiffness z {res.k_centre['z']:.4g} N/mm, rx "
                 f"{res.k_centre['rx']:.4g}, ry {res.k_centre['ry']:.4g} N mm/rad. Out-of-plane stiffness goes with "
                 f"plate depth cubed (now {depth:g} mm, allowed up to "
                 f"{(req.plate_depth_range_mm or (0, depth))[1]:g}) while the platform mass goes with depth; "
                 "widen the spacing of the flexures across the rocking axis, shorten the flexures that carry "
                 "the platform, or use a deeper plate")


def _tolerance_info(acc: _Acc, comp_r, req: Requirements) -> None:
    """Informational, never gated (amendment 17): the beam-model reduction ratio with every flexure thickness
    +10 um and -10 um (a uniform wire-offset error), stroke-matched. Reducer specs, full tier only."""
    if req.kinematic_class != "reducer":
        return
    from flexure_designer_gen3.builder.audit import audit_composition  # noqa: PLC0415
    from flexure_designer_gen3.builder.manufacturability_gate import _FLEXURE_THICKNESS_KEYS  # noqa: PLC0415
    for tag, d in (("plus10um", 0.010), ("minus10um", -0.010)):
        key = f"G2.beam_ratio_wire_{tag}"
        try:
            mods = []
            for m in comp_r.modules:
                p = dict(m.parameters or {})
                for k in _FLEXURE_THICKNESS_KEYS:
                    if k in p and "out_of_plane" not in k and _real(p[k]) is not None:
                        p[k] = round(float(p[k]) + d, 6)
                mods.append(dataclasses.replace(m, parameters=p))
            a = _timed(acc, "info_tol", audit_composition, dataclasses.replace(comp_r, modules=tuple(mods)),
                       match_stroke=True)
            r = _real(getattr(a, "coupled_signed_ratio", None))
            if r is None:
                raise RuntimeError("no finite coupled ratio")
            acc.gate_inputs[key] = Num(r, "ratio", f"beam-coupled-CR(n_seg={_n_seg(comp_r)})")
        except Exception as e:  # noqa: BLE001
            acc.notes.append(f"{key} unavailable: {type(e).__name__}: {e}")


def _frame_held_info(acc: _Acc, comp_r, req: Requirements) -> None:
    """Informational, never gated: the realized plate ratio with the frame rim held instead of the mount discs
    (``verify_realized(ground="frame_held")``; the discs fix the frame at the flexure roots and read optimistic,
    docs/experiments/2026-11-12-compliant-body-beam-model.md). Only for specs that score a realized ratio, and
    only when the scored realized ratio was measured. Unavailable (fail-closed verdict, exception) -> the key is
    omitted and a note carries the reason; it never adds an error, a failure or a graded metric."""
    if "G2.realized_ratio_in_over_out" not in acc.gate_inputs or not req.ratio_in_over_out:
        return
    key = "G2.realized_ratio_frame_held"
    try:
        # the graded entry point is called directly (not through rf.verify_realized) so this extra, informational
        # solve is not counted by anything that wraps the scored verify_realized calls
        from flexure_designer_gen3.builder.realized_mesh import FlexureMeshSpec, verify_realized_graded  # noqa: PLC0415
        n = _MESH_LEVELS[1]
        v = _timed(acc, "info_frame_held", verify_realized_graded, comp_r, req.process,
                   spec=FlexureMeshSpec(elements_across=n), fixed_area=req.envelope_wh_mm is not None,
                   ground="frame_held")
        r = _signed_ratio(v)
        if r is None:
            raise RuntimeError(f"no finite ratio (reason {getattr(v, 'reason', None)!r})")
        acc.gate_inputs[key] = Num(r, "ratio_in_over_out", _mesh_fid(n))   # label set is closed; the ground mode is in the key name
    except Exception as e:  # noqa: BLE001
        acc.notes.append(f"{key} unavailable: {type(e).__name__}: {e}")


def _g5(acc: _Acc, comp_r, req: Requirements) -> None:
    if req.kinematic_class == "reducer":
        _g5_reducer_payload(acc, comp_r, req)      # input held; a free-input mode is not meaningful for a reducer
        _g5_oop_payload(acc, comp_r, req)
    elif req.min_f1_hz is not None:
        from flexure_designer_gen3.builder.dynamics_fatigue import resonance_hz  # noqa: PLC0415
        kw = {"density_kg_m3": MATERIALS[req.material_id].density_kg_m3}
        if req.payload_kg is not None:
            kw["payload_kg"] = req.payload_kg
        else:
            acc.notes.append("G5: payload_kg unset; resonance_hz default payload (0.5 kg) used")
        try:
            f1 = _timed(acc, "G5", resonance_hz, comp_r, **kw)
        except Exception as e:  # noqa: BLE001
            acc.error("G5.resonance_hz", f"raised {type(e).__name__}: {e}", "Hz", "linear-fe-lumped-mass")
            f1 = None
        else:
            f1 = acc.put("G5.f1_hz", f1, "Hz", "linear-fe-lumped-mass")
        if f1 is not None and f1 < req.min_f1_hz:
            acc.fail("G5", "f1_hz", f1, req.min_f1_hz, (f1 - req.min_f1_hz) / req.min_f1_hz, (),
                     "linear-fe-lumped-mass", "first natural frequency below the floor; stiffen the travel "
                     "axis or reduce moving mass/payload")
    if req.stiffness_floors or req.kinematic_class == "guide":
        _stiffness(acc, comp_r, req)


# Out-of-plane axes are REPORTED with their fidelity label but never gated (Q-STIFFMAP-1).
_GATED_STIFF_AXES = ("x", "y", "rz")


def _stiffness(acc: _Acc, comp_r, req: Requirements) -> None:
    from flexure_designer_gen3.builder.stiffness_map import stiffness_map  # noqa: PLC0415
    fid = "beam-linear-isotropic"
    try:
        sm = _timed(acc, "G5", stiffness_map, comp_r, reference="output", travel_axis=req.axis)
    except Exception as e:  # noqa: BLE001
        if req.stiffness_floors:
            acc.error("G5.stiffness_map", f"raised {type(e).__name__}: {e}", fid=fid)
        else:
            acc.notes.append(f"stiffness report unavailable: {type(e).__name__}: {e}")
        return
    kt = _real(sm.k.get(req.axis))
    L = req.stiffness_ref_length_mm
    # raw rotational k is N*mm/rad; k_rot/k_travel has units mm^2, so rz is made dimensionless with L_ref.
    ratios: dict[str, tuple[float | None, str]] = {}
    for ax in ("x", "y", "z"):
        if ax != req.axis:
            ratios[ax] = (_real(sm.ratio_to_travel.get(ax)), "k_ratio")
    for ax in ("rx", "ry", "rz"):
        kax = _real(sm.k.get(ax))
        raw = kax / kt if (kax is not None and kt) else None
        if ax == "rz" and L is not None:
            ratios[ax] = (raw / (L * L) if raw is not None else None, "k_ratio")
        else:
            ratios[ax] = (raw, "mm^2")
    for ax, (ratio, unit) in ratios.items():
        gated_floor = req.stiffness_floors.get(ax) if ax in _GATED_STIFF_AXES else None
        if ax in req.stiffness_floors and ax not in _GATED_STIFF_AXES:
            acc.notes.append(f"stiffness floor on {ax!r} is reported, not gated (Q-STIFFMAP-1)")
        if ax in req.stiffness_floors or req.kinematic_class == "guide":
            if gated_floor is not None:
                ratio = acc.put(f"G5.k_{ax}_over_k_{req.axis}", ratio, unit, fid)
            else:
                acc.gate_inputs[f"G5.k_{ax}_over_k_{req.axis}"] = Num(ratio, unit, fid)  # report only
        if gated_floor is not None and ratio is not None and ratio < gated_floor:
            what = "k_rz/(k_%s*L_ref^2)" % req.axis if ax == "rz" else f"k_{ax}/k_{req.axis}"
            acc.fail("G5", what, ratio, gated_floor, (ratio - gated_floor) / gated_floor, (), fid,
                     f"stiffness along {ax} is only {ratio:.3g}x the travel-axis stiffness (need >= "
                     f"{gated_floor:g}); this behaves like a spring, not a guide - add constraint along {ax}")


def _parasitics(acc: _Acc, comp_r, req: Requirements) -> None:
    """Cross-axis translation + stage rotation of the output at RATED stroke (beam-coupled CR).
    Always reported for guides; gated when declared. Read from the audit's STROKE-MATCHED solve (the
    same solve the stress comes from), never from a separate force-controlled solve."""
    gated = req.cross_translation_max_frac is not None or req.parasitic_rotation_max_rad is not None
    if not gated and req.kinematic_class != "guide":
        return
    fid = f"beam-coupled-CR(n_seg={_n_seg(comp_r)})"
    try:
        disp = getattr(acc.audit, "coupled_output_displacement_mm", None)
        if disp is None:
            raise RuntimeError("stroke-matched audit did not report the output displacement")
        ux, uy, th = (float(v) for v in disp)
        if not all(math.isfinite(v) for v in (ux, uy, th)):
            raise RuntimeError("non-finite output displacement in the stroke-matched audit")
        along, cross = (uy, ux) if req.axis == "y" else (ux, uy)
    except Exception as e:  # noqa: BLE001
        if gated:
            acc.error("G2.parasitics", f"raised {type(e).__name__}: {e}", fid=fid)
        else:
            acc.notes.append(f"parasitic report unavailable: {type(e).__name__}: {e}")
        return
    if abs(along) < 1e-12:
        acc.error("G2.cross_translation_frac", "no output travel at rated stroke", fid=fid)
        return
    frac = acc.put("G2.cross_translation_frac", abs(cross) / abs(along), "frac", fid)
    acc.put("G2.cross_translation_mm", abs(cross), "mm", fid)
    rot = acc.put("G2.output_rotation_rad", abs(th), "rad", fid)
    if req.cross_translation_max_frac is not None and frac is not None and frac > req.cross_translation_max_frac:
        lim = req.cross_translation_max_frac
        acc.fail("G2", "cross_translation_frac", frac, lim, (lim - frac) / lim, (), fid,
                 f"output moves {abs(cross):.4g} mm sideways over {abs(along):.4g} mm travel (arc/foreshortening); "
                 "use a symmetric or compound parallelogram so the cross-axis shifts cancel")
    if req.parasitic_rotation_max_rad is not None and rot is not None and rot > req.parasitic_rotation_max_rad:
        lim = req.parasitic_rotation_max_rad
        acc.fail("G2", "output_rotation_rad", rot, lim, (lim - rot) / lim, (), fid,
                 f"output stage rotates {rot * 1e3:.3g} mrad at rated stroke; a guide must hold rotation - "
                 "use two parallel blades per side (parallelogram) rather than a single cantilever")


def _graded(acc: _Acc, comp_r, req: Requirements) -> None:
    gi = acc.gate_inputs
    if "G2.realized_ratio_in_over_out" in gi and req.ratio_in_over_out:
        r = gi["G2.realized_ratio_in_over_out"]
        acc.graded["ratio_error"] = Num(abs(r.value - req.ratio_in_over_out) / abs(req.ratio_in_over_out),
                                        "frac", r.fidelity)
    if "G2.realized_parasitic_ratio" in gi:
        p = gi["G2.realized_parasitic_ratio"]
        acc.graded["parasitic"] = Num(p.value, p.unit, p.fidelity)
        fs = gi.get("G2.finite_stroke_parasitic")
        if fs is not None and fs.value is not None and fs.value > p.value:
            acc.graded["parasitic"] = Num(fs.value, fs.unit, fs.fidelity)
            acc.notes.append("graded parasitic = finite-stroke (nonlinear, arc error) reading; it exceeds "
                             "the realized small-signal reading")
        else:
            acc.notes.append("graded parasitic = realized small-signal reading (finite-stroke reading "
                             "not larger)")
    if "G3.max_combined_mpa" in gi:
        c = gi.get("G3.corrected_stress_mpa", gi.get("G3.gated_stress_mpa", gi["G3.max_combined_mpa"]))
        lim = gi["G3.stress_limit_mpa"]
        acc.graded["stress_margin"] = Num((lim.value - c.value) / lim.value, "frac", c.fidelity)
    for k in ("G2.cross_translation_frac", "G2.output_rotation_rad"):
        if k in gi:
            acc.graded[k[3:]] = Num(gi[k].value, gi[k].unit, gi[k].fidelity)
    for k, n in gi.items():
        if k.startswith("G5.k_"):
            acc.graded["stiffness_" + k[3:]] = Num(n.value, n.unit, n.fidelity)
        if k in ("G5.f1_hz", "G5.payload_f1_hz") and req.min_f1_hz is not None:
            acc.graded["resonance"] = Num(n.value, n.unit, n.fidelity)
    try:
        from flexure_designer_gen3.builder.render_members import render_members  # noqa: PLC0415
        u = render_members(comp_r).union
        minx, miny, maxx, maxy = u.bounds
        acc.graded["footprint"] = Num((maxx - minx) * (maxy - miny), "mm2", "gate-geometry")
    except Exception as e:  # noqa: BLE001
        acc.notes.append(f"graded footprint unavailable: {type(e).__name__}")


def _finish(req: Requirements, tier: str, acc: _Acc, t0: float) -> DesignScorecard:
    if acc.errors:
        verdict = "error"
    elif acc.fails:
        verdict = "fail"
    elif tier == "fast":
        verdict = "unjudgeable"
    else:
        verdict = "pass"
    notes = list(acc.notes) + [f"error: {e}" for e in acc.errors]
    notes += [f"wall_s:{g}={s:.2f}" for g, s in acc.walls.items()]
    notes.append(f"wall_s:total={time.perf_counter() - t0:.2f}")
    if tier == "fast":
        notes.append("fast tier: cheap geometry + beam audit only (G2 realized FEA, G5 not run)"
                     if req.kinematic_class != "reducer" else
                     "fast tier: cheap geometry + beam audit + ONE realized solve at 8 across for the ratio "
                     "(reported, not convergence-checked; G5 not run except the beam-only input-held payload resonances, in plane and out of plane)")
    return DesignScorecard(req.spec_id, tier, verdict, acc.gate_inputs, tuple(acc.diags),
                           acc.graded if verdict == "pass" else {}, tuple(acc.not_checked), tuple(notes))


def evaluate(comp, requirements: Requirements, *, tier: str = "full") -> DesignScorecard:
    """Judge ``comp`` against ``requirements``. Never raises, never passes without a full-tier,
    fully-measured, all-gates-clear run. Classes other than guide/reducer -> ``unjudgeable``."""
    t0 = time.perf_counter()
    req = requirements
    if tier not in ("fast", "full"):
        raise ValueError(f"unknown tier {tier!r}; expected 'fast' or 'full'")
    acc = _Acc()
    if req.kinematic_class not in JUDGED_CLASSES or req.axis == "theta":
        why = (f"kinematic class {req.kinematic_class!r}" if req.kinematic_class not in JUDGED_CLASSES
               else "rotary (theta) guide/reducer")
        acc.info("G2", "validator_implemented", 0.0, 1.0, "closed-form",
                 f"no validator implemented yet for {why}; design cannot be judged (never pass)")
        return DesignScorecard(req.spec_id, tier, "unjudgeable", {}, tuple(acc.diags), {}, (),
                               (f"no validator implemented yet for {why}",))
    try:
        from flexure_designer_gen3.builder.composition import Composition  # noqa: PLC0415
        if not isinstance(comp, Composition):
            acc.error("G0.composition", f"expected Composition, got {type(comp).__name__}")
            return _finish(req, tier, acc, t0)
        comp_r = _at_rated_stroke(comp, req, acc)
        _axis_check(acc, comp_r, req)
        _platform_check(acc, comp_r, req)
        _plate_depth_check(acc, comp_r, req)
        g0_ok = _g0_g3(acc, comp_r, req)
        (_g1_full if tier == "full" else _g1_fast)(acc, comp_r, req)
        if tier == "fast" and g0_ok and req.kinematic_class == "reducer":
            _g2_reducer_fast(acc, comp_r, req)
            _g5_reducer_payload(acc, comp_r, req)       # beam-only linear solve, cheap, so the fast tier has it
            _g5_oop_payload(acc, comp_r, req)           # beam-only 3D solve, cheap
            _realized_vs_beam_stiffness(acc, comp_r, req)
            _apply_stress_trust(acc, req)
        elif tier == "fast" and g0_ok:
            acc.notes.append("fast tier: stress trust factor not applied (no realized solve in this tier); "
                             "the scored beam stress is uncorrected")
        if tier == "full":
            if g0_ok:
                _g2_g4_realized(acc, comp_r, req)
            else:
                acc.info("G2", "gate_skipped", 0.0, 0.0, "closed-form",
                         "realized FEA (15-50 s) skipped because G0 failed or errored; fix G0 first")
            if g0_ok:
                _parasitics(acc, comp_r, req)
            _g5(acc, comp_r, req)
            _realized_vs_beam_stiffness(acc, comp_r, req)
            _apply_stress_trust(acc, req)
            if g0_ok:
                _tolerance_info(acc, comp_r, req)        # informational; reducers, full tier only
                _frame_held_info(acc, comp_r, req)       # informational; specs that score a realized ratio
            if not acc.errors and not acc.fails:
                _graded(acc, comp_r, req)
    except Exception as e:  # noqa: BLE001  fail closed on any unexpected evaluator bug
        acc.error("evaluate", f"unexpected {type(e).__name__}: {e}")
    return _finish(req, tier, acc, t0)
