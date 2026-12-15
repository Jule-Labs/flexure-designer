"""Positions in the user's plate coordinates, checked on every assembled stage."""

from dataclasses import replace
from itertools import permutations
from math import atan2, degrees, radians, sin
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from shapely import Polygon, box

Distance = Annotated[float, Field(strict=True, ge=0, le=250)]
_EPS = 1e-6


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Contact(_Record):
    """External load point or the moving and stationary piezo face centers."""

    x: Distance
    y: Distance
    rx: Distance | None = None
    ry: Distance | None = None


class Zone(_Record):
    x: Distance
    y: Distance
    width: float = Field(strict=True, gt=0, le=250)
    height: float = Field(strict=True, gt=0, le=250)


class StageInterfaces(_Record):
    mode: Literal["fixed", "bounded", "free"] = "free"
    dx: Distance = 0
    dy: Distance = 0
    angle: float = Field(default=180, strict=True, ge=0, le=180)
    contacts: tuple[Contact, ...] = Field(default=(), max_length=2)
    keepouts: tuple[Zone, ...] = Field(default=(), max_length=8)

    def validate_plate(self, s):
        if (self.mode == "free") != (not self.contacts):
            raise ValueError("Choose an input location for a fixed or bounded input only.")
        for z in self.keepouts:
            if z.x + z.width > s.width + _EPS or z.y + z.height > s.height + _EPS:
                raise ValueError("Keep each keep-out rectangle inside the plate.")
        for c in self.contacts:
            if s.drive == "external":
                if len(self.contacts) != 1 or c.rx is not None or c.ry is not None:
                    raise ValueError("Choose one external load point in Interfaces.")
            elif c.rx is None or c.ry is None or (c.x, c.y) == (c.rx, c.ry):
                raise ValueError("Choose a piezo placement in Interfaces.")
            if max(c.x, c.rx or 0) > s.width or max(c.y, c.ry or 0) > s.height:
                raise ValueError("Move the input contacts inside the plate in Interfaces.")

    def matches(self, point, target):
        bounded = self.mode == "bounded"
        dx, dy = (self.dx, self.dy) if bounded else (0, 0)
        if abs(point.x - target.x) > dx + _EPS or abs(point.y - target.y) > dy + _EPS:
            return False
        if target.rx is None:
            return point.rx is None
        if (
            point.rx is None
            or abs(point.rx - target.rx) > dx + _EPS
            or abs(point.ry - target.ry) > dy + _EPS
        ):
            return False
        ax, ay = point.x - point.rx, point.y - point.ry
        bx, by = target.x - target.rx, target.y - target.ry
        angle = degrees(atan2(abs(ax * by - ay * bx), ax * bx + ay * by))
        return angle <= (self.angle if bounded else 0) + _EPS


def local(s, x, y):
    if s.fixed == "right":
        return y, s.width - x
    return s.world(x, y)


def zones(s):
    if not s.interfaces:
        return []
    return [
        box(*local(s, z.x, z.y), *local(s, z.x + z.width, z.y + z.height))
        for z in s.interfaces.keepouts
    ]


def contacts(s, layout):
    def stack(moving, stationary):
        x, y = s.world(*moving)
        rx, ry = s.world(*stationary)
        return Contact(x=x, y=y, rx=rx, ry=ry)

    def midpoint(a, b):
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)

    if layout.actuators:
        return tuple(
            stack(midpoint(b, c), midpoint(a, d))
            for a, b, c, d in (t.corners for t in layout.actuators)
        )
    if layout.stack:
        x1, y1, x2, y2 = layout.stack
        if layout.drive_axis == "x":
            y = (y1 + y2) / 2
            return (stack((x2, y), (x1, y)),)
        x = (x1 + x2) / 2
        return (stack((x, y2), (x, y1)),)
    x, y = s.world(*layout.position(layout.drive))
    return (Contact(x=x, y=y),)


def validate_layout(s, layout):
    spec = s.interfaces
    if not spec:
        return
    if spec.contacts:
        actual = contacts(s, layout)
        if len(actual) != len(spec.contacts) or not any(
            all(spec.matches(a, b) for a, b in zip(order, spec.contacts, strict=True))
            for order in permutations(actual)
        ):
            raise ValueError("The input does not fit the requested placement.")
    for zone in zones(s):
        if (
            layout.polygon.intersects(zone)
            or (layout.stack and box(*layout.stack).intersects(zone))
            or any(Polygon(t.corners).intersects(zone) for t in layout.actuators)
        ):
            raise ValueError("A keep-out overlaps the stage or an actuator.")


def external_target(s):
    if s.drive == "external" and s.interfaces and s.interfaces.contacts:
        point = s.interfaces.contacts[0]
        return local(s, point.x, point.y)
    return None


def external_variants(s, p):
    """Sample alternative arm tips and pad heights inside a bounded region."""
    target = external_target(s)
    if (
        not target
        or s.interfaces.mode != "bounded"
        or p.family not in ("single", "mirror", "guide")
    ):
        return
    x, y = target
    dx, dy = s.interfaces.dx, s.interfaces.dy
    if s.fixed in ("left", "right"):
        dx, dy = dy, dx
    center = s.size[0] / 2
    points = []
    if p.family == "single":
        points.extend([(x - dx, y), (x + dx, y)])
        nominal = (center + (4 if x >= center else -4), 7.5)
    else:
        nominal = (center, 9.5 if p.family == "guide" else 21.3)
    points.extend([(x, y - dy), (x, y + dy), nominal])
    for u, v in dict.fromkeys(points):
        if (u, v) == target or abs(x - u) > dx + _EPS or abs(y - v) > dy + _EPS:
            continue
        if 0 <= u <= s.size[0] and 0 <= v <= s.size[1]:
            yield replace(p, drive_position=(u, v))


def positioned_seed(s, p):
    """Recover adjustable seat geometry, including poses from evolved designs."""
    if not s.interfaces or not s.interfaces.contacts or s.drive != "piezo":
        return p
    c = s.interfaces.contacts[0]
    x, y = local(s, c.x, c.y)
    rx, ry = local(s, c.rx, c.ry)
    if p.family == "transverse":
        from flexure_designer_gen3.builder.stage_transverse import _PIVOT_CENTER

        return replace(p, split=round(ry - _PIVOT_CENTER, 6))
    if p.family not in ("inclined", "crank") or len(s.interfaces.contacts) != 2:
        return p
    angle = round(degrees(atan2(abs(x - rx), abs(y - ry))), 6)
    if s.orientation != "explore" and abs(angle - s.stack_angle) > _EPS:
        return p
    center = s.size[0] / 2
    distance = abs(center - rx)
    if p.family == "crank":
        from flexure_designer_gen3.builder.stage_crank import geometry

        offset = geometry(s, angle, p.reach, p.split)[3]
        inset = offset - (distance if p.outward else center - distance)
        if abs(inset) > 3 + _EPS:
            return p
        return replace(p, stack_angle=angle, inset=round(inset, 6))
    if p.coupler and angle >= 25:
        from flexure_designer_gen3.builder.stage_inclined import _span
        from flexure_designer_gen3.builder.stage_seat import SEAT_LENGTH

        reach = (distance - _span(s)[1]) / sin(radians(angle)) - s.stack_length - SEAT_LENGTH
        return replace(p, stack_angle=angle, reach=round(reach, 6))
    return replace(p, stack_angle=angle)
