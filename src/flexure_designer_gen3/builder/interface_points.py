"""Generate native Freeform mechanisms around four constrained point interfaces."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import islice, product, zip_longest
from typing import Literal

from pydantic import Field, model_validator
from scipy.stats import qmc
from shapely import Geometry, box
from shapely import Point as GeometryPoint
from shapely.errors import GEOSException

from flexure_designer_gen3.builder.composition import (
    Composition,
    MountingHole,
    composition_to_dict,
)
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
from flexure_designer_gen3.builder.freeform_seed import evaluate
from flexure_designer_gen3.builder.manufacturability_gate import (
    _attached_pairs,
    _check_crossing,
    _check_grounding_topo,
    _check_overlap,
    _contact_regions,
    _GateContext,
)
from flexure_designer_gen3.builder.point_layout import (
    _PIVOT_CLEARANCE_MM,
    Layout,
    Point,
    Points,
    resolve_points,
)
from flexure_designer_gen3.builder.render_members import render_members
from flexure_designer_gen3.builder.stiffness_map import stiffness_map
from flexure_designer_gen3.builder.studio import (
    Record,
    Targets,
    _checks,
    _path,
    _rank,
    coupler_check,
    coupler_choices,
)
from flexure_designer_gen3.builder.supports import propose_supports
from flexure_designer_gen3.builder.synthesis import _coarse_sizes, _Section
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError

_ROLES = ("a", "b", "input", "output")
_NAMES = ("Mount A", "Mount B", "Input", "Output")
# The strict layout inequalities need slack for coordinate subtraction.
_EPS = 1e-6
_MAX_LAYOUTS = 28
_MAX_SOLVES = 144
_Interval = tuple[float, float]
_Gap = tuple[int, int, float]
_Score = tuple[float, float, float]


class InterfacePoint(Point):
    mode: Literal["fixed", "bounded", "free"] = "fixed"
    dx: float = Field(default=0, ge=0, le=500, strict=True)
    dy: float = Field(default=0, ge=0, le=500, strict=True)


class Interfaces(Points):
    a: InterfacePoint
    b: InterfacePoint
    input: InterfacePoint
    output: InterfacePoint

    def ordered(self) -> tuple[InterfacePoint, InterfacePoint, InterfacePoint, InterfacePoint]:
        return self.a, self.b, self.input, self.output


class Keepout(Record):
    x: float = Field(ge=0, le=500, strict=True)
    y: float = Field(ge=0, le=500, strict=True)
    width: float = Field(gt=0, le=500, strict=True)
    height: float = Field(gt=0, le=500, strict=True)


class PointBrief(Targets):
    axis: Literal["x", "y"] = "y"
    points: Interfaces
    keepouts: tuple[Keepout, ...] = Field(default=(), max_length=32)

    @property
    def transverse(self) -> str:
        return "x" if self.axis == "y" else "y"

    @model_validator(mode="before")
    @classmethod
    def target_defaults(cls, data):
        if not isinstance(data, dict):
            return data
        # The Studio guide and reducer presets have different design targets.
        guide = data.get("ratio") == 1
        return {
            "tolerance": 5 if guide else 10,
            "max_force": 30 if guide else 5,
            "min_cross": 200 if guide else 5,
            "min_z": 3 if guide else 0.5,
            "max_drift": 0.1 if guide else 5,
            "max_stress": 750,
            **data,
        }

    @model_validator(mode="after")
    def check_regions(self):
        for name, point in zip(_NAMES, self.points.ordered(), strict=True):
            if not (0 <= point.x <= self.width and 0 <= point.y <= self.height):
                raise ValueError(f"{name} must lie within the envelope.")
        for i, area in enumerate(self.keepouts, 1):
            if area.x + area.width <= area.x or area.y + area.height <= area.y:
                raise ValueError(f"Keep-out {i} is too small to represent at its position.")
            if area.x + area.width > self.width or area.y + area.height > self.height:
                raise ValueError(f"Keep-out {i} must fit within the envelope.")
        for i, hole in enumerate(self.holes, 1):
            radius = hole.diameter / 2
            if not (
                radius <= hole.x <= self.width - radius and radius <= hole.y <= self.height - radius
            ):
                raise ValueError(f"Mounting hole {i} must fit within the envelope.")
        return self


def _bounds(center: float, limit: float, radius: float, mode: str) -> _Interval:
    if mode == "free":
        return 0.0, limit
    if mode == "bounded":
        return max(0.0, center - radius), min(limit, center + radius)
    return center, center


def _intersect(*intervals: _Interval) -> _Interval:
    return max(a for a, _ in intervals), min(b for _, b in intervals)


def _clamp(value: float, interval: _Interval) -> float:
    return max(interval[0], min(value, interval[1]))


def _choose(bounds: _Interval, preferred: float, seed: float | None) -> float:
    if seed is None:
        return _clamp(preferred, bounds)
    low, high = bounds
    return low + (high - low) * (0.12 + 0.76 * seed)


def _spread(
    bounds: tuple[_Interval, ...],
    gaps: tuple[_Gap, ...],
    preferred: tuple[float, ...],
    seeds: tuple[float | None, ...],
) -> tuple[float, ...] | None:
    """Assign coordinates satisfying a small set of minimum directed offsets."""
    low, high = map(list, zip(*bounds, strict=True))

    def propagate():
        for _ in bounds:
            for a, b, gap in gaps:
                low[b] = max(low[b], low[a] + gap)
                high[a] = min(high[a], high[b] - gap)
        return all(a <= b for a, b in zip(low, high, strict=True))

    for i, (center, seed) in enumerate(zip(preferred, seeds, strict=True)):
        if not propagate():
            return None
        low[i] = high[i] = _choose((low[i], high[i]), center, seed)
    return tuple(low) if propagate() else None


@dataclass(frozen=True)
class _Coordinates:
    across: tuple[float, ...]
    travel: tuple[float, ...]
    across_bounds: tuple[_Interval, ...]
    travel_bounds: tuple[_Interval, ...]
    x_axis: bool

    @classmethod
    def from_request(cls, req: PointBrief) -> _Coordinates:
        points = req.points.ordered()
        x = tuple(p.x for p in points)
        y = tuple(p.y for p in points)
        xb = tuple(_bounds(p.x, req.width, p.dx, p.mode) for p in points)
        yb = tuple(_bounds(p.y, req.height, p.dy, p.mode) for p in points)
        if req.axis == "x":
            return cls(y, x, yb, xb, True)
        return cls(x, y, xb, yb, False)

    def points(self, across: tuple[float, ...], travel: tuple[float, ...]) -> Points:
        # Restore exact coordinates on zero-width bounds after arithmetic such
        # as reflecting a trial or averaging two guide mounts.
        across = tuple(
            _clamp(value, bounds) for value, bounds in zip(across, self.across_bounds, strict=True)
        )
        travel = tuple(
            _clamp(value, bounds) for value, bounds in zip(travel, self.travel_bounds, strict=True)
        )
        x, y = (travel, across) if self.x_axis else (across, travel)
        return Points(
            **{role: Point(x=px, y=py) for role, px, py in zip(_ROLES, x, y, strict=True)}
        )

    def allows(self, points: Points) -> bool:
        for i, p in enumerate(points.ordered()):
            across, travel = (p.y, p.x) if self.x_axis else (p.x, p.y)
            u0, u1 = self.across_bounds[i]
            v0, v1 = self.travel_bounds[i]
            if not (u0 <= across <= u1 and v0 <= travel <= v1):
                return False
        return True

    @property
    def fixed(self) -> bool:
        return all(lo == hi for lo, hi in (*self.across_bounds, *self.travel_bounds))


def _guide_points(
    coords: _Coordinates,
    reverse: bool,
    flip: bool,
    seeds: tuple[float | None, ...],
) -> Points | None:
    mount = _intersect(*coords.across_bounds[:2])
    if mount[0] > mount[1]:
        return None
    gap = 4.0 + _EPS
    lower, upper = (1, 0) if flip else (0, 1)
    lo0, lo1 = coords.travel_bounds[lower]
    hi0, hi1 = coords.travel_bounds[upper]
    if lo0 + 2 * gap > hi1:
        return None
    midpoint = _intersect(
        *coords.travel_bounds[2:],
        ((lo0 + hi0) / 2, (lo1 + hi1) / 2),
        (lo0 + gap, hi1 - gap),
    )
    if midpoint[0] > midpoint[1]:
        return None
    centered = (sum(coords.travel[:2]) / 2 + sum(coords.travel[2:])) / 3
    center = _choose(midpoint, centered, seeds[4])
    lower_mount = _choose(
        (max(lo0, 2 * center - hi1), min(lo1, 2 * center - hi0, center - gap)),
        (coords.travel[lower] + 2 * center - coords.travel[upper]) / 2,
        seeds[5],
    )
    first, last = (
        (2 * center - lower_mount, lower_mount) if flip else (lower_mount, 2 * center - lower_mount)
    )
    mount_u = _choose(mount, sum(coords.across[:2]) / 2, seeds[0])
    ports = _spread(
        coords.across_bounds[2:],
        ((1, 0, _EPS),) if reverse else ((0, 1, _EPS),),
        coords.across[2:],
        seeds[2:4],
    )
    if ports is None:
        return None
    return coords.points((mount_u, mount_u, *ports), (first, last, center, center))


def _reducer_points(
    coords: _Coordinates,
    folded: bool,
    across_sign: int,
    travel_sign: int,
    seeds: tuple[float | None, ...],
) -> Points | None:
    hinge = _PIVOT_CLEARANCE_MM + _EPS
    # Normalize the first pivot to the right of the input and the input
    # below the output. Offsets then describe either chained lever geometry.
    across_gaps = (
        ((2, 0, 4.0), (3, 1, 3.0), (1, 0, -146.0))
        if folded
        else ((2, 0, 4.0), (0, 1, 7.0), (1, 3, 3.0))
    )
    travel_gaps = ((0, 2, hinge), (2, 3, 5 + _EPS), (3, 1, hinge) if folded else (1, 3, hinge))

    def signed(
        bounds: tuple[_Interval, ...],
        gaps: tuple[_Gap, ...],
        preferred: tuple[float, ...],
        seed: tuple[float | None, ...],
        sign: int,
    ) -> tuple[float, ...] | None:
        if sign < 0:
            bounds = tuple((-hi, -lo) for lo, hi in bounds)
        placed = _spread(bounds, gaps, tuple(sign * value for value in preferred), seed)
        if placed is None:
            return None
        return tuple(sign * value for value in placed)

    across = signed(coords.across_bounds, across_gaps, coords.across, seeds[:4], across_sign)
    travel = signed(coords.travel_bounds, travel_gaps, coords.travel, seeds[4:], travel_sign)
    if across is None or travel is None:
        return None
    return coords.points(across, travel)


def _fold_for_ratio(req: PointBrief, coords: _Coordinates, seed: Points) -> Points | None:
    """Choose the second pivot for a seed's approximate folded-lever ratio."""
    layout = resolve_points(
        seed,
        axis=req.axis,
        ratio=req.ratio,
        width=req.width,
        height=req.height,
    )
    if not layout.folded:
        return None
    cross = tuple(p.y if coords.x_axis else p.x for p in seed.ordered())
    travel = tuple(p.x if coords.x_axis else p.y for p in seed.ordered())
    a, _, inp, out = cross
    side = 1 if a > inp else -1
    # Ideal R = first_length * (first_arm + side * (A - B)) / (first_arm * reach).
    # Substitute B = output + side * reach and solve for reach. The section
    # search will size the first arm around this kinematic starting point.
    arm = 4.0
    reach = layout.length * (arm + side * (a - out)) / (arm * req.ratio + layout.length)
    if reach < 3.0:
        return None
    return coords.points((a, out + side * reach, inp, out), travel)


def _seeds(req: PointBrief) -> Iterator[Points]:
    coords = _Coordinates.from_request(req)
    nominal = coords.points(coords.across, coords.travel)
    yield nominal
    if coords.fixed:
        return

    # The existing support sampler proposes useful arm proportions. Give it
    # separated motion ports to work with when their sketched centers coincide.
    ports = [nominal]
    if req.ratio > 1:
        width, height = (req.height, req.width) if coords.x_axis else (req.width, req.height)
        longitudinal = min(7.5, height * 0.2)
        offsets = (0.5, 0.3, 0.7) if req.keepouts or req.holes else (0.5,)
        for across_sign, offset in product((1, -1), offsets):
            across_center = width / 2
            edge_offset = max(11.25, width * 0.1)
            center = height * offset
            ports.append(
                coords.points(
                    (
                        *coords.across[:2],
                        across_center - across_sign * width * 0.2,
                        across_center - across_sign * (across_center - edge_offset),
                    ),
                    (*coords.travel[:2], center - longitudinal, center + longitudinal),
                )
            )
    seen_ports = set()
    options = []
    for seed in ports:
        key = seed.input, seed.output
        if key in seen_ports:
            continue
        seen_ports.add(key)
        try:
            supports = propose_supports(
                seed, axis=req.axis, ratio=req.ratio, width=req.width, height=req.height
            )
        except ValueError:
            continue
        options.append(tuple(p for p in supports if coords.allows(p)))
        if req.ratio > 1 and coords.across_bounds[1][0] != coords.across_bounds[1][1]:
            ratio_seeds = []
            for support in supports:
                try:
                    tuned = _fold_for_ratio(req, coords, support)
                except ValueError:
                    continue
                if tuned is not None:
                    ratio_seeds.append(tuned)
            options.append(tuple(ratio_seeds))
    planned = (seed for row in zip_longest(*options) for seed in row if seed is not None)
    yield from islice(planned, 12)

    # Mixed constraints often make the preferred support proportions
    # impossible. Project the drawn points and a repeatable sample of the
    # available intervals onto each supported orientation.
    samples = qmc.Halton(d=8, scramble=False).random(n=20)
    for seeds in [(None,) * 8, *(tuple(row) for row in samples)]:
        if req.ratio == 1:
            for reverse, flip in product((False, True), repeat=2):
                points = _guide_points(coords, reverse, flip, seeds)
                if points is not None:
                    yield points
        else:
            for folded, across_sign, travel_sign in product((True, False), (1, -1), (1, -1)):
                points = _reducer_points(coords, folded, across_sign, travel_sign, seeds)
                if points is not None:
                    yield points


@dataclass(frozen=True)
class _Evaluation:
    layout: Layout
    size: _Section
    composition: Composition
    outline: Geometry
    checks: list[dict]
    metrics: dict[str, float | None]

    @property
    def rank(self) -> _Score:
        return _rank(self.checks)

    def result(self) -> dict:
        return {
            "name": self.composition.label.removeprefix("Fixed-port ").capitalize(),
            "composition": composition_to_dict(self.composition),
            "points": self.layout.points.model_dump(),
            "path": (
                _path(self.outline)
                if self.outline.geom_type == "Polygon"
                else "".join(_path(part) for part in self.outline.geoms)
            ),
            "metrics": self.metrics,
            "failed": [check["label"] for check in self.checks if not check["ok"]],
            "checks": self.checks,
        }


def _sizes_near(size: _Section, couplers: tuple[float, ...]) -> Iterator[_Section]:
    arm, t, d, coupler = size
    for thickness, depth in (
        (0.35, 3.0),
        (0.4, 4.0),
        (0.5, 3.0),
        (0.5, 4.0),
        (0.5, 6.0),
        (0.35, 5.0),
        (0.35, 7.0),
        (0.35, 8.0),
        (0.8, 8.0),
    ):
        yield arm, thickness, depth, coupler
    if arm is not None:
        for factor in (0.9, 0.95, 0.98, 1.02, 1.05, 1.1):
            trial = round(arm * factor, 4)
            if 3 <= trial <= 150:
                yield trial, t, d, coupler
        # Issue #6: size the coupler independently of the hinges.
        for width in couplers:
            yield arm, t, d, width


def _distinct(results: list[_Evaluation]) -> list[_Evaluation]:
    layouts = set()
    kept = []
    for result in sorted(results, key=lambda row: row.rank):
        coords = [(round(p.x, 3), round(p.y, 3)) for p in result.layout.points.ordered()]
        if result.layout.kind == "guide":
            coords[:2] = sorted(coords[:2])
        key = tuple(coords)
        if key in layouts:
            continue
        kept.append(result)
        layouts.add(key)
        if len(kept) == 4:
            break
    return kept


def _usable_outline(
    comp: Composition,
    envelope: Geometry,
    obstacles: tuple[Geometry, ...],
    process: str = "wire_edm",
) -> Geometry:
    assembly = render_members(comp)
    outline = assembly.union
    if (
        assembly.skipped_ids
        or outline.is_empty
        or not outline.is_valid
        or outline.geom_type not in {"Polygon", "MultiPolygon"}
    ):
        raise ValueError("A mechanism member could not be rendered.")
    if not envelope.covers(outline):
        raise ValueError("The mechanism outline extends outside the envelope.")
    anchors = tuple(GeometryPoint(a.x_mm, a.y_mm) for a in comp.anchors)
    if any(
        outline.intersects(region) or any(region.covers(p) for p in anchors) for region in obstacles
    ):
        raise ValueError("The mechanism outline or an interface meets a keep-out.")
    for hole in comp.mounting_holes:
        center = GeometryPoint(hole.x_mm, hole.y_mm)
        radius = hole.diameter_mm / 2
        if outline.distance(center) <= radius or any(center.distance(p) <= radius for p in anchors):
            raise ValueError("The mechanism outline or an interface meets a mounting hole.")

    # Freeform mounts ground the frame directly. The manufactured plate's
    # routing and stock checks belong to the separate fabrication workflow.
    ctx = _GateContext(
        comp=comp,
        process=process,
        assembly=assembly,
        attached=_attached_pairs(comp),
        contact_regions=_contact_regions(comp),
    )
    for check in (_check_crossing, _check_overlap, _check_grounding_topo):
        failures = check(ctx)
        if failures:
            raise ValueError(failures[0].message)
    return outline


def search(req: PointBrief) -> dict:
    """Screen guide and chained-lever layouts under exact interface constraints."""
    envelope = box(0.0, 0.0, req.width, req.height)
    obstacles = tuple(box(k.x, k.y, k.x + k.width, k.y + k.height) for k in req.keepouts)
    holes = tuple(
        MountingHole(f"hole_{i}", h.x, h.y, h.diameter) for i, h in enumerate(req.holes, 1)
    )
    notes = [
        "Motion and stiffness are beam estimates. Keep-outs apply to the nominal "
        "Freeform outline shown in the preview."
    ]
    rejects: Counter[str] = Counter()
    seen: set[Points] = set()
    evaluated: list[_Evaluation] = []
    geometries: dict[tuple[Points, float | None, float], Geometry | None] = {}
    attempted: set[tuple[Points, _Section]] = set()
    solved = 0

    def screen(layout: Layout, sizes: Iterator[_Section]) -> list[_Evaluation]:
        nonlocal solved
        rows = []
        for arm, thickness, depth, coupler in sizes:
            if solved >= _MAX_SOLVES:
                break
            if thickness < _PROCESS_FLOOR_MM[req.process]:
                continue
            depth = req.stock_depth_mm or depth
            if layout.kind == "reducer" and coupler is None:
                coupler = coupler_choices(req)[0]
            size = arm, thickness, depth, coupler
            trial = layout.points, size
            if trial in attempted:
                continue
            attempted.add(trial)
            try:
                comp = layout.build(
                    arm=arm,
                    thickness=thickness,
                    depth=depth,
                    stroke=req.stroke,
                    laser=req.process == "laser",
                    material_id=req.material_id,
                    coupler_t=coupler,
                )
                comp = replace(comp, mounting_holes=holes)
                key = layout.points, arm, thickness, coupler
                if key not in geometries:
                    geometries[key] = None
                    geometries[key] = _usable_outline(comp, envelope, obstacles, req.process)
                outline = geometries[key]
                if outline is None:
                    continue
                solved += 1
                motion = evaluate(comp, req.stroke)
                ratio = motion["ratio"] * motion["output_sign"]
                checks = _checks(
                    req,
                    stiffness_map(comp).k,
                    ratio,
                    motion["force"],
                    motion["stress"],
                    motion["drift"],
                    rotation=motion["tilt"] / 1e6,
                )
                for check in checks:
                    if check["source"] == "Beam at stroke":
                        check["source"] = "Freeform linear beam"
                if coupler is not None:
                    checks.append(coupler_check(coupler, req.process))
                metrics = {
                    "travel_mm": motion["travel_mm"],
                    "output_sign": motion["output_sign"],
                    **{check["key"]: check["value"] for check in checks},
                }
                rows.append(_Evaluation(layout, size, comp, outline, checks, metrics))
            except (ArithmeticError, ValueError, GEOSException, LinearSolveError) as exc:
                rejects[str(exc)] += 1
        evaluated.extend(rows)
        return rows

    leaders = []
    layouts = 0
    for points in _seeds(req):
        if points in seen:
            continue
        seen.add(points)
        try:
            layout = resolve_points(
                points, axis=req.axis, ratio=req.ratio, width=req.width, height=req.height
            )
        except ValueError as exc:
            rejects[str(exc)] += 1
            continue
        layouts += 1
        sizes = tuple(_coarse_sizes(layout, req.ratio, req.process))
        rows = screen(layout, iter(sizes))
        if rows:
            leaders.append(min(rows, key=lambda row: row.rank))
        elif not sizes:
            rejects["The pivot locations leave too little room for both coupler arms."] += 1
        if layouts >= _MAX_LAYOUTS or solved >= _MAX_SOLVES - 24:
            break

    for best in sorted(leaders, key=lambda row: row.rank)[:4]:
        screen(best.layout, _sizes_near(best.size, coupler_choices(req)))

    candidates = [row.result() for row in _distinct(evaluated)]
    if not candidates:
        notes = [
            "The search found no mechanism that fits these interface constraints. "
            "Move a point, widen its bounds, or make more room around the keep-outs.",
            *(error for error, _ in rejects.most_common(3)),
        ]
    elif candidates[0]["failed"]:
        notes.append("The closest fits miss at least one requested performance limit.")
    return {
        "tried": len(attempted),
        "layouts_tried": layouts,
        "notes": notes,
        "candidates": candidates,
    }
