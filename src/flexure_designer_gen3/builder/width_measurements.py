"""Blank CSV protocol rows for measuring fabricated width coupons."""

from __future__ import annotations

import csv
import io

_FIELDS = (
    "specimen_id",
    "profile",
    "nominal_width_mm",
    "stock_thickness_mm",
    "process",
    "material",
    "setup",
    "instrument_resolution_mm",
    "survived",
    "width_1_mm",
    "width_2_mm",
    "width_3_mm",
    "damage",
    "notes",
)


def measurement_csv(widths: tuple[float, ...], thickness_mm: float, process: str) -> str:
    """Return a CSV template with two blank measurement rows per nominal width."""
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=_FIELDS, lineterminator="\n")
    writer.writeheader()
    for index, width in enumerate(widths, start=1):
        for suffix, profile in (("L", "leaf"), ("N", "notch")):
            writer.writerow(
                {
                    "specimen_id": f"{suffix}{index}",
                    "profile": profile,
                    "nominal_width_mm": width,
                    "stock_thickness_mm": thickness_mm,
                    "process": process,
                }
            )
    return stream.getvalue()
