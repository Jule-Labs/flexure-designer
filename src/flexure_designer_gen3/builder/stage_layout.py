"""Generate an open frame with a translating outer rail, in a bottom-fixed frame.

The same web endpoints define material and beam free lengths. Ground is a
connected piece of the plate, never a set of independently fixed islands.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import batched
from math import hypot
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import LineString, Point, Polygon, box, union_all

from flexure_designer_gen3.builder import stage_interfaces as placements
from flexure_designer_gen3.builder.materials import MATERIALS
from flexure_designer_gen3.builder.stage_arm import add_arm
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)

STEEL = MATERIALS["spring_steel"]
WebPath = tuple[tuple[float, float], tuple[float, float], float, float, float]


class StageSpec(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, strict=True, validate_default=True
    )
    width: float = Field(130, ge=35, le=250)
    height: float = Field(52, ge=35, le=250)
    fixed: Literal["bottom", "top", "left", "right"] = "bottom"
    family: Literal[
        "auto", "guide", "single", "mirror", "cascade", "double", "transverse", "inclined"
    ] = "auto"
    orientation: Literal["standard", "explore", "fixed"] = "standard"
    input_angle: float = Field(0, ge=-12, le=12)
    return_angle: float = Field(0, ge=-12, le=12)
    pair_path: Literal["straight", "crank", "auto"] = "straight"
    crank_direction: Literal["inward", "outward", "auto"] = "inward"
    pair_seats: Literal["direct", "guided", "auto"] = "direct"
    stack_angle: float = Field(45, ge=0, le=75)
    max_stack_side: float = Field(0, ge=0, le=1e5)
    mismatch_pct: float = Field(0, ge=0, le=20)
    guidance: Literal["auto", "straight", "nested"] = "auto"
    drive: Literal["external", "piezo"] = "external"
    depth: float = Field(4, ge=1, le=12)
    stroke: float = Field(1, ge=0.001, le=2)
    ratio: float = Field(15, ge=0.05, le=100)
    tolerance: float = Field(10, ge=0.1, le=50)
    min_web: float = Field(0.2, ge=0.15, le=0.6)
    max_force: float = Field(5, gt=0, le=1e6)
    max_drift: float = Field(5, gt=0, le=100)
    max_input_drift: float = Field(5, ge=0, le=100)
    max_stress: float = Field(750, ge=1, le=STEEL.yield_mpa)
    min_cross: float = Field(5, gt=0, le=1e6)
    min_rotation: float = Field(0, ge=0, le=1e9)
    min_z: float = Field(0.5, gt=0, le=1e6)
    max_tilt: float = Field(100, gt=0, le=1e6)
    max_bow: float = Field(1, gt=0, le=1e5)
    max_spread: float = Field(0, ge=0, le=1e6)
    payload_n: float = Field(0, ge=0, le=1e5)
    max_seat_rotation: float = Field(0, ge=0, le=1e4)
    max_seat_skew: float = Field(0, ge=0, le=1e5)
    stack_length: float = Field(10, ge=1, le=200)
    stack_width: float = Field(6, ge=1, le=100)
    stack_k: float = Field(40000, gt=0, le=1e8)
    preload: float = Field(20, ge=0, le=1e4)

    interfaces: placements.StageInterfaces | None = None

    @model_validator(mode="after")
    def check_interfaces(self):
        if self.interfaces:
            self.interfaces.validate_plate(self)
        return self

    @property
    def size(self):
        if self.fixed in ("left", "right"):
            return self.height, self.width
        return self.width, self.height

    def world(self, x, y):
        if self.fixed == "bottom":
            return x, y
        if self.fixed == "top":
            return x, self.height - y
        if self.fixed == "left":
            return y, x
        return self.width - y, x


@dataclass(frozen=True)
class Pattern:
    family: str
    guide_length: float
    guide_web: float
    rows: int = 2
    split: float = 0.0
    reach: float = 0.0
    hinge: float = 0.0
    link: float = 0.0
    coupler: float = 0.0
    end_web: float = 0.0
    banks: int = 1
    nested: bool = False
    input_angle: float = 0.0
    return_angle: float = 0.0
    stack_angle: float = 0.0
    seat_span: float = 0.0
    output_web: float = 0.0
    output_arm: float = 0.0
    outward: bool = False
    inset: float = 0.0
    # Freeform sizing, applied in the same physical order as Layout.web_paths.
    web_offsets: tuple[float, ...] = ()
    drive_position: tuple[float, float] | None = None


@dataclass(frozen=True)
class Stack:
    """One actuator in the local plate frame. Axis points toward the moving seat."""

    drive: str | tuple[float, float]
    reaction: str | tuple[float, float]
    axis: tuple[float, float]
    corners: tuple[tuple[float, float], ...]


@dataclass
class Layout:
    model: NonlinearModel
    rail: tuple[str, ...]
    drive: str
    reaction: str | None
    polygon: Polygon
    stack: tuple[float, float, float, float] | None
    web: float
    bodies: dict[str, Polygon]
    drive_axis: Literal["x", "y", "inclined"] = "y"
    actuators: tuple[Stack, ...] = ()

    body_parts: dict[str, tuple[Polygon, ...]] = field(default_factory=dict)
    web_profiles: tuple[WebPath, ...] = ()

    def position(self, name):
        node = next(n for n in self.model.nodes if n.name == name)
        return node.x_mm, node.y_mm

    def web_paths(self, depth: float) -> Iterator[WebPath]:
        """Yield the original uniform webs before any stock profile is applied."""
        positions = {node.name: (node.x_mm, node.y_mm) for node in self.model.nodes}
        web_elements = (element for element in self.model.elements if element.family == "web")
        # The stage assembly emits four consecutive beam elements per web.
        for first, _, _, last in batched(web_elements, 4):
            width = first.area_mm2 / depth
            yield positions[first.node_a], positions[last.node_b], width, width, 0.0


class _Assembly:
    def __init__(self, depth, web_offsets=()):
        self.web_offsets = web_offsets
        self._wider_landings = {}
        self.depth = depth
        self.nodes = {}
        self.elements = []
        self.blocks = {}
        self.webs = []
        self._oblique_landings = {}
        self.minimum = float("inf")

    @property
    def body_parts(self):
        return {key: tuple(parts) for key, parts in self.blocks.items()}

    def block(self, body, x1, y1, x2, y2):
        self.blocks.setdefault(body, []).append(
            box(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        )

    def node(self, pt):
        x, y = key = tuple(round(float(v), 8) for v in pt)
        if key not in self.nodes:
            self.nodes[key] = NonlinearNode(
                f"n{len(self.nodes)}", x, y, "base" if y == 0 else "stage", y == 0
            )
        return self.nodes[key].name

    def bar(self, a, b, width, *, web=None):
        x, y = a
        dx, dy = b[0] - x, b[1] - y
        length = hypot(dx, dy)
        if length < 1e-7:
            return
        if web:
            if self.web_offsets:
                if len(self.webs) >= len(self.web_offsets):
                    raise ValueError("The number of flexures changed.")
                delta = self.web_offsets[len(self.webs)]
                width += delta
                if delta > 1e-8 and not (dx and dy):
                    # Axis-aligned bars can still touch a short landing after
                    # widening. Require contact across the entire new width.
                    nx, ny = -dy * width / (2 * length), dx * width / (2 * length)
                    self._wider_landings[len(self.webs)] = [
                        LineString([(u + nx, v + ny), (u - nx, v - ny)]) for u, v in (a, b)
                    ]
                if not 0.05 <= width <= 5:
                    raise ValueError("Invalid flexure thickness.")
            half = width / 2
            if dx and dy:
                ux, uy = dx / length, dy / length
                nx, ny = -uy * half, ux * half
                start = ((x + nx, y + ny), (x - nx, y - ny))
                end = ((b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny))
                poly = Polygon((*start, *reversed(end)))
                self._oblique_landings[len(self.webs)] = (start, end, ux, uy)
            elif dy:
                poly = box(x - half, min(y, b[1]), x + half, max(y, b[1]))
            else:
                poly = box(min(x, b[0]), y - half, max(x, b[0]), y + half)
            self.webs.append((poly, web))
            self.minimum = min(self.minimum, width)
        count = 4 if web else 1
        prev = self.node(a)
        for i in range(1, count + 1):
            nxt = self.node((x + dx * i / count, y + dy * i / count))
            self.elements.append(
                CorotationalBeamElement(
                    f"e{len(self.elements)}",
                    prev,
                    nxt,
                    STEEL.E_mpa,
                    self.depth * width,
                    self.depth * width**3 / 12,
                    length / count,
                    "web" if web else "body",
                    1,
                )
            )
            prev = nxt

    def _check_input_support(self, bodies, drives, face_tol):
        """Require two web-disjoint paths from each actuated body to ground.

        Nodes are rigid bodies and edges are physical webs, not the four
        beam elements per web. Parallel blades are distinct edges. A stack
        or external actuator supplies force, never a support in this model.
        """
        points = {n.name: Point(xy) for xy, n in self.nodes.items() if n.name in drives}
        inputs = set()
        for drive in drives:
            owner = next(
                (name for name, body in bodies.items() if body.distance(points[drive]) <= face_tol),
                None,
            )
            if owner is None or owner == "base":
                raise ValueError("The drive must act on a moving body.")
            inputs.add(owner)

        # These graphs have few bodies. Omitting each edge in turn also
        # catches two branches that depend on the same downstream hinge.
        neighbors = {name: [] for name in bodies}
        for index, (_, (left, right)) in enumerate(self.webs):
            neighbors[left].append((index, right))
            neighbors[right].append((index, left))
        for skip in range(max(1, len(self.webs))):
            connected = {"base"}
            pending = ["base"]
            while pending:
                for index, other in neighbors[pending.pop()]:
                    if index != skip and other not in connected:
                        connected.add(other)
                        pending.append(other)
            if not inputs <= connected:
                raise ValueError("An input depends on a single flexure for support.")

    def shape(self, *, drives):
        if self.web_offsets and len(self.web_offsets) != len(self.webs):
            raise ValueError("The number of flexures changed.")
        grid = 1e-7
        face_tol = 4 * grid
        overlap = 16 * grid
        bodies = {key: union_all(rects, grid_size=grid) for key, rects in self.blocks.items()}
        for name, body in bodies.items():
            if not isinstance(body, Polygon) or not body.is_valid:
                raise ValueError(f"{name} has no continuous load path.")
            for key, other in bodies.items():
                if key != name and body.distance(other) < 0.49:
                    raise ValueError("Insufficient gap between stage bodies.")
        if drives:
            self._check_input_support(bodies, drives, face_tol)
        plate_webs = []
        for i, (poly, owners) in enumerate(self.webs):
            for key, other in bodies.items():
                if key in owners:
                    if poly.distance(other) > 1e-6 or poly.intersection(other).area > 1e-5:
                        raise ValueError("Web does not terminate at the intended face.")
                elif poly.distance(other) < 0.49:
                    raise ValueError("Web crosses a different body.")
            if any(poly.distance(other) < 0.49 for other, _ in self.webs[:i]):
                raise ValueError("Webs too close together.")
            if i in self._wider_landings:
                for face, owner in zip(self._wider_landings[i], owners, strict=True):
                    if not bodies[owner].buffer(face_tol).covers(face):
                        raise ValueError("A widened flexure would overhang its landing.")
            if i in self._oblique_landings:
                start, end, ux, uy = self._oblique_landings[i]
                extended = []
                # Grid rounding can separate otherwise coincident oblique edges.
                # Extend into each owner only after checking the nominal contact.
                for face, owner, direction in zip((start, end), owners, (-1, 1), strict=True):
                    other = bodies.get(owner)
                    inside = tuple(
                        (x + direction * ux * overlap, y + direction * uy * overlap)
                        for x, y in face
                    )
                    if (
                        other is None
                        or not other.boundary.buffer(face_tol).covers(LineString(face))
                        or not other.buffer(face_tol).covers(LineString(inside))
                    ):
                        raise ValueError("Web does not terminate at the intended face.")
                    extended.append(inside)
                poly = Polygon((*extended[0], *reversed(extended[1])))
            plate_webs.append(poly)
        plate = union_all([*bodies.values(), *plate_webs], grid_size=grid)
        if self._oblique_landings:
            # Remove grid-scale steps when the web ends at a landing corner.
            plate = plate.buffer(0).simplify(2 * overlap, preserve_topology=True)
        if not isinstance(plate, Polygon) or not plate.is_valid:
            raise ValueError("The stage contains disconnected material.")
        return plate, bodies


def _nested_half(a, x, tag, center, length, web, levels, foot, root_y, mismatch):
    """Two parallel pairs per side share a free return link at their far ends."""
    low, middle, high, top = levels
    tip = 12.0 + length
    link = tag + " floating return"
    # Both roots face outward. The rail tongue fits between the fixed posts.
    a.block("base", x(7), foot, x(12), middle + 0.68)
    a.block("rail", x(6), high - 0.68, x(12), top + 0.68)
    a.block(link, x(tip), low - 0.68, x(tip + 4), top + 0.68)
    last = root_y
    for i, y in enumerate(levels):
        owner = "base" if i < 2 else "rail"
        if i < 2:
            a.bar((x(9.5), last), (x(9.5), y), 5)
            a.bar((x(9.5), y), (x(12), y), 1.3)
            last = y
        else:
            a.bar((center, y), (x(12), y), 1.3)
        a.bar((x(12), y), (x(tip), y), web + (mismatch if i == 0 else 0), web=(owner, link))
        a.bar((x(tip), y), (x(tip + 2), y), 1.3)
        if i:
            a.bar((x(tip + 2), levels[i - 1]), (x(tip + 2), y), 4)


def build(s: StageSpec, p: Pattern, *, mismatch=0.0) -> Layout:
    layout = _build(s, p, mismatch=mismatch)
    placements.validate_layout(s, layout)
    return layout


def _build(s: StageSpec, p: Pattern, *, mismatch=0.0) -> Layout:
    """Compile the selected guide and drive train into one connected plate."""
    if p.family == "crank":
        from flexure_designer_gen3.builder.stage_crank import build_crank

        return build_crank(s, p, mismatch=mismatch)
    if p.family == "inclined":
        from flexure_designer_gen3.builder.stage_inclined import build_inclined

        return build_inclined(s, p, mismatch=mismatch)
    if p.family == "transverse":
        from flexure_designer_gen3.builder.stage_transverse import build_transverse

        return build_transverse(s, p, mismatch=mismatch)
    if p.family == "cascade":
        from flexure_designer_gen3.builder.stage_cascade import build_cascade

        return build_cascade(s, p, mismatch=mismatch)
    w, h = s.size
    c = w / 2
    a = _Assembly(s.depth, p.web_offsets)
    stack = s.drive == "piezo"
    guide = p.family == "guide"
    direct = p.family == "single" and not p.link and not stack
    base = 5.0
    wall = 6.0
    rail_t = 6.0
    ceiling = h - rail_t
    rail_y = h - rail_t / 2
    lug = 6.0
    # Sidewalls carry both the upper pivots and horizontal guide roots.
    shelf = h - 14.0
    guide_root = lug + p.guide_length
    if guide_root > c - wall:
        raise ValueError("Use a wider rail for these guide blades.")
    bottom_guide = (
        shelf + 1.6
        if not guide
        else base + max(s.stack_length + 5 if stack else 7.0, (h - base - rail_t) * 0.28)
    )
    levels = [ceiling - 2.0] if p.rows == 1 else [bottom_guide, ceiling - 2.0]
    if levels[-1] - bottom_guide < 1.8:
        raise ValueError("Too little height for the guide rows.")
    if p.nested:
        if p.rows != 2 or p.end_web or 12 + p.guide_length + 4 > c - 0.5:
            raise ValueError("Nested returns require two rows and room for both floating links.")
        # Leave space for travel at each end of the floating link.
        first = bottom_guide
        last = ceiling - (1.6 if not guide else 2.5)
        step = (last - first - 2) / 3
        if step < 0.9:
            raise ValueError("Too little height to fold the guide pairs.")
        nested_levels = (first, first + step * 1.5, last - step * 1.5, last)
        levels = nested_levels[2:]
    root_top = ceiling - 1
    a.block("base", 0, 0, w, base)
    a.block("rail", 0, ceiling, w, h)
    a.block("rail", c - lug, bottom_guide - 1, c + lug, ceiling)
    samples = [i * w / 8 for i in range(9)]
    stations = sorted(set(samples + ([4.0, w - 4.0] if p.end_web else [])))
    for x1, x2 in zip(stations, stations[1:], strict=False):
        a.bar((x1, rail_y), (x2, rail_y), rail_t)
    rail = tuple(a.node((x, rail_y)) for x in samples)
    # A finite-width center tongue joins the output to the full-width rail.
    q = max(4.0, (s.stack_width / 2 + 2.0) if stack else 0.0)
    target = p.drive_position or placements.external_target(s)
    active_side = 1
    if direct and target:
        q = abs(target[0] - c)
        active_side = 1 if target[0] >= c else -1
    y1 = base + 6.3
    y2 = shelf - 9.0
    pad_y = y1 + 10.0
    if target and not direct and not guide:
        pad_y = max(y1 + 3.75, min(target[1], y2 - 5 - s.stroke))
    if not guide and (y2 - pad_y < 5 + s.stroke or q > c - 24):
        raise ValueError("Increase plate height or width for the two lever layers and drive.")
    if guide:
        pad_bottom = max(base + 3, s.stack_length + base if stack else base + 3)
        if pad_bottom + 4 > bottom_guide:
            raise ValueError("Increase plate height for the stack.")
        if stack and s.stack_width > 2 * lug - 1:
            raise ValueError("Use a narrower stack.")
        pad_y = pad_bottom + 1.5
        if target:
            pad_y = min(bottom_guide - 1, max(pad_bottom + 1, target[1]))
        a.block("rail", c - lug, pad_bottom, c + lug, bottom_guide)
    elif not direct:
        pad_bottom = pad_y - 1.25
        a.block("drive", c - q - 1, pad_bottom, c + q + 1, pad_y + 1.25)
    if not direct:
        drive = a.node((c, pad_y))
    reaction = None
    pocket = None
    if stack:
        seat = pad_bottom - s.stack_length
        if seat < base - 1e-7:
            raise ValueError("The stack is too long for the drive pocket.")
        half = s.stack_width / 2
        if seat > base:
            a.block("base", c - half - 0.5, base, c + half + 0.5, seat)
        pocket = (c - half, seat, c + half, pad_bottom)
        reaction = a.node((c, seat - 1))
        a.bar((c, 0), (c, seat - 1), s.stack_width + 1)
    spine = [pad_y, *levels, rail_y] if guide else [bottom_guide, *levels, rail_y]
    spine = sorted(set(spine))
    for lo, hi in zip(spine, spine[1:], strict=False):
        a.bar((c, lo), (c, hi), 2 * lug)
    out = 3.5
    for sign, tag in ((-1, "left"), (1, "right")):

        def x(offset, side=sign):
            return c + side * offset

        outer = x(c)
        wall_x = x(c - wall / 2)
        # An optional outboard blade connects each end of the rail to
        # the same ground as the inner blades. Keep its tongue free.
        if p.nested:
            if not guide:
                a.block("base", outer, 0, x(c - wall), shelf)
                a.block("base", outer, shelf - 4, x(7), shelf)
            support_x = x(9.5)
            _nested_half(
                a,
                x,
                tag,
                c,
                p.guide_length,
                p.guide_web,
                nested_levels,
                base if guide else shelf,
                0 if guide else shelf - 2,
                mismatch if guide and sign < 0 else 0,
            )
        elif p.end_web:
            if guide or p.rows != 2 or c - guide_root - 13 < 6:
                raise ValueError("Insufficient span for additional rail end guides.")
            a.block("base", outer, 0, x(c - wall), shelf)
            a.block("base", outer, shelf - 4, x(guide_root), shelf)
            a.block("base", x(guide_root), shelf, x(guide_root + 6), root_top)
            a.block("rail", x(c - 7), bottom_guide - 1, x(c - 1), ceiling)
            support_w = 6.0
            support_x = x(guide_root + 3)
            gy = bottom_guide
            a.bar((support_x, gy), (x(guide_root + 6), gy), 2)
            a.bar((x(guide_root + 6), gy), (x(c - 7), gy), p.end_web, web=("base", "rail"))
            a.bar((x(c - 7), gy), (x(c - 4), gy), 2)
            a.bar((x(c - 4), gy), (x(c - 4), rail_y), 6)
        else:
            a.block("base", outer, 0, x(c - wall), root_top)
            a.block("base", outer, base if guide else shelf - 4, x(guide_root), root_top)
            support_x = x((guide_root + c) / 2)
            support_w = c - guide_root
        if guide:
            prev_y = 0
        else:
            shelf_y = shelf - 2
            prev_y = shelf_y
            a.bar((wall_x, 0), (wall_x, shelf_y), wall)
        active = sign == active_side or p.family == "mirror"
        for gy in () if p.nested else levels:
            a.bar((support_x, prev_y), (support_x, gy), support_w)
            a.bar((support_x, gy), (x(guide_root), gy), 2)
            a.bar(
                (x(guide_root), gy),
                (x(lug), gy),
                p.guide_web + (mismatch if guide and sign < 0 and gy == levels[0] else 0.0),
                web=("base", "rail"),
            )
            end_of_pad = x(out) if active and not guide and gy == bottom_guide else c
            a.bar((x(lug), gy), (end_of_pad, gy), (6 if guide else 2) if gy == bottom_guide else 4)
            prev_y = gy
        if guide:
            continue
        if not active:
            a.bar((wall_x, shelf_y), (support_x, shelf_y), 4)
            continue
        end = c - wall - 2.2
        pivot = end - p.split
        pivot2 = out + p.reach
        if (
            pivot < q + 5
            or pivot2 >= end - 4
            or pivot2 < lug + 1.5
            or (not p.nested and pivot2 > guide_root - 1)
        ):
            raise ValueError("Insufficient room for the pivot spacing.")
        a.block("base", outer, shelf - 4, x(pivot2 - 1.4), shelf)
        roots = sorted({wall_x, support_x, x(pivot2)})
        for xa, xb in zip(roots, roots[1:], strict=False):
            a.bar((xa, shelf_y), (xb, shelf_y), 4.0)
        first = tag + " input arm"
        last = tag + " output arm"
        inner1, _, outer1 = add_arm(
            a,
            first,
            ((x(q), y1), (x(pivot), y1), (x(end), y1)),
            p.input_angle,
            inner_cap=2.0 if direct else None,
        )
        inner2, _, outer2 = add_arm(
            a, last, ((x(out), y2), (x(pivot2), y2), (x(end), y2)), p.return_angle
        )
        if (not direct and pad_bottom - inner1 - 2 < 0.5) or min(
            bottom_guide - inner2 - 3, outer2 - outer1 - 4
        ) < 0.5:
            raise ValueError("The arm angles leave too little room for the connecting webs.")
        a.bar((x(pivot), 0), (x(pivot), base), 5)
        a.bar((x(pivot), base), (x(pivot), y1 - 2), p.hinge, web=("base", first))
        a.bar((x(pivot), y1 - 2), (x(pivot), y1), 4)
        a.bar((x(pivot2), shelf_y), (x(pivot2), shelf - 4), 2.8)
        a.bar((x(pivot2), shelf - 4), (x(pivot2), y2 + 2), p.hinge, web=("base", last))
        a.bar((x(pivot2), y2 + 2), (x(pivot2), y2), 4)
        a.bar((x(end), outer1), (x(end), outer1 + 2), 1.4)
        a.bar(
            (x(end), outer1 + 2),
            (x(end), outer2 - 2),
            p.coupler + (mismatch if direct else 0),
            web=(first, last),
        )
        a.bar((x(end), outer2 - 2), (x(end), outer2), 1.4)
        if direct:
            # Drive the lever itself near the pivot's height to minimize
            # lateral arc motion. Keep the 0.8 mm load patch on a flat
            # landing and avoid a long extension on steeply angled arms.
            hinge_y = (base + y1 - 2) / 2
            low = max(hinge_y, base + 1 + 1.5 * s.stroke, inner1 - 4)
            load_y = min(inner1, low)
            if target:
                load_y = min(inner1, max(base + 1 + 1.5 * s.stroke, inner1 - 4, target[1]))
            if load_y - 1 < inner1 - 2:
                a.block(first, x(q) - 2, load_y - 1, x(q) + 2, inner1 - 2)
            a.bar((x(q), inner1), (x(q), load_y), 4)
            drive = a.node((x(q), load_y))
        else:
            a.bar((x(q), inner1), (x(q), inner1 + 2), 1.4)
            a.bar(
                (x(q), inner1 + 2),
                (x(q), pad_bottom),
                p.link + (mismatch if sign == 1 else 0),
                web=(first, "drive"),
            )
            a.bar((x(q), pad_bottom), (x(q), pad_y), 2)
            a.bar((x(q), pad_y), (c, pad_y), 2.5)
        a.bar((x(out), inner2), (x(out), inner2 + 2), 1.4)
        a.bar(
            (x(out), inner2 + 2),
            (x(out), bottom_guide - 1),
            max(s.min_web, 0.35),
            web=(last, "rail"),
        )
        a.bar((x(out), bottom_guide - 1), (x(out), bottom_guide), 2)
        a.bar((x(out), bottom_guide), (c, bottom_guide), 2)
    if a.minimum < s.min_web:
        raise ValueError("A blade is thinner than the requested minimum.")
    polygon, bodies = a.shape(drives=(drive,))
    if pocket and polygon.intersection(box(*pocket)).area > 1e-6:
        raise ValueError("The piezo pocket intersects stage material.")
    model = NonlinearModel(
        tuple(a.nodes.values()), tuple(a.elements), drive, rail[4], (), (), "parametric", ()
    )
    return Layout(
        model, rail, drive, reaction, polygon, pocket, a.minimum, bodies, body_parts=a.body_parts
    )
