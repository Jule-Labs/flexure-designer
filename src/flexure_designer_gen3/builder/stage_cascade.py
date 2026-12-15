"""Folded pairs stacked between a center drive pad and the guided rail."""

from collections.abc import Iterator
from dataclasses import replace
from math import sqrt
from random import Random

from shapely import box

from flexure_designer_gen3.builder.stage_arm import add_arm
from flexure_designer_gen3.builder.stage_layout import Layout, Pattern, StageSpec, _Assembly
from flexure_designer_gen3.nonlinear import NonlinearModel

_BASE = 5.0
_WALL = 6.0
_RAIL = 6.0
_ARM = 4.0
_ARM_END = 0.9
_SHELF = 4.0
_PAD = 3.0
_PIVOT_LENGTH = 3.0
_INPUT_LENGTH = 3.0
_MIN_SPAN = 6.0
_MAX_SPAN = 22.0
_INNER_ARM = 3.5
_OUTER_ARM = 2.0


def _planform(s: StageSpec) -> tuple[float, float]:
    w, _ = s.size
    tip = max(4.0, s.stack_width / 2 + 2.0) if s.drive == "piezo" else 4.0
    outside = w / 2 - _WALL - 2.2
    return tip, outside


def _levels(s: StageSpec, rows: int) -> list[float]:
    _, h = s.size
    return [h - _RAIL - 6, h - _RAIL - 2] if rows == 2 else [h - _RAIL - 2]


def _vertical(s: StageSpec, banks: int, rows: int) -> tuple[float, float, float]:
    seat = _BASE
    pad_bottom = seat + (s.stack_length if s.drive == "piezo" else 2.0)
    first = pad_bottom + _PAD + _INPUT_LENGTH + _ARM / 2
    last_limit = _levels(s, rows)[0] - 1.2 - _SHELF - _PIVOT_LENGTH - _ARM / 2
    bridge = _ARM + 2 * _PIVOT_LENGTH + _SHELF
    fold_span = min(_MAX_SPAN, (last_limit - first - (banks - 1) * bridge) / banks)
    return pad_bottom, fold_span, bridge


def change_banks(s: StageSpec, p: Pattern, banks: int) -> Pattern:
    """Keep the nominal input/output ratio when adding or removing a folded pair."""
    tip, outside = _planform(s)
    span = outside - tip
    second_ratio = p.reach / (span - p.reach)
    current = (span / p.split - 1) * second_ratio
    target = current ** (p.banks / banks)
    split = span / (1 + target / second_ratio)
    if not _OUTER_ARM <= split <= span - _INNER_ARM:
        split = span / (1 + sqrt(target))
        reach = span - split
    else:
        reach = p.reach
    return replace(p, banks=banks, split=round(split, 4), reach=round(reach, 4))


def seeds(s: StageSpec, rng: Random) -> Iterator[Pattern]:
    tip, outside = _planform(s)
    span = outside - tip
    guide_max = s.size[0] / 2 - _WALL - (tip + 1.0)
    if span <= _INNER_ARM + _OUTER_ARM or guide_max < 6.0:
        return
    for banks in (2, 1) if s.ratio >= 20 else (1, 2):
        per_bank = s.ratio ** (1 / banks)
        symmetric_reach = span * sqrt(per_bank) / (1 + sqrt(per_bank))
        if s.ratio < 1:
            offsets = (0.20, 0.08, 0.27, 0.22)
            corrections = (1.0, 1.45, 1.8)
        else:
            offsets = (-0.08, 0.08, 0.14, -0.12)
            corrections = (1.0, 2.4, 4.5) if banks == 2 else (1.0, 1.2, 1.5)
        for i in range(12):
            rows = 1 if i % 4 == 3 else 2
            if _vertical(s, banks, rows)[1] < _MIN_SPAN - 1e-8:
                continue
            reach = min(
                span - _OUTER_ARM,
                max(_INNER_ARM, symmetric_reach + span * offsets[i % 4]),
            )
            correction = corrections[i // 4]
            split = span / (1 + correction * per_bank * (span / reach - 1))
            split = min(span - _INNER_ARM, max(_OUTER_ARM, split))
            yield Pattern(
                "cascade",
                round(max(6.0, guide_max * (0.48, 0.72, 0.40, 0.82)[i % 4]), 4),
                max(s.min_web, (0.48, 0.54, 0.51, 0.55)[i % 4]),
                rows,
                round(split, 4),
                round(reach, 4),
                max(s.min_web, (0.23, 0.26, 0.28)[i // 4]),
                max(s.min_web, (0.23, 0.33, 0.26, 0.44)[i % 4]),
                max(s.min_web, 0.32 if i < 4 else rng.choice((0.29, 0.34, 0.38, 0.42))),
                banks=banks,
            )


def build_cascade(s: StageSpec, p: Pattern, *, mismatch=0.0) -> Layout:
    """Connect mirrored lever pairs in series through a shared center shuttle."""
    if p.banks not in (1, 2) or p.rows not in (1, 2):
        raise ValueError("The folded cascade needs one or two banks and guide rows.")
    if p.end_web or p.nested:
        raise ValueError("The folded cascade has center guides.")
    widths = (p.guide_web, p.hinge, p.link, p.link + mismatch, p.coupler)
    if min(widths) < s.min_web:
        raise ValueError("A blade is thinner than the requested minimum.")
    if max(widths) > 1.4:
        raise ValueError("A blade exceeds its attachment face.")

    w, h = s.size
    c = w / 2
    tip, outside = _planform(s)
    half_pad = tip + 1
    pivot_in, pivot_out = outside - p.split, tip + p.reach
    if min(pivot_in, pivot_out) < tip + _INNER_ARM - 1e-4 or (
        max(pivot_in, pivot_out) > outside - _OUTER_ARM + 1e-4
    ):
        raise ValueError("Insufficient width for the cascade pivots.")
    guide_root = half_pad + p.guide_length
    if p.guide_length < 6 or guide_root > c - _WALL + 1e-4:
        raise ValueError("Insufficient width for the cascade guides.")
    pad_bottom, fold_span, bridge = _vertical(s, p.banks, p.rows)
    if fold_span < _MIN_SPAN - 1e-8:
        raise ValueError("Increase plate height for the cascade, guides and actuator.")

    a = _Assembly(s.depth, p.web_offsets)
    levels = _levels(s, p.rows)
    rail_bottom, rail_y = h - _RAIL, h - _RAIL / 2
    drive_y = pad_bottom + _PAD / 2
    layers = []
    for bank in range(p.banks):
        first = pad_bottom + _PAD + _INPUT_LENGTH + _ARM / 2 + bank * (fold_span + bridge)
        layers.append((first, first + fold_span))

    last_y = layers[-1][1]
    output_bottom = last_y + _ARM / 2 + _INPUT_LENGTH
    output_y = output_bottom + _PAD / 2
    if levels[0] - output_y <= 0:
        raise ValueError("Insufficient room for the center guide tongue.")

    a.block("base", 0, 0, w, _BASE)
    a.block("rail", 0, rail_bottom, w, h)
    a.block("rail", c - half_pad, output_bottom, c + half_pad, rail_bottom)
    stations = [i * w / 8 for i in range(9)]
    for xl, xr in zip(stations, stations[1:], strict=False):
        a.bar((xl, rail_y), (xr, rail_y), _RAIL)
    rail = tuple(a.node((x, rail_y)) for x in stations)
    spine = [output_y, *levels, rail_y]
    for yl, yh in zip(spine, spine[1:], strict=False):
        a.bar((c, yl), (c, yh), 2 * half_pad)
    pad_centers = [drive_y] + [y2 + _ARM / 2 + _PIVOT_LENGTH + _SHELF / 2 for _, y2 in layers[:-1]]
    pad_names = ("drive", "shuttle")[: p.banks]
    for name, y in zip(pad_names, pad_centers, strict=True):
        a.block(name, c - half_pad, y - _PAD / 2, c + half_pad, y + _PAD / 2)
    drive = a.node((c, drive_y))
    reaction = stack = None
    if s.drive == "piezo":
        stack = (c - s.stack_width / 2, _BASE, c + s.stack_width / 2, pad_bottom)
        reaction = a.node((c, _BASE - 1))
        a.bar((c, 0), (c, _BASE - 1), s.stack_width + 1)

    for sign, side in ((-1, "left"), (1, "right")):

        def x(offset, side_sign=sign):
            return c + side_sign * offset

        outer, wall = x(c), x(c - _WALL / 2)
        support = x((c + guide_root) / 2)
        root_top = rail_bottom - 1
        first_foot = layers[0][0] - _ARM / 2 - _PIVOT_LENGTH
        # A short post grounds each first pivot directly into the fixed edge.
        a.block("base", x(pivot_in - 2), 0, x(pivot_in + 2), first_foot)
        # Each interior shelf supports the pivots of both adjacent pairs.
        shelves = [
            (y2 + _ARM / 2 + _PIVOT_LENGTH + _SHELF / 2, (pivot_in, pivot_out))
            for _, y2 in layers[:-1]
        ]
        shelves.append((last_y + _ARM / 2 + _PIVOT_LENGTH + _SHELF / 2, (pivot_out,)))
        top_shelf = shelves[-1][0]
        a.block("base", outer, 0, x(c - _WALL), top_shelf + _SHELF / 2)
        prev_y = 0.0
        for y, pivots in shelves:
            inner = min(pivots) - 1.6
            if y == top_shelf:
                inner = min(inner, guide_root)
            a.block("base", outer, y - _SHELF / 2, x(inner), y + _SHELF / 2)
            a.bar((wall, prev_y), (wall, y), _WALL)
            points = sorted({wall, *(x(v) for v in pivots), *([support] if y == top_shelf else [])})
            for xa, xb in zip(points, points[1:], strict=False):
                a.bar((xa, y), (xb, y), _SHELF)
            prev_y = y
        a.block("base", x(guide_root), top_shelf, outer, root_top)
        for y in levels:
            a.bar((support, prev_y), (support, y), c - guide_root)
            a.bar((support, y), (x(guide_root), y), 2.0)
            a.bar((x(guide_root), y), (x(half_pad), y), p.guide_web, web=("base", "rail"))
            a.bar((x(half_pad), y), (c, y), 2.0)
            prev_y = y

        def vertical(offset, mid1, face1, face2, mid2, width, owners, *, direction=1):
            if direction * (face2 - face1) <= 0:
                raise ValueError("Cascade web endpoints are inverted.")
            a.bar((x(offset), mid1), (x(offset), face1), 2 * _ARM_END)
            a.bar((x(offset), face1), (x(offset), face2), width, web=owners)
            a.bar((x(offset), face2), (x(offset), mid2), 2 * _ARM_END)

        for bank, (y1, y2) in enumerate(layers):
            first = f"{side} input arm {bank + 1}"
            last = f"{side} output arm {bank + 1}"
            input_tip, y1, input_outer = add_arm(
                a,
                first,
                ((x(tip), y1), (x(pivot_in), y1), (x(outside), y1)),
                p.input_angle,
                cap=_ARM_END,
            )
            output_tip, y2, output_outer = add_arm(
                a,
                last,
                ((x(tip), y2), (x(pivot_out), y2), (x(outside), y2)),
                p.return_angle,
                cap=_ARM_END,
            )
            for offset, y, owner, direction in (
                (pivot_in, y1, first, -1),
                (pivot_out, y2, last, 1),
            ):
                face = y + direction * _ARM / 2
                foot = face + direction * _PIVOT_LENGTH
                if bank == 0 and direction == -1:
                    a.bar((x(offset), 0), (x(offset), first_foot), 4.0)
                    support_y = first_foot
                else:
                    support_y = shelves[bank - (direction == -1)][0]
                vertical(
                    offset, y, face, foot, support_y, p.hinge, (owner, "base"), direction=direction
                )

            vertical(
                outside,
                input_outer,
                input_outer + _ARM / 2,
                output_outer - _ARM / 2,
                output_outer,
                p.coupler,
                (first, last),
            )
            y = pad_centers[bank]
            vertical(
                tip,
                y,
                y + _PAD / 2,
                input_tip - _ARM / 2,
                input_tip,
                p.link + (mismatch if bank == 0 and sign == 1 else 0),
                (pad_names[bank], first),
            )
            a.bar((x(tip), y), (c, y), _PAD)
            if bank + 1 < p.banks:
                y = pad_centers[bank + 1]
                face = y - _PAD / 2
                output = pad_names[bank + 1]
            else:
                y, face, output = output_y, output_bottom, "rail"
                a.bar((x(tip), y), (c, y), _PAD)
            vertical(tip, output_tip, output_tip + _ARM / 2, face, y, p.link, (last, output))

    polygon, bodies = a.shape(drives=(drive,))
    if stack and polygon.intersection(box(*stack)).area > 1e-6:
        raise ValueError("The piezo pocket intersects stage material.")
    model = NonlinearModel(
        tuple(a.nodes.values()), tuple(a.elements), drive, rail[4], (), (), "parametric", ()
    )
    return Layout(
        model, rail, drive, reaction, polygon, stack, a.minimum, bodies, body_parts=a.body_parts
    )
