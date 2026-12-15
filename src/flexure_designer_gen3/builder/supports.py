"""Propose Studio support locations around a fixed input and output."""

from __future__ import annotations

from math import isclose, isfinite
from typing import Literal

from flexure_designer_gen3.builder.point_layout import Point, Points

# Slot-plate defaults reserve an 8 mm frame, 1 mm clearance and 2 mm fallback allowance.
_FRAME_MARGIN_MM = 11.0
_FIRST_HINGE_MM = 6.0
_MIN_FIRST_HINGE_MM = 4.0
_SECOND_HINGE_MM = 4.0
_EPS = 1e-9  # Reflections of decimal coordinates can miss a boundary by a few ulps.
_FOLD_PROPORTIONS = ((0.875, 0.8), (0.65, 0.55), (0.9, 0.45))
_STRAIGHT_PROPORTIONS = ((0.21, 0.3), (0.25, 0.22), (0.15, 0.35))


def propose_supports(
    points: Points, *, axis: Literal["x", "y"], ratio: float, width: float, height: float
) -> tuple[Points, ...]:
    """Sample support locations inside the plate while retaining both motion ports.

    The samples cover different geometric proportions. The caller evaluates
    their compliance, reduction, clearance and manufacturability.
    """
    if axis not in ("x", "y"):
        raise ValueError("Travel axis must be 'x' or 'y'.")
    if not isfinite(ratio) or ratio < 1.0:
        raise ValueError("Target reduction must be finite and at least 1.")
    if not all(isfinite(dimension) and dimension > 0.0 for dimension in (width, height)):
        raise ValueError("Plate width and height must be positive and finite.")

    u_size, v_size = (width, height) if axis == "y" else (height, width)
    u_min = v_min = _FRAME_MARGIN_MM
    u_max, v_max = u_size - _FRAME_MARGIN_MM, v_size - _FRAME_MARGIN_MM

    def local(point: Point) -> tuple[float, float]:
        return (point.x, point.y) if axis == "y" else (height - point.y, point.x)

    def global_point(u: float, v: float) -> Point:
        return Point(x=u, y=v) if axis == "y" else Point(x=v, y=height - u)

    def proposal(a_u: float, a_v: float, b_u: float, b_v: float) -> Points:
        return points.model_copy(update={"a": global_point(a_u, a_v), "b": global_point(b_u, b_v)})

    in_u, in_v = local(points.input)
    out_u, out_v = local(points.output)
    for name, u, v in (("Input", in_u, in_v), ("Output", out_u, out_v)):
        if not (u_min - _EPS <= u <= u_max + _EPS and v_min - _EPS <= v <= v_max + _EPS):
            raise ValueError(
                f"{name} must be at least {_FRAME_MARGIN_MM:g} mm from each plate edge."
            )

    if ratio == 1.0:
        if not isclose(in_v, out_v, abs_tol=1e-8, rel_tol=0.0):
            raise ValueError("Align the guide input and output at the same travel coordinate.")
        if abs(out_u - in_u) <= 1e-8:
            raise ValueError("Separate the guide input and output across the travel axis.")
        room_behind_input = in_u - u_min if out_u > in_u else u_max - in_u
        if room_behind_input <= 4.0:
            raise ValueError("Move the guide input away from the frame to fit its blades.")

        max_span = 2.0 * min(in_v - v_min, v_max - in_v)
        if max_span <= 8.0:
            raise ValueError("Move the guide ports inward to fit a mount span over 8 mm.")
        # If every preferred span would hit the frame, leave room for
        # the outer blades on both sides of their centerlines.
        if 8.8 < max_span < 16.8:
            max_span -= 0.8
        spans = dict.fromkeys(min(preferred, max_span) for preferred in (30.0, 22.0, 38.0, 16.0))
        side = 1 if out_u > in_u else -1
        return tuple(
            proposal(in_u, in_v + side * span / 2.0, in_u, in_v - side * span / 2.0)
            for span in spans
        )

    delta_v = out_v - in_v
    if abs(delta_v) <= 5.0:
        raise ValueError("Separate the input and output by more than 5 mm along the travel axis.")
    travel = 1 if delta_v > 0 else -1
    # Keep both user ports fixed. The first pivot may move towards the
    # input, down to the same 4 mm hinge used by the second stage.
    room = in_v - v_min if travel > 0 else v_max - in_v
    if room < _MIN_FIRST_HINGE_MM - _EPS:
        edge = ("bottom" if travel > 0 else "top") if axis == "y" else (
            "left" if travel > 0 else "right"
        )
        limit = v_min + _MIN_FIRST_HINGE_MM if travel > 0 else v_max - _MIN_FIRST_HINGE_MM
        relation = "at least" if travel > 0 else "at most"
        raise ValueError(
            f"Set input {axis.upper()} to {relation} {limit:g} mm "
            f"(now {in_v:g} mm). The first pivot and frame need "
            f"{_FRAME_MARGIN_MM + _MIN_FIRST_HINGE_MM:g} mm from the {edge} edge."
        )
    a_v = in_v - travel * min(room, _FIRST_HINGE_MM)

    candidates: list[Points] = []
    prefer_fold = abs(out_u - in_u) < 0.6 * (u_max - u_min)
    for folded in (prefer_fold, not prefer_fold):
        b_v = out_v + (travel if folded else -travel) * _SECOND_HINGE_MM
        if not v_min - _EPS <= b_v <= v_max + _EPS:
            continue
        for side in (1, -1):
            if folded:
                # The first pivot sits beyond the second in this lateral direction.
                # Use several lever proportions while keeping the downstream arm
                # directed back toward the input side.
                a_room = (u_max - in_u) if side > 0 else (in_u - u_min)
                for first_fraction, last_fraction in _FOLD_PROPORTIONS:
                    first_arm = a_room * first_fraction
                    a_u = in_u + side * first_arm
                    last_room = side * (a_u - out_u) - 3.0
                    last_arm = min(first_arm * last_fraction, last_room)
                    if first_arm >= 4.0 - _EPS and last_arm >= 3.0 - _EPS:
                        candidates.append(proposal(a_u, a_v, out_u + side * last_arm, b_v))
            else:
                # Both pivots sit between the input and output. Leave the middle
                # portion free for the connected arms and their movable coupler.
                distance = side * (out_u - in_u)
                for first_fraction, last_fraction in _STRAIGHT_PROPORTIONS:
                    first_arm = distance * first_fraction
                    last_arm = distance * last_fraction
                    pivot_span = distance - first_arm - last_arm
                    if (
                        first_arm >= 4.0 - _EPS and last_arm >= 3.0 - _EPS
                        and pivot_span >= 8.0 - _EPS
                    ):
                        candidates.append(
                            proposal(in_u + side * first_arm, a_v, out_u - side * last_arm, b_v)
                        )

    if not candidates:
        raise ValueError(
            "The fixed ports leave no room for both reducer pivots. "
            "Move the ports farther from the plate edges or enlarge the plate."
        )
    return tuple(candidates)
