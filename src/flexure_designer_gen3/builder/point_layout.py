"""Resolve four fixed interface points into supported Studio mechanisms."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import isclose, isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from flexure_designer_gen3.builder.compact_reducer import _stage_lever
from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect
from flexure_designer_gen3.builder.compound import build_compound
from flexure_designer_gen3.builder.design_bench.oop_payload import with_plate_depth
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.modules.lever import _ARM_WIDTH_MM
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.realized_fea import _PATCH_RADIUS_MM

# The mount disc must clear the moving rigid arm. Otherwise the plate
# boundary condition can clamp the lever even when the beam model moves.
_PIVOT_CLEARANCE_MM = _ARM_WIDTH_MM / 2 + _PATCH_RADIUS_MM

_Axis = Literal["x", "y"]
_Coordinate = Annotated[float, Field(strict=True, allow_inf_nan=False)]
_ALIGNMENT_TOL_MM = 1e-8
_GUIDE_PREFERRED_BLADE_MM = 14.0
_GUIDE_STAGE_HALF_WIDTH_MM = 2.0
# Match the slot-plate fabrication defaults: 8 mm frame, 1 mm clearance,
# and the 2 mm fallback safety allowance.
_GUIDE_FRAME_MARGIN_MM = 11.0
# Coupler widths a reducer search may choose from (issue #6). The search drops
# any width below the process minimum unless the user locks a width.
COUPLER_WIDTHS_MM = (0.4, 0.5, 0.6, 0.8, 1.0)


def default_coupler_mm(thickness: float, laser: bool) -> float:
    """The coupler width used before it became a search variable.

    A saved design without a coupler width restores with this value, so its
    geometry does not change.
    """
    return max(thickness, 0.6) if laser else 0.4


class Point(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    x: _Coordinate
    y: _Coordinate


class Points(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    a: Point
    b: Point
    input: Point
    output: Point

    def ordered(self) -> tuple[Point, Point, Point, Point]:
        return self.a, self.b, self.input, self.output


def _positive(name: str, value: float) -> None:
    if not isfinite(value) or value <= 0.0:
        raise ValueError(f"{name} must be positive and finite.")


@dataclass(frozen=True)
class Layout:
    points: Points
    axis: _Axis
    width: float
    height: float
    kind: Literal["guide", "reducer"]
    length: float
    reach: float
    span: float
    reversed: bool
    folded: bool = False
    mirrored: bool = False
    inner_length: float | None = None
    hinge1: float | None = None
    hinge2: float | None = None
    coupler: float | None = None

    @property
    def rotation_deg(self) -> float:
        return (-90.0 if self.axis == "x" else 0.0) + (180.0 if self.reversed else 0.0)

    def build(
        self, *, thickness: float, depth: float, stroke: float, arm: float | None = None,
        laser: bool = False,
        material_id: str = "spring_steel",
        coupler_t: float | None = None,
    ) -> Composition:
        """Build the mechanism with the resolved dimensions and supplied section sizes.

        ``coupler_t`` is the reducer's coupler width (mm). ``None`` uses
        ``default_coupler_mm``. Guides have no coupler.
        """
        _positive("Flexure thickness", thickness)
        _positive("Plate depth", depth)
        _positive("Stroke", stroke)
        if coupler_t is not None:
            if self.kind == "guide":
                raise ValueError("A guide has no coupler.")
            _positive("Coupler width", coupler_t)

        if self.kind == "guide":
            comp = build_compound(
                {
                    "outer_blade_len_mm": self.length,
                    "inner_blade_len_mm": self.inner_length,
                    "outer_blade_t_mm": thickness,
                    "inner_blade_t_mm": thickness,
                    "outer_span_mm": self.span,
                    "inner_span_mm": self.span - 8.0,
                },
                "y",
                # Laser stock needs a full 2 mm between the blade edge and platform
                # so the motion slot does not cut a step into the mount pad.
                stage_platform_wh_mm=(self.reach, self.span - 4.0 - (thickness if laser else 0)),
            )
            # build_compound places its first mount on the positive local Y side.
            # Always use the user's A as the reference for the final translation.
            a_before_b = (
                self.points.a.x > self.points.b.x if self.axis == "x"
                else self.points.a.y > self.points.b.y
            )
            if a_before_b == self.reversed:
                comp = replace(comp, anchors=(comp.anchors[1], comp.anchors[0], *comp.anchors[2:]))
            label = "Fixed-port compound guide"
        else:
            if arm is None:
                raise ValueError("Provide the first lever's output arm.")
            _positive("First output arm", arm)
            second_arm = arm - self.span if self.folded else self.span - arm
            if second_arm <= 0.0:
                relation = "greater" if self.folded else "less"
                raise ValueError(
                    f"First output arm must be {relation} than {self.span:g} mm "
                    "to leave a positive second input arm."
                )
            first = _stage_lever(self.length, arm, self.hinge1, thickness)
            second = _stage_lever(second_arm, self.reach, self.hinge2, thickness)
            comp = nest(
                first,
                second,
                mode="chained",
                coupler_len_mm=self.coupler,
                coupler_t_mm=(
                    coupler_t if coupler_t is not None else default_coupler_mm(thickness, laser)
                ),
                fold_deg=180.0 if self.folded else 0.0,
            )
            label = f"Fixed-port {'folded' if self.folded else 'straight'} two-lever reducer"

        ox, oy = comp.anchors[0].x_mm, comp.anchors[0].y_mm

        def place(x: float, y: float) -> tuple[float, float]:
            dx, dy = x - ox, y - oy
            if self.mirrored:
                dx = -dx
            if self.reversed:
                dx, dy = -dx, -dy
            if self.axis == "x":
                dx, dy = dy, -dx
            return self.points.a.x + dx, self.points.a.y + dy

        modules = []
        for module in comp.modules:
            x, y = place(module.x_mm, module.y_mm)
            modules.append(replace(
                module,
                x_mm=x,
                y_mm=y,
                rotation_deg=module.rotation_deg + self.rotation_deg,
                mirror_x=self.mirrored and module.module_id == "lever",
            ))

        anchors = []
        for anchor, point in zip(comp.anchors, self.points.ordered(), strict=True):
            anchor = replace(anchor, x_mm=point.x, y_mm=point.y)
            if anchor.role == "input":
                anchor = replace(anchor, force_axis=self.axis, max_stroke_mm=stroke)
            elif anchor.role == "output":
                anchor = replace(anchor, motion_axis=self.axis)
            anchors.append(anchor)

        placed = replace(
            comp,
            envelope=EnvelopeRect(self.width, self.height),
            anchors=tuple(anchors),
            modules=tuple(modules),
            label=label,
        )
        return with_material(with_plate_depth(placed, depth), material_id)


def resolve_points(
    points: Points, *, axis: _Axis, ratio: float, width: float, height: float
) -> Layout:
    """Infer guide or chained-lever geometry in a local Y-travel frame.

    The clockwise rotation for X travel maps local (x, y) to global (y, -x).
    Either axis can also use a 180-degree reversal. Module geometry is derived
    in the local frame before its rigid transform into the plate.
    A reducer can be reflected across the travel axis. Its signed span is
    measured in the canonical lever frame with the first input arm to the left.
    """
    if axis not in ("x", "y"):
        raise ValueError("Travel axis must be 'x' or 'y'.")
    if not isfinite(ratio) or ratio < 1.0:
        raise ValueError("Target reduction must be finite and at least 1.")
    _positive("Plate width", width)
    _positive("Plate height", height)
    names = ("Mount A", "Mount B", "Input", "Output")
    for name, point in zip(names, points.ordered(), strict=True):
        if not (0.0 <= point.x <= width and 0.0 <= point.y <= height):
            raise ValueError(f"{name} must lie within the plate envelope.")

    def local(point: Point) -> tuple[float, float]:
        dx, dy = point.x - points.a.x, point.y - points.a.y
        return (-dy, dx) if axis == "x" else (dx, dy)

    bx, by = local(points.b)
    ix, iy = local(points.input)
    qx, qy = local(points.output)

    if ratio == 1.0:
        return _resolve_guide(points, axis, width, height, bx, by, ix, iy, qx, qy)

    reversed_layout = iy < 0.0
    if reversed_layout:
        bx, by, ix, iy, qx, qy = -bx, -by, -ix, -iy, -qx, -qy
    mirrored = ix > 0.0
    if mirrored:
        bx, ix, qx = -bx, -ix, -qx
    if -ix < 4.0 - _ALIGNMENT_TOL_MM:
        raise ValueError("Place the input at least 4 mm from mount A across the travel axis.")
    if iy <= _PIVOT_CLEARANCE_MM:
        raise ValueError(
            f"Place the input more than {_PIVOT_CLEARANCE_MM:g} mm from mount A along "
            "the travel axis so the clamp clears the moving lever."
        )
    coupler = qy - iy
    if coupler <= 5.0:
        raise ValueError(
            "Along the travel axis, place the output more than 5 mm beyond the input "
            "in the direction from mount A toward the input."
        )
    output_x = qx - bx
    output_y = qy - by
    if output_x * output_y <= 0.0:
        raise ValueError(
            "For a straight second lever, the offset from mount B to the output "
            "must follow the travel direction from mount A to the input and "
            "point laterally to the other side. For a folded second lever, "
            "reverse both those directions."
        )
    if abs(output_x) < 3.0 - _ALIGNMENT_TOL_MM:
        raise ValueError("Place the output at least 3 mm from mount B across the travel axis.")
    if abs(output_y) <= _PIVOT_CLEARANCE_MM:
        raise ValueError(
            f"Place the output more than {_PIVOT_CLEARANCE_MM:g} mm from mount B along "
            "the travel axis so the clamp clears the moving lever."
        )
    folded = output_x < 0.0
    if not folded and bx <= 0.0:
        raise ValueError(
            "For a straight reducer, move mount B to the opposite side of mount A "
            "from the input across the travel axis."
        )

    # Both tips of a lever share a local Y coordinate. Folding turns the second
    # hinge and both of its arms through 180 degrees about the coupler tip.
    return Layout(
        points, axis, width, height, "reducer",
        length=-ix, reach=abs(output_x), span=bx, reversed=reversed_layout,
        folded=folded, mirrored=mirrored, hinge1=iy, hinge2=abs(output_y), coupler=coupler,
    )


def _resolve_guide(
    points: Points, axis: _Axis, width: float, height: float,
    bx: float, by: float, ix: float, iy: float, qx: float, qy: float,
) -> Layout:
    def aligned(first: float, second: float) -> bool:
        return isclose(first, second, abs_tol=_ALIGNMENT_TOL_MM, rel_tol=0.0)

    if not aligned(bx, 0.0):
        raise ValueError("Guide mounts A and B must lie on a line parallel to the travel axis.")
    span = abs(by)
    if span <= 8.0:
        raise ValueError("Separate the guide mounts by more than 8 mm along the travel axis.")
    if not (aligned(iy, by / 2.0) and aligned(qy, by / 2.0)):
        raise ValueError("Place both guide ports on the perpendicular bisector of the two mounts.")
    reach = abs(qx - ix)
    if reach <= _ALIGNMENT_TOL_MM:
        raise ValueError("Separate the guide input and output to give the platform width.")
    reversed_layout = qx < ix
    offset = -ix if reversed_layout else ix
    # The intermediate stage sits behind both the mounts and the input port.
    # Its far edge is two millimeters behind the center of the outer blades' tips.
    if axis == "x":
        room = height - points.a.y if not reversed_layout else points.a.y
    else:
        room = points.a.x if not reversed_layout else width - points.a.x
    max_outer = room - _GUIDE_STAGE_HALF_WIDTH_MM - _GUIDE_FRAME_MARGIN_MM
    if max_outer <= _GUIDE_STAGE_HALF_WIDTH_MM + max(0.0, -offset):
        raise ValueError(
            "Move the mounts and guide input away from the plate edge opposite "
            "the output to make room for the folded blades, intermediate stage, and frame."
        )
    outer = min(max_outer, _GUIDE_PREFERRED_BLADE_MM + max(0.0, -offset))
    return Layout(
        points, axis, width, height, "guide",
        length=outer, reach=reach, span=span, reversed=reversed_layout,
        inner_length=outer + offset,
    )
