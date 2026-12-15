# src/flexure_designer_next/render.py
"""PIL-based density rendering for Gen 2.

`density_png`: 8-bit grayscale of the density field, with optional port and
mount overlays.
`binary_png`: thresholded (default 0.5) for visual binary check.

No matplotlib dependency. PNG y-axis flips relative to our (ej increasing up)
grid convention so output looks "right side up".
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw

from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import PrecisionStageProblem


def _to_rgb(rho: np.ndarray) -> np.ndarray:
    """Convert (nely, nelx) density → (nely, nelx, 3) uint8 grayscale RGB.
    Flips ej axis so rendered image has ej=0 at the bottom."""
    rho_clipped = np.clip(rho, 0.0, 1.0)
    gray = (rho_clipped * 255.0).astype(np.uint8)
    gray = gray[::-1, :]  # flip ej so output's row 0 = top of physical domain
    rgb = np.stack([gray, gray, gray], axis=2)
    return rgb


def _upscale(arr: np.ndarray, factor: int) -> np.ndarray:
    if factor == 1:
        return arr
    return np.repeat(np.repeat(arr, factor, axis=0), factor, axis=1)


def _draw_region_overlay(
    img: Image.Image,
    *,
    x_min: float,
    y_min: float,
    x_max: float,
    y_max: float,
    cell_size_mm: float,
    domain_h_mm: float,
    upscale: int,
    color: tuple[int, int, int, int],
) -> None:
    """Draw a translucent rectangle for a (mm-coordinates) region onto img.
    Flips y to match the rendered image."""
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    px_per_mm = upscale / cell_size_mm
    px_x0 = int(x_min * px_per_mm)
    px_x1 = int(x_max * px_per_mm)
    # PNG y is from top; physical y is from bottom
    px_y0 = int((domain_h_mm - y_max) * px_per_mm)
    px_y1 = int((domain_h_mm - y_min) * px_per_mm)
    draw.rectangle([px_x0, px_y0, px_x1 - 1, px_y1 - 1], outline=color, width=2)
    img.alpha_composite(overlay)


def density_png(
    rho: np.ndarray,
    out_path: Path,
    *,
    upscale: int = 4,
    problem: Optional[PrecisionStageProblem] = None,
    grid: Optional[Grid2D] = None,
) -> None:
    """Save density field as PNG. Optional port / mount overlays.

    `upscale` is integer pixel-per-cell repeat. Default 4 makes a 80×80 grid
    a 320×320 image — useful for visual inspection.
    """
    rgb = _to_rgb(rho)
    rgb_up = _upscale(rgb, upscale)
    img = Image.fromarray(rgb_up, mode="RGB").convert("RGBA")
    if problem is not None and grid is not None:
        # Mount = blue rect, ports = green rect outlines
        for region in problem.fixed_solid_regions:
            _draw_region_overlay(
                img,
                x_min=region.x_min_mm,
                y_min=region.y_min_mm,
                x_max=region.x_max_mm,
                y_max=region.y_max_mm,
                cell_size_mm=grid.cell_size_mm,
                domain_h_mm=problem.domain_height_mm,
                upscale=upscale,
                color=(0, 0, 255, 220),
            )
        _draw_region_overlay(
            img,
            x_min=problem.input_port.region.x_min_mm,
            y_min=problem.input_port.region.y_min_mm,
            x_max=problem.input_port.region.x_max_mm,
            y_max=problem.input_port.region.y_max_mm,
            cell_size_mm=grid.cell_size_mm,
            domain_h_mm=problem.domain_height_mm,
            upscale=upscale,
            color=(0, 255, 0, 220),
        )
    img.convert("RGB").save(out_path)


def binary_png(
    rho: np.ndarray,
    out_path: Path,
    *,
    threshold: float = 0.5,
    upscale: int = 4,
    problem: Optional[PrecisionStageProblem] = None,
    grid: Optional[Grid2D] = None,
) -> None:
    """Save thresholded binary density field as PNG."""
    binary = (rho >= threshold).astype(float)
    density_png(binary, out_path, upscale=upscale, problem=problem, grid=grid)
