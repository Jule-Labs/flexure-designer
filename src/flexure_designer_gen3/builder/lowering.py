"""Lowering adapter: composition -> one coupled NonlinearModel.

Fuses per-primitive NonlinearModelFragments at GEOMETRICALLY COINCIDENT
port terminals (world distance <= snap_tol_mm) into shared FE nodes.  A
union-find on all port terminal names drives the merge: coincident terminals
collapse to a single survivor node (lexicographically smallest name in the
equivalence class).

Correctness invariant — do NOT violate:
  A rigid_island's N/S/E/W ports span a physical distance.  They MUST remain
  distinct nodes.  The coincidence test handles this naturally because their
  world coordinates differ by the island's width/height.  Only ports from
  DIFFERENT instances that happen to land on the same world point are fused.
  (Two ports from the same instance CAN be fused if the module places them at
  the same world point, but that is pathological geometry, not the island case.)

Anchors do NOT add FE nodes.  An anchor that lands on a port's world
coordinate simply labels that port's survivor node:
  - mount: pins the DOFs listed in anchor.pin_dofs (default "x","y","rz").
  - input: records the node + load direction for the solver.
  - output: records the node + motion axis for the kinematic readout.

API
---
    lowered = lower_composition_to_model(comp)
    # lowered.model     -- merged NonlinearModel
    # lowered.input_dof -- (node_name, dof_index) for verify_finite_stroke
    # lowered.output_dof
    # lowered.base_loads -- {node_name: (Fx, Fy, M)}
    # lowered.fixed_dofs -- [(node_name, dof_index), ...]
"""
from __future__ import annotations

import inspect
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Literal, Sequence

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model
from flexure_designer_gen3.nonlinear import NonlinearModel

# Snap tolerance: terminals within this distance in world space are fused.
_SNAP_TOL_MM = 0.05

# ---------------------------------------------------------------------------
# Beam-model BURIAL FIX constants (2026-06-17).
#
# A fixed_guided_blade's own `_analysis` builds n_seg+1 nodes over its FULL
# nominal length with no awareness of the rigid bodies it overlaps.  When a
# blade's tip is WELDED INTO a rigid body (is_connector=True module), the buried
# portion does NOT flex in the realized part — it is fused solid.  The isolated
# beam model over-counts that buried length as compliant, so the composed beam
# ratio reads softer than the realized FEA.  This post-merge pass reclassifies
# the BURIED `family="blade"` elements to rigid_stub (×_RIGID_STIFFNESS_RATIO on
# area + inertia, the SAME convention notch_hinge/lever already use for their
# rigid lugs/arms) so only the free elements bend.
#
# THE HAZARD this guards against: a blade running TANGENT to (lying flat along)
# a rigid edge has its centerline geometrically "inside" the closed rigid
# polygon for most of its length even though it is only grazing the edge — a
# pivot blade, NOT a tip weld (bell_crank / rotary_stage tangential pivots).
# Rigidifying those would collapse a real compliant pivot to a solid link.  The
# discriminator below distinguishes a TRUE end-on tip weld from EDGE-TANGENCY.
#
# THE DISCRIMINATOR (hardened 2026-06-17, reviewer P1).  The earlier
# length-FRACTION test (buried_fraction <= 0.5) was LENGTH-DEPENDENT and unsound:
# a tangential pivot blade running along a FIXED-SIZE hub edge has a FIXED
# ABSOLUTE buried run (e.g. bell_crank pivots overlap the hub for ~7.0 mm
# regardless of blade length), so its FRACTION drops below 0.5 as the blade
# lengthens and slips past the filter — over-stiffening long tangential pivots
# (build_bell_crank(blade_len_mm=16/18/20/24) clamped 8-12 elements when it must
# clamp 0).  The replacement is a LENGTH-INDEPENDENT GEOMETRY criterion built on
# two signals, neither of which depends on the blade's free length:
#
#   (A) TRANSVERSE INTERIOR PENETRATION (the load-bearing signal).  Does the
#       blade centerline CROSS a body boundary edge that is NOT parallel to the
#       blade (a "crossed" edge, blade-vs-edge angle >= _CROSS_EDGE_MIN_DEG) and
#       run a real perpendicular distance PAST it into the body interior?  An
#       END-ON weld pokes INTO the body across a transverse edge
#       (perpendicular crossing); a TANGENTIAL pivot only runs ALONG a boundary
#       edge and never crosses a non-parallel edge into the interior, so its
#       penetration is ~0.  This is the angle/transverse-crossing criterion: the
#       blade direction vs the boundary-edge direction selects crossed (≈⊥) vs
#       hugged (≈∥) edges, and penetration is measured only past crossed edges.
#       Length-independent: penetration depth is set by the body geometry, not
#       the blade's free length.
#
#   (B) SHALLOW EDGE-ABUTTING TIP WELD (covers the codebase's edge-hugging
#       end-on welds).  Many real end-on welds in this codebase do NOT penetrate
#       a transverse edge at all: the blade tip lands on a body edge and the
#       buried segment runs a short way ALONG a side edge (parallel_guide /
#       xy_stage / compound_parallelogram blades hug the stage's side edge —
#       geometrically tangential, but a genuine shallow tip weld).  Those are
#       admitted when the blade STARTS the buried run AT A BLADE END and the
#       ABSOLUTE buried run is within the weld reach (_WELD_REACH_MM).  A
#       tangential PIVOT fails this because its absolute buried run along the hub
#       edge EXCEEDS the weld reach (bell_crank ~7.0 mm > 5.5 at EVERY length;
#       rotary_stage likewise) — the reach cap is the length-independent
#       separator for the edge-hugging class.
#
# A blade is END-ON (clamp) if (A) OR (B).  Otherwise TANGENTIAL (reject — clamp
# nothing).  See docs/experiments/2026-06-17-beam-burial-fix.md for the full
# blade-length sweep table and the geometric rationale (parallel_guide's end-on
# blade and bell_crank's tangential pivot are LOCALLY identical edge-huggers; the
# transverse-penetration + absolute-reach pair is what separates them).
_RIGID_STIFFNESS_RATIO = 1000.0  # matches notch_hinge / lever / rigid_island
# Cap on the licensed buried length (mirrors the manufacturability gate's
# _WELD_REACH_MM = 5.5): a weld may run only this far from the blade tip.  Buried
# centerline beyond this is NOT licensed to clamp — AND, in the discriminator, a
# blade whose ABSOLUTE buried run exceeds this (with no transverse interior
# penetration) is a tangential pivot lying along an edge, not a tip weld.
_WELD_REACH_MM = 5.5
# Minimum blade-vs-boundary-edge angle (deg) for an edge to count as "crossed"
# (transverse) rather than "hugged" (the blade runs along it).  Edges within this
# of PARALLEL to the blade are the tangency edges and are ignored when measuring
# interior penetration.  ~20° gives wide margin around the observed populations:
# crossed edges are 73-90°, hugged edges are 0°.
_CROSS_EDGE_MIN_DEG = 20.0
# Minimum transverse interior penetration (mm) past a crossed edge for the blade
# to count as an END-ON deep weld via signal (A).  Below this is numerical
# grazing of a corner crossing, not a real poke into the interior.
_MIN_PENETRATION_MM = 0.5
# Centerline-overlap below this length is treated as numerical grazing, ignored.
_MIN_BURIED_MM = 0.05
# A blade tip welded to a rigid body lands EXACTLY on the body's polygon boundary
# (ports meet at edges by design).  Shapely's exact-boundary intersection is
# orientation-sensitive: a blade on a body's +x edge clips, the mirror blade on
# the −x edge may not — producing an ASYMMETRIC clamp on a SYMMETRIC mechanism
# (40× tilt blow-up on nested guide-guide).  Buffering each rigid polygon by this
# hair (well below _SNAP_TOL_MM) makes boundary-grazing detection symmetric.  The
# inflation (~0.02 mm) is far below an element length, so it never flips an
# element-midpoint burial verdict.
_RIGID_DETECT_BUFFER_MM = 0.02

# Maps axis string to DOF index: 0=ux, 1=uy, 2=theta.
_AXIS_TO_DOF: dict[str, int] = {
    "x": 0, "tx": 0,
    "y": 1, "ty": 1,
    "theta": 2, "rz": 2,
}

# Maps pin_dofs axis labels to DOF indices (Anchor.pin_dofs uses "x","y","rz").
_PIN_DOF_MAP: dict[str, int] = {"x": 0, "y": 1, "rz": 2}


@dataclass(frozen=True)
class LoweredModel:
    """Result of lowering a composition to a coupled NonlinearModel."""

    model: NonlinearModel
    input_dof: tuple[str, int]       # (node_name, dof_index)
    output_dof: tuple[str, int]      # (node_name, dof_index)
    base_loads: dict[str, tuple[float, float, float]]
    fixed_dofs: list[tuple[str, int]]
    notes: tuple[str, ...] = ()
    twin_input_dof: tuple[str, int] | None = None
    """(node_name, dof_index) of the mirrored twin's free-riding input node, or None.

    Populated when the composition contains mirror-twin modules (any instance_id
    with a ``mir_`` prefix, per mirror.py's _namespace_comp convention).  The twin
    input world position is recovered geometrically: it is the reflection of the
    primary input anchor about the mirror axis (= the output anchor x, mirror.py's
    default).  The resolved FE node is the survivor node within _SNAP_TOL_MM of
    that reflected position, found via the same _node_at helper that anchors use.

    Stays None when no mir_-prefixed module exists (non-mirrored composition) or
    when the reflected position does not land within snap tolerance of any FE node.
    """
    synthetic_sign_witness: bool = False
    """True when no fragment declares the composition's input→output transform and
    lowering inserted the synthetic same-sign witness instead.  The expected sign is
    then an assumption, not a declaration (see audit_composition)."""
    input_anchor_id: str | None = None
    """id of the input anchor behind ``input_dof``: the last input anchor that lands
    on a port. Other input anchors are neither driven nor fixed in this model."""
    anchor_nodes: tuple[tuple[str, str], ...] = ()
    """All snapped (anchor id, survivor node) pairs in composition order."""
    output_anchor_id: str | None = None
    """Last snapped output anchor, or None for input fallback."""


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _fragment_for(inst):
    """Call the registered analysis_model for a ModuleInstance."""
    entry = MODULE_REGISTRY[inst.module_id]
    analysis = resolve_model(entry.analysis_model)
    kwargs = dict(
        world_x_mm=inst.x_mm,
        world_y_mm=inst.y_mm,
        rotation_deg=float(getattr(inst, "rotation_deg", 0.0) or 0.0),
        instance_id=inst.instance_id,
    )
    # Pass user-defined snap points only to analysis models that declare the
    # parameter (rigid_island turns them into extra FE attach nodes, so another
    # module's port can bind anywhere on the body — the basis for nesting).
    if "extra_snap_points" in inspect.signature(analysis).parameters:
        kwargs["extra_snap_points"] = tuple(getattr(inst, "extra_snap_points", ()) or ())
    # Pass mirror_x only to analysis models that declare the parameter
    # (only asymmetric modules like the lever need it; others ignore it).
    if "mirror_x" in inspect.signature(analysis).parameters:
        kwargs["mirror_x"] = bool(getattr(inst, "mirror_x", False))
    return analysis(inst.parameters or {}, **kwargs)


def _find(parent: dict[str, str], a: str) -> str:
    """Path-compressed find for union-find."""
    while parent[a] != a:
        parent[a] = parent[parent[a]]  # path compression (halving)
        a = parent[a]
    return a


def _union(parent: dict[str, str], a: str, b: str) -> None:
    """Union two elements.  Survivor is the lexicographically smallest root."""
    ra, rb = _find(parent, a), _find(parent, b)
    if ra == rb:
        return
    # Keep the lexicographically smaller name as the canonical survivor so the
    # merge result is deterministic regardless of iteration order.
    lo, hi = (ra, rb) if ra < rb else (rb, ra)
    parent[hi] = lo


# ---------------------------------------------------------------------------
# Beam-model burial fix: stiffen blade elements welded inside a rigid body.
# ---------------------------------------------------------------------------

def _transverse_interior_penetration_mm(centerline, poly, buried_geoms) -> float:
    """Max perpendicular distance the buried path runs PAST a CROSSED body edge.

    Signal (A) of the end-on / tangential discriminator.  A body boundary edge is
    "crossed" (transverse) if the blade direction makes an angle >=
    ``_CROSS_EDGE_MIN_DEG`` with it AND the blade centerline intersects that edge
    at a point INTERIOR to both the edge and the blade (not a corner / endpoint).
    For each crossed edge, the penetration is the max signed perpendicular
    distance (into the body) of any buried-path sample point from that edge's
    line.  An END-ON weld pokes a real distance past a transverse edge into the
    interior; a TANGENTIAL pivot only runs ALONG a boundary edge (the hugged
    edge, < _CROSS_EDGE_MIN_DEG) and never crosses a non-parallel edge inward, so
    this returns ~0.  Length-independent: penetration is set by body geometry.

    Returns the penetration in mm (0.0 on any geometry error or no crossing).
    """
    from shapely.geometry import LineString, Point  # noqa: PLC0415

    try:
        coords = list(centerline.coords)
        if len(coords) < 2:
            return 0.0
        dx = coords[-1][0] - coords[0][0]
        dy = coords[-1][1] - coords[0][1]
        blen = math.hypot(dx, dy)
        if blen <= 0.0:
            return 0.0
        ux, uy = dx / blen, dy / blen
        bc = list(poly.exterior.coords)

        # Dense sample of the buried path (for the perpendicular-depth measurement).
        pts = []
        for g in buried_geoms:
            if getattr(g, "length", 0.0) <= _MIN_BURIED_MM:
                continue
            for k in range(21):
                pts.append(g.interpolate(k / 20.0, normalized=True))
        if not pts:
            return 0.0

        best = 0.0
        for i in range(len(bc) - 1):
            ax, ay = bc[i]
            bx, by = bc[i + 1]
            ex, ey = bx - ax, by - ay
            elen = math.hypot(ex, ey)
            if elen <= 0.0:
                continue
            edx, edy = ex / elen, ey / elen
            # blade-vs-edge angle, folded to [0, 90]
            dot = min(1.0, abs(ux * edx + uy * edy))
            ang = math.degrees(math.acos(dot))
            if ang < _CROSS_EDGE_MIN_DEG:
                continue  # hugged (near-parallel) edge — not a transverse crossing
            # Require an interior crossing point on this edge.
            seg = LineString([(ax, ay), (bx, by)])
            inter = centerline.intersection(seg)
            if inter.geom_type != "Point":
                continue
            t_edge = ((inter.x - ax) * edx + (inter.y - ay) * edy) / elen
            s_blade = ((inter.x - coords[0][0]) * ux
                       + (inter.y - coords[0][1]) * uy) / blen
            if not (0.02 < t_edge < 0.98 and 0.0 <= s_blade <= 1.0):
                continue  # corner / endpoint crossing, not a transverse poke-in
            # Edge normal pointing INTO the body.
            nx, ny = -edy, edx
            probe = Point((ax + bx) / 2.0 + nx * 0.05, (ay + by) / 2.0 + ny * 0.05)
            if not poly.contains(probe):
                nx, ny = -nx, -ny
            pen = max((p.x - ax) * nx + (p.y - ay) * ny for p in pts)
            if pen > best:
                best = pen
        return best
    except Exception:
        return 0.0


def _stiffen_buried_blade_elements(comp, merged_elems, node_world):
    """Reclassify BURIED ``family="blade"`` elements to ``rigid_stub``.

    For each ``fixed_guided_blade`` instance, clip its rest-state centerline by
    each ``is_connector`` rigid body's polygon (``render_members``).  The clipped
    length is the axial buried extent.  A blade element whose MIDPOINT lies on a
    licensed buried segment is reclassified to ``rigid_stub`` (area + inertia ×
    ``_RIGID_STIFFNESS_RATIO``), so only the FREE elements bend — matching the
    realized part where the buried portion is fused solid.

    THE DISCRIMINATOR (end-on weld vs edge-tangency — hardened 2026-06-17).
    LENGTH-INDEPENDENT, geometry/topology based (see the constant-block doc for
    the full rationale + the reviewer-P1 over-clamp it replaces).  A blade is
    END-ON (its buried elements clamp) if EITHER:
      (A) TRANSVERSE INTERIOR PENETRATION >= ``_MIN_PENETRATION_MM`` — the blade
          centerline crosses a NON-PARALLEL body edge (blade-vs-edge angle >=
          ``_CROSS_EDGE_MIN_DEG``) and runs a real perpendicular distance PAST it
          into the body interior.  This is the load-bearing geometric criterion;
          it fires for deep welds regardless of blade length and is ~0 for an
          edge-running tangential pivot.
      (B) SHALLOW EDGE-ABUTTING TIP WELD — the buried run STARTS AT A BLADE END
          (within snap tol) AND the ABSOLUTE buried length is within
          ``_WELD_REACH_MM``.  Covers the codebase's edge-hugging end-on welds
          (parallel_guide / xy_stage / compound) whose tips abut a side edge
          without a transverse poke-in.
    Otherwise the blade is TANGENTIAL and NOTHING on it is clamped.  Bell_crank /
    rotary_stage tangential pivots have zero transverse penetration AND an
    absolute buried run along the hub edge that EXCEEDS the weld reach
    (~7.0 mm > 5.5 at EVERY blade length), so they fail both (A) and (B) and come
    out unchanged at ALL lengths; their pivots keep articulating.

    The licensed buried intervals (which elements actually flip to rigid_stub)
    are then the weld-reach-deep portion nearest the qualifying blade end.

    Returns a NEW element tuple (buried blade elements reclassified); the rest
    pass through unchanged.  Node positions and names are untouched (the
    union-find survivor map + connectivity guard stay valid).  Fail-safe: any
    geometry error leaves the elements unchanged (no spurious rigidification).
    """
    try:
        from flexure_designer_gen3.builder.render_members import render_members
        from flexure_designer_gen3.builder.registry import MODULE_REGISTRY
        from shapely.geometry import Point
    except Exception:
        return merged_elems

    try:
        by_id = render_members(comp).by_id()
    except Exception:
        return merged_elems

    # Rigid-body polygons (is_connector=True modules with a rendered polygon).
    # We keep BOTH a hair-BUFFERED copy (for symmetric burial detection — a blade
    # tip exactly ON the body boundary clips identically regardless of edge
    # orientation; see _RIGID_DETECT_BUFFER_MM doc) AND the UNBUFFERED original
    # (for the transverse-penetration discriminator, whose blade-vs-edge angles
    # would be corrupted near corners by the buffer's rounded fillets).
    rigid_polys = []           # buffered — used for clipping / buried extent
    rigid_polys_raw = []       # unbuffered — used for the penetration test
    for m in comp.modules:
        entry = MODULE_REGISTRY.get(m.module_id)
        if entry is None or not getattr(entry, "is_connector", False):
            continue
        mem = by_id.get(m.instance_id)
        if mem is not None and mem.polygon is not None and not mem.polygon.is_empty:
            raw = mem.polygon
            try:
                # Hair-buffer so a blade tip exactly ON the body boundary clips
                # symmetrically regardless of edge orientation (see constant doc).
                poly = raw.buffer(_RIGID_DETECT_BUFFER_MM)
            except Exception:
                poly = raw
            if not poly.is_empty:
                rigid_polys.append(poly)
                rigid_polys_raw.append(raw)
    if not rigid_polys:
        return merged_elems

    # Per fixed_guided_blade instance: compute the licensed buried sub-segments
    # along the blade axis (as [s0, s1] arc-length intervals measured from the
    # blade's node-0 end), per the discriminator above.
    licensed_intervals: dict[str, list[tuple[float, float]]] = {}
    for m in comp.modules:
        if m.module_id != "fixed_guided_blade":
            continue
        mem = by_id.get(m.instance_id)
        if mem is None or mem.centerline is None:
            continue
        cl = mem.centerline
        coords = list(cl.coords)
        if len(coords) < 2:
            continue
        total = cl.length
        if total <= 0.0:
            continue
        # Evaluate the discriminator PER rigid body (a blade may abut several).
        # For each body we (1) clip the buried sub-segments, (2) classify the
        # blade-vs-body relationship as END-ON or TANGENTIAL via the hardened
        # discriminator, and (3) for END-ON bodies license the weld-reach-deep
        # buried intervals.  A body that classifies TANGENTIAL contributes NO
        # licensed interval (its buried elements are left compliant).
        intervals: list[tuple[float, float]] = []
        for poly, poly_raw in zip(rigid_polys, rigid_polys_raw):
            try:
                clipped = cl.intersection(poly)
            except Exception:
                continue
            if clipped.is_empty:
                continue
            geoms = (list(clipped.geoms)
                     if clipped.geom_type.startswith("Multi") else [clipped])
            body_segs = [g for g in geoms
                         if getattr(g, "length", 0.0) > _MIN_BURIED_MM]
            if not body_segs:
                continue

            # [s0, s1] arc-length intervals of this body's buried sub-segments.
            body_intervals: list[tuple[float, float]] = []
            for g in body_segs:
                gc = list(g.coords)
                s_a = cl.project(Point(gc[0]))
                s_b = cl.project(Point(gc[-1]))
                lo, hi = (s_a, s_b) if s_a <= s_b else (s_b, s_a)
                body_intervals.append((lo, hi))
            body_buried = sum(hi - lo for lo, hi in body_intervals)

            # --- the hardened, length-independent discriminator --------------
            # Signal (A): does the blade poke transversely PAST a crossed edge
            # into this body's interior? (load-bearing geometric criterion)
            penetration = _transverse_interior_penetration_mm(cl, poly_raw, body_segs)
            deep_end_on = penetration >= _MIN_PENETRATION_MM

            # Signal (B): a shallow edge-abutting tip weld — the buried run starts
            # at a blade end AND its ABSOLUTE length is within the weld reach.  A
            # tangential pivot fails this because its hub-edge run exceeds reach.
            starts_at_end = any(
                lo <= _SNAP_TOL_MM or hi >= total - _SNAP_TOL_MM
                for lo, hi in body_intervals
            )
            shallow_tip_weld = starts_at_end and body_buried <= _WELD_REACH_MM

            if not (deep_end_on or shallow_tip_weld):
                # TANGENTIAL relative to this body — clamp nothing here.
                continue

            # END-ON: license each end-touching sub-segment's weld-reach-deep
            # portion nearest the blade end.  (A deep-penetration weld also runs
            # from the tip; its buried interval likewise touches a blade end.)
            for lo, hi in body_intervals:
                touches_end0 = lo <= _SNAP_TOL_MM
                touches_end1 = hi >= total - _SNAP_TOL_MM
                if touches_end0 and not touches_end1:
                    intervals.append((0.0, min(hi, _WELD_REACH_MM)))
                elif touches_end1 and not touches_end0:
                    intervals.append((max(lo, total - _WELD_REACH_MM), total))
                elif touches_end0 and touches_end1:
                    # spans the whole blade (fully swallowed) — license the whole
                    # buried run capped at reach from each end is the full blade;
                    # license it entirely (a blade fully inside a body is fused).
                    intervals.append((lo, hi))
                # a mid-floating segment (touches neither end) is rejected.
        if intervals:
            licensed_intervals[m.instance_id] = intervals

    if not licensed_intervals:
        return merged_elems

    def _in_licensed(inst_id: str, s: float) -> bool:
        for lo, hi in licensed_intervals.get(inst_id, ()):
            if lo - 1e-9 <= s <= hi + 1e-9:
                return True
        return False

    # Reclassify buried blade elements: an element is buried if its MIDPOINT's
    # arc-length (projected onto its OWN blade centerline) lies in a licensed
    # interval.  Element node names are namespaced "<instance_id>::n<i>"; the
    # owning instance is the element's namespace prefix.
    out = []
    n_stiffened = 0
    for e in merged_elems:
        if e.family != "blade":
            out.append(e)
            continue
        inst_id = e.name.split("::", 1)[0]
        if inst_id not in licensed_intervals:
            out.append(e)
            continue
        mem = by_id.get(inst_id)
        if mem is None or mem.centerline is None:
            out.append(e)
            continue
        wa = node_world.get(e.node_a)
        wb = node_world.get(e.node_b)
        if wa is None or wb is None:
            out.append(e)
            continue
        from shapely.geometry import Point  # noqa: PLC0415
        mid = Point((wa[0] + wb[0]) / 2.0, (wa[1] + wb[1]) / 2.0)
        try:
            s_mid = mem.centerline.project(mid)
        except Exception:
            out.append(e)
            continue
        if _in_licensed(inst_id, s_mid):
            out.append(replace(
                e,
                area_mm2=e.area_mm2 * _RIGID_STIFFNESS_RATIO,
                inertia_mm4=e.inertia_mm4 * _RIGID_STIFFNESS_RATIO,
                family="rigid_stub",
            ))
            n_stiffened += 1
        else:
            out.append(e)

    if n_stiffened == 0:
        return merged_elems
    return tuple(out)


# ---------------------------------------------------------------------------
# Compliant-body beam model (Q-BEAM-FLEXURE-OVERLAP, 2026-11-12).
#
# A  exact free lengths: a flexure's covered portion is rigid and the element boundary sits AT the body edge
#    (nodes of the flexure chain are re-spaced; no element-midpoint quantisation), for every covering body type.
# B  slender bodies are beams: lever arms and rigid links carry their real section (width x depth) with a
#    Timoshenko shear correction; islands and platforms stay rigid.
# C  root compliance: where a flexure enters a body (or ground) its compliant length is extended by
#    _ROOT_DELTA_OVER_T x its local thickness (equivalent length of the half-plane root rotation compliance,
#    calibrated on a blade built into a large plate block by plate FEA, see the experiment log).
# The flags come from the environment variable FD_BEAM_BODY_MODEL (letters among A, B, C). The model is OFF by
# default: unset or empty = the pre-2026-11-12 behaviour, element-midpoint burial only. Set it to "ABC" to turn
# the full model on. Making it the default is an open owner decision (Q-BEAM-FLEXURE-OVERLAP): it changes
# audit badges and the sizing of already-printed coupon kits.
# ---------------------------------------------------------------------------
import os as _os

_ROOT_DELTA_OVER_T = 0.35         # delta / t, plate-FEA calibration (canonical blade-in-block, see log)
# Double-count guard (run-10 diagnostic, 2026-11-13): where a flexure end enters a body that ingredient B turns into
# a beam AND that body is narrower than this multiple of the flexure's local thickness, B's own bending of the body
# already carries the junction compliance, so the C root extension is skipped there (run 10: a 2 mm tab receiving a
# 0.968 mm blade = 2.07 t; plate FEA shows ~0.19 mm effective extension, the beam model added 0.64 mm with both).
_ROOT_SKIP_BODY_WIDTH_OVER_T = 3.0
_MIN_RIGID_LEN_MM = 0.05          # a covered run / root extension shorter than this is dropped, not modelled as a stub
_RIGID_REF_LEN_MM = 0.3           # rigid stubs shorter than this get their stiffness scaled by (L/ref)^3 (I) and L/ref (A):
                                  # a 0.07 mm stub at x1000 section is ~1e5 times stiffer than its neighbours and
                                  # stalls the finite-stroke Newton solve (precision_reducer example, 2026-11-12)
_SHEAR_KAPPA = 5.0 / 6.0          # rectangular section shear coefficient
_NU_BODY = 0.30


_studio_model = ContextVar("studio_compliant_body", default=False)


@contextmanager
def compliant_body_model():
    """Select the calibrated beam model locally, without changing other requests."""
    token = _studio_model.set(True)
    try:
        yield
    finally:
        _studio_model.reset(token)


def _cb_flags() -> frozenset:
    if _studio_model.get():
        return frozenset("ABC")
    v = _os.environ.get("FD_BEAM_BODY_MODEL")
    if v is None:
        v = ""
    return frozenset(v.upper())


def _rigid_body_polys(comp, by_id):
    """Rigid-body polygons that can cover a flexure: ``(owner_instance_id, buffered, raw, kind)``.
    connectors (island / link): whole polygon; lever: the two ARM rectangles (not the hinge strip; the lever's
    own arms DO cover its own hinge top); notch_hinge: the two lugs (owner excluded)."""
    from flexure_designer_gen3.builder.export import module_outline_and_hole_polys  # noqa: PLC0415
    from shapely.ops import unary_union  # noqa: PLC0415

    def _pair(raw):
        try:
            buf = raw.buffer(_RIGID_DETECT_BUFFER_MM)
        except Exception:
            buf = raw
        return buf, raw

    out = []
    for m in comp.modules:
        entry = MODULE_REGISTRY.get(m.module_id)
        if entry is None:
            continue
        if getattr(entry, "is_connector", False):
            mem = by_id.get(m.instance_id)
            if mem is not None and mem.polygon is not None and not mem.polygon.is_empty:
                buf, raw = _pair(mem.polygon)
                if not buf.is_empty:
                    out.append((m.instance_id, buf, raw, "connector"))
        elif m.module_id in ("lever", "notch_hinge"):
            try:
                polys, _holes = module_outline_and_hole_polys(m)
            except Exception:
                continue
            if len(polys) != 3:
                continue
            if m.module_id == "lever":
                buf, raw = _pair(unary_union([polys[1], polys[2]]))
                out.append((m.instance_id, buf, raw, "lever_arms"))
            else:
                for k in (0, 2):
                    buf, raw = _pair(polys[k])
                    out.append((m.instance_id, buf, raw, "notch_lug"))
    return out


def _flexure_chains(merged_elems, node_world):
    """Maximal paths of one instance's ``family="blade"`` elements between nodes of blade-degree != 2:
    ``[(instance_id, [element_index...], [node_name...])]``. Closed loops are skipped."""
    by_inst: dict[str, list[int]] = {}
    for i, e in enumerate(merged_elems):
        if e.family == "blade":
            by_inst.setdefault(e.name.split("::", 1)[0], []).append(i)
    chains = []
    for inst, idxs in by_inst.items():
        inc: dict[str, list[int]] = {}
        for i in idxs:
            e = merged_elems[i]
            inc.setdefault(e.node_a, []).append(i)
            inc.setdefault(e.node_b, []).append(i)
        used: set[int] = set()
        for start in sorted(n for n, v in inc.items() if len(v) != 2):
            for first in inc[start]:
                if first in used:
                    continue
                nodes = [start]
                eids = []
                cur, ei = start, first
                while True:
                    used.add(ei)
                    e = merged_elems[ei]
                    nxt = e.node_b if e.node_a == cur else e.node_a
                    eids.append(ei)
                    nodes.append(nxt)
                    cur = nxt
                    if len(inc[cur]) != 2:
                        break
                    ei = next(j for j in inc[cur] if j != ei)
                    if ei in used:
                        break
                if all(n in node_world for n in nodes):
                    chains.append((inst, eids, nodes))
    return chains


def _chain_licensed_intervals(cl, total, bodies, inst, poly_cache=None):
    """Licensed covered arc-length intervals of one flexure chain (END-ON discriminator, per body)."""
    from shapely.geometry import Point  # noqa: PLC0415
    intervals: list[tuple[float, float]] = []
    for owner, poly, poly_raw, kind in bodies:
        if owner == inst and kind != "lever_arms":
            continue
        try:
            clipped = cl.intersection(poly)
        except Exception:
            continue
        if clipped.is_empty:
            continue
        geoms = list(clipped.geoms) if clipped.geom_type.startswith("Multi") else [clipped]
        body_segs = [g for g in geoms if getattr(g, "length", 0.0) > _MIN_BURIED_MM]
        if not body_segs:
            continue
        body_intervals = []
        for g in body_segs:
            gc = list(g.coords)
            s_a = cl.project(Point(gc[0])); s_b = cl.project(Point(gc[-1]))
            body_intervals.append((min(s_a, s_b), max(s_a, s_b)))
        body_buried = sum(hi - lo for lo, hi in body_intervals)
        penetration = _transverse_interior_penetration_mm(cl, poly_raw, body_segs)
        deep_end_on = penetration >= _MIN_PENETRATION_MM
        starts_at_end = any(lo <= _SNAP_TOL_MM or hi >= total - _SNAP_TOL_MM for lo, hi in body_intervals)
        shallow_tip_weld = starts_at_end and body_buried <= _WELD_REACH_MM
        if not (deep_end_on or shallow_tip_weld):
            continue
        # exact extents: the detection polygon is hair-buffered (_RIGID_DETECT_BUFFER_MM), which lengthens the covered
        # run at its inner end by the buffer (perpendicular entry, or a blade running along the body edge past a
        # corner); take it back off. (Clipping with the raw polygon instead is unreliable for a centreline lying
        # exactly ON the boundary.)
        exact = []
        for lo, hi in body_intervals:
            lo = lo if lo <= _SNAP_TOL_MM else lo + _RIGID_DETECT_BUFFER_MM
            hi = hi if hi >= total - _SNAP_TOL_MM else hi - _RIGID_DETECT_BUFFER_MM
            exact.append((lo, hi))
        body_intervals = exact
        for lo, hi in body_intervals:
            t0 = lo <= _SNAP_TOL_MM
            t1 = hi >= total - _SNAP_TOL_MM
            if t0 and not t1:
                intervals.append((0.0, min(hi, _WELD_REACH_MM)))
            elif t1 and not t0:
                intervals.append((max(lo, total - _WELD_REACH_MM), total))
            elif t0 and t1:
                intervals.append((lo, hi))
    return intervals


def _rigidified(e, length_mm: float, **kw):
    """``e`` as a rigid stub of ``length_mm`` (area/inertia x _RIGID_STIFFNESS_RATIO, scaled down for very short stubs)."""
    f = min(1.0, max(length_mm, 1e-9) / _RIGID_REF_LEN_MM)
    return replace(e, area_mm2=e.area_mm2 * _RIGID_STIFFNESS_RATIO * f,
                   inertia_mm4=e.inertia_mm4 * _RIGID_STIFFNESS_RATIO * f ** 3,
                   family="rigid_stub", length_mm=length_mm, **kw)


def _local_thickness(e) -> float:
    return math.sqrt(12.0 * e.inertia_mm4 / e.area_mm2) if e.area_mm2 > 0 and e.inertia_mm4 > 0 else 0.0


def _b_beam_body_width_at_node(comp, merged_elems, node_name, own_inst):
    """Section width of the body ingredient B models as a beam (lever arm / rigid link) that meets ``node_name``,
    or None if no such body is incident there (ground, islands, other rigid bodies keep the C root extension).
    With several such bodies the widest is returned."""
    from flexure_designer_gen3.builder.modules.lever import _ARM_WIDTH_MM  # noqa: PLC0415
    mod_of = {m.instance_id: m for m in comp.modules}
    widths = []
    for e in merged_elems:
        if e.family != "rigid_stub" or node_name not in (e.node_a, e.node_b) or "::" not in e.name:
            continue
        inst, suffix = e.name.split("::", 1)
        m = mod_of.get(inst)
        if m is None or inst == own_inst:
            continue
        if m.module_id == "lever" and suffix in ("in_arm", "out_arm"):
            widths.append(_ARM_WIDTH_MM)
        elif m.module_id == "rigid_link_straight" and suffix == "link":
            widths.append(float((m.parameters or {}).get("link_width_mm", 4.0)))
    return max(widths) if widths else None


def _exact_layout_pass(comp, merged_nodes, merged_elems, node_world, terminal_names, *, root: bool):
    """Ingredients A (+ C when ``root``). Returns ``(nodes, elems, stats)``; on any geometry error returns the
    inputs unchanged. See the block comment above."""
    stats = {"chains": 0, "relaid": 0, "legacy_fallback": 0, "floor_hit": 0, "root_hairpins": 0}
    try:
        from flexure_designer_gen3.builder.render_members import render_members  # noqa: PLC0415
        from shapely.geometry import LineString  # noqa: PLC0415
        by_id = render_members(comp).by_id()
        bodies = _rigid_body_polys(comp, by_id)
    except Exception:
        return merged_nodes, merged_elems, stats
    chains = _flexure_chains(merged_elems, node_world)
    inc: dict[str, int] = {}
    for e in merged_elems:
        inc[e.node_a] = inc.get(e.node_a, 0) + 1
        inc[e.node_b] = inc.get(e.node_b, 0) + 1

    new_pos: dict[str, tuple[float, float]] = {}
    elem_new: dict[int, object] = {}
    add_nodes = []
    add_elems = []
    rename_end: dict[int, tuple[str, str]] = {}     # element index -> (old node, new node) for hairpin starts/ends
    legacy_cover: dict[int, bool] = {}

    for ci, (inst, eids, nodes) in enumerate(chains):
        stats["chains"] += 1
        try:
            coords = [node_world[n] for n in nodes]
            P0 = coords[0]; P1 = coords[-1]
            total = math.hypot(P1[0] - P0[0], P1[1] - P0[1])
            if total <= 1e-9:
                continue
            ux, uy = (P1[0] - P0[0]) / total, (P1[1] - P0[1]) / total
            n = len(eids)
            # straight chain required
            straight = all(abs((c[0] - P0[0]) * uy - (c[1] - P0[1]) * ux) < 1e-6 for c in coords)
            ends_ok = [inc.get(nodes[0], 0) >= 2 or nodes[0] in terminal_names,
                       inc.get(nodes[-1], 0) >= 2 or nodes[-1] in terminal_names]   # a free tip: incidence 1, not a port
            interior_ok = all(inc.get(nm, 0) == 2 and nm not in terminal_names for nm in nodes[1:-1])
            cl = LineString(coords)
            intervals = _chain_licensed_intervals(cl, total, bodies, inst)
            c0 = max([hi for lo, hi in intervals if lo <= _SNAP_TOL_MM], default=0.0)
            c1 = max([total - lo for lo, hi in intervals if hi >= total - _SNAP_TOL_MM], default=0.0)
            if not ends_ok[0]:
                c0 = 0.0
            if not ends_ok[1]:
                c1 = 0.0
            e_first, e_last = merged_elems[eids[0]], merged_elems[eids[-1]]
            d0 = _ROOT_DELTA_OVER_T * _local_thickness(e_first) if (root and ends_ok[0]) else 0.0
            d1 = _ROOT_DELTA_OVER_T * _local_thickness(e_last) if (root and ends_ok[1]) else 0.0
            if root and "B" in _cb_flags():
                for _end, _e, _nm in ((0, e_first, nodes[0]), (1, e_last, nodes[-1])):
                    _w = _b_beam_body_width_at_node(comp, merged_elems, _nm, inst)
                    if _w is not None and _w < _ROOT_SKIP_BODY_WIDTH_OVER_T * _local_thickness(_e):
                        if _end == 0:
                            d0 = 0.0
                        else:
                            d1 = 0.0
            if c0 <= 0.0 and c1 <= 0.0 and d0 <= 0.0 and d1 <= 0.0:
                continue
            if not (straight and interior_ok):
                # cannot re-space: fall back to element-midpoint rigidification of the covered part
                stats["legacy_fallback"] += 1
                cum = [0.0]
                for a, b in zip(coords[:-1], coords[1:]):
                    cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
                for k, ei in enumerate(eids):
                    s_mid = 0.5 * (cum[k] + cum[k + 1])
                    if s_mid <= c0 or s_mid >= total - c1:
                        legacy_cover[ei] = True
                continue
            tol = 1e-6
            hp0 = (d0 - c0) > _MIN_RIGID_LEN_MM      # root extension reaches beyond the chain end (hairpin start)
            hp1 = (d1 - c1) > _MIN_RIGID_LEN_MM
            r0 = max(c0 - d0, 0.0); r1 = max(c1 - d1, 0.0)
            k0 = 1 if r0 > _MIN_RIGID_LEN_MM else 0
            k1 = 1 if r1 > _MIN_RIGID_LEN_MM else 0
            s_start = r0 if k0 else ((c0 - d0) if hp0 else 0.0)
            s_end = (total - r1) if k1 else ((total + (d1 - c1)) if hp1 else total)
            n_c = n - k0 - k1
            if n_c < 1 or (s_end - s_start) < 0.5 * (total / n):
                stats["floor_hit"] += 1
                stats["legacy_fallback"] += 1
                cum = [0.0]
                for a, b in zip(coords[:-1], coords[1:]):
                    cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
                cov = [(0.5 * (cum[k] + cum[k + 1]) <= c0 or 0.5 * (cum[k] + cum[k + 1]) >= total - c1) for k in range(n)]
                if all(cov):
                    cov[n // 2] = False
                for k, ei in enumerate(eids):
                    if cov[k]:
                        legacy_cover[ei] = True
                continue
            # node positions along the chain
            S = [0.0] * (n + 1)
            S[0] = s_start if not k0 else 0.0
            if k0:
                S[1] = r0
            lc = (s_end - s_start) / n_c
            for j in range(n_c + 1):
                S[k0 + j] = s_start + j * lc
            if k1:
                S[n] = total
            # the first compliant node of each rigid side is s_start / s_end (set above)
            lens = [S[j + 1] - S[j] for j in range(n)]
            if min(lens) <= 1e-9:
                raise ValueError("degenerate layout")
            for j in range(1, n):          # interior nodes move (the end nodes keep their place unless hairpin)
                nm = nodes[j]
                new_pos[nm] = (P0[0] + ux * S[j], P0[1] + uy * S[j])
            # hairpin: a new node carries the compliant start / end, tied to the old end node by a rigid link
            def _hairpin(end_idx, s_pos, tag):
                old = nodes[end_idx]
                newname = f"{inst}::rt{ci}{tag}"
                add_nodes.append((newname, (P0[0] + ux * s_pos, P0[1] + uy * s_pos), old))
                ei = eids[0] if end_idx == 0 else eids[-1]
                rename_end[ei] = (old, newname)
                eref = merged_elems[ei]
                add_elems.append(_rigidified(
                    eref, abs(s_pos - (0.0 if end_idx == 0 else total)),
                    name=f"{inst}::rtl{ci}{tag}", node_a=old, node_b=newname))
                stats["root_hairpins"] += 1
            if hp0:
                _hairpin(0, S[0], "a")
            if hp1:
                _hairpin(len(nodes) - 1, S[n], "b")
            for j, ei in enumerate(eids):
                e = merged_elems[ei]
                rigid = (k0 and j == 0) or (k1 and j == n - 1)
                elem_new[ei] = _rigidified(e, lens[j]) if rigid else replace(e, length_mm=lens[j])
            stats["relaid"] += 1
        except Exception:
            stats["legacy_fallback"] += 1
            continue

    if not (new_pos or elem_new or add_nodes or legacy_cover):
        return merged_nodes, merged_elems, stats
    out_nodes = []
    from flexure_designer_gen3.nonlinear import NonlinearNode  # noqa: PLC0415
    ref = {nd.name: nd for nd in merged_nodes}
    for nd in merged_nodes:
        if nd.name in new_pos:
            x, y = new_pos[nd.name]
            out_nodes.append(replace(nd, x_mm=x, y_mm=y))
        else:
            out_nodes.append(nd)
    for newname, (x, y), old in add_nodes:
        out_nodes.append(NonlinearNode(name=newname, x_mm=x, y_mm=y, role="hinge_interior", fixed=False))
    out_elems = []
    for i, e in enumerate(merged_elems):
        e2 = elem_new.get(i, e)
        if i in rename_end:
            old, new = rename_end[i]
            e2 = replace(e2, node_a=new if e2.node_a == old else e2.node_a, node_b=new if e2.node_b == old else e2.node_b)
        if i in legacy_cover:
            e2 = replace(e2, area_mm2=e2.area_mm2 * _RIGID_STIFFNESS_RATIO,
                         inertia_mm4=e2.inertia_mm4 * _RIGID_STIFFNESS_RATIO, family="rigid_stub")
        out_elems.append(e2)
    out_elems.extend(add_elems)
    return tuple(out_nodes), tuple(out_elems), stats


def _design_depth_mm(comp) -> float:
    vals = []
    for m in comp.modules:
        p = m.parameters or {}
        if m.module_id in ("fixed_guided_blade", "fixed_fixed_blade", "lever", "notch_hinge", "cross_spring_pivot"):
            vals.append(float(p.get("out_of_plane_thickness_mm", 3.0) or 3.0))
    if not vals:
        return 3.0
    vals.sort()
    return vals[len(vals) // 2]


def _compliant_body_elements(comp, merged_elems):
    """Ingredient B: lever arms and rigid links become beams of their real section (Timoshenko-corrected)."""
    from flexure_designer_gen3.builder.modules.lever import _ARM_WIDTH_MM  # noqa: PLC0415
    mod_of = {m.instance_id: m for m in comp.modules}
    depth = _design_depth_mm(comp)
    Es = sorted(e.E_mpa for e in merged_elems if e.family == "blade")
    E_design = Es[len(Es) // 2] if Es else 200000.0
    out = []
    for e in merged_elems:
        if e.family != "rigid_stub":
            out.append(e); continue
        inst = e.name.split("::", 1)[0]
        m = mod_of.get(inst)
        if m is None:
            out.append(e); continue
        suffix = e.name.split("::", 1)[1] if "::" in e.name else ""
        if m.module_id == "lever" and suffix in ("in_arm", "out_arm"):
            w = _ARM_WIDTH_MM
            d = float((m.parameters or {}).get("out_of_plane_thickness_mm", 3.0) or 3.0)
            share = 0.25            # arm is loaded like a cantilever from the pivot
            E = e.E_mpa
        elif m.module_id == "rigid_link_straight" and suffix == "link":
            w = float((m.parameters or {}).get("link_width_mm", 4.0))
            d = depth
            share = 1.0             # a link is loaded at both ends (fixed-guided)
            E = E_design
        else:
            out.append(e); continue
        L = e.length_mm
        if L <= 0:
            out.append(e); continue
        A = w * d
        I = d * w ** 3 / 12.0
        G = E / (2.0 * (1.0 + _NU_BODY))
        phi = 12.0 * E * I / (_SHEAR_KAPPA * G * A * L * L)
        out.append(replace(e, E_mpa=E, area_mm2=A, inertia_mm4=I / (1.0 + share * phi)))
    return tuple(out)



# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def lower_composition_to_model(
    comp: Composition,
    snap_tol_mm: float = _SNAP_TOL_MM,
    allow_output_fallback: bool = False,
) -> LoweredModel:
    """Merge all registered module fragments in *comp* into a single
    :class:`NonlinearModel` suitable for :func:`verify_finite_stroke`.

    Raises
    ------
    ValueError
        If the composed model is not connected (as determined by
        :func:`flexure_designer_gen3.nonlinear.validate_connectivity`).
    KeyError
        If a module_id is not found in MODULE_REGISTRY.
    """
    # Step 1: build per-instance fragments for every registered module.
    frags = []
    for m in comp.modules:
        if m.module_id not in MODULE_REGISTRY:
            raise KeyError(
                f"module_id {m.module_id!r} not in MODULE_REGISTRY; "
                f"available: {sorted(MODULE_REGISTRY)}"
            )
        frags.append(_fragment_for(m))

    if not frags:
        raise ValueError("composition has no modules")

    # Step 2: collect all nodes and all port terminals.
    all_nodes = [n for f in frags for n in f.nodes]
    # Map terminal node_name -> world (x, y) for coincidence testing.
    terminal_world: dict[str, tuple[float, float]] = {}
    for f in frags:
        for t in f.port_terminals:
            terminal_world[t.node_name] = (t.world_x_mm, t.world_y_mm)

    # Step 3: union-find on terminal names to merge coincident ports.
    term_names = sorted(terminal_world)          # sorted for determinism
    parent: dict[str, str] = {nm: nm for nm in term_names}
    tol2 = snap_tol_mm ** 2
    for i in range(len(term_names)):
        ni = term_names[i]
        xi, yi = terminal_world[ni]
        for j in range(i + 1, len(term_names)):
            nj = term_names[j]
            xj, yj = terminal_world[nj]
            if (xi - xj) ** 2 + (yi - yj) ** 2 <= tol2:
                _union(parent, ni, nj)

    # survivor[nm] is the canonical name for terminal nm after merging.
    survivor: dict[str, str] = {nm: _find(parent, nm) for nm in term_names}

    # Names of non-survivor terminal nodes (to be dropped from node list).
    dropped: frozenset[str] = frozenset(
        nm for nm in term_names if survivor[nm] != nm
    )

    # Step 4: assemble merged node tuple (drop superseded terminal nodes).
    # Interior (non-terminal) nodes are always kept.
    terminal_node_names: frozenset[str] = frozenset(term_names)
    merged_nodes = tuple(
        n for n in all_nodes
        if n.name not in dropped
    )

    # Verify no duplicate node names (sanity).
    _names = [n.name for n in merged_nodes]
    if len(_names) != len(set(_names)):
        dupes = [nm for nm in set(_names) if _names.count(nm) > 1]
        raise RuntimeError(
            f"BUG: merged node list has duplicates: {dupes}"
        )

    # Step 5: rewrite element endpoints to use survivor names.
    # Interior node names that are not port terminals pass through unchanged.
    def _remap(name: str) -> str:
        return survivor.get(name, name)

    merged_elems = tuple(
        replace(e, node_a=_remap(e.node_a), node_b=_remap(e.node_b))
        for f in frags
        for e in f.elements
    )

    # Step 5b: BURIAL FIX (2026-06-17). Stiffen blade elements welded INSIDE a
    # rigid body so only the effective free length bends — matching the realized
    # FEA (the isolated per-blade _analysis is burial-blind and over-counts the
    # buried length as compliant). Lowering-only: per-primitive _analysis and the
    # isolation _audit path are untouched. node_world maps each merged node name
    # to its rest-state world (x, y) for the element-midpoint burial test.
    node_world = {n.name: (n.x_mm, n.y_mm) for n in merged_nodes}
    _flags = _cb_flags()
    if "A" in _flags:
        _terminal_names = set(survivor.values()) | set(term_names)
        merged_nodes, merged_elems, _cb_stats = _exact_layout_pass(
            comp, merged_nodes, merged_elems, node_world, _terminal_names, root="C" in _flags)
    else:
        merged_elems = _stiffen_buried_blade_elements(comp, merged_elems, node_world)
    if "B" in _flags:
        merged_elems = _compliant_body_elements(comp, merged_elems)

    # Step 6: resolve anchors -> fixed_dofs, input_node, output_node, loads.
    # An anchor is matched to the survivor node whose world position is within
    # snap_tol_mm.  We build a lookup: world_pos -> survivor node_name for
    # every port terminal.
    # Use the survivor's world coords (all coincident ports share the same
    # coords within snap_tol; we just pick the survivor terminal's coords).
    survivor_pos: dict[str, tuple[float, float]] = {}  # survivor_name -> world (x,y)
    for nm in term_names:
        sv = survivor[nm]
        if sv not in survivor_pos:
            survivor_pos[sv] = terminal_world[nm]

    def _node_at(wx: float, wy: float) -> str | None:
        for sv, (x, y) in survivor_pos.items():
            if (x - wx) ** 2 + (y - wy) ** 2 <= tol2:
                return sv
        return None

    fixed_dofs: list[tuple[str, int]] = []
    input_node: str | None = None
    input_anchor_id: str | None = None
    output_node: str | None = None
    output_anchor_id: str | None = None
    in_dof_idx: int = 1   # default: y-direction
    out_dof_idx: int = 1

    anchor_nodes = []
    for a in comp.anchors:
        nm = _node_at(a.x_mm, a.y_mm)
        if nm is None:
            continue  # anchor doesn't land on any port — no effect on model

        anchor_nodes.append((a.id, nm))
        if a.role == "mount":
            # Pin the DOFs specified in anchor.pin_dofs (default ("x","y","rz")).
            for dof_label in a.pin_dofs:
                dof_idx = _PIN_DOF_MAP.get(dof_label)
                if dof_idx is not None:
                    fixed_dofs.append((nm, dof_idx))
        elif a.role == "input":
            input_node = nm
            input_anchor_id = a.id
            in_dof_idx = _AXIS_TO_DOF.get(a.force_axis, 1)
        elif a.role == "output":
            output_node = nm
            output_anchor_id = a.id
            out_dof_idx = _AXIS_TO_DOF.get(a.motion_axis, 1)

    # Output-anchor resolution (reviewer P2, fail closed). If the composition has an
    # output anchor that did NOT resolve onto a module port, raise rather than silently
    # measuring the input node (which yields a false unity ratio). Fall back to the input
    # node only when there is genuinely no output anchor (internal fixtures), or when a
    # caller explicitly opts in via allow_output_fallback.
    if output_node is None:
        if any(a.role == "output" for a in comp.anchors) and not allow_output_fallback:
            raise ValueError(
                "composition has an output anchor not coincident with any module port; "
                "it cannot be measured. Snap the output anchor onto a port, or pass "
                "allow_output_fallback=True for an internal fixture with no resolvable output."
            )
        output_node = input_node
        out_dof_idx = in_dof_idx

    # Step 7: build base_loads (unit force in the input direction).
    base_loads: dict[str, tuple[float, float, float]] = {}
    if input_node is not None:
        load = [0.0, 0.0, 0.0]
        load[in_dof_idx] = 1.0
        base_loads[input_node] = (load[0], load[1], load[2])

    # Step 8: collect motion_transforms from all fragments.
    #
    # If a fragment declares a motion_transform whose endpoints (after survivor
    # remapping) match the composition's resolved input/output nodes, that
    # fragment is the authoritative sign witness — trust it over any synthetic
    # same-sign assumption.  This allows inverting primitives (e.g. the lever,
    # which declares sign="opposite") to have their sign correctly propagated
    # to verify_finite_stroke without being overridden by a hard-coded "same".
    #
    # When NO fragment covers the resolved input→output pair (e.g. pure-blade
    # compositions where blades declare no motion_transforms), fall back to a
    # synthetic same-sign witness so existing guide compositions continue to
    # produce sign_ok=True.
    _axis_label = ["x", "y", "theta"]
    # Remap each fragment transform's endpoint node-names through the survivor map.
    frag_transforms = []
    for f in frags:
        for mt in f.motion_transforms:
            mt2 = dict(mt)
            mt2["input_port"] = survivor.get(mt.get("input_port"), mt.get("input_port"))
            mt2["output_port"] = survivor.get(mt.get("output_port"), mt.get("output_port"))
            frag_transforms.append(mt2)
    # A fragment declaring the composition's actual input->output kinematics is
    # the authoritative sign witness — trust it over the synthetic same-sign
    # assumption.
    has_authoritative = any(
        mt.get("input_port") == input_node and mt.get("output_port") == output_node
        for mt in frag_transforms
    )
    if has_authoritative:
        all_transforms = tuple(frag_transforms)
    else:
        synth = ()
        if input_node is not None and output_node is not None:
            synth = ({"input_port": input_node, "input_dof": _axis_label[in_dof_idx],
                      "output_port": output_node, "output_dof": _axis_label[out_dof_idx],
                      "ratio_input_to_output": 1.0, "sign": "same"},)
        all_transforms = synth + tuple(frag_transforms)

    # Choose a fallback port name for the connectivity guard when no input/output
    # anchor was resolved: the first survivor terminal serves as the BFS root so
    # validate_connectivity can walk the graph. This affects ONLY the model's
    # input_port/output_port (the guard's root); the LoweredModel's
    # input_dof/output_dof below record the REAL resolved node ("" if none), so a
    # direct caller can still detect the no-anchor case.
    _sorted_survivors = sorted(survivor_pos.keys())
    _fallback_port = _sorted_survivors[0] if _sorted_survivors else ""
    _input_for_check = input_node if input_node else _fallback_port
    _output_for_check = output_node if output_node else _fallback_port

    # Step 9: build the NonlinearModel.
    model = NonlinearModel(
        nodes=merged_nodes,
        elements=merged_elems,
        input_port=_input_for_check,
        output_port=_output_for_check,
        motion_transforms=all_transforms,
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )

    # Step 10: connectivity guard.
    from flexure_designer_gen3.nonlinear import validate_connectivity
    ok, diag = validate_connectivity(model)
    if not ok:
        raise ValueError(f"lowered model is not connected: {diag}")

    input_dof = (input_node or "", in_dof_idx)
    output_dof = (output_node or "", out_dof_idx)

    # Step 11: resolve twin_input_dof for mirror compositions.
    #
    # Detection: any composition that contains at least one module instance whose
    # instance_id starts with "mir_" was built by mirror() (mirror.py's
    # _namespace_comp prefixes all twin instance_ids with "mir_").
    #
    # Twin input node recovery: NAME-based, not geometric. mirror() namespaces
    # every twin node as "mir_<module>::<port>", so the twin input node is
    # literally the mir_-prefixed counterpart of the primary input node. The
    # previous approach re-derived the mirror axis as output.x — silently
    # duplicating mirror()'s OLD default; when mirror() learned to pick the
    # output module's symmetry plane (2026-06-13) the two derivations
    # disagreed and twin resolution failed. The name route is axis-independent
    # and dedupe-aware: if the input-bearing twin module was (incorrectly)
    # dropped, the node is absent and this honestly resolves to None.
    twin_input_dof: tuple[str, int] | None = None
    has_twin_modules = any(m.instance_id.startswith("mir_") for m in comp.modules)
    if has_twin_modules and input_node is not None:
        _mod, _, _port = input_node.partition("::")
        _cand = f"mir_{_mod}::{_port}"
        if any(n.name == _cand for n in model.nodes):
            twin_input_dof = (_cand, in_dof_idx)

    return LoweredModel(
        model=model,
        input_dof=input_dof,
        output_dof=output_dof,
        base_loads=base_loads,
        fixed_dofs=fixed_dofs,
        notes=(),
        twin_input_dof=twin_input_dof,
        synthetic_sign_witness=bool(not has_authoritative and input_node is not None
                                    and output_node is not None),
        input_anchor_id=input_anchor_id,
        output_anchor_id=output_anchor_id,
        anchor_nodes=tuple(anchor_nodes),
    )


# ---------------------------------------------------------------------------
# Dual-drive load helper
# ---------------------------------------------------------------------------

def dual_drive_loads(
    lowered: LoweredModel,
    mode: Literal["common", "differential"],
    magnitude: float = 1.0,
) -> dict[str, tuple[float, float, float]]:
    """Build a two-entry load dict for dual-actuator drive.

    Parameters
    ----------
    lowered:
        A LoweredModel produced from a mirrored composition (must have
        twin_input_dof resolved to a non-None value).
    mode:
        "common"       → both inputs driven with the same sign (+magnitude each).
                         Models the Z-piston DOF: symmetric loads, tilt cancels.
        "differential" → inputs driven with opposite signs (+magnitude primary,
                         -magnitude twin).
                         Models the tilt DOF: antisymmetric loads, Z cancels.
    magnitude:
        Load magnitude applied at each input (N or consistent units). Default 1.0.

    Returns
    -------
    dict {node_name: (Fx, Fy, M)} with exactly two entries: one for the primary
    input node (from lowered.base_loads, scaled by magnitude) and one for the
    twin input node (same axis, ±magnitude).

    Raises
    ------
    ValueError
        If lowered.twin_input_dof is None — the composition is not mirrored or
        the twin input position could not be resolved onto a FE node.
    """
    if lowered.twin_input_dof is None:
        raise ValueError(
            "dual_drive_loads: twin_input_dof is None — this LoweredModel does not "
            "come from a mirrored composition or the twin input node could not be "
            "resolved (check that the composition contains mir_-prefixed modules and "
            "that the reflected input position coincides with a FE port node)."
        )

    primary_node, dof_idx = lowered.input_dof
    twin_node, _twin_dof_idx = lowered.twin_input_dof

    # Build primary load at magnitude (same axis as the unit base_loads).
    primary_base = lowered.base_loads.get(primary_node, (0.0, 0.0, 0.0))
    scale = magnitude / max(abs(v) for v in primary_base) if any(v != 0.0 for v in primary_base) else magnitude
    primary_load: tuple[float, float, float] = (
        primary_base[0] * scale,
        primary_base[1] * scale,
        primary_base[2] * scale,
    )

    # Twin load: same axis as primary, sign depends on mode.
    twin_sign = 1.0 if mode == "common" else -1.0
    twin_load: tuple[float, float, float] = (
        primary_base[0] * scale * twin_sign,
        primary_base[1] * scale * twin_sign,
        primary_base[2] * scale * twin_sign,
    )

    return {primary_node: primary_load, twin_node: twin_load}
