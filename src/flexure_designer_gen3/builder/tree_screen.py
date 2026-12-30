"""Cheap screen harness for composition trees — P2 of the generative composition search.

This module is the second tier of the three-tier pipeline (spec §3):
  1. Proposer (LLM) — generates candidate trees
  2. Cheap screen (this module) — milliseconds/candidate, kills obviously bad trees
  3. Verify (nonlinear FE) — truth model for survivors

Pipeline for each tree (gates in cheap-first order):
  expand_tree → lower_composition_to_model → solve_linear_frame
    → precision metrics (ratio, parasitic_frac, tilt, signed_output)
    → compute_buckling_load_factor
    → gate checks (ALL evaluated that are computable; all failures recorded)

Expansion/lowering/solve exceptions are caught: verdict="kill", reason recorded.
Failed trees are data — always persisted in artifacts_dir when provided.

Spec reference: docs/superpowers/specs/2026-06-09-generative-composition-search-design.md §3 §5 Q-GCS-2

Dual-drive extension (T3, 2026-06-11):
  screen_dual_drive(tree, dual_spec) → DualScreenRecord
  Parallel to screen_tree; mirrors the same fail-closed policy (§6-T3).
  Spec reference: docs/superpowers/specs/2026-06-11-dual-actuator-drive-mode-design.md §6-T3
"""
from __future__ import annotations

from flexure_designer._json_strict import dumps_strict
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from flexure_designer_gen3.builder._json_strict import sanitize
from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.precision import precision_report
from flexure_designer_gen3.builder.tree import Leaf, Node, tree_to_dict
from flexure_designer_gen3.buckling import compute_buckling_load_factor
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec


# ---------------------------------------------------------------------------
# ScreenSpec
# ---------------------------------------------------------------------------


@dataclass
class ScreenSpec:
    """Gate thresholds for the cheap screen.

    All gates are optional / have generous defaults — the screen prunes,
    the verify tier judges.

    Parameters
    ----------
    target_ratio
        Expected |input_on_axis / output_on_axis|.  None = don't gate on ratio.
    ratio_rel_tol
        Relative tolerance around target_ratio: passes when
        |ratio - target| / target <= ratio_rel_tol.  Default 0.5 (very generous).
    expected_sign
        "same"     → output moves in the same direction as the input.
        "opposite" → output moves in the opposite direction.
        None       → skip sign gate.
        The sign is inferred from the sign of the output displacement at the
        unit-load linear solve (positive = same direction as the applied load).
    max_parasitic_frac
        Upper limit on |out_off_axis / out_on_axis|.  Default 0.05 (5%).
    max_tilt_rad_per_mm
        Upper limit on |out_theta / out_on_axis| in rad/mm.  Default 1e-3.
    min_buckling_load_factor
        Kills trees whose linearized buckling load factor is below this value.
        Only a verified tension-dominated spectrum passes without a load factor
        per Q-GCS-2.  Default 4.0.
    check_envelope
        If True and envelope_budget is provided, every ModuleInstance position
        and every Anchor of the expanded Composition is checked against
        [0, budget.width_mm] × [0, budget.height_mm] with a 0.01 mm tolerance.
        Any point outside that region kills the tree with
        "envelope_violation: <detail>".
        Default True (active when a budget is supplied; silently skipped when
        envelope_budget is None, because the expanded Composition's auto-sized
        envelope always contains its own coordinates).
    envelope_budget
        The user's plate-envelope constraint (mm).  None = don't gate on envelope.
        When provided and check_envelope=True, every module origin and anchor
        coordinate must lie within [0, width_mm] × [0, height_mm].
        Typical use: set this to the available plate/stage footprint so the
        search discards trees that would not fit.
    max_footprint_mm2
        Upper limit on the bounding-box area of the composition outline (mm²).
        None = don't gate on footprint.
        When set and footprint_mm2 is computable and exceeds it, the tree is
        killed with reason "footprint_kill: footprint=<v> max=<m>".
        When set but footprint_mm2 is NOT computable (outline call failed or
        returned empty), the tree is killed with reason "footprint_unavailable"
        (fail-closed — consistent with the other always-active gates).
    dual_spec
        Optional :class:`~flexure_designer_gen3.builder.dual_drive.DualDriveSpec`
        for 2-DOF tip/tilt-piston screening.  When not None, the single-drive
        gates run first (unchanged); if they pass, ``screen_dual_drive(tree,
        dual_spec)`` is called and a dual kill appends its reasons to the record.
        None (default) = exact current single-drive-only behavior.
    min_first_mode_clamped_hz
        Optional clamped-input first-mode floor (Hz).  When set, the composition
        is expanded (reusing the same Composition already built in the cheap
        screen) and ``first_mode_hz(comp, clamp_input=True, payload_kg=payload_kg)``
        is called.  The tree is killed with reason
        ``"first_mode_clamped_below_floor: <value> < <floor>"`` if the first mode
        is below this value.  If the modal computation fails or returns no modes,
        the tree is killed with reason ``"first_mode_unavailable"`` (fail-closed).
        Placed after all other gates so the eigensolve (the most expensive cheap
        step) only runs on trees that survive the algebraic screens.
        None (default) = no modal gate (no eigensolve, no cost).
    payload_kg
        Payload mass in kg used for the clamped F1 gate (attached at the output
        node as a concentrated mass — e.g. the WLI head).  Ignored when
        min_first_mode_clamped_hz is None.  Default 0.5 kg.
    """

    target_ratio: float | None = None
    ratio_rel_tol: float = 0.5
    expected_sign: Literal["same", "opposite"] | None = None
    max_parasitic_frac: float = 0.05
    max_tilt_rad_per_mm: float = 1e-3
    min_buckling_load_factor: float = 4.0
    check_envelope: bool = True
    envelope_budget: EnvelopeRect | None = None
    max_footprint_mm2: float | None = None
    dual_spec: "DualDriveSpec | None" = None
    min_first_mode_clamped_hz: float | None = None
    payload_kg: float = 0.5


# ---------------------------------------------------------------------------
# ScreenRecord
# ---------------------------------------------------------------------------


@dataclass
class ScreenRecord:
    """Result of screening one tree.

    Attributes
    ----------
    tree_dict
        JSON-compatible dict from tree_to_dict(tree).  Persisted as-is.
    verdict
        "pass" if all applicable gates cleared, "kill" otherwise.
    kill_reasons
        List of ALL failed gate descriptions.  Empty on a passing tree.
        Possible entries:
          "expand_failed: <msg>"
          "lower_failed: <msg>"
          "solve_failed: <msg>"
          "ratio_unavailable"     — target_ratio set but metric not computable
          "ratio_kill: ratio=<v> target=<t> rel_err=<e>"
          "sign_unavailable"      — expected_sign set but metric not computable
          "sign_kill: expected=<s> got=<s>"
          "parasitic_unavailable" — parasitic gate always active; metric not computable
          "parasitic_kill: parasitic_frac=<v> max=<m>"
          "tilt_unavailable"      — tilt gate always active; metric not computable
          "tilt_kill: tilt_rad_per_mm=<v> max=<m>"
          "buckling_kill: load_factor=<v> min=<m>"
          "envelope_violation: <detail>"
          "footprint_kill: footprint=<v> max=<m>"  — max_footprint_mm2 set and exceeded
          "footprint_unavailable" — max_footprint_mm2 set but footprint not computable
          "fold_collision: overlap=<v>mm2 depth=<d>" — folded subtree overlaps outer (area>0.5mm²)
          "fold_clearance: min_gap=<v>mm depth=<d>"  — folded subtree too close to outer (<1.0mm)
          "fold_check_failed: <msg>"                  — fold clearance check itself raised
          "dual_mode_unavailable: not a mirrored composition" — dual_spec set but not mirrored
          "tilt_under_common_kill: …"  etc.   — dual gate failures (forwarded from DualScreenRecord)
          "first_mode_clamped_below_floor: <v> Hz < <floor> Hz" — F1 gate
          "first_mode_unavailable"             — modal compute failed (fail-closed)
    ratio
        Measured |input / output| ratio.  None if solve failed.
    signed_output
        Sign of the output displacement relative to applied load.
        "same" if output moved in the same direction as load,
        "opposite" if inverted, None if not computable.
    parasitic_frac
        |out_off_axis / out_on_axis|.  None if not computable.
    tilt_rad_per_mm
        |out_theta / out_on_axis| in rad/mm.  None if not computable.
    buckling_load_factor
        Smallest positive real eigenvalue λ (structure buckles at λ × load).
        None means no root or unavailable. See kill reasons.
    solve_ok
        True if expand + lower + linear solve all succeeded.
    footprint_mm2
        Bounding-box area of the composition outline in mm².
        None if the outline call failed or returned an empty geometry.
    material_mm2
        Union area of the composition outline (material cross-section) in mm².
        None if the outline call failed or returned an empty geometry.
        Always ≤ footprint_mm2 when both are available.
    """

    tree_dict: dict
    verdict: Literal["pass", "kill"]
    kill_reasons: list[str]
    ratio: float | None = None
    signed_output: Literal["same", "opposite"] | None = None
    parasitic_frac: float | None = None
    tilt_rad_per_mm: float | None = None
    buckling_load_factor: float | None = None
    solve_ok: bool = False
    footprint_mm2: float | None = None
    material_mm2: float | None = None
    notes: list[str] = field(default_factory=list)
    """Non-fatal informational notes (do not affect verdict).

    Example: when spec.dual_spec is set, the single-drive tilt and parasitic
    gates are skipped and this field records:
      "single-drive tilt/parasitic gates deferred to dual gates (dual_spec set)"
    """

    def to_dict(self) -> dict:
        """Serialize to a JSON-compatible dict."""
        return {
            "tree": self.tree_dict,
            "verdict": self.verdict,
            "kill_reasons": self.kill_reasons,
            "ratio": self.ratio,
            "signed_output": self.signed_output,
            "parasitic_frac": self.parasitic_frac,
            "tilt_rad_per_mm": self.tilt_rad_per_mm,
            "buckling_load_factor": self.buckling_load_factor,
            "solve_ok": self.solve_ok,
            "footprint_mm2": self.footprint_mm2,
            "material_mm2": self.material_mm2,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# Envelope helper
# ---------------------------------------------------------------------------

_ENVELOPE_TOL_MM: float = 0.01  # floating-point slop tolerance (mm)


def _check_envelope(
    comp: Composition,
    budget: EnvelopeRect,
) -> list[str]:
    """Return a list of envelope_violation kill reasons (empty = passes).

    Checks every ModuleInstance origin (x_mm, y_mm) and every Anchor
    coordinate against [0, budget.width_mm] × [0, budget.height_mm] with
    a tolerance of _ENVELOPE_TOL_MM.

    Semantics
    ---------
    The v1 check uses the module/anchor *origin* coordinates, not a
    full per-blade footprint.  This is deliberately conservative (origins
    are sufficient for the cheap screen; refined-fidelity spatial overlap
    is a verify-tier concern).  The check mirrors the fabrication.py logic
    that treats the envelope as origin-anchored at (0, 0).

    No richer per-module footprint helper (e.g. the Shapely-based
    composition_outline in export.py) is reused here because:
      - that helper requires Shapely and is ms-range slow per call;
      - origin coordinates already bound the mechanism extent well enough
        for a cheap kill gate;
      - fabrication.py itself treats the envelope as [0, w] × [0, h] with
        the same origin assumption (see _frame_outer).
    """
    w = budget.width_mm
    h = budget.height_mm
    tol = _ENVELOPE_TOL_MM
    reasons: list[str] = []

    for m in comp.modules:
        if m.x_mm < -tol or m.x_mm > w + tol or m.y_mm < -tol or m.y_mm > h + tol:
            reasons.append(
                f"envelope_violation: module {m.instance_id!r} origin "
                f"({m.x_mm:.4g}, {m.y_mm:.4g}) mm outside budget "
                f"{w:.4g}×{h:.4g} mm"
            )

    for a in comp.anchors:
        if a.x_mm < -tol or a.x_mm > w + tol or a.y_mm < -tol or a.y_mm > h + tol:
            reasons.append(
                f"envelope_violation: anchor {a.id!r} ({a.role}) "
                f"({a.x_mm:.4g}, {a.y_mm:.4g}) mm outside budget "
                f"{w:.4g}×{h:.4g} mm"
            )

    # Geometry-extent check (added 2026-06-14, proposer-gym Q-GYM-1 point 1).
    # Origins + anchors alone MISS members whose geometry extends past the budget
    # while their origin sits inside — e.g. a mirrored lever ARM. That gap let
    # ~231 mm-wide mirrored mechanisms pass the screen but fail the verify audit
    # envelope, so the proposer never got an envelope signal during the rounds.
    # Bounding the actual outline closes it. Only runs when a budget is set
    # (most goals don't set one), so blast radius is small; outline failures
    # fall back to the origin/anchor check.
    try:
        from flexure_designer_gen3.builder.export import composition_outline  # noqa: PLC0415

        geom = composition_outline(comp)
        if geom is not None and not geom.is_empty:
            minx, miny, maxx, maxy = geom.bounds
            if minx < -tol or miny < -tol or maxx > w + tol or maxy > h + tol:
                reasons.append(
                    f"envelope_violation: geometry extent "
                    f"[{minx:.4g}, {miny:.4g}]–[{maxx:.4g}, {maxy:.4g}] mm "
                    f"outside budget {w:.4g}×{h:.4g} mm (a member's footprint, "
                    f"e.g. a mirrored lever arm, pokes out)"
                )
    except Exception:
        pass  # outline unavailable → origin/anchor check stands

    return reasons


# ---------------------------------------------------------------------------
# Fold clearance gate — active only when any Node has fold_deg != 0
# ---------------------------------------------------------------------------


def _module_outline_polygon(comp: "Composition", mi):
    """Return a shapely Polygon union for a single ModuleInstance, or None on failure.

    Reuses the same per-module geometry call as composition_outline() in export.py
    (same MODULE_REGISTRY + geometry_model path) so outline shapes are byte-identical.
    """
    import inspect

    from shapely.geometry import Polygon as _Polygon
    from shapely.ops import unary_union as _unary_union

    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model

    if mi.module_id not in MODULE_REGISTRY:
        return None
    entry = MODULE_REGISTRY[mi.module_id]
    gfn = resolve_model(entry.geometry_model)
    rotation = getattr(mi, "rotation_deg", 0.0)
    try:
        kwargs: dict = {"rotation_deg": rotation}
        if "mirror_x" in inspect.signature(gfn).parameters:
            kwargs["mirror_x"] = bool(getattr(mi, "mirror_x", False))
        polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm, **kwargs)
    except TypeError:
        try:
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm)
        except TypeError:
            polys = gfn(mi.parameters or {}, mi.x_mm, mi.y_mm)
    except Exception:
        return None

    rings = polys.get("outline", [])
    ps = []
    for ring in rings:
        if len(ring) < 3:
            continue
        try:
            p = _Polygon(list(ring))
            if p.is_valid and not p.is_empty:
                ps.append(p)
        except Exception:
            continue
    if not ps:
        return None
    return _unary_union(ps)


def _fold_clearance_issues(
    tree: "Leaf | Node",
    comp: "Composition",
) -> list[str]:
    """Return fold clearance kill reasons for any folded node in the tree.

    Active only when the tree contains at least one Node with fold_deg != 0.
    Zero added cost for trees with no folded nodes (early exit).

    For each folded node at nesting depth d:
      - inner-side modules: instance_ids starting with "in_" * (d+1)
      - outer-side modules: instance_ids starting with "in_" * d but NOT "in_" * (d+1)
      - coupler module at that level: id = "in_" * d + "coupler" — excluded from both sides
      - builds shapely unions of each side's module outlines
      - subtracts a disc around the coupler centroid (radius = coupler length + 6.0 mm)
        from both unions to allow legitimate approach at the junction
      - kill conditions:
          overlap area > 0.5 mm²  → "fold_collision: overlap=<a:.1f>mm2 depth=<d>"
          distance < 1.0 mm       → "fold_clearance: min_gap=<g:.2f>mm depth=<d>"
    """
    # Quick pre-check: does the tree contain any folded node?
    def _has_fold(t: "Leaf | Node") -> bool:
        if isinstance(t, Leaf):
            return False
        if getattr(t, "fold_deg", 0.0) != 0.0:
            return True
        if t.outer is not None and _has_fold(t.outer):
            return True
        if t.inner is not None and _has_fold(t.inner):
            return True
        return False

    if not _has_fold(tree):
        return []

    try:
        from shapely.geometry import Point as _Point
        from shapely.ops import unary_union as _unary_union
    except ImportError:
        return ["fold_check_failed: shapely not available"]

    reasons: list[str] = []

    def _check_depth(t: "Leaf | Node", depth: int) -> None:
        if isinstance(t, Leaf):
            return
        # Check this node if it's folded
        if getattr(t, "fold_deg", 0.0) != 0.0 and t.op == "nest_chained":
            _check_fold_at_depth(depth)
        # Recurse into children
        if t.outer is not None:
            _check_depth(t.outer, depth + 1)
        if t.inner is not None:
            _check_depth(t.inner, depth + 1)

    def _check_fold_at_depth(d: int) -> None:
        try:
            inner_prefix = "in_" * (d + 1)
            outer_prefix = "in_" * d
            coupler_id = outer_prefix + "coupler"

            inner_mods = [m for m in comp.modules
                          if m.instance_id.startswith(inner_prefix)
                          and m.instance_id != coupler_id]
            outer_mods = [m for m in comp.modules
                          if m.instance_id.startswith(outer_prefix)
                          and not m.instance_id.startswith(inner_prefix)
                          and m.instance_id != coupler_id]

            if not inner_mods or not outer_mods:
                return  # nothing to compare — skip silently

            # Build per-side shapely unions
            inner_polys = [_module_outline_polygon(comp, m) for m in inner_mods]
            outer_polys = [_module_outline_polygon(comp, m) for m in outer_mods]
            inner_polys = [p for p in inner_polys if p is not None]
            outer_polys = [p for p in outer_polys if p is not None]

            if not inner_polys or not outer_polys:
                return  # no geometry — skip silently

            inner_union = _unary_union(inner_polys)
            outer_union = _unary_union(outer_polys)

            # Find coupler module to build exclusion disc
            coupler_mods = [m for m in comp.modules if m.instance_id == coupler_id]
            if coupler_mods:
                cm = coupler_mods[0]
                # Coupler length from parameters (default 6.0)
                coupler_length = float((cm.parameters or {}).get("length_mm", 6.0))
                disc_radius = coupler_length + 6.0
                disc = _Point(cm.x_mm, cm.y_mm).buffer(disc_radius)
                inner_union = inner_union.difference(disc)
                outer_union = outer_union.difference(disc)

            if inner_union.is_empty or outer_union.is_empty:
                return

            intersection = inner_union.intersection(outer_union)
            if not intersection.is_empty:
                area = float(intersection.area)
                if area > 0.5:
                    reasons.append(
                        f"fold_collision: overlap={area:.1f}mm2 depth={d}"
                    )
                    return  # collision kills; no need to compute distance

            dist = float(inner_union.distance(outer_union))
            if dist < 1.0:
                reasons.append(
                    f"fold_clearance: min_gap={dist:.2f}mm depth={d}"
                )
        except Exception as exc:
            reasons.append(f"fold_check_failed: {exc}")

    _check_depth(tree, depth=0)
    return reasons


# ---------------------------------------------------------------------------
# screen_tree — single-tree entry point
# ---------------------------------------------------------------------------


# Attached module pairs may overlap by construction (a blade root drawn into
# its stage, a coupler seated on the arm it drives). Known-good verified
# designs show attached overlaps up to ~1.2 mm2; real interference found in
# the wild starts at ~2 mm2 (a lever arm through a stage is 16 mm2).
_ATTACHED_OVERLAP_TOL_MM2 = 5.0
_INTERFERENCE_KILL_MM2 = 1.5


def _member_centerline(m):
    """LineString of a member's long axis (its two farthest ports), or None.

    Used by the interference CROSSING check: two thin members can cross with a
    tiny overlap area that ducks the area threshold, but their centerlines still
    properly cross. Returns None for members with fewer than two resolvable
    ports or any failure (the area check still applies).
    """
    try:
        from flexure_designer_gen3.builder.mirror import _module_port_world_positions  # noqa: PLC0415
        from shapely.geometry import LineString  # noqa: PLC0415

        pts = list(_module_port_world_positions(m).values())
        if len(pts) < 2:
            return None
        best = None
        bd = -1.0
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                dd = (pts[i][0] - pts[j][0]) ** 2 + (pts[i][1] - pts[j][1]) ** 2
                if dd > bd:
                    bd = dd
                    best = (pts[i], pts[j])
        if best is None or bd <= 0.0:
            return None
        return LineString([best[0], best[1]])
    except Exception:
        return None


def _interference_issues(comp) -> list[str]:
    """Pairwise module-outline interference check (Gate I).

    Returns kill reasons for every NON-attached module pair whose rest
    outlines overlap by more than _INTERFERENCE_KILL_MM2, and for attached
    pairs beyond _ATTACHED_OVERLAP_TOL_MM2. Attached = joined by a coincident
    port edge in the connectivity graph, or members of the same rigid group.
    Fail-closed: an internal error becomes a single interference_check_failed
    kill reason.
    """
    try:
        from itertools import combinations
        from flexure_designer_gen3.builder.connectivity import build_connectivity_graph

        graph = build_connectivity_graph(comp)
        attached: set[frozenset] = set()
        for ra, rb in graph.edges:
            ia, ib = ra.split(".")[0], rb.split(".")[0]
            if ia != ib:
                attached.add(frozenset((ia, ib)))
        for grp in (comp.groups or ()):
            for ia, ib in combinations(grp.instance_ids, 2):
                attached.add(frozenset((ia, ib)))

        outlines = {}
        for m in comp.modules:
            try:
                g = _module_outline_polygon(comp, m)
            except Exception:
                continue
            if g is not None and not g.is_empty:
                outlines[m.instance_id] = g

        # Member centerlines (long axis), for the crossing check below. A THIN
        # member crossing another thin member produces a tiny overlap area that
        # ducks under _INTERFERENCE_KILL_MM2 (a coupler through a blade ≈ 0.8 mm2)
        # — but it is still a real, non-manufacturable CROSSING. Catch it by the
        # centerlines properly crossing, regardless of area. (Added 2026-06-14
        # after the p11 winner was found to have couplers crossing guide blades
        # that every area-based check passed.)
        _mod_by_id = {m.instance_id: m for m in comp.modules}
        centerlines = {mid: _member_centerline(_mod_by_id[mid]) for mid in outlines}

        issues: list[str] = []
        for (ia, ga), (ib, gb) in combinations(outlines.items(), 2):
            if not ga.intersects(gb):
                continue
            ov = ga.intersection(gb).area
            pair = frozenset((ia, ib))
            if pair in attached:
                # Attached-pair tolerance is RELATIVE: a coupler seated in the
                # stage it drives may be substantially buried in it by
                # construction, and that overlap scales with the geometry
                # (a uniformly scaled-up legit design must not start failing).
                # Cap: half the smaller member's outline area, floor 5 mm2.
                tol = max(_ATTACHED_OVERLAP_TOL_MM2, 0.5 * min(ga.area, gb.area))
                if ov > tol:
                    issues.append(
                        f"interference_kill: {ia}~{ib} overlap={ov:.1f}mm2 (attached, tol {tol:.1f})")
            elif ov > _INTERFERENCE_KILL_MM2:
                issues.append(
                    f"interference_kill: {ia}~{ib} overlap={ov:.1f}mm2")
            else:
                # Small overlap — but a true CROSSING of two non-attached thin
                # members (centerlines properly cross) is still a hard defect.
                ca, cb = centerlines.get(ia), centerlines.get(ib)
                if ca is not None and cb is not None and ca.crosses(cb):
                    issues.append(
                        f"interference_kill: {ia}~{ib} centerline crossing "
                        f"overlap={ov:.2f}mm2 (members cross)")
        return issues
    except Exception as e:  # pragma: no cover — fail closed
        return [f"interference_check_failed: {type(e).__name__}: {e}"]


def screen_tree(tree: "Leaf | Node", spec: ScreenSpec) -> ScreenRecord:
    """Expand, lower, solve, and gate-check one composition tree.

    Gates are evaluated in cheap-first order.  ALL computable gates are
    checked even if one already fails — every kill reason is recorded so the
    proposer (P3) has complete feedback.

    Exceptions during expand/lower/solve are caught; the tree is killed with
    an informative reason rather than crashing the batch.
    """
    tree_dict = tree_to_dict(tree)
    kill_reasons: list[str] = []
    screen_notes: list[str] = []

    # ------------------------------------------------------------------
    # Step 1: expand tree → Composition
    # ------------------------------------------------------------------
    try:
        from flexure_designer_gen3.builder.tree import expand_tree
        comp = expand_tree(tree)
    except Exception as exc:
        kill_reasons.append(f"expand_failed: {exc}")
        return ScreenRecord(
            tree_dict=tree_dict,
            verdict="kill",
            kill_reasons=kill_reasons,
            solve_ok=False,
        )

    # ------------------------------------------------------------------
    # Step 1b: compute footprint/material from the composition outline
    # ------------------------------------------------------------------
    # Lazy import of composition_outline to avoid a hard Shapely dependency at
    # module import time.  If the outline is empty or the call raises for any
    # reason, both values stay None — never kill on the computation itself.
    footprint_mm2: float | None = None
    material_mm2: float | None = None
    try:
        from flexure_designer_gen3.builder.export import composition_outline  # noqa: PLC0415
        outline = composition_outline(comp)
        if outline is not None and not outline.is_empty:
            bounds = outline.bounds  # (minx, miny, maxx, maxy)
            footprint_mm2 = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])
            material_mm2 = float(outline.area)
    except Exception:
        pass  # outline failure is non-fatal; footprint remains None

    # ------------------------------------------------------------------
    # Step 2: lower → LoweredModel
    # ------------------------------------------------------------------
    try:
        lo = lower_composition_to_model(comp)
    except Exception as exc:
        kill_reasons.append(f"lower_failed: {exc}")
        return ScreenRecord(
            tree_dict=tree_dict,
            verdict="kill",
            kill_reasons=kill_reasons,
            solve_ok=False,
        )

    # ------------------------------------------------------------------
    # Step 3: linear solve (provides displacements + axial forces for buckling)
    # ------------------------------------------------------------------
    moment_springs = getattr(lo.model, "pivot_moment_springs", ()) or ()
    try:
        lin = solve_linear_frame(
            lo.model,
            loads=lo.base_loads,
            fixed_dofs=lo.fixed_dofs,
            moment_springs=moment_springs,
        )
    except Exception as exc:
        kill_reasons.append(f"solve_failed: {exc}")
        return ScreenRecord(
            tree_dict=tree_dict,
            verdict="kill",
            kill_reasons=kill_reasons,
            solve_ok=False,
        )

    # Solve succeeded — now extract precision metrics.
    # Use precision_report (which re-solves internally) for the clean API;
    # it is milliseconds and uses the same linear solver.
    pr = precision_report(comp)

    ratio: float | None = None
    signed_output: Literal["same", "opposite"] | None = None
    parasitic_frac: float | None = None
    tilt: float | None = None

    if pr.ok and pr.reduction_ratio is not None:
        ratio = pr.reduction_ratio
        parasitic_frac = pr.parasitic_frac
        tilt = pr.tilt_rad_per_mm

        # Determine output sign from the linear displacement field.
        # The sign of the output DOF displacement relative to the unit load
        # tells us whether input and output move in the same direction.
        dof_map = lin.dof_map
        u = lin.displacements_mm
        out_node, out_dof_idx = lo.output_dof
        in_node, in_dof_idx = lo.input_dof
        if out_node and in_node and out_node in dof_map and in_node in dof_map:
            oi = dof_map[out_node]
            ii = dof_map[in_node]
            out_val = u[oi[out_dof_idx]]
            in_val = u[ii[in_dof_idx]]
            if abs(out_val) > 1e-18 and abs(in_val) > 1e-18:
                signed_output = "same" if (out_val * in_val) > 0 else "opposite"

    # ------------------------------------------------------------------
    # Step 4: buckling load factor
    # ------------------------------------------------------------------
    buckling_lf: float | None = None
    try:
        bk = compute_buckling_load_factor(
            lo.model,
            lo.base_loads,
            lo.fixed_dofs,
            moment_springs=moment_springs,
        )
        buckling_lf = bk.load_factor
        if buckling_lf is None and bk.status != "tension_dominated":
            kill_reasons.append(f"buckling_unavailable: {bk.status}")
    except Exception:
        kill_reasons.append("buckling_unavailable: solver_failed")

    # ------------------------------------------------------------------
    # Step 5: gate checks (ALL evaluated; all failures recorded)
    # ------------------------------------------------------------------
    # FAIL-CLOSED POLICY: when a required gate metric is unavailable (None)
    # the tree is killed rather than silently passed.  Unknown required evidence
    # must not become a survivor (same class of soft-pass bug corrected in earlier
    # viability/audit paths — see CLAUDE.md anti-patterns + reviewer Finding 2).

    # Gate A: ratio
    #
    # Deferred to the dual z-gain gate when dual_spec is set: the single-drive
    # ratio of a mirrored pair measures an off-design condition — the twin
    # train loads the shared stage, roughly doubling the apparent ratio (the
    # mirrored p9 reads 173 single-drive while its design-condition dual
    # z-gain is the targeted 0.01). screen_dual_drive's Gate C (z_gain vs
    # target_z_per_input_mm) is the honest design-condition ratio check.
    if spec.target_ratio is not None and spec.dual_spec is not None:
        screen_notes.append(
            "single-drive ratio gate deferred to dual z-gain gate (dual_spec set)"
        )
    elif spec.target_ratio is not None:
        if ratio is None:
            kill_reasons.append("ratio_unavailable")
        else:
            rel_err = abs(ratio - spec.target_ratio) / spec.target_ratio
            if rel_err > spec.ratio_rel_tol:
                kill_reasons.append(
                    f"ratio_kill: ratio={ratio:.6g} target={spec.target_ratio:.6g} "
                    f"rel_err={rel_err:.4f} tol={spec.ratio_rel_tol:.4f}"
                )

    # Gate B: sign
    if spec.expected_sign is not None:
        if signed_output is None:
            kill_reasons.append("sign_unavailable")
        elif signed_output != spec.expected_sign:
            kill_reasons.append(
                f"sign_kill: expected={spec.expected_sign!r} got={signed_output!r}"
            )

    # Gates C + D: parasitic and tilt.
    #
    # When spec.dual_spec is set, these single-drive gates are SKIPPED and a
    # note is recorded instead.  Rationale: driving one input of a mirrored
    # pair with the twin free-riding is an off-design condition (same rationale
    # as the verify-stage stroke exemption in tree_verify.py ~line 316).  The
    # dual screen's tilt_under_common and z_under_diff gates (Gate J) are the
    # honest crosstalk checks for mirrored 2-DOF compositions and run afterwards.
    # dual_spec=None → byte-identical behavior to before (both gates fully active).

    if spec.dual_spec is not None:
        # Record the deferral note once (for both gates C and D).
        screen_notes.append(
            "single-drive tilt/parasitic gates deferred to dual gates (dual_spec set)"
        )
        # Gates C and D deliberately skipped.
    else:
        # Gate C: parasitic fraction (always active — max_parasitic_frac has a default)
        if parasitic_frac is None:
            kill_reasons.append("parasitic_unavailable")
        elif parasitic_frac > spec.max_parasitic_frac:
            kill_reasons.append(
                f"parasitic_kill: parasitic_frac={parasitic_frac:.6g} "
                f"max={spec.max_parasitic_frac:.6g}"
            )

        # Gate D: tilt (always active — max_tilt_rad_per_mm has a default)
        if tilt is None:
            kill_reasons.append("tilt_unavailable")
        elif tilt > spec.max_tilt_rad_per_mm:
            kill_reasons.append(
                f"tilt_kill: tilt_rad_per_mm={tilt:.6g} "
                f"max={spec.max_tilt_rad_per_mm:.6g}"
            )

    # Gate E: check finite roots. Missing evidence was handled above.
    if buckling_lf is not None:
        if buckling_lf < spec.min_buckling_load_factor:
            kill_reasons.append(
                f"buckling_kill: load_factor={buckling_lf:.6g} "
                f"min={spec.min_buckling_load_factor:.6g}"
            )

    # Gate F: envelope check
    # When check_envelope=True and envelope_budget is provided, every ModuleInstance
    # origin and every Anchor coordinate must lie within
    # [0, budget.width_mm] × [0, budget.height_mm] (±_ENVELOPE_TOL_MM tolerance).
    # The expanded Composition's auto-sized envelope always contains its own coords
    # (nest.py grows it), so checking coords against the Composition's own envelope
    # always passes; the useful kill gate compares against an externally-supplied
    # budget (the user's plate footprint constraint).
    if spec.check_envelope and spec.envelope_budget is not None:
        kill_reasons.extend(_check_envelope(comp, spec.envelope_budget))

    # Gate G: footprint
    # When max_footprint_mm2 is set, the bounding-box area of the composition
    # outline must not exceed the limit.  Fail-closed: if the outline could not
    # be computed (footprint_mm2 is None), kill with "footprint_unavailable".
    if spec.max_footprint_mm2 is not None:
        if footprint_mm2 is None:
            kill_reasons.append("footprint_unavailable")
        elif footprint_mm2 > spec.max_footprint_mm2:
            kill_reasons.append(
                f"footprint_kill: footprint={footprint_mm2:.0f} "
                f"max={spec.max_footprint_mm2:.0f}"
            )

    # Gate H: fold clearance
    # Active only when the tree contains at least one folded node (fold_deg != 0).
    # Zero added cost for non-folded trees (the helper returns immediately).
    # Fail-closed: if the helper itself raises, the kill reason records the error.
    kill_reasons.extend(_fold_clearance_issues(tree, comp))

    # Gate I: member interference (ALL trees, folded or not).
    # The FE model is beam centerlines with no contact: members can pass
    # straight through each other and still "verify". As a physical monolithic
    # plate that is fused/colliding geometry. Pairwise module-outline overlap;
    # pairs joined by a coincident port (or sharing a rigid group) are
    # attachments and may overlap a little by construction — everything else
    # must not overlap materially. Found live: a verified 100:1 whose lever
    # arm passed through its compound stage (2026-06-12, user report).
    kill_reasons.extend(_interference_issues(comp))

    # Gate K: cheap manufacturability geometry (the FE-free subset of the
    # rendered-geometry manufacturability gate — crossing/overlap via LOCAL
    # ContactRegions, floating-island grounding, blocked mount-tab routing).
    # Stricter than Gate I's whole-pair AREA tolerance: it catches a blade
    # EMBEDDED in a body (the proposer's recurring coupler-in-stage defect) that
    # Gate I's attached-pair tolerance lets through. motion_clearance + the
    # slot-plate checks stay in the full gate at verify (too expensive here).
    # Conservative: kill only on hard `fail`-severity defects; an un-evaluable
    # (`error`) result passes through to the authoritative gate at verify. Never
    # crash the search — this is a screen optimization, not the authority.
    try:
        from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: PLC0415
            gate_cheap_geometry,
        )
        for _f in gate_cheap_geometry(comp):
            if _f.severity == "fail":
                _ids = "~".join(_f.offending_ids) if _f.offending_ids else ""
                kill_reasons.append(
                    f"mfg_geometry_kill: {_f.check_id} {_ids}".rstrip())
    except Exception:
        pass

    # Gate J: dual-drive screen (only when no prior kills; conditional import).
    # Runs only when spec.dual_spec is set and all single-drive gates passed.
    # A dual kill appends reasons from the DualScreenRecord to kill_reasons.
    # dual_spec=None → exact current behavior (gate skipped entirely).
    if spec.dual_spec is not None and not kill_reasons:
        from flexure_designer_gen3.builder.dual_drive import DualDriveSpec as _DDS  # noqa: PLC0415
        dual_rec = screen_dual_drive(tree, spec.dual_spec)
        if dual_rec.verdict == "kill":
            kill_reasons.extend(dual_rec.kill_reasons)

    # Gate K: clamped first-mode floor (only when no prior kills; most expensive step).
    # Placed last so the eigensolve only runs on trees that cleared all other gates.
    # Reuses the Composition (comp) already built above — no second expansion.
    # min_first_mode_clamped_hz=None → no eigensolve, no cost (exact current behavior).
    if spec.min_first_mode_clamped_hz is not None and not kill_reasons:
        from flexure_designer_gen3.modal import first_mode_hz as _fmhz  # noqa: PLC0415
        try:
            modal_result = _fmhz(
                comp,
                payload_kg=spec.payload_kg,
                clamp_input=True,
            )
            freqs = modal_result.frequencies_hz
            if not freqs:
                kill_reasons.append("first_mode_unavailable")
            else:
                f1 = freqs[0]
                if f1 < spec.min_first_mode_clamped_hz:
                    kill_reasons.append(
                        f"first_mode_clamped_below_floor: "
                        f"{f1:.4g} Hz < {spec.min_first_mode_clamped_hz:.4g} Hz"
                    )
        except Exception:
            kill_reasons.append("first_mode_unavailable")

    verdict: Literal["pass", "kill"] = "kill" if kill_reasons else "pass"
    return ScreenRecord(
        tree_dict=tree_dict,
        verdict=verdict,
        kill_reasons=kill_reasons,
        ratio=ratio,
        signed_output=signed_output,
        parasitic_frac=parasitic_frac,
        tilt_rad_per_mm=tilt,
        buckling_load_factor=buckling_lf,
        solve_ok=True,
        footprint_mm2=footprint_mm2,
        material_mm2=material_mm2,
        notes=screen_notes,
    )


# ---------------------------------------------------------------------------
# DualScreenRecord + screen_dual_drive — T3 dual-actuator screen sibling
# ---------------------------------------------------------------------------


@dataclass
class DualScreenRecord:
    """Result of screening one composition tree via the dual-drive screen.

    Parallel to ScreenRecord but for mirrored 2-DOF compositions.

    Attributes
    ----------
    tree_dict
        JSON-compatible dict from tree_to_dict(tree).  Persisted as-is.
    verdict
        "pass" if all applicable dual-drive gates cleared, "kill" otherwise.
    kill_reasons
        List of ALL failed gate descriptions.  Empty on a passing tree.
        Possible entries:
          "expand_failed: <msg>"
          "dual_mode_unavailable: not a mirrored composition"
          "tilt_under_common_unavailable"
          "tilt_under_common_kill: <v> exceeds <limit>"
          "z_under_diff_unavailable"
          "z_under_diff_kill: <v> exceeds <limit>"
          "z_gain_unavailable"        — only when target_z_per_input_mm set
          "z_gain_kill: <v> target <t>"
          "tilt_gain_unavailable"     — only when target_tilt_per_diff_rad set
          "tilt_gain_kill: <v> target <t>"
    z_gain_common
        Stage on-axis / primary-input on-axis under common-mode drive.
    tilt_under_common_rad_per_mm
        Stage theta / stage z under common-mode drive [rad/mm].  Piston purity.
    tilt_gain_diff
        Stage theta / differential input displacement [rad/mm].
    z_under_diff_frac
        |stage z| / (|tilt_gain_diff * stage_half_width_mm|) under differential.
    stage_half_width_mm
        Auto-derived or spec-supplied stage half-width.
    tier
        Always "linear-2dof".
    solve_ok
        True if expand + lower + dual_precision_report all succeeded (no exception).
    """

    tree_dict: dict
    verdict: Literal["pass", "kill"]
    kill_reasons: list[str]
    z_gain_common: float | None = None
    tilt_under_common_rad_per_mm: float | None = None
    tilt_gain_diff: float | None = None
    z_under_diff_frac: float | None = None
    stage_half_width_mm: float = 0.0
    tier: str = "linear-2dof"
    solve_ok: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a strict-JSON-safe dict (no NaN passthrough)."""
        raw = {
            "tree": self.tree_dict,
            "verdict": self.verdict,
            "kill_reasons": self.kill_reasons,
            "z_gain_common": self.z_gain_common,
            "tilt_under_common_rad_per_mm": self.tilt_under_common_rad_per_mm,
            "tilt_gain_diff": self.tilt_gain_diff,
            "z_under_diff_frac": self.z_under_diff_frac,
            "stage_half_width_mm": self.stage_half_width_mm,
            "tier": self.tier,
            "solve_ok": self.solve_ok,
        }
        return sanitize(raw)


def screen_dual_drive(
    tree: "Leaf | Node",
    dual_spec: "Any",
) -> DualScreenRecord:
    """Expand, lower, and dual-drive-gate-check one composition tree.

    Parallel to screen_tree() but for the 2-DOF dual-actuator use case.
    Uses dual_precision_report() (2 linear solves, ~ms) to compute the four
    2-DOF metrics, then applies the DualDriveSpec gates with the same
    fail-closed policy as screen_tree (lines 340-343 of the single-drive screen).

    FAIL-CLOSED POLICY (mirrors tree_screen.py §340-343):
      - A tree whose lowered model has no twin_input_dof → kill with reason
        "dual_mode_unavailable: not a mirrored composition".
      - An unavailable metric (None) when its gate is active → corresponding
        *_unavailable kill reason (metric not computable → not a survivor).

    Gates (ALL evaluated; all failures recorded):
      A. tilt_under_common gate (always active — has a default)
      B. z_under_diff gate      (always active — has a default)
      C. z_gain target          (only when dual_spec.target_z_per_input_mm is set)
      D. tilt_gain target       (only when dual_spec.target_tilt_per_diff_rad is set)

    Parameters
    ----------
    tree
        A Leaf or Node tree to screen.
    dual_spec
        A DualDriveSpec (from dual_drive.py) with gate thresholds.

    Returns
    -------
    DualScreenRecord
    """
    from flexure_designer_gen3.builder.dual_drive import DualDriveSpec, dual_precision_report  # noqa: PLC0415
    from flexure_designer_gen3.builder.tree import expand_tree  # noqa: PLC0415

    tree_dict = tree_to_dict(tree)
    kill_reasons: list[str] = []

    # ------------------------------------------------------------------
    # Step 1: expand tree → Composition
    # ------------------------------------------------------------------
    try:
        comp = expand_tree(tree)
    except Exception as exc:
        kill_reasons.append(f"expand_failed: {exc}")
        return DualScreenRecord(
            tree_dict=tree_dict,
            verdict="kill",
            kill_reasons=kill_reasons,
            solve_ok=False,
        )

    # ------------------------------------------------------------------
    # Step 2: dual_precision_report (2 linear solves)
    # ------------------------------------------------------------------
    try:
        rpt = dual_precision_report(comp, dual_spec)
    except Exception as exc:
        kill_reasons.append(f"dual_report_failed: {exc}")
        return DualScreenRecord(
            tree_dict=tree_dict,
            verdict="kill",
            kill_reasons=kill_reasons,
            solve_ok=False,
        )

    # ------------------------------------------------------------------
    # Step 3: detect dual_mode_unavailable (twin DOF not resolved)
    # ------------------------------------------------------------------
    # dual_precision_report fails closed on non-mirrored compositions
    # with a kill verdict and a reason mentioning "twin_input_dof".
    # We map that to the canonical "dual_mode_unavailable" kill token.
    if rpt.z_gain_common is None and rpt.tilt_under_common_rad_per_mm is None:
        # Check if it is specifically the twin-DOF issue.
        reasons_joined = " ".join(str(r) for r in rpt.reasons)
        if "twin_input_dof" in reasons_joined or "twin" in reasons_joined.lower():
            kill_reasons.append("dual_mode_unavailable: not a mirrored composition")
            return DualScreenRecord(
                tree_dict=tree_dict,
                verdict="kill",
                kill_reasons=kill_reasons,
                z_gain_common=None,
                tilt_under_common_rad_per_mm=None,
                tilt_gain_diff=None,
                z_under_diff_frac=None,
                stage_half_width_mm=rpt.stage_half_width_mm,
                tier=rpt.tier,
                solve_ok=True,
            )

    # Solve succeeded with a real mirrored composition; extract metrics.
    solve_ok = True
    z_gain = rpt.z_gain_common
    tilt_common = rpt.tilt_under_common_rad_per_mm
    tilt_diff = rpt.tilt_gain_diff
    z_diff = rpt.z_under_diff_frac
    stage_hw = rpt.stage_half_width_mm

    # ------------------------------------------------------------------
    # Step 4: gate checks (ALL evaluated; fail-closed on unavailable)
    # ------------------------------------------------------------------
    # FAIL-CLOSED POLICY: unavailable required metric → kill, not soft-pass.

    # Gate A: tilt_under_common (always active — has a default limit)
    if tilt_common is None:
        kill_reasons.append("tilt_under_common_unavailable")
    elif tilt_common > dual_spec.max_tilt_under_common_rad_per_mm:
        kill_reasons.append(
            f"tilt_under_common_kill: {tilt_common:.3e} rad/mm exceeds limit "
            f"{dual_spec.max_tilt_under_common_rad_per_mm:.3e} rad/mm"
        )

    # Gate B: z_under_diff (always active — has a default limit)
    if z_diff is None:
        kill_reasons.append("z_under_diff_unavailable")
    elif z_diff > dual_spec.max_z_under_diff_frac:
        kill_reasons.append(
            f"z_under_diff_kill: {z_diff:.3e} exceeds limit "
            f"{dual_spec.max_z_under_diff_frac:.3e}"
        )

    # Gate C: z_gain target (only when target_z_per_input_mm is set)
    if dual_spec.target_z_per_input_mm is not None:
        if z_gain is None:
            kill_reasons.append("z_gain_unavailable")
        else:
            target = dual_spec.target_z_per_input_mm
            rel_err = abs(z_gain - target) / (abs(target) + 1e-18)
            if rel_err > dual_spec.ratio_rel_tol:
                kill_reasons.append(
                    f"z_gain_kill: {z_gain:.4g} outside "
                    f"±{dual_spec.ratio_rel_tol * 100:.0f}% of target {target:.4g} "
                    f"(rel_err={rel_err:.2f})"
                )

    # Gate D: tilt_gain target (only when target_tilt_per_diff_rad is set)
    if dual_spec.target_tilt_per_diff_rad is not None:
        if tilt_diff is None:
            kill_reasons.append("tilt_gain_unavailable")
        else:
            target = dual_spec.target_tilt_per_diff_rad
            rel_err = abs(tilt_diff - target) / (abs(target) + 1e-18)
            if rel_err > dual_spec.ratio_rel_tol:
                kill_reasons.append(
                    f"tilt_gain_kill: {tilt_diff:.4g} outside "
                    f"±{dual_spec.ratio_rel_tol * 100:.0f}% of target {target:.4g} "
                    f"(rel_err={rel_err:.2f})"
                )

    verdict: Literal["pass", "kill"] = "kill" if kill_reasons else "pass"
    return DualScreenRecord(
        tree_dict=tree_dict,
        verdict=verdict,
        kill_reasons=kill_reasons,
        z_gain_common=z_gain,
        tilt_under_common_rad_per_mm=tilt_common,
        tilt_gain_diff=tilt_diff,
        z_under_diff_frac=z_diff,
        stage_half_width_mm=stage_hw,
        tier=rpt.tier,
        solve_ok=solve_ok,
    )


# ---------------------------------------------------------------------------
# screen_trees — batch driver
# ---------------------------------------------------------------------------


def screen_trees(
    trees: "list[Leaf | Node]",
    spec: ScreenSpec,
    artifacts_dir: Path | str | None = None,
) -> list[ScreenRecord]:
    """Screen a batch of trees; optionally persist artifacts.

    Parameters
    ----------
    trees
        List of Tree objects (Leaf or Node) to screen.
    spec
        Gate thresholds.
    artifacts_dir
        When provided, writes:
          - records/NNN.json  — one ScreenRecord per tree (NNN = zero-padded index)
          - summary.json      — aggregate counts (total, passed, killed, per kill reason)
        The directory is created if it does not exist.  Timestamps are NOT embedded
        inside individual records — the caller is responsible for naming the directory.
        Failed trees are always persisted (same "failed families are data" policy).

    Returns
    -------
    list[ScreenRecord]
        One record per input tree, in input order.
    """
    records: list[ScreenRecord] = []
    for tree in trees:
        records.append(screen_tree(tree, spec))

    if artifacts_dir is not None:
        _write_artifacts(records, Path(artifacts_dir))

    return records


# ---------------------------------------------------------------------------
# Artifact writer
# ---------------------------------------------------------------------------


def _write_artifacts(records: list[ScreenRecord], out_dir: Path) -> None:
    """Write per-tree JSON records and a summary to out_dir."""
    rec_dir = out_dir / "records"
    rec_dir.mkdir(parents=True, exist_ok=True)

    width = max(3, len(str(len(records) - 1)))
    for i, rec in enumerate(records):
        path = rec_dir / f"{str(i).zfill(width)}.json"
        path.write_text(dumps_strict(rec.to_dict(), indent=2))

    # Summary: counts per verdict and per kill reason
    n_total = len(records)
    n_passed = sum(1 for r in records if r.verdict == "pass")
    n_killed = n_total - n_passed

    reason_counts: dict[str, int] = {}
    for rec in records:
        for reason in rec.kill_reasons:
            # Bucket by the reason prefix (before the colon) for aggregation
            key = reason.split(":")[0]
            reason_counts[key] = reason_counts.get(key, 0) + 1

    summary = {
        "n_total": n_total,
        "n_passed": n_passed,
        "n_killed": n_killed,
        "kill_reason_counts": reason_counts,
    }
    (out_dir / "summary.json").write_text(dumps_strict(summary, indent=2))
