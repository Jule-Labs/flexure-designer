"""Translate a built Moving stage into native Freeform parts."""

from dataclasses import dataclass, field
from math import atan2, ceil, cos, degrees, dist, radians, sin
from typing import Literal

from shapely import LineString, Point, Polygon, box, union_all
from shapely.affinity import rotate
from shapely.ops import nearest_points

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    Group,
    ModuleInstance,
)
from flexure_designer_gen3.builder.stage_layout import Layout, Pattern, StageSpec

XY = tuple[float, float]
_EPS = 2e-6


@dataclass
class _Panel:
    polygon: Polygon
    center: XY
    width: float
    height: float
    angle: float = 0.0
    snaps: dict[XY, str] = field(default_factory=dict)

    def module(self, instance_id: str, label: str, world) -> ModuleInstance:
        x, y = world(*self.center)
        theta = radians(self.angle)
        ux, uy = world(self.center[0] + cos(theta), self.center[1] + sin(theta))
        angle = degrees(atan2(uy - y, ux - x))
        c, s = cos(radians(angle)), sin(radians(angle))
        snaps = []
        for (px, py), name in self.snaps.items():
            wx, wy = world(px, py)
            dx, dy = wx - x, wy - y
            lx, ly = c * dx + s * dy, -s * dx + c * dy
            # The rectangle has mirror symmetry, so transform its snap points
            # through the actual world transform even on a reflected fixed face.
            if any(
                dist((lx, ly), existing) < _EPS
                for existing in (
                    (0, self.height / 2),
                    (self.width / 2, 0),
                    (0, -self.height / 2),
                    (-self.width / 2, 0),
                )
            ):
                continue
            snaps.append({"id": name, "local_x_mm": lx, "local_y_mm": ly, "region_id": "body"})
        return ModuleInstance(
            instance_id,
            "rigid_island",
            x,
            y,
            angle,
            {"width_mm": self.width, "height_mm": self.height},
            label=label,
            extra_snap_points=tuple(snaps),
        )


def _panel(bounds, angle=0.0) -> _Panel:
    x1, y1, x2, y2 = bounds
    polygon = box(*bounds)
    center = polygon.centroid
    if angle:
        polygon = rotate(polygon, angle, origin=(0, 0))
        center = polygon.centroid
    return _Panel(polygon, (center.x, center.y), x2 - x1, y2 - y1, angle)


def _polygons(geometry):
    if isinstance(geometry, Polygon):
        yield geometry
    else:
        for part in getattr(geometry, "geoms", ()):
            yield from _polygons(part)


def _strips(poly: Polygon) -> list[_Panel]:
    """Partition an orthogonal body exactly and inset chamfers in short steps."""
    rings = [poly.exterior, *poly.interiors]
    xs = sorted({round(x, 6) for ring in rings for x, _ in ring.coords})
    sloping = any(
        abs(x - u) > _EPS and abs(y - v) > _EPS
        for ring in rings
        for (x, y), (u, v) in zip(ring.coords[:-1], ring.coords[1:], strict=True)
    )
    _, min_y, _, max_y = poly.bounds
    strips = []
    for a, b in zip(xs[:-1], xs[1:], strict=True):
        if b - a < 0.12:
            continue
        count = min(8, ceil((b - a) / 3)) if sloping else 1
        for i in range(count):
            lo, hi = a + (b - a) * i / count, a + (b - a) * (i + 1) / count
            for section in _polygons(poly.intersection(box(lo, min_y, hi, max_y))):
                left = section.intersection(LineString([(lo + _EPS, min_y), (lo + _EPS, max_y)]))
                right = section.intersection(LineString([(hi - _EPS, min_y), (hi - _EPS, max_y)]))
                if left.is_empty or right.is_empty:
                    continue
                bottom, top = (
                    max(left.bounds[1], right.bounds[1]),
                    min(left.bounds[3], right.bounds[3]),
                )
                if top - bottom < 0.12:
                    continue
                bounds = (lo, bottom, hi, top)
                match = next(
                    (
                        p
                        for p in strips
                        if abs(p[2] - lo) < _EPS
                        and abs(p[1] - bottom) < _EPS
                        and abs(p[3] - top) < _EPS
                    ),
                    None,
                )
                if match is not None:
                    match[2] = hi
                else:
                    strips.append(list(bounds))
    return [_panel(bounds) for bounds in strips]


def _panels(poly: Polygon) -> list[_Panel]:
    orthogonal = box(*poly.bounds)
    if poly.symmetric_difference(orthogonal).area < _EPS:
        return [_panel(poly.bounds)]
    corners = poly.simplify(_EPS).exterior.coords
    if len(corners) == 5:
        (x, y), (u, v), *_ = corners
        angle = degrees(atan2(v - y, u - x))
        local = rotate(poly, -angle, origin=(0, 0))
        if local.symmetric_difference(box(*local.bounds)).area < 2e-5:
            # Give oblique butt joints the same numerical overlap as the stage
            # outline builder, keeping their snap points at the true faces.
            return [_panel(local.buffer(4 * _EPS).bounds, angle)]
    return _strips(poly)


def _attach(panels: list[_Panel], point: XY, name: str) -> None:
    location = Point(point)
    panel = min(
        panels,
        key=lambda p: (
            round(p.polygon.distance(location), 6),
            -p.polygon.boundary.distance(location),
        ),
    )
    panel.snaps.setdefault(point, name)


def _join(panels: list[_Panel]) -> None:
    """Give each rigid body a connected spanning tree of shared points."""
    joined = {0}
    edges = sorted(
        (first.polygon.distance(second.polygon), i, j)
        for i, first in enumerate(panels)
        for j, second in enumerate(panels)
        if i < j
    )
    while len(joined) < len(panels):
        _, i, j = next(edge for edge in edges if (edge[1] in joined) != (edge[2] in joined))
        joined.update((i, j))
        a, b = panels[i].polygon, panels[j].polygon
        contact = a.intersection(b)
        if contact.is_empty:
            near_a, near_b = nearest_points(a, b)
            contact = LineString([near_a, near_b]).centroid
        else:
            contact = contact.representative_point() if contact.area else contact.centroid
        pos = (contact.x, contact.y)
        panels[i].snaps.setdefault(pos, f"joint_{i + 1}_{j + 1}")
        panels[j].snaps.setdefault(pos, f"joint_{i + 1}_{j + 1}")


def _beam(instance_id, start: XY, stop: XY, width: float, depth: float, label: str, *, rigid=False):
    length = dist(start, stop)
    angle = degrees(atan2(stop[1] - start[1], stop[0] - start[0]))
    if rigid:
        return ModuleInstance(
            f"stage_{instance_id}",
            "rigid_link_straight",
            *start,
            angle,
            {"length_mm": length, "link_width_mm": width},
            label=label,
        )
    return ModuleInstance(
        f"stage_{instance_id}",
        "fixed_guided_blade",
        *start,
        angle,
        {
            "length_mm": length,
            "thickness_mm": width,
            "out_of_plane_thickness_mm": depth,
            "material": "spring_steel",
        },
        label=label,
    )


def _landing(panels: list[_Panel], body: Polygon, face: XY, inside: XY, width: float) -> None:
    """Retain the exact weld face where a stepped panel misses an angled tip."""
    length = dist(face, inside)
    ux, uy = (face[0] - inside[0]) / length, (face[1] - inside[1]) / length
    angle = degrees(atan2(uy, ux))
    x, y = face[0] * ux + face[1] * uy, -face[0] * uy + face[1] * ux
    for depth in (3.0, 1.3, 0.65, 0.25):
        panel = _panel((x, y - width / 2, x + depth, y + width / 2), angle)
        if not body.buffer(_EPS).covers(panel.polygon):
            continue
        if panel.polygon.difference(union_all([p.polygon for p in panels])).area > _EPS:
            panels.append(_panel((x - 4 * _EPS, y - width / 2, x + depth, y + width / 2), angle))
        break


def _axis(s: StageSpec, local: str) -> Literal["x", "y"]:
    if s.fixed in ("left", "right"):
        return "y" if local == "x" else "x"
    return "x" if local == "x" else "y"


def to_composition(s: StageSpec, p: Pattern, layout: Layout) -> Composition:
    """Copy the stage's geometry and attachment points into editable Freeform parts.

    Freeform's axis-aligned input anchor cannot express a paired piezo drive.
    Both moving and reaction seats remain accessible as named snap points.
    """
    body_parts = layout.body_parts
    panels = {
        name: [panel for part in body_parts.get(name, (body,)) for panel in _panels(part)]
        for name, body in layout.bodies.items()
    }
    modules = []
    groups = []
    anchors = []

    def body_name(pos: XY) -> str:
        location = Point(pos)
        return min(panels, key=lambda name: layout.bodies[name].distance(location))

    webs = layout.web_profiles or layout.web_paths(s.depth)
    for i, (start, end, waist, center, neck) in enumerate(webs, 1):
        first, last = body_name(start), body_name(end)
        _landing(panels[first], layout.bodies[first], start, end, waist)
        _landing(panels[last], layout.bodies[last], end, start, waist)
        _attach(panels[first], start, f"web_{i}_a")
        _attach(panels[last], end, f"web_{i}_b")
        label = f"{first.capitalize()} to {last} blade {i}"
        start, end = s.world(*start), s.world(*end)
        if neck > 0:
            length = dist(start, end)
            direction = ((end[0] - start[0]) / length, (end[1] - start[1]) / length)
            a = (start[0] + neck * direction[0], start[1] + neck * direction[1])
            b = (end[0] - neck * direction[0], end[1] - neck * direction[1])
            parts = (
                _beam(f"web_{i}_a", start, a, waist, s.depth, f"{label}, first neck"),
                _beam(f"web_{i}_center", a, b, center, s.depth, f"{label}, center", rigid=True),
                _beam(f"web_{i}_b", b, end, waist, s.depth, f"{label}, second neck"),
            )
            modules.extend(parts)
            groups.append(Group(f"stage_web_{i}", label, tuple(part.instance_id for part in parts)))
        else:
            modules.append(_beam(f"web_{i}", start, end, waist, s.depth, label))

    width, _ = s.size
    for i, x in enumerate((width / 8, 7 * width / 8), 1):
        name = f"mount_{i}"
        _attach(panels["base"], (x, 0), name)
        anchors.append(Anchor(name, "mount", *s.world(x, 0)))
    output = layout.position(layout.model.output_port)
    _attach(panels["rail"], output, "moving_rail")
    anchors.append(
        Anchor(
            "moving_rail",
            "output",
            *s.world(*output),
            motion_axis=_axis(s, "y"),
            parasitic_budget_mm=s.stroke / s.ratio * s.max_drift / 100,
        )
    )

    if layout.actuators:
        for i, stack in enumerate(layout.actuators, 1):
            for role in ("drive", "reaction"):
                node = getattr(stack, role)
                pos = layout.position(node) if isinstance(node, str) else node
                _attach(panels[body_name(pos)], pos, f"{role}_seat_{i}")
    else:
        drive = layout.position(layout.drive)
        _attach(panels[body_name(drive)], drive, "drive")
        if layout.drive_axis != "inclined":
            anchors.append(
                Anchor(
                    "drive",
                    "input",
                    *s.world(*drive),
                    force_n=s.max_force,
                    force_axis=_axis(s, layout.drive_axis),
                    max_stroke_mm=s.stroke,
                )
            )
        if layout.reaction:
            reaction = layout.position(layout.reaction)
            _attach(panels[body_name(reaction)], reaction, "reaction_seat")

    for name, body_panels in panels.items():
        _join(body_panels)
        key = "stage_" + name.replace(" ", "_")
        label = {"rail": "Moving rail", "base": "Fixed frame"}.get(name, name.capitalize())
        for i, panel in enumerate(body_panels, 1):
            part_label = label if len(body_panels) == 1 else f"{label} {i}"
            modules.append(panel.module(f"{key}_{i}", part_label, s.world))
        if len(body_panels) > 1:
            groups.append(
                Group(key, label, tuple(f"{key}_{i + 1}" for i in range(len(body_panels))))
            )
    return Composition(
        EnvelopeRect(s.width, s.height),
        tuple(anchors),
        tuple(modules),
        groups=tuple(groups),
        label=f"Moving stage · {p.family.capitalize()}",
        snap_tolerance_mm=0.05,
    )
