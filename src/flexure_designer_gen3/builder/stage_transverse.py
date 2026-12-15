"""Mirrored bell cranks driven by a horizontal piezo between moving seats."""

from __future__ import annotations

from collections.abc import Iterator
from random import Random

from shapely import box

from flexure_designer_gen3.builder.stage_layout import Layout, Pattern, StageSpec, _Assembly
from flexure_designer_gen3.nonlinear import NonlinearModel

_BASE_HEIGHT = 5.0
_WALL_WIDTH = 6.0
_RAIL_HEIGHT = 6.0
_TONGUE_WIDTH = 6.0
_PIVOT_LENGTH = 4.0
_PIVOT_CENTER = _BASE_HEIGHT + _PIVOT_LENGTH / 2
_PIVOT_TOP = _BASE_HEIGHT + _PIVOT_LENGTH
_PIVOT_INSET = 10.0
_ARM_HEIGHT = 6.0
_ARM_GAP = 0.8
_GUIDE_OFFSETS = {1: (3.0,), 2: (8.0, 3.0)}
_TONGUE_OVERHANG = 2.0
_SEAT_WIDTH = 10.0


def _seat_geometry(s: StageSpec, rows: int) -> tuple[float, float, float]:
    """Return the seat half-height and the admissible input arm lengths."""
    pad_half = max(1.6, s.stack_width / 2 + 0.5)
    lower = max(_PIVOT_TOP + 1, _BASE_HEIGHT + pad_half + 0.6) - _PIVOT_CENTER
    # The arm passes under the rail tongues on its way inward to the link.
    clearance = _GUIDE_OFFSETS[rows][0] + _TONGUE_OVERHANG + 0.6
    upper = s.size[1] - _RAIL_HEIGHT - _PIVOT_CENTER - pad_half - _ARM_GAP - _ARM_HEIGHT - clearance
    return pad_half, lower, upper


def _guided_seat(a, x, side, *, seat, pivot, stack_y, pad_half, coupler, guide_web):
    """Guide the seat in X with a pair of grounded vertical blades."""
    pad_name = f"{side} seat"
    crank_name = f"{side} crank"
    pad_bottom = stack_y - pad_half
    pad_end = seat + _SEAT_WIDTH
    crank_face = pivot - 3
    a.block(pad_name, x(seat), pad_bottom, x(pad_end), stack_y + pad_half)
    stations = (seat + 1, seat + 2, pad_end - 2, pad_end)
    for left, right in zip(stations, stations[1:], strict=False):
        a.bar((x(left), stack_y), (x(right), stack_y), 2 * pad_half)
    for guide in (x(stations[1]), x(stations[2])):
        a.bar((guide, 0), (guide, _BASE_HEIGHT), 3)
        a.bar((guide, _BASE_HEIGHT), (guide, pad_bottom), guide_web, web=("base", pad_name))
        a.bar((guide, pad_bottom), (guide, stack_y), 3)
    a.bar((x(pad_end), stack_y), (x(crank_face), stack_y), coupler, web=(pad_name, crank_name))
    a.bar((x(crank_face), stack_y), (x(pivot), stack_y), 4)


def build_transverse(s: StageSpec, p: Pattern, *, mismatch: float = 0.0) -> Layout:
    """Build two moving stack seats, their pivots and a common guided rail.

    A positive coupler width adds a horizontal blade from each crank to a
    separate seat. Its vertical guide blades are 0.25 mm or the specified
    minimum web thickness, whichever is greater.
    """
    if s.drive != "piezo":
        raise ValueError("The transverse stage requires a piezo between the two seats.")
    if p.rows not in (1, 2):
        raise ValueError("Use one or two guide rows for the transverse stage.")

    w, h = s.size
    center = w / 2
    underside = h - _RAIL_HEIGHT
    rail_y = h - _RAIL_HEIGHT / 2
    pivot = center - _PIVOT_INSET
    seat = s.stack_length / 2
    pad_half, split_min, split_max = _seat_geometry(s, p.rows)
    if pivot - seat < 4:
        raise ValueError("The stack is too long for the two transverse seats.")
    guided_seats = p.coupler > 0
    if guided_seats and pivot - seat < _SEAT_WIDTH + 4:
        raise ValueError("The stack is too long for separate guided transverse seats.")
    if not split_min <= p.split <= split_max:
        raise ValueError("Insufficient height for the transverse stack, crank arms and links.")

    stack_y = _PIVOT_CENTER + p.split
    pad_bottom, pad_top = stack_y - pad_half, stack_y + pad_half
    arm_bottom = pad_top + _ARM_GAP
    arm_top = arm_bottom + _ARM_HEIGHT
    arm_y = (arm_bottom + arm_top) / 2
    tip = pivot - p.reach
    root = center - _WALL_WIDTH
    tongue = root - p.guide_length - _TONGUE_WIDTH / 2
    if tip < 3 or p.reach < 3 or tongue < 4 or p.guide_length <= 0:
        raise ValueError("Insufficient span for the transverse crank arms and guides.")

    pocket = (
        center - seat,
        stack_y - s.stack_width / 2,
        center + seat,
        stack_y + s.stack_width / 2,
    )
    levels = tuple(underside - offset for offset in _GUIDE_OFFSETS[p.rows])
    a = _Assembly(s.depth, p.web_offsets)
    a.block("base", 0, 0, w, _BASE_HEIGHT)
    a.block("rail", 0, underside, w, h)
    samples = [i * w / 8 for i in range(9)]
    stations = sorted(set(samples + [center + side * x for side in (-1, 1) for x in (tip, tongue)]))
    for left, right in zip(stations, stations[1:], strict=False):
        a.bar((left, rail_y), (right, rail_y), _RAIL_HEIGHT)
    rail = tuple(a.node((x, rail_y)) for x in samples)

    pads = []
    for side, label in ((-1, "left"), (1, "right")):
        name = f"{label} crank"

        def x(offset, sign=side):
            return center + sign * offset

        wall_x, pivot_x, tip_x = x(root + _WALL_WIDTH / 2), x(pivot), x(tip)
        pad_x = x(seat + 1)
        a.block("base", x(center), 0, x(root), levels[-1] + 2)
        a.block(
            "rail",
            x(tongue - _TONGUE_WIDTH / 2),
            levels[0] - _TONGUE_OVERHANG,
            x(tongue + _TONGUE_WIDTH / 2),
            underside,
        )
        a.block(name, x(pivot - 3), _PIVOT_TOP, x(pivot + 3), arm_top)
        a.block(name, x(tip - 2), arm_bottom, pivot_x, arm_top)

        pads.append(a.node((pad_x, stack_y)))
        if guided_seats:
            _guided_seat(
                a,
                x,
                label,
                seat=seat,
                pivot=pivot,
                stack_y=stack_y,
                pad_half=pad_half,
                coupler=p.coupler,
                guide_web=max(s.min_web, 0.25),
            )
        else:
            # A low stack seat can overhang the pivot, so join it inboard of the web.
            a.block(name, x(seat), pad_bottom, x(pivot - 2), pad_top)
            a.bar((pad_x, stack_y), (pivot_x, stack_y), 2 * pad_half)
        a.bar((pivot_x, 0), (pivot_x, _BASE_HEIGHT), 6)
        a.bar((pivot_x, _BASE_HEIGHT), (pivot_x, _PIVOT_TOP), p.hinge, web=("base", name))
        a.bar((pivot_x, _PIVOT_TOP), (pivot_x, stack_y), 6)
        a.bar((pivot_x, stack_y), (pivot_x, arm_y), 6)
        a.bar((pivot_x, arm_y), (tip_x, arm_y), _ARM_HEIGHT)
        a.bar((tip_x, arm_y), (tip_x, arm_top), 4)
        a.bar(
            (tip_x, arm_top),
            (tip_x, underside),
            p.link + (mismatch if side > 0 else 0),
            web=(name, "rail"),
        )
        a.bar((tip_x, underside), (tip_x, rail_y), 4)

        previous_wall_y = 0
        for guide_y in levels:
            root_point = (x(root), guide_y)
            lug_point = (x(tongue + _TONGUE_WIDTH / 2), guide_y)
            a.bar((wall_x, previous_wall_y), (wall_x, guide_y), _WALL_WIDTH)
            a.bar((wall_x, guide_y), root_point, 4)
            a.bar(root_point, lug_point, p.guide_web, web=("base", "rail"))
            a.bar(lug_point, (x(tongue), guide_y), 4)
            previous_wall_y = guide_y
        for lo, hi in zip(levels, (*levels[1:], rail_y), strict=True):
            a.bar((x(tongue), lo), (x(tongue), hi), _TONGUE_WIDTH)

    if a.minimum < s.min_web:
        raise ValueError("A blade is thinner than the requested minimum.")
    polygon, bodies = a.shape(drives=pads)
    if polygon.intersection(box(*pocket), grid_size=1e-7).area > 1e-6:
        raise ValueError("The piezo pocket intersects stage material.")
    reaction, drive = pads
    model = NonlinearModel(
        tuple(a.nodes.values()), tuple(a.elements), drive, rail[4], (), (), "parametric", ()
    )
    return Layout(
        model,
        rail,
        drive,
        reaction,
        polygon,
        pocket,
        a.minimum,
        bodies,
        drive_axis="x",
        body_parts=a.body_parts,
    )


def seeds(s: StageSpec, rng: Random) -> Iterator[Pattern]:
    """Size crank arms to the requested ratio and vary guides and flexures."""
    pivot = s.size[0] / 2 - _PIVOT_INSET
    max_reach = pivot - 3.5
    if s.drive != "piezo" or pivot - s.stack_length / 2 < 4:
        return
    for i in range(24):
        rows = 1 if i % 4 == 3 else 2
        _, split_min, split_max = _seat_geometry(s, rows)
        if split_min > split_max:
            continue
        # Both stack seats translate, so the nominal ratio is twice the
        # input arm divided by the output arm of either crank.
        reach = max_reach * (0.75, 0.60, 0.88, 0.97, 0.43, 0.27)[i % 6]
        bias = (0.76, 0.92, 0.63, 1.09)[i // 6]
        reach = min(reach, 2 * split_max / (s.ratio * bias))
        if reach < 7:
            continue
        split = min(split_max, max(split_min, s.ratio * reach * bias / 2))
        guide_length = max(2.5, (reach - 5) * (0.50, 0.67, 0.82)[(i + i // 6) % 3])
        yield Pattern(
            "transverse",
            round(guide_length, 3),
            max(s.min_web, rng.choice((0.32, 0.4, 0.5))),
            rows,
            min(split_max, max(split_min, round(split, 3))),
            round(reach, 3),
            max(s.min_web, rng.choice((0.22, 0.28, 0.34))),
            max(s.min_web, rng.choice((0.28, 0.34, 0.42))),
        )
    # Stiffer pivots reduce sideways hinge motion at short input arms.
    # These two-row layouts also give the rail more support under face loads.
    _, split_min, split_max = _seat_geometry(s, 2)
    if s.ratio >= 1 or split_min > split_max:
        return
    for reach_frac, guide_frac, bias, guide_web, hinge, link in (
        (0.81, 0.70, 0.67, 0.43, 0.46, 0.34),
        (0.85, 0.43, 0.68, 0.31, 0.48, 0.28),
        (0.89, 0.58, 0.61, 0.51, 0.48, 0.44),
        (0.93, 0.73, 0.75, 0.44, 0.42, 0.33),
        (0.85, 0.76, 0.81, 0.61, 0.49, 0.42),
    ):
        reach = round(max_reach * reach_frac, 3)
        guide_limit = reach - 5
        if guide_limit < 2.5:
            continue
        split = round(s.ratio * reach * bias / 2, 3)
        yield Pattern(
            "transverse",
            round(max(2.5, min(guide_limit, reach * guide_frac)), 3),
            max(s.min_web, guide_web),
            2,
            min(split_max, max(split_min, split)),
            reach,
            max(s.min_web, hinge),
            max(s.min_web, link),
        )
