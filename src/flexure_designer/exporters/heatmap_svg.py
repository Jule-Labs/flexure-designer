"""Heatmap-overlay renderer that color-codes mesh elements by von Mises stress.

Renders the plate polygon as a base, then overlays each triangle as a
filled polygon coloured on a viridis colormap from 0 to max_stress_mpa
(auto-scaled to the field's max if not provided). Used to visualise where
stress concentrates in a flexure design.
"""
from pathlib import Path

import numpy as np

from flexure_designer.encoding import Candidate
from flexure_designer.spec import Spec


def _viridis_rgb(t: float) -> tuple[int, int, int]:
    """Tiny viridis colormap approximation (no matplotlib dep).

    Linear interpolation across 5 anchor points spanning the
    perceptually-uniform viridis path. Returns (r, g, b) ints 0-255.
    """
    anchors = [
        (0.0,  ( 68,   1,  84)),  # dark purple
        (0.25, ( 59,  82, 139)),  # blue
        (0.50, ( 33, 144, 141)),  # teal
        (0.75, ( 94, 201,  98)),  # green
        (1.0,  (253, 231,  37)),  # yellow
    ]
    t = max(0.0, min(1.0, t))
    for i in range(len(anchors) - 1):
        t0, c0 = anchors[i]
        t1, c1 = anchors[i + 1]
        if t <= t1:
            u = (t - t0) / (t1 - t0)
            r = int(c0[0] + u * (c1[0] - c0[0]))
            g = int(c0[1] + u * (c1[1] - c0[1]))
            b = int(c0[2] + u * (c1[2] - c0[2]))
            return r, g, b
    return anchors[-1][1]


def render_candidate_with_stress_svg(
    candidate: Candidate,
    spec: Spec,
    stress_field_mpa: np.ndarray,
    triangle_indices: np.ndarray,
    point_coords: np.ndarray,
    output_path: Path | str,
    max_stress_mpa: float | None = None,
) -> None:
    """Write an SVG of the design with per-triangle stress heatmap."""
    output_path = Path(output_path)
    if max_stress_mpa is None:
        max_stress_mpa = float(np.max(stress_field_mpa)) or 1.0

    # Plate bounds for SVG viewBox
    plate_outline = spec.plate.outline
    xs = [p[0] for p in plate_outline]
    ys = [p[1] for p in plate_outline]
    minx, miny = min(xs), min(ys)
    maxx, maxy = max(xs), max(ys)
    width = maxx - minx
    height = maxy - miny
    # Pixel size: target 800 px wide
    px = 800
    scale = px / width
    svg_h = int(height * scale)

    lines: list[str] = []
    lines.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{px}" height="{svg_h}" '
        f'viewBox="{minx} {-maxy} {width} {height}">'
    )
    # Note: SVG y-axis points DOWN; we negate y to flip mathematically.
    # Background: light grey for non-mesh area
    lines.append(
        f'<rect x="{minx}" y="{-maxy}" width="{width}" height="{height}" '
        f'fill="#e6e6e6"/>'
    )
    # One <polygon> per triangle, coloured by stress
    for tri_idx in range(len(triangle_indices)):
        t = triangle_indices[tri_idx]
        pts = point_coords[t]  # (3, 2)
        pts_str = " ".join(f"{p[0]},{-p[1]}" for p in pts)
        t_norm = float(stress_field_mpa[tri_idx]) / max_stress_mpa
        r, g, b = _viridis_rgb(t_norm)
        lines.append(
            f'<polygon points="{pts_str}" fill="rgb({r},{g},{b})" '
            f'stroke="none"/>'
        )
    # Legend: simple text in the corner showing the scale
    lines.append(
        f'<text x="{minx + 1}" y="{-maxy + 4}" font-family="sans-serif" '
        f'font-size="2" fill="#000">0 - {max_stress_mpa:.1f} MPa (viridis)</text>'
    )
    lines.append("</svg>")
    output_path.write_text("\n".join(lines))
