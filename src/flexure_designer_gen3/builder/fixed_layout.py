"""Parametric guide and reducer layouts with a fixed mounting reference."""

from __future__ import annotations

from dataclasses import replace
from math import isfinite

from flexure_designer_gen3.builder.compact_reducer import _stage_lever
from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect
from flexure_designer_gen3.builder.compound import build_compound
from flexure_designer_gen3.builder.design_bench.oop_payload import with_plate_depth
from flexure_designer_gen3.builder.materials import with_material
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.builder.point_layout import default_coupler_mm

_FIRST_OUTPUT_ARM_MM = 8.0
_FIRST_HINGE_LENGTH_MM = 6.0
_SECOND_HINGE_LENGTH_MM = 4.0
_COUPLER_LENGTH_MM = 15.0


def _guide(span: float, reach: float, length: float, thickness: float, laser: bool) -> Composition:
    if span <= 8.0:
        raise ValueError("Guide mount span must exceed 8 mm.")
    # S1 compound guide from design_bench/pilot_baselines. Equal folded blade
    # lengths keep the platform root on the same line as the ground mounts.
    return build_compound(
        {
            "outer_blade_len_mm": length,
            "inner_blade_len_mm": length,
            "outer_blade_t_mm": thickness,
            "inner_blade_t_mm": thickness,
            "outer_span_mm": span,
            "inner_span_mm": span - 8.0,
        },
        "y",
        stage_platform_wh_mm=(reach, span - 4.0 - (thickness if laser else 0)),
    )


def _reducer(
    span: float, reach: float, length: float, thickness: float, arm: float, laser: bool,
    coupler_t: float | None = None,
) -> Composition:
    if not isfinite(arm) or not 0.0 < arm < span:
        raise ValueError(
            "The first output arm must be positive and shorter than the reducer pivot span."
        )
    # S3 positive reducer from design_bench/pilot_baselines. With a vertical
    # coupler, the second input arm fills the distance between its pivot and
    # the tip of the first lever.
    first = _stage_lever(length, arm, _FIRST_HINGE_LENGTH_MM, thickness)
    second = _stage_lever(span - arm, reach, _SECOND_HINGE_LENGTH_MM, thickness)
    return nest(
        first,
        second,
        mode="chained",
        coupler_len_mm=_COUPLER_LENGTH_MM,
        coupler_t_mm=coupler_t if coupler_t is not None else default_coupler_mm(thickness, laser),
    )


def make_layout(
    *,
    kind: str,
    axis: str,
    width: float,
    height: float,
    x: float,
    y: float,
    span: float,
    reach: float,
    length: float,
    thickness: float,
    depth: float,
    stroke: float,
    arm: float = _FIRST_OUTPUT_ARM_MM,
    laser: bool = False,
    material_id: str = "spring_steel",
    coupler_t: float | None = None,
) -> Composition:
    """Build a single-material layout in an origin-based plate envelope (mm).

    The guide reference at (x, y) is the mounting midpoint. The guide's
    platform is reach wide and span - 4 high in its local Y-travel frame.
    The laser variant removes half a blade thickness from each platform edge.
    Its input sits at the near edge midpoint and its output at the far
    edge midpoint. Length changes both folded blade lengths together.

    The reducer reference at (x, y) is the first pivot. Span locates the
    second pivot along local X, length sizes the first input arm, and reach
    sizes the last output arm. Arm sets the first output arm and trades
    length with the second input arm while preserving the interfaces.
    ``coupler_t`` sets the reducer's coupler width. ``None`` keeps the
    earlier rule (``default_coupler_mm``). A guide has no coupler.

    X travel rotates either layout 90 degrees clockwise about its mounting
    reference, so local +Y travel maps to global +X.
    """
    if kind not in ("guide", "reducer"):
        raise ValueError("Layout must be 'guide' or 'reducer'.")
    if axis not in ("x", "y"):
        raise ValueError("Travel axis must be 'x' or 'y'.")
    if not (isfinite(x) and isfinite(y)):
        raise ValueError("Mount reference coordinates must be finite.")
    for name, value in {
        "width": width,
        "height": height,
        "span": span,
        "reach": reach,
        "length": length,
        "thickness": thickness,
        "depth": depth,
        "stroke": stroke,
    }.items():
        if not isfinite(value) or value <= 0.0:
            raise ValueError(f"{name.capitalize()} must be positive and finite.")
    if coupler_t is not None and (kind == "guide" or not isfinite(coupler_t) or coupler_t <= 0.0):
        raise ValueError("Only a reducer takes a coupler width, and it must be positive.")

    if kind == "guide":
        comp = _guide(span, reach, length, thickness, laser)
        first, second = (a for a in comp.anchors if a.role == "mount")
        origin = (first.x_mm, (first.y_mm + second.y_mm) / 2.0)
        # Set the nominal anchors from the layout dimensions directly so a
        # blade-length update preserves even their floating-point values.
        local_anchors = ((0.0, span / 2.0), (0.0, -span / 2.0), (0.0, 0.0), (reach, 0.0))
        label = "Fixed-port compound guide"
    else:
        comp = _reducer(span, reach, length, thickness, arm, laser, coupler_t)
        first = next(a for a in comp.anchors if a.role == "mount")
        origin = (first.x_mm, first.y_mm)
        lever_height = _FIRST_HINGE_LENGTH_MM + _COUPLER_LENGTH_MM
        local_anchors = (
            (0.0, 0.0),
            (span, lever_height - _SECOND_HINGE_LENGTH_MM),
            (-length, _FIRST_HINGE_LENGTH_MM),
            (span + reach, lever_height),
        )
        label = "Fixed-port two-lever reducer"

    def place(local_x: float, local_y: float) -> dict[str, float]:
        if axis == "x":
            return {"x_mm": x + local_y, "y_mm": y - local_x}
        return {"x_mm": x + local_x, "y_mm": y + local_y}

    anchors = []
    for anchor, (local_x, local_y) in zip(comp.anchors, local_anchors, strict=True):
        anchor = replace(anchor, **place(local_x, local_y))
        if anchor.role == "input":
            anchor = replace(anchor, force_axis=axis, max_stroke_mm=stroke)
        elif anchor.role == "output":
            anchor = replace(anchor, motion_axis=axis)
        anchors.append(anchor)

    rotation = -90.0 if axis == "x" else 0.0
    modules = tuple(
        replace(
            module,
            **place(module.x_mm - origin[0], module.y_mm - origin[1]),
            rotation_deg=module.rotation_deg + rotation,
        )
        for module in comp.modules
    )
    placed = replace(
        comp,
        envelope=EnvelopeRect(width, height),
        anchors=tuple(anchors),
        modules=modules,
        label=label,
    )
    return with_material(with_plate_depth(placed, depth), material_id)
