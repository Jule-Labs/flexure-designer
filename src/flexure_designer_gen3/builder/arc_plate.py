"""Nominal rectangular plate with two circular slots around an ArcBlade (#24)."""

import math
from numbers import Real

from .arc_blade import ArcBlade, _cut_dxf
from .process_limits import resolve_limits


def _scalar(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite real number.")
    return float(value)


def arc_plate_dxf(
    blade: ArcBlade,
    *,
    process: str = "laser",
    slot_mm: float = 2.0,
    margin_mm: float = 5.0,
    min_feature_mm: float | None = None,
    min_slot_mm: float | None = None,
) -> bytes:
    """Return mm DXF cuts. The frame surrounds both slots and joins the blade ends."""
    if process not in ("laser", "wire_edm"):
        raise ValueError("Choose laser or wire_edm for an arc plate.")
    limits = resolve_limits(
        process,
        None if min_feature_mm is None else _scalar(min_feature_mm, "min_feature_mm"),
        None if min_slot_mm is None else _scalar(min_slot_mm, "min_slot_mm"),
    )
    # Normalize before both floor comparisons and DXF coordinate arithmetic.
    blade = ArcBlade(
        _scalar(blade.radius_mm, "blade radius"),
        _scalar(blade.sweep_deg, "blade sweep"),
        _scalar(blade.thickness_mm, "blade thickness"),
    )
    margin_mm = _scalar(margin_mm, "margin")
    slot_mm = _scalar(slot_mm, "slot width")
    for name, value, floor in (
        ("blade thickness", blade.thickness_mm, limits.min_feature_mm),
        ("margin", margin_mm, limits.min_feature_mm),
        ("slot width", slot_mm, limits.min_slot_mm),
    ):
        if value < floor:
            raise ValueError(f"{name} must be finite and at least {floor:g} mm.")

    half = blade.thickness_mm / 2
    extent = half + slot_mm
    inner = blade.radius_mm - extent
    if inner <= 0:
        raise ValueError("The inner slot must have positive inner radius.")
    angle = math.radians(abs(blade.sweep_deg))
    if inner * angle < limits.min_slot_mm:
        raise ValueError(f"Inner slot length must be at least {limits.min_slot_mm:g} mm.")

    slots = [blade._sector_vertices(-extent, -half), blade._sector_vertices(half, extent)]
    # For sweeps up to 180 degrees Y is monotone on every arc. The largest
    # X is the outermost arc's tip or its 90-degree station, if reached.
    ys = [y for slot in slots for _, y, _ in slot]
    xmax = blade.radius_mm + extent if abs(blade.sweep_deg) >= 90 else slots[1][1][0]
    left, right = -margin_mm, xmax + margin_mm
    low, high = min(ys) - margin_mm, max(ys) + margin_mm
    if not (
        math.isfinite(right - left)
        and math.isfinite(high - low)
        and right > xmax
        and low < min(ys)
        and high > max(ys)
        and inner < blade.radius_mm - half < blade.radius_mm + half < blade.radius_mm + extent
    ):
        raise ValueError("Cannot represent arc plate dimensions.")

    frame = [(left, low, 0.0), (right, low, 0.0), (right, high, 0.0), (left, high, 0.0)]
    return _cut_dxf(frame, *slots)
