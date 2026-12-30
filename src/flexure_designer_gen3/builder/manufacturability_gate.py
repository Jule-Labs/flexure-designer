"""Manufacturability gate — the fail-closed rendered-geometry validity authority.

Part 1: rest-state geometry checks (crossing, illegal overlap, min-gap, islands,
envelope, dropped pieces) on the member-preserving RenderedAssembly (C1), each
naming the offending member ids, plus an annotated overlay. Part 2 adds
motion-clearance + grounding; Part 3 wires the gate into the five consumers.

Spec: docs/superpowers/specs/2026-06-14-manufacturability-gate-design.md
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


def _fin(x):
    """Strict-JSON-safe float: NaN/Inf → None."""
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


@dataclass(frozen=True)
class GateFailure:
    check_id: str
    severity: str
    message: str
    offending_ids: tuple[str, ...]
    bbox_mm: tuple[float, float, float, float] | None
    measured_mm: float | None = None   # process-limit checks: the offending width ...
    limit_mm: float | None = None      # ... and the limit it misses

    def to_dict(self) -> dict:
        return {
            "check_id": self.check_id,
            "severity": self.severity,
            "message": self.message,
            "offending_ids": list(self.offending_ids),
            "bbox_mm": [
                _fin(v) for v in self.bbox_mm
            ] if self.bbox_mm is not None else None,
            "measured_mm": _fin(self.measured_mm),
            "limit_mm": _fin(self.limit_mm),
        }


# Checks that compare a drawn width with what the process can make. They decide whether a
# part is manufacturing-ready. They say nothing about the mechanics of the drawn geometry,
# so the audit badge does not depend on them (issue #40). Every other check is about the
# geometry itself (crossing, overlap, grounding, motion), which the beam model assumes.
PROCESS_LIMIT_CHECKS = frozenset({"min_feature_thickness", "min_web", "min_gap"})


@dataclass(frozen=True)
class GateResult:
    passed: bool
    process: str
    failures: tuple[GateFailure, ...]
    checks_run: tuple[str, ...]
    overlay_svg: bytes | None
    deferred_checks: tuple[str, ...] = ()   # checks not yet implemented — NOT passes
    limits: Any = None                      # the ProcessLimits the gate used

    def passed_except(self, checks) -> bool:
        """No blocking failure outside ``checks``."""
        return not any(f.severity in ("fail", "error") and f.check_id not in checks
                       for f in self.failures)

    @property
    def geometry_passed(self) -> bool:
        return self.passed_except(PROCESS_LIMIT_CHECKS)

    @property
    def process_limits_passed(self) -> bool:
        return not any(f.severity in ("fail", "error") and f.check_id in PROCESS_LIMIT_CHECKS
                       for f in self.failures)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "geometry_passed": self.geometry_passed,
            "process_limits_passed": self.process_limits_passed,
            "limits": self.limits.to_dict() if self.limits is not None else None,
            "process": self.process,
            "failures": [f.to_dict() for f in self.failures],
            "checks_run": list(self.checks_run),
            "deferred_checks": list(self.deferred_checks),
            "has_overlay": self.overlay_svg is not None,
        }


from flexure_designer_gen3.builder.render_members import (  # noqa: E402
    RenderedAssembly,
    render_members,
)


@dataclass(frozen=True)
class _GateContext:
    comp: Any
    process: str
    assembly: RenderedAssembly
    attached: frozenset            # frozenset[frozenset[str]] — connectivity adjacency
    plate_geom: Any = None         # shapely Polygon from refine_slot_plate (cached once)
    plate_report: Any = None       # dict report from refine_slot_plate (cached once)
    # contact_regions: the spatially-bounded touch LICENSE — frozenset(pair) ->
    # shapely Polygon, a small region around each declared joint within which two
    # connected members may legitimately overlap. ``attached`` says a pair is
    # joined SOMEWHERE; ``contact_regions`` says WHERE that join is, so overlap
    # AWAY from the joint still fails (reviewer Part-2 F2). None == no local
    # license (any overlap of a non-connected pair fails, as before).
    contact_regions: Any = None    # dict[frozenset[str], shapely Polygon] | None
    limits: Any = None             # ProcessLimits; None == the built-in limits of `process`
    # (Part 2 adds: process solids, solved deformations)


def _attached_pairs(comp) -> frozenset:
    """Member pairs joined by a connectivity port-edge (allowed to touch).

    Part-1 allowed-touch model: ONLY explicit connectivity port-edges between two
    real module instances. UX ``Group``s are deliberately NOT included — a
    ``Group`` is documented as pure UX with no audit/physics effect
    (``composition.py``), so a grouping must not license overlap/crossing
    (reviewer F2). Anchor refs (bare "mount_base", no dot) are filtered out. The
    local, spatially-bounded ContactRegion refinement is Part 2.

    On any connectivity failure this returns the pairs found so far (an empty or
    partial set over-reports crossings — the SAFE, fail-closed direction for a
    gate — rather than hiding a real crossing).
    """
    from flexure_designer_gen3.builder.connectivity import (  # noqa: PLC0415
        build_connectivity_graph,
    )

    member_ids = {m.instance_id for m in comp.modules}
    pairs: set = set()
    try:
        graph = build_connectivity_graph(comp)
        for ra, rb in graph.edges:
            ia, ib = ra.split(".")[0], rb.split(".")[0]
            if ia != ib and ia in member_ids and ib in member_ids:
                pairs.add(frozenset((ia, ib)))
    except Exception:
        pass
    return frozenset(pairs)


# Shape-adaptive weld licensing (reviewer Part-2 F2, refined 2026-06-14).
#
# A connected pair's licensed contact region is derived from the ACTUAL weld
# shape, not a fixed disc centred on the joint node. The fixed-disc model
# false-FAILED the catalog ``parallel_guide``: a blade END that EMBEDS ~5 mm into
# a stage welds over a region extending farther than the old 3 mm disc, so part
# of the LEGITIMATE weld read as "overlap away from the joint" (and tripped
# motion_clearance every stroke). The license must follow the real weld whatever
# its extent — as long as that overlap is contiguous with a declared joint.
#
# Construction (per connected pair):
#   1. Joint points J = world coords of the pair's connectivity edges.
#   2. inter = A_rest.intersection(B_rest). Split into connected components.
#   3. Keep components TOUCHING a joint (within _JOINT_TOUCH_TOL_MM of some J);
#      clip each kept component to a disc of _WELD_REACH_MM around the joints.
#      The clip bounds how far a weld may run from its joint — it licenses a deep
#      embed (parallel_guide ~5 mm) but NOT a blade lying flat along another
#      blade (the F2 fold's ~11 mm sliver, which touches the joint but runs far),
#      so the F2 far-overlap defect stays caught.
#   4. Union the clipped welds with a small fallback disc (_FALLBACK_RADIUS_MM)
#      so a zero-overlap declared joint still licenses a hair of touch.
#   5. Buffer the result by _MOTION_ALLOWANCE_MM so the DEFORMED weld (which
#      shifts by up to the stroke travel) stays covered through motion.
#
# Constants tuned 2026-06-14 against the verification set (margins reported in
# the experiment log / task report):
#   * _WELD_REACH_MM = 5.5 covers parallel_guide's 5.0 mm embed (residual 0.0)
#     and simple_guide's 2.0 mm weld with margin, while leaving the F2 fold's
#     overlap ~0.87 mm² UNlicensed (> the 0.05 mm² overlap epsilon) — the hole
#     stays closed with a comfortable ~17x margin over the epsilon.
#   * _MOTION_ALLOWANCE_MM = 1.5 covers small-stroke weld movement + numerical
#     margin without re-opening the far-overlap hole.
#   * _JOINT_TOUCH_TOL_MM = 0.75 — a component "touches" the joint if within
#     this of J (covers numeric grazing at the shared port).
#   * _FALLBACK_RADIUS_MM = 2.0 — fallback small-disc radius for a declared
#     joint with no (or negligible) rest overlap.
# Modest by design: enlarging _WELD_REACH_MM toward ~8 mm starts eroding the F2
# margin; keep it tight.
_JOINT_TOUCH_TOL_MM = 0.75
_WELD_REACH_MM = 5.5
_MOTION_ALLOWANCE_MM = 1.5
_FALLBACK_RADIUS_MM = 2.0
# Kept only as the documented fallback small-disc radius name for back-compat.
_CONTACT_RADIUS_MM = _FALLBACK_RADIUS_MM


def _contact_regions(comp) -> dict:
    """frozenset(pair) -> shapely Polygon: the shape-adaptive weld license for
    each connected member pair (the region within which they may overlap).

    Allowed touch is LOCAL and shape-adaptive: the license is the connected
    component(s) of the pair's REST intersection that TOUCH a declared joint
    (clipped to a reach around the joint), unioned with a small fallback disc,
    buffered by a motion allowance. Overlap OUTSIDE this region still fails — a
    separate overlap component far from any joint, OR a weld component that runs
    past the reach, is not licensed (reviewer Part-2 F2). Fail-closed: on any
    error a pair simply gets NO region, so its overlap is treated as illegal
    everywhere (the safe direction for a gate).
    """
    from shapely.geometry import Point  # noqa: PLC0415
    from shapely.ops import unary_union  # noqa: PLC0415
    from flexure_designer_gen3.builder.connectivity import (  # noqa: PLC0415
        build_connectivity_graph,
    )

    member_ids = {m.instance_id for m in comp.modules}
    joints: dict = {}   # frozenset(pair) -> list[Point]
    try:
        g = build_connectivity_graph(comp)
        for ra, rb in g.edges:
            ia, ib = ra.split(".")[0], rb.split(".")[0]
            if ia == ib or ia not in member_ids or ib not in member_ids:
                continue
            key = frozenset((ia, ib))
            xy = g.nodes.get(ra) or g.nodes.get(rb)
            if xy is not None:
                joints.setdefault(key, []).append(Point(xy[0], xy[1]))
    except Exception:
        return {}

    try:
        by_id = render_members(comp).by_id()
    except Exception:
        by_id = {}

    regions: dict = {}
    for key, jpts in joints.items():
        a_id, b_id = tuple(key)
        parts: list = []
        ma, mb = by_id.get(a_id), by_id.get(b_id)
        if ma is not None and mb is not None:
            try:
                inter = ma.polygon.intersection(mb.polygon)
            except Exception:
                inter = None
            if inter is not None and not inter.is_empty:
                comps = (list(inter.geoms)
                         if inter.geom_type.startswith("Multi")
                         else [inter])
                reach = unary_union([p.buffer(_WELD_REACH_MM) for p in jpts])
                for c in comps:
                    if any(p.buffer(_JOINT_TOUCH_TOL_MM).intersects(c)
                           for p in jpts):
                        clipped = c.intersection(reach)
                        if not clipped.is_empty:
                            parts.append(clipped)
        # fallback small disc so a zero-overlap declared joint still licenses a
        # hair of touch (and so a pair whose render failed still gets a region).
        parts.extend(p.buffer(_FALLBACK_RADIUS_MM) for p in jpts)
        regions[key] = unary_union(parts).buffer(_MOTION_ALLOWANCE_MM)
    return regions


def _allowed_overlap_outside_region(ctx: _GateContext, a_id, b_id, pa, pb):
    """Return (overlap_geom_outside_license, area). The licensed weld region of a
    connected pair is subtracted; a non-connected pair (no region) has its whole
    intersection returned. Raises on un-evaluable geometry (caller fails closed).
    """
    inter = pa.intersection(pb)
    if inter.is_empty:
        return inter, 0.0
    region = (ctx.contact_regions or {}).get(frozenset((a_id, b_id)))
    if region is not None:
        inter = inter.difference(region)
    return inter, (inter.area if not inter.is_empty else 0.0)


def _check_crossing(ctx: _GateContext) -> list[GateFailure]:
    """Members whose centerlines properly cross OUTSIDE any licensed joint region.

    A connected pair may legitimately touch at its joint (a shared endpoint makes
    ``.crosses()`` False anyway); but if the centerlines PROPERLY cross at a point
    that is NOT inside the pair's contact region, that is a real crossing and
    fails (reviewer Part-2 F2 — connectivity is not a global crossing license).
    """
    members = [m for m in ctx.assembly.members if m.centerline is not None]
    out: list[GateFailure] = []
    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            a, b = members[i], members[j]
            try:
                crosses = a.centerline.crosses(b.centerline)
            except Exception as exc:
                out.append(GateFailure(
                    check_id="crossing", severity="error",
                    message=(f"could not evaluate crossing for {a.instance_id} and "
                             f"{b.instance_id}: {exc}"),
                    offending_ids=(a.instance_id, b.instance_id),
                    bbox_mm=None,
                ))
                continue
            if not crosses:
                continue
            # A connected pair may cross only WITHIN its licensed joint region.
            region = (ctx.contact_regions or {}).get(
                frozenset((a.instance_id, b.instance_id)))
            if region is not None:
                try:
                    cp = a.centerline.intersection(b.centerline)
                    if not cp.is_empty and region.contains(cp):
                        continue  # crossing sits inside the declared joint — licensed
                except Exception:
                    pass  # fail closed: un-evaluable -> do NOT suppress, fall through
            try:
                inter = a.polygon.intersection(b.polygon)
                ov = inter.area if not inter.is_empty else 0.0
                bbox = tuple(inter.bounds) if not inter.is_empty else None
            except Exception:
                ov, bbox = float("nan"), None
            out.append(GateFailure(
                check_id="crossing", severity="fail",
                message=(f"{a.instance_id} and {b.instance_id} cross "
                         f"(overlap {ov:.2f} mm²)"),
                offending_ids=(a.instance_id, b.instance_id),
                bbox_mm=bbox,
            ))
    return out


_OVERLAP_EPS_MM2 = 0.05  # ignore numeric grazing below this


def _check_overlap(ctx: _GateContext) -> list[GateFailure]:
    """Solid polygon overlap between members, OUTSIDE any licensed joint region.

    A connected pair's overlap WITHIN its contact region (the local weld) is
    licensed; overlap away from the joint still fails (reviewer Part-2 F2). A
    non-connected pair has no region, so any overlap fails (prior behavior).
    """
    members = ctx.assembly.members
    out: list[GateFailure] = []
    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            a, b = members[i], members[j]
            try:
                inter, ov = _allowed_overlap_outside_region(
                    ctx, a.instance_id, b.instance_id, a.polygon, b.polygon)
            except Exception:
                # fail closed: an un-evaluable pair is reported, not skipped
                out.append(GateFailure(
                    check_id="overlap", severity="error",
                    message=f"could not evaluate overlap for {a.instance_id} and {b.instance_id}",
                    offending_ids=(a.instance_id, b.instance_id), bbox_mm=None,
                ))
                continue
            if ov > _OVERLAP_EPS_MM2:
                out.append(GateFailure(
                    check_id="overlap", severity="fail",
                    message=(f"{a.instance_id} and {b.instance_id} overlap "
                             f"{ov:.2f} mm² away from any declared joint"),
                    offending_ids=(a.instance_id, b.instance_id),
                    bbox_mm=tuple(inter.bounds),
                ))
    return out


def _plate_get(report, *names, default=None):
    """Read a field from the slot-plate report (dict OR dataclass)."""
    if report is None:
        return default
    for n in names:
        if isinstance(report, dict):
            if n in report:
                return report[n]
        elif hasattr(report, n):
            return getattr(report, n)
    return default


def _limits(ctx: _GateContext):
    from flexure_designer_gen3.builder.process_limits import resolve_limits  # noqa: PLC0415
    return ctx.limits if ctx.limits is not None else resolve_limits(ctx.process)


def _gap_width_mm(plate_geom, bbox) -> float | None:
    """Widest circle that fits the interior void with bounds ``bbox`` (None if not found)."""
    from shapely import maximum_inscribed_circle  # noqa: PLC0415
    from shapely.geometry import Polygon  # noqa: PLC0415
    for part in getattr(plate_geom, "geoms", [plate_geom]):
        for ring in getattr(part, "interiors", ()):
            if tuple(ring.bounds) == tuple(bbox):
                return 2.0 * float(maximum_inscribed_circle(Polygon(ring)).length)
    return None


def _check_min_gap(ctx: _GateContext) -> list[GateFailure]:
    """Interior voids below the process floor (fusing gaps).

    ``fusing_gaps`` from refine_slot_plate is a list of (minx, miny, maxx, maxy)
    bounds tuples for interior holes the process would fuse shut. Widening the
    moat cannot fix these — they sit BETWEEN two moving members.
    """
    out: list[GateFailure] = []
    # The web check stays laser-only. For the other processes it would reject 0.25 mm webs that
    # come from the generated stock, also in the printed, working corpus design.
    if ctx.process == "laser" and getattr(ctx.plate_geom, "geom_type", None) == "Polygon":
        from shapely import shortest_line

        from flexure_designer_gen3.builder.fabrication import closest_cut_loops

        floor = _limits(ctx).min_feature_mm
        pair = closest_cut_loops(ctx.plate_geom)
        if pair is not None and pair[0] < floor - 1e-8:
            web, first, second = pair
            segment = shortest_line(first, second)
            (x1, y1), (x2, y2) = segment.coords
            out.append(GateFailure(
                check_id="min_web", severity="fail", offending_ids=(), bbox_mm=segment.bounds,
                message=(
                    f"Web between cuts is {web:.4g} mm, below the {floor:g} mm {ctx.process} minimum feature. "
                    f"From ({x1:.6g}, {y1:.6g}) to ({x2:.6g}, {y2:.6g}) mm."
                ),
                measured_mm=web, limit_mm=floor,
            ))
    gaps = _plate_get(ctx.plate_report, "fusing_gaps", default=None) or []
    for g in gaps:
        try:
            bbox = tuple(float(v) for v in g)
        except Exception:
            bbox = None
        bbox = bbox if (bbox and len(bbox) == 4) else None
        limit = _limits(ctx).min_slot_mm
        width = _gap_width_mm(ctx.plate_geom, bbox) if bbox else None
        size = "" if width is None else f" of {width:.3g} mm"
        out.append(GateFailure(
            check_id="min_gap", severity="fail",
            message=f"interior gap{size} is below the {ctx.process} minimum slot ({limit:g} mm)",
            offending_ids=(),
            bbox_mm=bbox, measured_mm=width, limit_mm=limit,
        ))
    return out


# In-plane flexure thickness parameters — the dimension that must stay THIN to
# flex. min_gap catches voids/slots below the floor; this catches the opposite
# blind spot: a SOLID flexure feature (blade/hinge) thinner than the process can
# print, which fuses or drops and makes the mechanism RIGID. (Exposed by a user
# FDM print of a 0.2–0.5 mm-flexure compact reducer that came out solid.)
_FLEXURE_THICKNESS_KEYS = (
    "thickness_mm", "hinge_thickness_mm", "notch_thickness_mm",
    "hinge_t_mm", "blade_t_mm", "notch_t_mm",
)


def _check_min_feature_thickness(ctx: _GateContext) -> list[GateFailure]:
    """Flexure features below the process minimum printable feature size.

    A blade/hinge thinner than the process floor cannot be realised as a thin
    flexure — it fuses to neighbouring material (or the slicer drops it), so the
    mechanism prints RIGID. The out-of-plane (depth) dimension is excluded; only
    the in-plane bending thickness matters here.
    """
    floor = _limits(ctx).min_feature_mm
    bounds = {m.instance_id: m.polygon.bounds for m in ctx.assembly.members}
    out: list[GateFailure] = []
    for m in getattr(ctx.comp, "modules", ()) or ():
        params = getattr(m, "parameters", None) or {}
        for k, v in params.items():
            if "out_of_plane" in k:
                continue
            if k in _FLEXURE_THICKNESS_KEYS and isinstance(v, (int, float)) and v < floor:
                out.append(GateFailure(
                    check_id="min_feature_thickness", severity="fail",
                    message=(f"{getattr(m, 'module_id', '?')} flexure {k}={float(v):.4g} mm is below "
                             f"the {ctx.process} minimum feature ({floor:g} mm). "
                             f"Thicken it or choose a finer process."),
                    offending_ids=(getattr(m, "instance_id", "") or "",),
                    bbox_mm=bounds.get(getattr(m, "instance_id", None)),
                    measured_mm=float(v), limit_mm=floor,
                ))
    return out


# Minimum overlap (mm²) between a dropped plate piece and a rendered member's
# rest polygon for the piece to count as LOST STRUCTURE rather than a benign
# interior slug. Numeric grazing below this is ignored.
_DROPPED_OVERLAP_EPS_MM2 = 0.05


def _check_dropped_piece(ctx: _GateContext) -> list[GateFailure]:
    """Classify each plate piece dropped by island removal as BENIGN or LOST.

    ``refine_slot_plate`` keeps the largest connected plate component and drops
    the rest, recording their geometry in ``dropped_polys``. A dropped piece is:

    * BENIGN — an interior slug (e.g. a compound parallelogram's pocket void,
      correctly cut free). It does NOT overlap any rendered member's rest
      footprint, so no functional structure was lost. No failure.
    * LOST STRUCTURE — it overlaps a rendered member's rest polygon, meaning a
      functional member got severed from the plate. This is a real
      ``dropped_piece`` ``severity="fail"`` naming the overlapped member(s).

    Fail-closed: if the report reports a drop COUNT but exposes no geometry to
    classify, emit an ``error`` (never silently pass an un-classifiable drop).
    """
    dropped = _plate_get(ctx.plate_report, "dropped_polys", default=None)
    count = _plate_get(
        ctx.plate_report, "components_dropped", "dropped_count", default=0
    ) or 0
    if dropped is None:
        if count:
            return [GateFailure(
                check_id="dropped_piece", severity="error",
                message=(f"plate drops {count} piece(s) but their geometry is "
                         f"unavailable to classify (no dropped_polys in report) — "
                         f"cannot certify the drop is a benign interior slug"),
                offending_ids=(), bbox_mm=None,
            )]
        return []

    out: list[GateFailure] = []
    members = ctx.assembly.members
    for piece in dropped:
        offenders: list[str] = []
        for m in members:
            try:
                area = piece.intersection(m.polygon).area
            except Exception:
                # un-evaluable overlap -> fail closed, treat as lost structure
                offenders.append(m.instance_id)
                continue
            if area > _DROPPED_OVERLAP_EPS_MM2:
                offenders.append(m.instance_id)
        if offenders:
            try:
                bbox = tuple(float(v) for v in piece.bounds)
            except Exception:
                bbox = None
            out.append(GateFailure(
                check_id="dropped_piece", severity="fail",
                message=(f"plate drops a piece overlapping functional member(s) "
                         f"{sorted(offenders)} — lost structure, not a benign "
                         f"interior slug"),
                offending_ids=tuple(sorted(offenders)),
                bbox_mm=bbox if (bbox and len(bbox) == 4) else None,
            ))
    return out


def _check_grounding_topo(ctx: _GateContext) -> list[GateFailure]:
    """No fully-disconnected floating subassembly (Q-GATE-GROUND-1, option C-augmented).

    A member is grounded if it has a connectivity path to a mount anchor. The
    connectivity graph only links ports that COINCIDE between modules; it does
    NOT add an intra-member edge linking a single member's own ports (the member
    physically IS that link). So we AUGMENT the graph with one intra-member edge
    per member before computing connected components — otherwise a blade's mount
    side and its stage side land in different components and a legitimately
    grounded moving stage looks "floating" (the probe that motivated this design
    false-flagged the VALID guide's stage without the augmentation).

    This is a cheap *floating-island* sanity check ONLY: it catches a member (or
    subassembly) with no path to any mount — "indirect grounding through the
    chain" is allowed (that path exists in the augmented graph). It is NOT the
    p11 "no room to ground" check (that is physical swept-volume clearance —
    motion_clearance, including the C2 frame solids); p11 PASSES grounding_topo.
    A future kinematic-grounding check (which blade END must be reference-grounded)
    is deferred until primitives expose port roles — see Q-GATE-GROUND-1.

    Fail-closed: if the connectivity graph cannot be built, that is a grounding
    error, not a pass.
    """
    comp = ctx.comp
    member_ids = {m.instance_id for m in comp.modules}
    if not member_ids:
        return []
    try:
        from flexure_designer_gen3.builder.connectivity import (  # noqa: PLC0415
            build_connectivity_graph,
        )
        graph = build_connectivity_graph(comp)
    except Exception as exc:
        return [GateFailure(
            check_id="grounding_topo", severity="error",
            message=f"could not build the connectivity graph to check grounding: {exc}",
            offending_ids=(), bbox_mm=None)]

    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def union(a, b):
        parent[find(a)] = find(b)

    nodes = set(graph.nodes)
    for n in nodes:
        find(n)
    # coincidence / connector edges
    for a, b in graph.edges:
        union(a, b)
    # AUGMENT: intra-member edges — each member connects its own ports.
    by_member: dict = {}
    for n in nodes:
        iid = n.split(".")[0]
        if iid in member_ids:
            by_member.setdefault(iid, []).append(n)
    for member_nodes in by_member.values():
        first = member_nodes[0]
        for other in member_nodes[1:]:
            union(first, other)

    mount_ids = {a.id for a in (getattr(comp, "anchors", ()) or ())
                 if getattr(a, "role", None) == "mount"}
    mount_roots = {find(m) for m in mount_ids if m in parent}

    out: list[GateFailure] = []
    for m in comp.modules:
        mnodes = by_member.get(m.instance_id, [])
        if not mnodes:
            # a member whose ports never resolved into the graph cannot be shown
            # grounded — fail closed.
            out.append(GateFailure(
                check_id="grounding_topo", severity="fail",
                message=(f"member {m.instance_id!r} has no resolved connectivity ports — "
                         f"cannot establish a path to ground"),
                offending_ids=(m.instance_id,), bbox_mm=None))
            continue
        if not any(find(n) in mount_roots for n in mnodes):
            reason = ("no mount anchor exists to ground against"
                      if not mount_roots else
                      "no connectivity path to any mount (floating subassembly)")
            out.append(GateFailure(
                check_id="grounding_topo", severity="fail",
                message=f"member {m.instance_id!r} is not grounded — {reason}",
                offending_ids=(m.instance_id,), bbox_mm=None))
    return out


def _check_mount_tab_blocked(ctx: _GateContext) -> list[GateFailure]:
    """ADVISORY (severity=warn, does NOT fail the gate): a mount anchor that the
    auto-synthesized frame cannot route a tab to (every one of the four directions
    to the outer edge crosses the mechanism).

    This was originally a HARD fail (reviewer Part-2 F2, to catch p11's cramped
    stages). It is DEMOTED to a warning (2026-06-15) because it false-positives on
    real, manufacturable designs: a mount is grounded by being BOLTED TO THE BASE
    (or printed onto it), NOT by a frame tab — an interior mount with no tab route
    is still grounded. Proven by a user's hand-built compact (1:1) flexure that
    was exported, 3D-printed, and works in simulation, yet was failed ONLY by this
    check. ``grounding_topo`` (every member reaches a mount) is the real grounding
    gate; mount-tab routing is a wire-EDM frame CONVENIENCE, not a validity defect.
    p11 stays INVALID via crossing + motion_clearance regardless.
    """
    try:
        from flexure_designer_gen3.builder.fabrication import (  # noqa: PLC0415
            blocked_mount_tabs,
        )
        blocked = blocked_mount_tabs(ctx.comp)
    except Exception as exc:
        return [GateFailure(
            check_id="mount_tab_blocked", severity="warn",
            message=f"could not evaluate mount-tab routing: {exc}",
            offending_ids=(), bbox_mm=None)]
    # Issue #28: a mount on a bolted ground island the slot plate accepted is grounded by
    # its bolts; ``bolted_ground`` reports it instead.
    bolted = _bolted_mount_ids(ctx)
    return [GateFailure(
        check_id="mount_tab_blocked", severity="warn",
        message=(f"mount anchor {mid!r} is interior — the auto-synthesized frame "
                 f"cannot route a tab to it (wire-EDM note). Ground it directly "
                 f"(bolt/boss to the base); it is otherwise valid. On a slot plate you can "
                 f"convert it to a bolted ground island in the mount's settings."),
        offending_ids=(mid,), bbox_mm=None) for mid in blocked if mid not in bolted]


def _bolted_mount_ids(ctx: _GateContext) -> set[str]:
    """Ids of the mounts that sit on a bolted ground island the slot plate kept."""
    out: set[str] = set()
    for e in _plate_get(ctx.plate_report, "ground_islands", default=None) or ():
        if e.get("status") == "bolted":
            out.add(e["anchor_id"])
            out.update(e.get("mount_ids_on_island") or ())
    return out


def _check_bolted_ground(ctx: _GateContext) -> list[GateFailure]:
    """Mounts the user set to a bolted ground island (issue #28).

    An accepted island is a ``warn`` (advisory, does not fail the gate): the plate piece
    around the mount is kept and must be bolted to the base. A rejected one is a ``fail``
    naming every geometry check it missed; the slot plate then drops that piece as before,
    so ``dropped_piece`` and ``mount_tab_blocked`` stay in the report too.
    """
    out: list[GateFailure] = []
    for e in _plate_get(ctx.plate_report, "ground_islands", default=None) or ():
        bbox = e.get("island_bounds_mm")
        bbox = tuple(bbox) if bbox and len(bbox) == 4 else None
        holes = e.get("holes") or []
        if e.get("status") == "bolted":
            sizes = ", ".join(f"Ø{h['diameter_mm']:g}" for h in holes)
            out.append(GateFailure(
                check_id="bolted_ground", severity="warn",
                message=(f"mount anchor {e['anchor_id']!r} is grounded on a bolted island "
                         f"({len(holes)} hole(s): {sizes} mm). Bolt that piece to the base; "
                         f"it is a separate part of the plate."),
                offending_ids=(e["anchor_id"],), bbox_mm=bbox))
        else:
            out.append(GateFailure(
                check_id="bolted_ground", severity="fail",
                message=(f"mount anchor {e['anchor_id']!r} is set to a bolted ground island "
                         f"but it does not pass: " + "; ".join(e.get("reasons") or ["unknown"])),
                offending_ids=(e["anchor_id"],), bbox_mm=bbox))
    return out


# Ground-contact gate (Q-COUPON-3, 2026-11-10). A contact shorter than this (mm) is a corner
# graze of the polygon arithmetic, not a weld; the reducer-plate weld it exists to catch is ~14 mm.
_GROUND_CONTACT_MIN_MM = 0.3
_GROUND_CONTACT_PROBE_MM = 0.05
_GROUND_SLIVER_MM = 0.05     # ground slivers narrower than 2x this are arithmetic noise


def _check_ground_contact(ctx: _GateContext) -> list[GateFailure]:
    """A moving body must not touch GROUND material except through its declared root features.

    On the REALIZED plate (``ctx.plate_geom``), ground = plate material that belongs to no rendered
    member. Any member whose boundary runs along that material for more than
    ``_GROUND_CONTACT_MIN_MM`` (outside the licensed root joint) is welded to ground — it bypasses
    its flexures entirely and the 2D void/burial/dropped-piece gates cannot see it (the compound
    reducer coupons were fused this way: mount pads welded the intermediate stage's corners).

    Licensed contacts (never a failure):

    * the clamped end of a blade / lever hinge / notch hinge matched to a ``mount`` anchor
      (``fabrication._mount_blade_match``) — only within a small disc around that end;
    * a ``rigid_island`` / ``rigid_link_straight`` that CONTAINS a mount anchor — the island is
      welded to ground on purpose (September 2026 commit 63793d68);
    * any member within one keep-pad radius of a mount anchor that matches neither of the above
      (the legacy round pad — nothing more specific is known about that joint).

    Fail-closed: if the plate is missing the check is skipped (the ``plate`` error already fails
    the gate); an un-evaluable member is reported as ``error``.
    """
    if ctx.plate_geom is None:
        return []
    try:
        from shapely.geometry import Point  # noqa: PLC0415
        from shapely.ops import unary_union  # noqa: PLC0415
        from flexure_designer_gen3.builder import fabrication as fab  # noqa: PLC0415

        members = ctx.assembly.members
        if not members:
            return []
        member_union = unary_union([m.polygon for m in members])
        ground = ctx.plate_geom.difference(member_union)
        # Morphological opening: ``plate - members`` leaves micron-wide slivers along oblique member
        # edges (polygon-arithmetic noise, ~3 um on a rotated blade) that would read as a "weld"
        # along the whole edge. Real ground material (a pad, the stock) is orders of magnitude wider.
        ground = ground.buffer(-_GROUND_SLIVER_MM).buffer(_GROUND_SLIVER_MM)
        if ground.is_empty:
            return []
        ground_probe = ground.buffer(_GROUND_CONTACT_PROBE_MM)

        slot = float(_plate_get(ctx.plate_report, "slot_width_mm", default=0.8) or 0.8)
        pad_r = slot + 2.0 + 0.1
        matches = fab._mount_blade_match(ctx.comp)
        islands = fab.mount_island_ids(ctx.comp)
        exempt_ids = {iid for iid in islands.values() if iid is not None}
        island_geoms = {m.instance_id: m.polygon for m in members if m.instance_id in exempt_ids}
        licence: dict[str, list] = {}
        any_member_discs: list = []
        for a in ctx.comp.anchors:
            if getattr(a, "role", None) != "mount":
                continue
            mt = matches.get(a.id)
            if mt is not None:
                r = max(float(mt["thickness_mm"]), 2.0) / 2.0 + 0.6
                licence.setdefault(mt["instance_id"], []).append(Point(mt["near_xy"]).buffer(r))
            elif islands.get(a.id) is None:
                any_member_discs.append(Point(a.x_mm, a.y_mm).buffer(pad_r))
        any_licence = unary_union(any_member_discs) if any_member_discs else None
    except Exception as exc:
        return [GateFailure(
            check_id="ground_contact", severity="error",
            message=f"could not evaluate ground contact on the plate: {exc}",
            offending_ids=(), bbox_mm=None)]

    out: list[GateFailure] = []
    for m in members:
        if m.instance_id in exempt_ids:
            continue
        try:
            contact = m.polygon.boundary.intersection(ground_probe)
            allowed = list(licence.get(m.instance_id, []))
            if any_licence is not None:
                allowed.append(any_licence)
            if allowed and not contact.is_empty:
                contact = contact.difference(unary_union(allowed))
            length = float(contact.length)
        except Exception as exc:
            out.append(GateFailure(
                check_id="ground_contact", severity="error",
                message=f"could not evaluate ground contact for member {m.instance_id!r}: {exc}",
                offending_ids=(m.instance_id,), bbox_mm=None))
            continue
        if length > _GROUND_CONTACT_MIN_MM:
            # Name the mount(s) whose keep pad reaches the fused stretch, so the designer knows
            # which joint to move (distance from the anchor to the contact <= pad radius).
            culprits = []
            for a in ctx.comp.anchors:
                if getattr(a, "role", None) != "mount":
                    continue
                on = islands.get(a.id)
                try:
                    # an island/link mount's pad follows the WHOLE link outline, so measure to it
                    ref = island_geoms.get(on) if on else None
                    d = contact.distance(ref if ref is not None else Point(a.x_mm, a.y_mm))
                except Exception:
                    continue
                if d <= pad_r + 1.0:
                    culprits.append(f"{a.id!r} (on {on!r}, {d:.1f} mm away)" if on
                                    else f"{a.id!r} ({d:.1f} mm away)")
            who = ("fused by the keep pad of mount " + ", ".join(culprits)
                   if culprits else "no mount pad is within reach: a frame tab or a neighbouring "
                   "member's slot is bridging to it")
            out.append(GateFailure(
                check_id="ground_contact", severity="fail",
                message=(f"member {m.instance_id!r} is welded to ground material over "
                         f"{length:.1f} mm of its outline outside its declared root features — "
                         f"it bypasses its flexures; {who}. Fix: put the mount on this member's "
                         f"own clamped root end, or move the mount/ground link at least "
                         f"{slot + 2.0:.1f} mm (slot + 2) away from it, or shorten the rigid "
                         f"link that carries the mount so its pad does not reach this member."),
                offending_ids=(m.instance_id,),
                bbox_mm=tuple(float(v) for v in contact.bounds) if not contact.is_empty else None))
    return out


# The rest-state checks run in this order; Part 2 appends motion_clearance etc.
# _check_dropped_piece classifies dropped plate pieces (benign interior slug vs
# lost functional structure) — a real check now, listed in checks_run.
# _check_grounding_topo is the augmented-graph floating-island sanity check.
# _check_mount_tab_blocked hard-fails a mount with no legal tab route to ground.
# _check_bolted_ground reports the mounts set to a bolted ground island (issue #28).
_REST_CHECKS = (_check_crossing, _check_overlap, _check_min_gap, _check_min_feature_thickness,
                _check_dropped_piece, _check_grounding_topo, _check_mount_tab_blocked,
                _check_bolted_ground, _check_ground_contact)
_DEFERRED_CHECKS: tuple[str, ...] = ()


_ENVELOPE_TOL_MM = 0.5


def _check_envelope_gate(ctx: _GateContext, budget_wh: tuple[float, float] | None = None) -> list[GateFailure]:
    """Rendered extent must fit the budget (when one is set)."""
    if budget_wh is None:
        return []
    w, h = budget_wh
    geom = ctx.assembly.union
    if geom is None or geom.is_empty:
        return []
    minx, miny, maxx, maxy = geom.bounds
    tol = _ENVELOPE_TOL_MM
    if minx < -tol or miny < -tol or maxx > w + tol or maxy > h + tol:
        return [GateFailure(
            check_id="envelope", severity="fail",
            message=(f"geometry extent [{minx:.1f},{miny:.1f}]-[{maxx:.1f},{maxy:.1f}] "
                     f"outside budget {w:.0f}×{h:.0f} mm"),
            offending_ids=(), bbox_mm=(minx, miny, maxx, maxy),
        )]
    return []


_MOTION_STROKE_FRACTIONS = (-1.0, -0.5, 0.0, 0.5, 1.0)
_MOTION_OVERLAP_EPS_MM2 = 0.05


def _rated_input_stroke(comp):
    """The declared input stroke (mm), or None if undeclared."""
    for a in getattr(comp, "anchors", ()) or ():
        if getattr(a, "role", None) == "input":
            s = getattr(a, "max_stroke_mm", None)
            if s and s > 0:
                return float(s)
    return None


# Reserved pseudo-id for the STATIC process-realized static solid (slot plate +
# frame ring + mount tabs). Never a real member instance_id, never a key in
# contact_regions. Kept literally "__frame__" for downstream/test stability even
# though the C2 static solid is now broader than just the frame (reviewer Part-2
# F1: it must include interior plate keepout walls, not only the outer ring).
_FRAME_PSEUDO_ID = "__frame__"


def _c2_static_solid(ctx: "_GateContext"):
    """The full process-realized STATIC solid for motion clearance: the slot
    plate (interior keepout walls + frame) unioned with the synthesized frame
    ring + mount tabs. Members must not sweep into this beyond their rest-seated
    footprint. Falls back to frame_region alone if the plate geometry is
    unavailable (the gate already fails closed on the plate error elsewhere).

    Reviewer Part-2 F1 (P1): previously the C2 static solid was ONLY
    ``frame_region`` (the outer ring + mount tabs), so a member could sweep into
    INTERIOR static plate / slot-wall material — inside the envelope, away from
    the outer ring — and never be caught (a fail-open route). The slot plate is
    the dense stock with motion-clearance slots carved around the members; its
    remaining solid includes the interior walls the members must not sweep into.
    """
    from shapely.ops import unary_union  # noqa: PLC0415
    from flexure_designer_gen3.builder.fabrication import frame_region  # noqa: PLC0415
    solids = []
    pg = ctx.plate_geom
    if pg is not None and not pg.is_empty:
        solids.append(pg)
    try:
        fr = frame_region(ctx.comp)
        if fr is not None and not fr.is_empty:
            solids.append(fr)
    except Exception:
        pass
    if not solids:
        return None
    return unary_union(solids)


def _check_motion_clearance(ctx: _GateContext) -> list[GateFailure]:
    """Moving members must not collide through the rated stroke — with each other
    (C1) NOR with the static frame solid (C2).

    Sampled-clear (NOT continuous-clear) at fractions _MOTION_STROKE_FRACTIONS of
    the rated input stroke. Fail closed: a sample that cannot be solved yields a
    deformation error failure, not a pass. Returns [] only when the geometry is
    genuinely clear at all samples.

    C2 (frame intrusion): a member's mount ROOT is seated in a tab at rest, so it
    already overlaps the frame — that is NOT a collision. The concern is a moving
    member sweeping FURTHER into the frame through stroke. So we establish each
    member's REST overlap with the frame (at fraction 0.0) and fail only on the
    INCREMENT beyond that seated footprint. The frame is STATIC (same polygon at
    every fraction). (Caller decides deferred vs run when there is no rated
    stroke; this fn assumes the caller only invokes it when a stroke exists.)
    """
    from flexure_designer_gen3.builder.gate_deformation import (  # noqa: PLC0415
        deform_members_for_gate,
    )
    stroke = _rated_input_stroke(ctx.comp)
    if stroke is None:
        return []
    out: list[GateFailure] = []
    rendered_ids = {m.instance_id for m in ctx.assembly.members}

    # First pass: solve every fraction into {frac: member_polys}, failing closed
    # on any sample that cannot be solved or that omits a rendered member.
    solved: dict[float, dict] = {}
    for frac in _MOTION_STROKE_FRACTIONS:
        sol = deform_members_for_gate(ctx.comp, frac * stroke)
        if isinstance(sol, GateFailure):
            # re-label so it's attributable to the stroke sample, stay fail-closed
            out.append(GateFailure(
                check_id="motion_clearance", severity="error",
                message=f"could not solve deformation at stroke fraction {frac:+.2f}: {sol.message}",
                offending_ids=sol.offending_ids, bbox_mm=None))
            continue
        # Fail closed if the solve does not cover EVERY rendered member (reviewer
        # Part-2 F1): the motion gate must not certify a smaller moving assembly
        # than the rendered/exported part. A member present in C1 but absent from
        # the solve is uncertifiable motion.
        missing = rendered_ids - set(sol.member_polys)
        if missing:
            out.append(GateFailure(
                check_id="motion_clearance", severity="error",
                message=(f"deformation at stroke fraction {frac:+.2f} omitted rendered "
                         f"member(s) {sorted(missing)} — cannot certify motion of the "
                         f"whole part"),
                offending_ids=tuple(sorted(missing)), bbox_mm=None))
            continue
        solved[frac] = sol.member_polys

    # C2 setup: build the full STATIC solid once — the slot plate (interior
    # keepout walls + frame) unioned with the synthesized frame ring + mount tabs
    # (reviewer Part-2 F1: not just the outer ring). If a static solid is REQUIRED
    # (mount anchors exist) but cannot be built, that is itself a fail-closed
    # error — we do NOT silently skip the intrusion dimension. If it is empty (no
    # solid at all), member-vs-static is genuinely un-testable and skipped.
    frame = None
    has_mounts = any(getattr(a, "role", None) == "mount"
                     for a in getattr(ctx.comp, "anchors", ()) or ())
    try:
        frame = _c2_static_solid(ctx)
        if frame is None or frame.is_empty:
            frame = None
    except Exception as exc:
        frame = None
        if has_mounts:
            out.append(GateFailure(
                check_id="motion_clearance", severity="error",
                message=(f"could not build the static process solid for the "
                         f"motion-vs-frame clearance check: {exc}"),
                offending_ids=(_FRAME_PSEUDO_ID,), bbox_mm=None))

    # Rest baseline (C2): each member's seated overlap GEOMETRY with the static
    # solid at frac 0.0. A member already overlapping the static solid at rest
    # (its mount root in a tab) is not a collision; only static material it enters
    # OUTSIDE this rest-seated geometry through stroke is. We keep the GEOMETRY
    # (not a scalar area) so a member that VACATES part of its rest overlap while
    # entering an equal-or-smaller amount of DIFFERENT static material is still
    # caught — the predicate is "new overlap outside the rest-seated footprint",
    # not "total overlap area grew" (reviewer Part-3a F1).
    # The rest geometry is buffered by the motion allowance before subtraction so
    # a member's legitimate sub-mm edge-sweep (it rocks within its seated/slot
    # clearance as it deforms, shedding old overlap and grazing a hair of adjacent
    # material) is absorbed, while material it enters FAR from its rest footprint
    # (a real swept intrusion, incl. the reviewer's constant-area "moved region"
    # case) survives the difference and fails.
    from shapely.geometry import Polygon as _Polygon  # noqa: PLC0415
    _EMPTY = _Polygon()
    rest_frame_geom: dict[str, Any] = {}
    if frame is not None and 0.0 in solved:
        for mid, poly in solved[0.0].items():
            try:
                rest_frame_geom[mid] = poly.intersection(frame).buffer(_MOTION_ALLOWANCE_MM)
            except Exception:
                # un-evaluable rest baseline -> empty, so ALL stroke overlap with
                # the static solid is caught (fail-closed direction)
                rest_frame_geom[mid] = _EMPTY

    for frac in _MOTION_STROKE_FRACTIONS:
        member_polys = solved.get(frac)
        if member_polys is None:
            continue
        # C1: member-vs-member
        ids = list(member_polys)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a_id, b_id = ids[i], ids[j]
                pa, pb = member_polys[a_id], member_polys[b_id]
                try:
                    # Deformed polys move with the stroke but the licensed weld
                    # region travels with them; subtract the (rest-frame) joint
                    # license so a connected pair's local weld is allowed while a
                    # collision AWAY from the joint still fails (reviewer Part-2 F2).
                    inter, ov = _allowed_overlap_outside_region(
                        ctx, a_id, b_id, pa, pb)
                except Exception:
                    out.append(GateFailure(
                        check_id="motion_clearance", severity="error",
                        message=f"could not evaluate motion overlap for {a_id} and {b_id} at frac {frac:+.2f}",
                        offending_ids=(a_id, b_id), bbox_mm=None))
                    continue
                if ov > _MOTION_OVERLAP_EPS_MM2:
                    out.append(GateFailure(
                        check_id="motion_clearance", severity="fail",
                        message=(f"{a_id} and {b_id} collide ({ov:.2f} mm²) at "
                                 f"stroke fraction {frac:+.2f}"),
                        offending_ids=(a_id, b_id), bbox_mm=tuple(inter.bounds)))

        # C2: member-vs-static-frame (intrusion beyond rest-seated footprint).
        if frame is None:
            continue
        for mid, poly in member_polys.items():
            try:
                inter = poly.intersection(frame)
                if inter.is_empty:
                    continue
                # NEW static material = current overlap MINUS the rest-seated
                # geometry (not minus a scalar area) — catches a member moving
                # into different static material at constant total overlap.
                new = inter.difference(rest_frame_geom.get(mid, _EMPTY))
                new_area = new.area if not new.is_empty else 0.0
            except Exception:
                out.append(GateFailure(
                    check_id="motion_clearance", severity="error",
                    message=(f"could not evaluate motion-vs-static overlap for {mid} "
                             f"at frac {frac:+.2f}"),
                    offending_ids=(mid, _FRAME_PSEUDO_ID), bbox_mm=None))
                continue
            if new_area > _MOTION_OVERLAP_EPS_MM2:
                out.append(GateFailure(
                    check_id="motion_clearance", severity="fail",
                    message=(f"{mid} sweeps into static process material "
                             f"({new_area:.2f} mm² outside its seated footprint) at "
                             f"stroke fraction {frac:+.2f}"),
                    offending_ids=(mid, _FRAME_PSEUDO_ID),
                    bbox_mm=tuple(new.bounds) if not new.is_empty else None))
    return out


def _ctx_full(comp, process: str = "wire_edm", limits=None) -> _GateContext:
    """Build a fully-populated gate context (incl. ``plate_geom``/``plate_report``
    from ``refine_slot_plate``) the same way ``gate_manufacturability`` does.

    Exposed so the motion-clearance C2 path (which reads ``ctx.plate_geom``) can
    be exercised directly in tests. On a plate-build error ``plate_geom`` is None
    and the gate fails closed elsewhere; the context still constructs.
    """
    asm = render_members(comp)
    from flexure_designer_gen3.builder.fabrication import refine_slot_plate  # noqa: PLC0415
    try:
        plate_geom, plate_report = refine_slot_plate(comp, process=process, limits=limits)
    except Exception as exc:
        plate_geom, plate_report = None, {"_error": str(exc)}
    return _GateContext(
        comp=comp, process=process, assembly=asm,
        attached=_attached_pairs(comp),
        contact_regions=_contact_regions(comp),
        plate_geom=plate_geom, plate_report=plate_report, limits=limits,
    )


def process_limit_failures(comp, process: str, limits=None) -> list[GateFailure]:
    """Only the process-limit checks of ``gate_manufacturability``, without its motion solves.

    For the routes that simulate or export a part below the limits and must say so.
    """
    ctx = _ctx_full(comp, process=process, limits=limits)
    return _check_min_gap(ctx) + _check_min_feature_thickness(ctx)


def gate_cheap_geometry(comp, *, budget_wh=None) -> list[GateFailure]:
    """The FE-free, slot-plate-free subset of the manufacturability gate, for the
    cheap proposer SCREEN.

    Runs crossing, illegal overlap, floating-island grounding, blocked mount-tab
    routing, and envelope — all pure shapely / connectivity (~ms). DELIBERATELY
    excludes ``motion_clearance`` (an FE solve) and ``min_gap``/``dropped_piece``
    (need the slot-plate), which stay in the full ``gate_manufacturability`` at
    the verify/audit tier. Returns the list of failures (empty == clean).

    Lets the search kill the major rendered-geometry defects early — a blade
    embedded in a body, two arms crossing, a floating subassembly, a mount with
    no route to ground — so verify-FE isn't wasted on them and they don't surface
    as survivors. The full gate (with motion + plate) remains authoritative.
    """
    asm = render_members(comp)
    ctx = _GateContext(
        comp=comp, process="wire_edm", assembly=asm,
        attached=_attached_pairs(comp),
        contact_regions=_contact_regions(comp),
    )
    out: list[GateFailure] = []
    out.extend(_check_crossing(ctx))
    out.extend(_check_overlap(ctx))
    out.extend(_check_grounding_topo(ctx))
    out.extend(_check_mount_tab_blocked(ctx))
    out.extend(_check_envelope_gate(ctx, budget_wh=budget_wh))
    return out


def gate_manufacturability(comp, process: str = "wire_edm", *, make_overlay: bool = True, budget_wh=None,
                          limits=None) -> GateResult:
    """Certify whether *comp* is a buildable rendered part for *process*.

    ``limits`` (``process_limits.ProcessLimits``) replaces the built-in process limits.
    ``passed`` needs both the geometry checks and the process limits;
    ``geometry_passed`` and ``process_limits_passed`` report them separately.

    Part 1: rest-state checks only. Fail-closed: any failure => passed=False.
    """
    from flexure_designer_gen3.builder.process_limits import resolve_limits  # noqa: PLC0415
    limits = limits if limits is not None else resolve_limits(process)
    ctx = _ctx_full(comp, process=process, limits=limits)
    failures: list[GateFailure] = []
    checks_run: list[str] = []

    # Fail closed if the slot-plate could not be built: without it the
    # plate-derived checks (min_gap/dropped_piece) can only return [],
    # which would silently PASS those dimensions. An un-buildable plate is a
    # gate failure, not a free pass.
    if isinstance(ctx.plate_report, dict) and ctx.plate_report.get("_error"):
        failures.append(GateFailure(
            check_id="plate", severity="error",
            message=f"could not build the {process} slot-plate: {ctx.plate_report['_error']}",
            offending_ids=(), bbox_mm=None,
        ))

    # Fail closed on any composition module that produced no rendered geometry
    # (unknown module_id, empty outline, or hole-consumed). Without this, the
    # gate would run on a SMALLER assembly and could PASS — certifying a part
    # whose missing pieces were never audited (reviewer F1).
    for sid in ctx.assembly.skipped_ids:
        failures.append(GateFailure(
            check_id="missing_member", severity="error",
            message=(f"composition module {sid!r} produced no rendered geometry "
                     f"(unknown module, empty outline, or hole-consumed) — cannot certify"),
            offending_ids=(sid,), bbox_mm=None,
        ))
    checks_run.append("missing_member")

    for check in _REST_CHECKS:
        failures.extend(check(ctx))
        checks_run.append(check.__name__.replace("_check_", ""))

    failures.extend(_check_envelope_gate(ctx, budget_wh=budget_wh))
    if "envelope" not in checks_run:
        checks_run.append("envelope")

    if _rated_input_stroke(comp) is not None:
        failures.extend(_check_motion_clearance(ctx))
        if "motion_clearance" not in checks_run:
            checks_run.append("motion_clearance")
        deferred = _DEFERRED_CHECKS
    else:
        deferred = _DEFERRED_CHECKS + ("motion_clearance",)

    overlay = None
    if make_overlay and failures:
        overlay = _render_overlay(ctx, failures)

    # passed: only `fail`/`error` severities block. `warn` findings are recorded
    # (surfaced in the UI) but do NOT fail the gate — they are advisory
    # fabrication notes, not validity defects (e.g. an interior mount that an
    # auto-synthesized wire-EDM frame can't tab to, but which is grounded by
    # being bolted to the base — proven by a real printed, simulated design).
    blocking = [f for f in failures if f.severity in ("fail", "error")]
    return GateResult(
        passed=not blocking, process=process,
        failures=tuple(failures), checks_run=tuple(checks_run),
        overlay_svg=overlay, deferred_checks=deferred, limits=limits,
    )


def _render_overlay(ctx: _GateContext, failures: list[GateFailure]) -> bytes | None:
    """SVG of the assembly or cut plate with each failure's bbox marked in red."""
    from flexure_designer_gen3.builder.export import geometry_to_svg_bytes  # noqa: PLC0415

    # The frame and mounting holes can be entirely outside the assembly view.
    geom = ctx.plate_geom if any(f.check_id == "min_web" for f in failures) else ctx.assembly.union
    if geom is None or geom.is_empty:
        return None
    try:
        base = geometry_to_svg_bytes(geom, margin_mm=4.0).decode("utf-8")
    except Exception:
        return None
    # geometry_to_svg_bytes y-flips (svg_y = (gminy+gmaxy) - y) so the part renders
    # upright; emit the failure marks in the SAME flipped frame so they sit over
    # their geometry. A bbox [.,miny,.,maxy] -> rect top edge at flip - maxy.
    gminx, gminy, gmaxx, gmaxy = geom.bounds
    flip = gminy + gmaxy
    marks = []
    for f in failures:
        if f.bbox_mm is None:
            continue
        minx, miny, maxx, maxy = f.bbox_mm
        if f.check_id == "min_web":
            # Center a visible marker even for horizontal or vertical webs.
            dx = max(0, 2 - (maxx - minx)) / 2
            dy = max(0, 2 - (maxy - miny)) / 2
            minx, miny, maxx, maxy = minx - dx, miny - dy, maxx + dx, maxy + dy
        marks.append(
            f'<rect x="{minx:.2f}" y="{flip - maxy:.2f}" '
            f'width="{max(maxx-minx,0.5):.2f}" height="{max(maxy-miny,0.5):.2f}" '
            f'fill="none" stroke="red" stroke-width="0.6" />'
        )
    if marks and "</svg>" in base:
        base = base.replace("</svg>", "".join(marks) + "</svg>")
    return base.encode("utf-8")
