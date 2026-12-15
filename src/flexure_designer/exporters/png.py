"""PNG raster exporter — same content as SVG but as a raster image."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from flexure_designer.encoding import Candidate
from flexure_designer.geometry import plate_polygon, realize_candidate, region_polygon
from flexure_designer.spec import Spec


def export_candidate_png(
    candidate: Candidate,
    spec: Spec,
    out_path: Path | str,
    width_px: int = 800,
) -> None:
    """Render the candidate's final shape to a PNG raster image.

    Produces the same visual content as the SVG exporter: material in dark
    blue-grey, voids as white, plate outline in light grey, and region
    annotations as coloured outlines.

    Parameters
    ----------
    candidate:
        The candidate to render.
    spec:
        The spec used to evaluate the candidate.
    out_path:
        Output path for the PNG file.
    width_px:
        Width of the output image in pixels (height is computed to preserve
        the plate's aspect ratio plus padding).
    """
    plate = plate_polygon(spec)
    poly = realize_candidate(candidate, spec)
    minx, miny, maxx, maxy = plate.bounds
    pad = 0.05 * max(maxx - minx, maxy - miny)
    minx -= pad
    miny -= pad
    maxx += pad
    maxy += pad
    height_px = int(width_px * (maxy - miny) / (maxx - minx))

    img = Image.new("RGB", (width_px, height_px), "white")
    draw = ImageDraw.Draw(img)

    def to_px(x: float, y: float) -> tuple[float, float]:
        return (
            (x - minx) / (maxx - minx) * width_px,
            height_px - (y - miny) / (maxy - miny) * height_px,
        )

    # Plate outline (light grey dashed look achieved with a thin grey outline)
    plate_coords = [to_px(*p) for p in plate.exterior.coords]
    draw.polygon(plate_coords, outline="#cccccc")

    # Material: solid dark polygons with holes
    geoms = [poly] if poly.geom_type == "Polygon" else list(poly.geoms)
    for g in geoms:
        if g.is_empty:
            continue
        draw.polygon([to_px(*p) for p in g.exterior.coords], fill="#3a4a6a", outline="#1a2540")
        for hole in g.interiors:
            draw.polygon([to_px(*p) for p in hole.coords], fill="white")

    # Region overlays (coloured outlines)
    for name, color in (
        ("fixed_mount", "#666666"),
        ("moving_platform", "#2a8a3a"),
        ("actuator_pad", "#d97706"),
        ("actuator_allowed_area", "#008b8b"),
    ):
        if name == "actuator_allowed_area" and spec.regions.actuator_allowed_area is None:
            continue
        try:
            r = region_polygon(spec, name)
            draw.polygon([to_px(*p) for p in r.exterior.coords], outline=color, width=3)
        except Exception:
            pass

    img.save(out_path)
