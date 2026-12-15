"""Project the automatic support templates onto the port being placed.

Across and along travel the inequalities are independent within one template.
Keep the projections separate until the Cartesian product so, for example,
a straight arm's extra axial room can't be combined with a folded return.
"""

from itertools import product
from math import ceil, floor, hypot
from typing import Literal

from pydantic import Field

from flexure_designer_gen3.builder.modules.lever import _ARM_WIDTH_MM
from flexure_designer_gen3.builder.point_layout import Point
from flexure_designer_gen3.builder.studio import Record
from flexure_designer_gen3.builder.supports import (
    _FOLD_PROPORTIONS,
    _FRAME_MARGIN_MM,
    _MIN_FIRST_HINGE_MM,
    _SECOND_HINGE_MM,
    _STRAIGHT_PROPORTIONS,
)

_STEP = 0.01  # Canvas resolution in mm, also used for strict inequalities.
_EPS = 1e-9
_Interval = tuple[float, float]


class PlacementRequest(Record):
    axis: Literal["x", "y"]
    width: float = Field(ge=25, le=500, strict=True)
    height: float = Field(ge=25, le=500, strict=True)
    ratio: float = Field(ge=1, le=200, strict=True)
    tool: Literal["input", "output"]
    other: Point | None = None


def _separated(start, end, gap, placing_input, fixed):
    """start <= input <= output - gap and output <= end."""
    if placing_input:
        if fixed is None or fixed <= end + _EPS:
            yield start, (end if fixed is None else fixed) - gap
    elif fixed is None or fixed >= start - _EPS:
        yield (start if fixed is None else fixed) + gap, end


def _intervals(size, fixed, project) -> list[_Interval]:
    """Include reflections and merge overlaps on the canvas grid."""
    pieces = []
    for mirrored in (False, True):
        for lo, hi in project(size - fixed if mirrored and fixed is not None else fixed):
            if mirrored:
                lo, hi = size - hi, size - lo
            lo, hi = ceil(lo * 100 - 1e-8) / 100, floor(hi * 100 + 1e-8) / 100
            if lo <= hi:
                pieces.append((lo, hi))
    merged = []
    for lo, hi in sorted(pieces):
        if merged and merged[-1][1] >= lo:
            lo, prev = merged.pop()
            hi = max(hi, prev)
        merged.append((lo, hi))
    return merged


def _zones(request: PlacementRequest):
    vertical = request.axis == "y"
    u, v = (request.width, request.height) if vertical else (request.height, request.width)
    other = request.other
    across = (other.x if vertical else other.y) if other else None
    along = (other.y if vertical else other.x) if other else None
    placing_input = request.tool == "input"
    margin = _FRAME_MARGIN_MM
    high = u - margin

    def guide(fixed):
        yield from _separated(margin + 4 + _STEP, high, _STEP, placing_input, fixed)

    def straight(fixed):
        gap = min(max(4 / a, 3 / b, 8 / (1 - a - b)) for a, b in _STRAIGHT_PROPORTIONS)
        yield from _separated(margin, high, gap, placing_input, fixed)

    def folded(fixed):
        for first, last in _FOLD_PROPORTIONS:
            # At pivot A = input + first * (high - input), leave at
            # least 3 mm plus half the thinnest coarse coupler to the right.
            # To the left, the return arm and pivot gap each need 3 mm.
            room = max(4 / first, 3 / (first * last), 3.2 / (1 - first))
            upper = high - room
            if upper < margin - _EPS:
                continue
            if placing_input:
                output = margin if fixed is None else fixed
                if output >= margin - _EPS:
                    yield max(margin, (output + 6 - first * high) / (1 - first)), upper
            else:
                # The limiting input must itself be selectable on the grid.
                drive = floor(upper * 100 + 1e-8) / 100 if fixed is None else fixed
                if margin - _EPS <= drive <= upper + _EPS:
                    yield margin, drive + first * (high - drive) - 6

    if request.ratio == 1:
        inset = margin + 4.5  # Half the minimum guide span plus blade clearance.
        if along is not None and not inset - _EPS <= along <= v - inset + _EPS:
            return
        axial = (
            [(along, along)]
            if along is not None
            else _intervals(v, None, lambda _: [(inset, v - inset)])
        )
        families = [(guide, axial)]
    else:

        def axial_room(end_gap):
            return _intervals(
                v,
                along,
                lambda fixed: _separated(
                    margin + _MIN_FIRST_HINGE_MM,
                    v - margin - end_gap,
                    5 + _STEP,
                    placing_input,
                    fixed,
                ),
            )

        families = [
            (straight, axial_room(_ARM_WIDTH_MM / 2)),
            (folded, axial_room(_SECOND_HINGE_MM)),
        ]

    for project, axial in families:
        for lateral, travel in product(_intervals(u, across, project), axial):
            x, y = (lateral, travel) if vertical else (travel, lateral)
            yield {"x_min": x[0], "x_max": x[1], "y_min": y[0], "y_max": y[1]}


def placement(request: PlacementRequest):
    zones = list(_zones(request))
    repair = None
    if zones:
        if request.ratio == 1 and request.other:
            message = "The second point snaps to the highlighted guide line."
        else:
            message = (
                "Shading estimates layout room. Check clearance and performance after placement."
            )
    else:
        message = "No room for this layout. Enlarge the plate or change the travel axis."
        if other := request.other:
            role = "output" if request.tool == "input" else "input"
            first = request.model_copy(update={"tool": role, "other": None})
            options = []
            for zone in _zones(first):
                x = min(zone["x_max"], max(zone["x_min"], other.x))
                y = min(zone["y_max"], max(zone["y_min"], other.y))
                options.append((hypot(x - other.x, y - other.y), x, y))
            if options:
                _, x, y = min(options)
                repair = {"role": role, "x": x, "y": y}
                message = f"Move the {role} to leave room for the {request.tool}."
    return {"zones": zones, "message": message, "repair": repair}
