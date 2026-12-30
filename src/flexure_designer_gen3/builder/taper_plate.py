"""Nominal two-slot plate for inspecting a straight tapered web (#51)."""

import math
from numbers import Real

from shapely.geometry import Polygon, box

from .export import geometry_to_dxf_bytes
from .process_limits import resolve_limits
from .registry import MODULE_REGISTRY
from .variable_section import LinearTaperProfile


def taper_band_warnings(
    profile: LinearTaperProfile, reference: str, *, out_of_plane_thickness_mm: float | None = None
) -> tuple[str, ...]:
    """Compare nominal dimensions with a straight blade, without qualifying a taper.

    A linear taper reaches both extrema at its endpoints. Check them directly
    so the result is independent of beam mesh and fabrication overrides.
    Omit sheet thickness when unknown to check only the in-plane dimensions.
    """
    if reference not in ("fixed_guided_blade", "fixed_fixed_blade"):
        raise ValueError("Choose fixed_guided_blade or fixed_fixed_blade as the reference.")
    bands = {p.name: p.validated_band for p in MODULE_REGISTRY[reference].parameters}
    dimensions = [
        ("length_mm", profile.length_mm, bands["length_mm"]),
        ("thickness_start_mm", profile.thickness_start_mm, bands["thickness_mm"]),
        ("thickness_end_mm", profile.thickness_end_mm, bands["thickness_mm"]),
    ]
    depth = out_of_plane_thickness_mm
    if depth is not None:
        if (
            isinstance(depth, bool)
            or not isinstance(depth, Real)
            or not math.isfinite(depth)
            or depth <= 0
        ):
            raise ValueError("out_of_plane_thickness_mm must be finite and positive.")
        dimensions.append(("out_of_plane_thickness_mm", depth, bands["out_of_plane_thickness_mm"]))

    warnings = []
    for field, value, (low, high) in dimensions:
        if not low <= value <= high:
            warnings.append(
                f"{field}={value} outside {reference} catalog range [{low:g}, {high:g}] mm"
            )
    return tuple(warnings)


def taper_plate_dxf(
    profile: LinearTaperProfile,
    *,
    process: str = "laser",
    slot_mm: float = 2.0,
    margin_mm: float = 5.0,
    min_feature_mm: float | None = None,
    min_slot_mm: float | None = None,
) -> bytes:
    """Return a millimetre DXF with a tapered web between two through slots.

    The slot width is specified at the wider end of the blade. The margin
    surrounds both slots on all sides. Only nominal linear dimensions are
    screened here. The surrounding frame also carries load.
    """
    if process not in ("laser", "wire_edm"):
        raise ValueError("Choose laser or wire_edm for a cut taper plate.")
    limits = resolve_limits(process, min_feature_mm, min_slot_mm)
    for name, value, floor in (
        ("blade thickness", profile.min_thickness_mm, limits.min_feature_mm),
        ("margin", margin_mm, limits.min_feature_mm),
        ("slot width", slot_mm, limits.min_slot_mm),
        ("slot length", profile.length_mm, limits.min_slot_mm),
    ):
        if type(value) not in (int, float) or not math.isfinite(value) or value < floor:
            raise ValueError(f"{name} must be finite and at least {floor:g} mm.")

    length = profile.length_mm
    low_start, low_end, high_end, high_start = profile.outline_mm
    outer = max(high_start[1], high_end[1]) + slot_mm
    half_height = outer + margin_mm
    right = length + margin_mm
    if not math.isfinite(half_height) or not math.isfinite(right):
        raise ValueError("Plate dimensions overflow.")
    frame = box(-margin_mm, -half_height, right, half_height)
    plate = Polygon(
        frame.exterior,
        holes=[
            [high_start, (0, outer), (length, outer), high_end],
            [low_start, low_end, (length, -outer), (0, -outer)],
        ],
    )
    if not plate.is_valid or not math.isfinite(plate.area):
        raise ValueError("Cannot represent the plate and slots at these dimensions.")
    return geometry_to_dxf_bytes(plate)
