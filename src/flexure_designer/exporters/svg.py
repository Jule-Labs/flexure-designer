"""SVG renderer for plates / regions / candidates.

Pure-string SVG generation (no extra dep) — keeps the exporter trivial.
"""

from __future__ import annotations

from pathlib import Path

from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from flexure_designer.encoding import Candidate
from flexure_designer.geometry import (
    fixed_hole_polygons,
    plate_polygon,
    realize_candidate,
    region_polygon,
)
from flexure_designer.spec import Spec


def _polygon_to_path(poly: Polygon, transform_y: float) -> str:
    """Convert a shapely Polygon (with possible holes) to an SVG path d= string.

    transform_y inverts Y so the SVG looks visually correct (Y up in spec, Y down in SVG).
    """

    def ring_to_d(coords: list[tuple[float, float]], close: bool = True) -> str:
        if not coords:
            return ""
        x0, y0 = coords[0]
        d = [f"M {x0:.4f} {transform_y - y0:.4f}"]
        for x, y in coords[1:]:
            d.append(f"L {x:.4f} {transform_y - y:.4f}")
        if close:
            d.append("Z")
        return " ".join(d)

    parts = [ring_to_d(list(poly.exterior.coords))]
    for interior in poly.interiors:
        parts.append(ring_to_d(list(interior.coords)))
    return " ".join(parts)


def _geom_to_paths(geom: BaseGeometry, transform_y: float) -> list[str]:
    if isinstance(geom, Polygon):
        return [_polygon_to_path(geom, transform_y)]
    if hasattr(geom, "geoms"):
        out = []
        for g in geom.geoms:
            if isinstance(g, Polygon):
                out.append(_polygon_to_path(g, transform_y))
        return out
    return []


def _viewbox_for(plate: Polygon) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = plate.bounds
    pad = 0.05 * max(maxx - minx, maxy - miny)
    return (minx - pad, miny - pad, (maxx - minx) + 2 * pad, (maxy - miny) + 2 * pad)


def render_spec_svg(spec: Spec, out_path: Path | str) -> None:
    """Render the spec's plate + regions + fixed holes (no cuts) to SVG."""
    out = Path(out_path)
    plate = plate_polygon(spec)
    vx, vy, vw, vh = _viewbox_for(plate)
    transform_y = vy + vh + vy  # so visual top corresponds to spec top

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vx:.4f} {vy:.4f} {vw:.4f} {vh:.4f}" '
        'width="600" height="600">',
        '<g stroke-width="0.2" font-family="sans-serif" font-size="2">',
    ]
    plate_d = _polygon_to_path(plate, transform_y)
    parts.append(f'<path d="{plate_d}" fill="#dde7ff" stroke="#3366cc" />')

    for name, color in (
        ("fixed_mount", "#888888"),
        ("moving_platform", "#88cc88"),
        ("actuator_pad", "#ffaa44"),
        ("actuator_allowed_area", "#00a6a6"),
    ):
        if name == "actuator_allowed_area" and spec.regions.actuator_allowed_area is None:
            continue
        r = region_polygon(spec, name)
        for d in _geom_to_paths(r, transform_y):
            extra = ' stroke-dasharray="1.2,0.8"' if name == "actuator_allowed_area" else ""
            parts.append(
                f'<path d="{d}" fill="{color}" fill-opacity="0.35" stroke="{color}"{extra} />'
            )

    for hole in fixed_hole_polygons(spec):
        for d in _geom_to_paths(hole, transform_y):
            parts.append(f'<path d="{d}" fill="#222" stroke="#222" />')

    if spec.symmetry and spec.symmetry.mirror_axis == "y" and spec.symmetry.at_x is not None:
        x = spec.symmetry.at_x
        parts.append(
            f'<line x1="{x:.4f}" y1="{transform_y - plate.bounds[1]:.4f}" '
            f'x2="{x:.4f}" y2="{transform_y - plate.bounds[3]:.4f}" '
            'stroke="#cc44cc" stroke-dasharray="1,1" stroke-width="0.3" />'
        )

    parts.append("</g></svg>")
    out.write_text("\n".join(parts))


def render_candidate_svg(candidate: Candidate, spec: Spec, out_path: Path | str) -> None:
    """Render the candidate's final shape (plate minus cuts) clearly as a printable part.

    The MATERIAL is bold/solid (this is what you 3D-print or wire-EDM).
    Voids are transparent. Fixed mount, moving platform, actuator pad are
    annotated overlays. Motion direction is shown with arrows. A legend
    explains what's what.
    """
    out = Path(out_path)
    plate = plate_polygon(spec)
    vx, vy, vw, vh = _viewbox_for(plate)
    # Make extra room at the bottom for the legend
    legend_height = vh * 0.18
    full_height = vh + legend_height
    transform_y = vy + vh + vy

    final_shape = realize_candidate(candidate, spec)

    minx, miny, maxx, maxy = plate.bounds
    plate_w = maxx - minx
    stroke_w = max(plate_w * 0.005, 0.15)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{vx:.4f} {vy:.4f} {vw:.4f} {full_height:.4f}" '
        'width="640" height="780">',
        # Background: clearly empty space (so voids are visibly empty)
        f'<rect x="{vx:.4f}" y="{vy:.4f}" width="{vw:.4f}" height="{vh:.4f}" '
        'fill="#fafafa" stroke="none" />',
        f'<g stroke-width="{stroke_w:.4f}" font-family="sans-serif">',
    ]

    # Plate outline as a faint reference (so the user sees the original envelope)
    parts.append(
        f'<path d="{_polygon_to_path(plate, transform_y)}" '
        'fill="none" stroke="#cccccc" stroke-dasharray="1.5,1.5" />'
    )

    # The MATERIAL — bold, solid, clearly the thing you print
    for d in _geom_to_paths(final_shape, transform_y):
        parts.append(
            f'<path d="{d}" fill="#3a4a6a" fill-rule="evenodd" '
            f'stroke="#1a2540" stroke-width="{stroke_w * 1.5:.4f}" />'
        )

    # Region overlays — outline-only so they don't obscure the material color
    for name, color, label in (
        ("fixed_mount", "#666666", "FIXED"),
        ("moving_platform", "#2a8a3a", "MOVING"),
        ("actuator_pad", "#d97706", "ACTUATOR"),
    ):
        r = region_polygon(spec, name)
        for d in _geom_to_paths(r, transform_y):
            parts.append(
                f'<path d="{d}" fill="none" stroke="{color}" '
                f'stroke-width="{stroke_w * 2:.4f}" stroke-dasharray="1,0.8" />'
            )
        cx, cy = r.centroid.x, r.centroid.y
        parts.append(
            f'<text x="{cx:.4f}" y="{transform_y - cy:.4f}" '
            f'fill="{color}" font-size="{plate_w * 0.025:.4f}" '
            'font-weight="bold" text-anchor="middle" dominant-baseline="middle" '
            'paint-order="stroke" stroke="#ffffff" stroke-width="0.3">'
            f'{label}</text>'
        )

    # Symmetry axis (if defined) — magenta dashed
    if spec.symmetry and spec.symmetry.mirror_axis == "y" and spec.symmetry.at_x is not None:
        x = spec.symmetry.at_x
        parts.append(
            f'<line x1="{x:.4f}" y1="{transform_y - miny:.4f}" '
            f'x2="{x:.4f}" y2="{transform_y - maxy:.4f}" '
            f'stroke="#cc44cc" stroke-dasharray="2,1.5" '
            f'stroke-width="{stroke_w:.4f}" />'
        )

    # Motion arrows on the moving platform — show which way the GA designed it to flex
    platform = region_polygon(spec, "moving_platform")
    pcx, pcy = platform.centroid.x, platform.centroid.y
    arrow_len = plate_w * 0.12
    if spec.motion.intended_dof == "x":
        # Bidirectional X arrow
        parts.append(_arrow_marker_def())
        parts.append(
            f'<line x1="{pcx - arrow_len:.4f}" y1="{transform_y - pcy:.4f}" '
            f'x2="{pcx + arrow_len:.4f}" y2="{transform_y - pcy:.4f}" '
            'stroke="#cc1f1f" stroke-width="0.7" '
            'marker-start="url(#arrL)" marker-end="url(#arrR)" />'
        )
        parts.append(
            f'<text x="{pcx:.4f}" y="{transform_y - pcy - arrow_len * 0.4:.4f}" '
            f'fill="#cc1f1f" font-size="{plate_w * 0.03:.4f}" font-weight="bold" '
            f'text-anchor="middle">±{spec.motion.target_stroke / 2:.2f} mm</text>'
        )
    elif spec.motion.intended_dof == "y":
        parts.append(_arrow_marker_def())
        parts.append(
            f'<line x1="{pcx:.4f}" y1="{transform_y - pcy - arrow_len:.4f}" '
            f'x2="{pcx:.4f}" y2="{transform_y - pcy + arrow_len:.4f}" '
            'stroke="#cc1f1f" stroke-width="0.7" '
            'marker-start="url(#arrL)" marker-end="url(#arrR)" />'
        )
        parts.append(
            f'<text x="{pcx + arrow_len * 0.5:.4f}" y="{transform_y - pcy:.4f}" '
            f'fill="#cc1f1f" font-size="{plate_w * 0.03:.4f}" font-weight="bold" '
            f'dominant-baseline="middle">±{spec.motion.target_stroke / 2:.2f} mm</text>'
        )

    parts.append("</g>")

    # Legend ----------------------------------------------------------
    legend_top = vy + vh + legend_height * 0.1
    legend_x = vx + vw * 0.04
    legend_pitch = legend_height / 4.5
    swatch_size = legend_pitch * 0.6
    fs = plate_w * 0.03

    def legend_row(i: int, swatch_svg: str, text: str) -> str:
        ly = legend_top + i * legend_pitch
        ty = ly + swatch_size * 0.65
        return swatch_svg.format(x=legend_x, y=ly, s=swatch_size) + (
            f'<text x="{legend_x + swatch_size * 1.6:.4f}" y="{ty:.4f}" '
            f'fill="#222" font-size="{fs:.4f}">{text}</text>'
        )

    parts.append(
        f'<g font-family="sans-serif">'
        + legend_row(
            0,
            '<rect x="{x}" y="{y}" width="{s}" height="{s}" fill="#3a4a6a" stroke="#1a2540" stroke-width="0.2"/>',
            "MATERIAL — print this (the STL is exactly this shape extruded)",
        )
        + legend_row(
            1,
            '<rect x="{x}" y="{y}" width="{s}" height="{s}" fill="#fafafa" stroke="#999" stroke-width="0.2"/>',
            "VOID — empty space (cuts and outside-plate)",
        )
        + legend_row(
            2,
            '<rect x="{x}" y="{y}" width="{s}" height="{s}" fill="none" stroke="#666" stroke-width="0.4" stroke-dasharray="0.6,0.4"/>'
            '<rect x="{x}" y="{y}" width="{s}" height="{s}" fill="none" stroke="#2a8a3a" stroke-width="0.4" stroke-dasharray="0.6,0.4" transform="translate(' + f'{swatch_size * 1.05:.4f}' + ',0)"/>'
            '<rect x="{x}" y="{y}" width="{s}" height="{s}" fill="none" stroke="#d97706" stroke-width="0.4" stroke-dasharray="0.6,0.4" transform="translate(' + f'{swatch_size * 2.1:.4f}' + ',0)"/>',
            "Annotated zones (NOT extra parts — they live inside the material above)",
        )
        + legend_row(
            3,
            f'<line x1="{{x}}" y1="{{y}} + {swatch_size / 2}" x2="{{x}}" y2="{{y}} + {swatch_size / 2}" '
            f'stroke="#cc44cc" stroke-dasharray="0.6,0.4" stroke-width="0.4"/>'
            f'<line x1="{{x}}" y1="{{y}}" x2="{{x}}" y2="{{y}}" stroke="#cc44cc" stroke-width="0"/>'
            '<line x1="{x}" x2="{x}" y1="{y}" y2="{y}" stroke="#cc44cc" stroke-width="0.4" stroke-dasharray="0.6,0.4" transform="translate(0,' + f'{swatch_size / 2:.4f})"/>',
            "Symmetry axis (cuts mirror across this; not a physical feature)",
        )
        + "</g>"
    )

    parts.append("</svg>")
    out.write_text("\n".join(parts))


def _arrow_marker_def() -> str:
    return (
        '<defs>'
        '<marker id="arrR" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#cc1f1f" />'
        '</marker>'
        '<marker id="arrL" viewBox="0 0 10 10" refX="1" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#cc1f1f" />'
        '</marker>'
        '</defs>'
    )
