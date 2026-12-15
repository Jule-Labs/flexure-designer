"""Module-granular render — contract C1 of the manufacturability gate.

`composition_outline()` returns the boolean UNION of all member polygons, which
erases member identity and contact provenance. The gate needs the PRE-union
primitives: per member, its polygon, centerline, and id. `render_members` builds
that, and the export union is DERIVED from it (so DXF/SVG stay identical).

The per-member polygons are built from the export's own
``export.module_outline_and_hole_polys`` helper, so the derived union is equal
to ``composition_outline(comp)`` by construction (same outline rings, same
global hole subtraction).

SCOPE (Part 1, reviewer F3): this is **module-granular** — exactly one
``RenderedMember`` per ``ModuleInstance``, one unioned polygon, centerline from
the module's two farthest ports. It is NOT yet truly member-preserving: a
multi-solid / multi-blade module hides its internal blades inside that single
union, so an internal crossing/overlap within one module is invisible here and
a named offender would be the coarse module id, not the specific submember.
Named-submember identity (geometry models emitting named member primitives) is
future work. p11 is caught only because its offending arms are SEPARATE
low-level module instances.

Spec: docs/superpowers/specs/2026-06-14-manufacturability-gate-design.md (C1)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flexure_designer_gen3.builder.export import module_outline_and_hole_polys
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY


@dataclass(frozen=True)
class RenderedMember:
    """One ModuleInstance's rest-state rendered geometry (module-granular).

    One per ``ModuleInstance``; ``polygon`` is the module's whole outline union.
    Submembers of a multi-solid module are NOT split out (reviewer F3)."""

    instance_id: str
    module_id: str
    polygon: Any            # shapely Polygon | MultiPolygon (outline minus global holes)
    centerline: Any | None  # shapely LineString (long axis), or None
    role: str = ""          # family hint, e.g. "amplifier"


@dataclass(frozen=True)
class RenderedAssembly:
    """All members with identity preserved, plus the derived export union."""

    members: tuple[RenderedMember, ...]
    union: Any              # shapely geometry == composition_outline(comp)
    skipped_ids: tuple[str, ...] = ()   # comp modules that produced no rendered member
    errored_ids: tuple[str, ...] = ()   # modules whose geometry resolution raised

    def by_id(self) -> dict[str, RenderedMember]:
        return {m.instance_id: m for m in self.members}


def _member_centerline(m) -> Any | None:
    """LineString of the member's long axis (its two farthest ports), or None."""
    from shapely.geometry import LineString  # noqa: PLC0415
    from flexure_designer_gen3.builder.mirror import _module_port_world_positions  # noqa: PLC0415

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


def render_members(comp) -> RenderedAssembly:
    """Build the member-preserving assembly + the derived export union.

    Per member we keep its outline-union polygon (with the assembly's global
    holes subtracted), its centerline, and its identity. The export union is
    rebuilt with the EXACT semantics of ``composition_outline``: union of all
    member outline polygons, then subtract the union of all member hole polygons.
    """
    from shapely.geometry import GeometryCollection  # noqa: PLC0415
    from shapely.ops import unary_union  # noqa: PLC0415

    # Pass 1: collect per-member outline-unions + the global hole pool.
    # Fail-closed observability (reviewer Part-2 F4): a geometry model that RAISES
    # must NOT propagate out of the gate — record the id in errored_ids and skip
    # it; the gate then fails closed via missing_member (errored ids are also
    # absent from `represented`, so they land in skipped_ids).
    raw: list[tuple] = []  # (instance_id, module_id, outline_union, role)
    all_holes: list = []
    errored: list[str] = []
    for m in comp.modules:
        try:
            outline_polys, hole_polys = module_outline_and_hole_polys(m)
            all_holes.extend(hole_polys)
            if not outline_polys:
                continue
            outline_union = unary_union(outline_polys)
        except Exception:
            errored.append(m.instance_id)
            continue
        if outline_union.is_empty:
            continue
        entry = MODULE_REGISTRY.get(m.module_id)
        role = getattr(entry, "family", "") if entry else ""
        raw.append((m.instance_id, m.module_id, outline_union, role))

    holes_union = unary_union(all_holes) if all_holes else None

    # Pass 2: build members (outline minus global holes) and the export union.
    members: list[RenderedMember] = []
    member_outlines: list = []
    for instance_id, module_id, outline_union, role in raw:
        member_outlines.append(outline_union)
        poly = outline_union
        if holes_union is not None:
            poly = poly.difference(holes_union)
        if poly.is_empty:
            continue
        m = _instance_by_id(comp, instance_id)
        members.append(RenderedMember(
            instance_id=instance_id,
            module_id=module_id,
            polygon=poly,
            centerline=_member_centerline(m) if m is not None else None,
            role=role,
        ))

    if not member_outlines:
        union = GeometryCollection()
    else:
        union = unary_union(member_outlines)
        if holes_union is not None:
            union = union.difference(holes_union)

    represented = {m.instance_id for m in members}
    skipped = tuple(
        mod.instance_id for mod in comp.modules if mod.instance_id not in represented
    )

    return RenderedAssembly(members=tuple(members), union=union,
                            skipped_ids=skipped, errored_ids=tuple(errored))


def _instance_by_id(comp, instance_id: str):
    for m in comp.modules:
        if m.instance_id == instance_id:
            return m
    return None
