"""Bounded guided search for Studio mechanisms with two fixed motion ports."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import islice, zip_longest

from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
from flexure_designer_gen3.builder.lowering import compliant_body_model
from flexure_designer_gen3.builder.point_layout import Layout, Point, Points
from flexure_designer_gen3.builder.studio import (
    Brief,
    Selection,
    Targets,
    _fits,
    _linear_rank,
    _measure,
    _rank,
    coupler_choices,
)
from flexure_designer_gen3.builder.supports import propose_supports

_MAX_MEASUREMENTS = 12
_MAX_SUPPORT_SEEDS = 12
_MIN_SUPPORT_SEPARATION_MM = 2.0
_FRAME_MARGIN_MM = 11.0
_Score = tuple[float, float, float]
# (arm, thickness, depth, coupler width). A None coupler on a reducer means the
# search's first coupler choice (coupler_choices); a guide has no coupler.
_Section = tuple[float | None, float, float, float | None]


class MotionRequest(Targets):
    input: Point
    output: Point


@dataclass(eq=False)
class _SupportTrial:
    request: MotionRequest
    spec: Brief
    layout: Layout
    sizes: list[tuple[_Score, Selection]] = field(default_factory=list)
    fits: dict[tuple[float | None, float, float | None], bool] = field(default_factory=dict)
    attempted: set[_Section] = field(default_factory=set)

    @property
    def score(self) -> _Score:
        return self.sizes[0][0]


def _arms(layout: Layout, target_ratio: float) -> tuple[float | None, ...]:
    if layout.kind == "guide":
        return (None,)
    if layout.folded:
        lower, upper = max(3.0, layout.span + 4.0), 150.0
        numerator, denominator = layout.length * layout.span, (
            layout.length - target_ratio * layout.reach
        )
    else:
        lower, upper = 3.0, min(150.0, layout.span - 4.0)
        numerator, denominator = layout.length * layout.span, (
            layout.length + target_ratio * layout.reach
        )
    if upper < lower:
        return ()
    if denominator and (ideal := numerator / denominator) > 0.0:
        arms = [ideal * factor for factor in (0.95, 1.05, 1.17, 1.3)]
    else:
        arms = [lower, lower + 4.0, lower + 12.0, lower + 24.0]
    return tuple(dict.fromkeys(round(min(upper, max(lower, arm)), 3) for arm in arms))


def _coarse_sizes(layout: Layout, target_ratio: float, process: str) -> Iterator[_Section]:
    # The original seed grid stops at 0.6 mm, below the FDM minimum.
    if process == "fdm":
        floor = _PROCESS_FLOOR_MM[process]
        arms = (None,) if layout.kind == "guide" else _arms(layout, target_ratio)
        for arm in arms:
            for depth in (3, 6):
                yield arm, floor, depth, None
        return
    if layout.kind == "guide":
        for thickness, depth in ((0.35, 4), (0.35, 6), (0.4, 6), (0.5, 8), (0.6, 12)):
            yield None, thickness, depth, None
    else:
        for arm in _arms(layout, target_ratio):
            yield arm, 0.4, 3.0, None
            yield arm, 0.6, 5.0, None


def _refine_sizes(trial: _SupportTrial) -> Iterator[_Section]:
    selection = trial.sizes[0][1]
    if selection.arm is None:
        for thickness, depth in (
            (0.35, 5), (0.35, 5.5), (0.35, 7), (0.35, 8), (0.4, 7), (0.45, 8),
            (0.5, 10), (0.8, 15),
        ):
            yield None, thickness, depth, None
        return
    arm, coupler = selection.arm, selection.coupler
    for thickness, depth in (
        (0.35, 3), (0.5, 3), (0.5, 4), (0.5, 6), (0.8, 4), (0.8, 6),
        (1.0, 6), (1.1, 8),
    ):
        yield arm, thickness, depth, coupler
    for factor in (0.975, 1.025, 1.075):
        refined = round(arm * factor, 3)
        if 3 <= refined <= 150:
            yield refined, selection.thickness, selection.depth, coupler
    # Issue #6: size the coupler independently of the hinges.
    for width in coupler_choices(trial.spec):
        yield arm, selection.thickness, selection.depth, width


def _refine_supports(trial: _SupportTrial) -> Iterator[Points]:
    points = trial.layout.points
    axis = trial.spec.axis

    def moved(point: Point, across: float) -> Point:
        dx, dy = (across, 0.0) if axis == "y" else (0.0, -across)
        return Point(x=point.x + dx, y=point.y + dy)

    if trial.layout.kind == "guide":
        lateral = (
            points.output.x - points.input.x if axis == "y"
            else points.input.y - points.output.y
        )
        towards = math.copysign(2.5, lateral)
        updates = ((towards, towards), (-towards, -towards))
    else:
        if axis == "y":
            a_to_port, b_to_port = points.input.x - points.a.x, points.output.x - points.b.x
        else:
            a_to_port, b_to_port = points.a.y - points.input.y, points.b.y - points.output.y
        a_step = math.copysign(max(2.5, 0.05 * abs(a_to_port)), a_to_port)
        b_step = math.copysign(max(2.5, 0.08 * abs(b_to_port)), b_to_port)
        updates = ((a_step, 0.0), (0.0, b_step), (a_step, b_step))
    for a_step, b_step in updates:
        a, b = moved(points.a, a_step), moved(points.b, b_step)
        if all(
            _FRAME_MARGIN_MM <= p.x <= trial.spec.width - _FRAME_MARGIN_MM
            and _FRAME_MARGIN_MM <= p.y <= trial.spec.height - _FRAME_MARGIN_MM
            for p in (a, b)
        ):
            yield points.model_copy(update={"a": a, "b": b})


def _measurements(trials: list[_SupportTrial]) -> Iterator[Selection]:
    # Give both reducer topologies and multiple pivot pairs a full-model chance.
    first_by_topology = {}
    for trial in trials:
        first_by_topology.setdefault(trial.layout.folded, trial)
    leaders = list(first_by_topology.values())
    breadth = (leaders + [trial for trial in trials if trial not in leaders])[:8]
    for trial in breadth:
        yield trial.sizes[0][1]
    # Use remaining evaluations to challenge the best section dimensions.
    alternates = []
    for trial in trials[:6]:
        alternates.extend(trial.sizes[1:3] if trial in breadth else trial.sizes[:1])
    for _, selection in sorted(alternates, key=lambda row: row[0]):
        yield selection


def _candidate_rank(candidate):
    if candidate["status"] != "candidate":
        return 1, *_rank(candidate["checks"]), candidate["footprint_mm2"]
    ratio, force = candidate["checks"][:2]
    return (
        0,
        candidate["footprint_mm2"],
        abs(ratio["value"] / ratio["limit"] - 1.0),
        force["value"],
    )


def _distinct(candidate, kept) -> bool:
    def separate(existing):
        return any(
            math.hypot(
                candidate["points"][key]["x"] - existing["points"][key]["x"],
                candidate["points"][key]["y"] - existing["points"][key]["y"],
            ) >= _MIN_SUPPORT_SEPARATION_MM
            for key in ("a", "b", "input", "output")
        )

    return all(separate(existing) for existing in kept)


def _symmetry_key(candidate):
    comp = candidate["composition"]
    if comp["mounting_holes"]:
        return None
    width = comp["envelope"]["width_mm"]
    height = comp["envelope"]["height_mm"]
    points = tuple(candidate["points"][key] for key in ("a", "b", "input", "output"))
    reflections = []
    for flip_x, flip_y in ((False, False), (True, False), (False, True), (True, True)):
        reflected = []
        for point in points:
            x = width - point["x"] if flip_x else point["x"]
            y = height - point["y"] if flip_y else point["y"]
            reflected.append((round(x, 6), round(y, 6)))
        if candidate["layout"] == "Compound guide":
            reflected[:2] = sorted(reflected[:2])
        reflections.append(tuple(reflected))
    return width, height, candidate["layout"], min(reflections)


def optimize(request: MotionRequest) -> dict:
    """Compare support pairs, lever arms and section sizes around fixed ports."""
    return optimize_many([request])


@compliant_body_model()
def optimize_many(requests: list[MotionRequest]) -> dict:
    """Compare motion port options using one shared search budget."""
    seeds = []
    errors = []
    for request in requests:
        initial = Points(
            a=request.input, b=request.output, input=request.input, output=request.output
        )
        try:
            proposals = propose_supports(
                initial,
                axis=request.axis,
                width=request.width,
                height=request.height,
                ratio=request.ratio,
            )
        except ValueError as exc:
            errors.append(str(exc))
            continue
        seeds.append([(request, points) for points in proposals])
    scheduled = (seed for row in zip_longest(*seeds) for seed in row if seed is not None)
    attempted_supports: set[tuple[MotionRequest, Points]] = set()
    trials: list[_SupportTrial] = []
    tried = 0

    def screen(trial: _SupportTrial, sizes: Iterator[_Section]):
        nonlocal tried
        for arm, thickness, depth, coupler in sizes:
            if thickness < _PROCESS_FLOOR_MM[trial.spec.process]:
                continue
            depth = trial.spec.stock_depth_mm or depth
            if trial.layout.kind == "reducer" and coupler is None:
                coupler = coupler_choices(trial.spec)[0]
            size = arm, thickness, depth, coupler
            if size in trial.attempted:
                continue
            trial.attempted.add(size)
            tried += 1
            try:
                selection = Selection(
                    spec=trial.spec, thickness=thickness, depth=depth, arm=arm, coupler=coupler
                )
                key = arm, thickness, coupler
                if key not in trial.fits:
                    trial.fits[key] = _fits(selection)
                if trial.fits[key]:
                    trial.sizes.append((_linear_rank(selection), selection))
            except (ArithmeticError, ValueError) as exc:
                errors.append(str(exc))
        trial.sizes.sort(key=lambda row: row[0])

    def sample(request: MotionRequest, points: Points):
        points = points.model_copy(update={
            name: Point(x=round(point.x, 6), y=round(point.y, 6))
            for name, point in (("a", points.a), ("b", points.b))
        })
        key = request, points
        if key in attempted_supports:
            return
        attempted_supports.add(key)
        try:
            targets = request.model_dump(exclude={"input", "output"})
            spec = Brief(**targets, kind="auto", points=points)
            layout = spec.resolve()
        except ValueError as exc:
            errors.append(str(exc))
            return
        trial = _SupportTrial(request, spec, layout)
        screen(trial, _coarse_sizes(layout, request.ratio, request.process))
        if trial.sizes:
            trials.append(trial)

    for request, points in islice(scheduled, _MAX_SUPPORT_SEEDS):
        sample(request, points)
    trials.sort(key=lambda trial: trial.score)
    # Explore local support changes around two promising seeds. Re-evaluate the
    # arm sample at each moved pair because the ratio depends on pivot spacing.
    for trial in trials[:2]:
        for points in _refine_supports(trial):
            sample(trial.request, points)
    trials.sort(key=lambda trial: trial.score)
    for trial in trials[:5]:
        screen(trial, _refine_sizes(trial))
    trials.sort(key=lambda trial: trial.score)

    candidates = []
    for i, selection in enumerate(_measurements(trials)):
        if i >= _MAX_MEASUREMENTS:
            break
        try:
            measured, _ = _measure(selection)
            x0, y0, x1, y1 = composition_outline(selection.build()).bounds
            measured["points"] = selection.spec.points.model_dump()
            measured["footprint_mm2"] = (x1 - x0) * (y1 - y0)
            candidates.append(measured)
        except (ArithmeticError, ValueError) as exc:
            errors.append(str(exc))
    if not candidates:
        raise ValueError(
            errors[-1] if errors else "No layouts fit. Leave room for the frame and both arms."
        )

    ranked = []
    symmetries = set()
    for candidate in sorted(candidates, key=_candidate_rank):
        key = _symmetry_key(candidate)
        mirrored = key is not None and key in symmetries
        ranked.append((candidate["status"] != "candidate", mirrored, candidate))
        if key is not None:
            symmetries.add(key)

    kept = []
    for _, _, candidate in sorted(ranked, key=lambda row: row[:2]):
        if _distinct(candidate, kept):
            kept.append(candidate)
            if len(kept) == 4:
                break
    return {"tried": tried, "layouts_tried": len(attempted_supports), "candidates": kept}
