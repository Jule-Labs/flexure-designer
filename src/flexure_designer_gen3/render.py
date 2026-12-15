"""PIL-based rendering for Gen 3 candidates.

No matplotlib dependency.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from flexure_designer_gen3.compiler import _allocate_body_region
from flexure_designer_gen3.spec import FlexureProblemSpec

# color per flexure family (RGB)
_FAMILY_COLORS: dict[str, tuple[int, int, int]] = {
    "lever": (220, 50, 50),
    "compound_parallelogram": (50, 180, 50),
    "parallel_blade": (0, 200, 220),
    "folded_beam": (200, 0, 200),
    "bridge": (220, 130, 0),
    "double_compound": (140, 0, 220),
}
_DEFAULT_COLOR = (40, 40, 40)


def _mm_to_px(val_mm: float, px_per_mm: float) -> int:
    return int(val_mm * px_per_mm)


def _flip_y(y_px: int, img_h: int) -> int:
    """Flip y so physical y=0 is at bottom of image."""
    return img_h - 1 - y_px


def render_architecture_png(
    candidate,
    spec: FlexureProblemSpec,
    out_path: Path,
    *,
    upscale: int = 4,
) -> None:
    """Render a schematic of the architecture candidate as a PNG.

    Draws domain rectangle, mount band(s), passive bodies as labeled
    rectangles, and flexure edges as colored connectors.
    """
    px_per_mm = upscale
    img_w = _mm_to_px(spec.domain_width_mm, px_per_mm)
    img_h = _mm_to_px(spec.domain_height_mm, px_per_mm)

    img = Image.new("RGB", (img_w, img_h), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Domain border
    draw.rectangle([0, 0, img_w - 1, img_h - 1], outline=(200, 200, 200), width=1)

    # Allocate regions for all bodies
    regions_by_body: dict = {}
    for body in candidate.bodies:
        try:
            regions_by_body[body.name] = _allocate_body_region(body, spec)
        except Exception:
            pass

    def region_to_box(r):
        x0 = _mm_to_px(r.x0, px_per_mm)
        y0 = _flip_y(_mm_to_px(r.y1, px_per_mm), img_h)
        x1 = _mm_to_px(r.x1, px_per_mm)
        y1 = _flip_y(_mm_to_px(r.y0, px_per_mm), img_h)
        return (x0, y0, x1, y1)

    def body_centroid_px(name):
        r = regions_by_body[name]
        cx_mm = (r.x0 + r.x1) / 2.0
        cy_mm = (r.y0 + r.y1) / 2.0
        cx = _mm_to_px(cx_mm, px_per_mm)
        cy = _flip_y(_mm_to_px(cy_mm, px_per_mm), img_h)
        return (cx, cy)

    # Draw mounts as blue filled rectangles
    for mount_region in spec.mounts:
        bx = (
            _mm_to_px(mount_region.x0, px_per_mm),
            _flip_y(_mm_to_px(mount_region.y1, px_per_mm), img_h),
            _mm_to_px(mount_region.x1, px_per_mm),
            _flip_y(_mm_to_px(mount_region.y0, px_per_mm), img_h),
        )
        draw.rectangle(bx, fill=(100, 149, 237), outline=(0, 0, 180), width=2)

    # Draw passive bodies as gray rectangles with label
    for body in candidate.bodies:
        if body.role == "mount":
            continue
        if body.name not in regions_by_body:
            continue
        r = regions_by_body[body.name]
        bx = region_to_box(r)
        draw.rectangle(bx, fill=(180, 180, 180), outline=(80, 80, 80), width=2)
        # Label at centroid
        cx, cy = body_centroid_px(body.name)
        draw.text((cx, cy), body.name, fill=(20, 20, 20), anchor="mm")

    # Collect families present
    families_present: list[str] = []
    for edge in candidate.flexures:
        if edge.family not in families_present:
            families_present.append(edge.family)

    # Draw flexure edges as colored lines between body centroids
    for edge in candidate.flexures:
        color = _FAMILY_COLORS.get(edge.family, _DEFAULT_COLOR)
        if edge.source not in regions_by_body or edge.target not in regions_by_body:
            continue
        src_pt = body_centroid_px(edge.source)
        dst_pt = body_centroid_px(edge.target)
        draw.line([src_pt, dst_pt], fill=color, width=3)
        # Small circle at endpoints
        r = 4
        for pt in (src_pt, dst_pt):
            draw.ellipse([pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r], fill=color)

    # Legend at top-left
    legend_x, legend_y = 4, 4
    for fam in families_present:
        color = _FAMILY_COLORS.get(fam, _DEFAULT_COLOR)
        draw.rectangle([legend_x, legend_y, legend_x + 14, legend_y + 10], fill=color)
        draw.text((legend_x + 18, legend_y), fam, fill=(0, 0, 0))
        legend_y += 14

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def render_density_png(
    rho: np.ndarray,
    out_path: Path,
    *,
    upscale: int = 4,
    multi_port_problem=None,
    grid=None,
) -> None:
    """Render density field as PNG with optional MultiPortProblem region overlays."""
    rho_clipped = np.clip(rho, 0.0, 1.0)
    gray = (rho_clipped * 255.0).astype(np.uint8)
    gray = gray[::-1, :]  # flip ej axis
    if upscale != 1:
        gray = np.repeat(np.repeat(gray, upscale, axis=0), upscale, axis=1)
    rgb = np.stack([gray, gray, gray], axis=2)
    img = Image.fromarray(rgb, mode="RGB").convert("RGBA")

    if multi_port_problem is not None and grid is not None:
        cell_mm = grid.cell_size_mm
        domain_h = multi_port_problem.domain_height_mm

        def draw_outline(region, color):
            px_per_mm = upscale / cell_mm
            x0 = int(region.x_min_mm * px_per_mm)
            x1 = int(region.x_max_mm * px_per_mm)
            y0 = int((domain_h - region.y_max_mm) * px_per_mm)
            y1 = int((domain_h - region.y_min_mm) * px_per_mm)
            overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
            odraw = ImageDraw.Draw(overlay)
            odraw.rectangle([x0, y0, x1 - 1, y1 - 1], outline=color, width=2)
            img.alpha_composite(overlay)

        for r in multi_port_problem.fixed_solid_regions:
            draw_outline(r, (0, 0, 255, 220))
        for r in getattr(multi_port_problem, "fixed_void_regions", ()):
            draw_outline(r, (255, 0, 0, 180))
        for r in getattr(multi_port_problem, "passive_solid_regions", ()):
            draw_outline(r, (128, 128, 128, 180))
        for port in getattr(multi_port_problem, "ports", ()):
            draw_outline(port.region, (0, 255, 0, 220))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path)


def render_density_binary_png(
    rho: np.ndarray,
    out_path: Path,
    *,
    threshold: float = 0.5,
    upscale: int = 4,
    multi_port_problem=None,
    grid=None,
) -> None:
    """Render thresholded binary density as PNG."""
    binary = (rho >= threshold).astype(float)
    render_density_png(binary, out_path, upscale=upscale,
                       multi_port_problem=multi_port_problem, grid=grid)
