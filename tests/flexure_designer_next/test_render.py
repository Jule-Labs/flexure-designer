# tests/flexure_designer_next/test_render.py
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from flexure_designer_next.experiments import wli_z_stage_testbed
from flexure_designer_next.grid import Grid2D
from flexure_designer_next.render import binary_png, density_png


def test_density_png_writes_grayscale_with_correct_dims(tmp_path: Path) -> None:
    rho = np.array([[0.0, 0.5, 1.0], [0.25, 0.75, 0.1]])
    out = tmp_path / "density.png"
    density_png(rho, out)
    img = Image.open(out)
    assert img.mode in ("L", "RGB")
    # Image should be at least as large as the array; we may upscale for clarity.
    assert img.size[0] >= rho.shape[1]
    assert img.size[1] >= rho.shape[0]


def test_density_png_zero_gives_black_one_gives_white(tmp_path: Path) -> None:
    rho = np.array([[0.0, 1.0]])
    out = tmp_path / "bw.png"
    density_png(rho, out, upscale=1)
    img = np.array(Image.open(out).convert("L"))
    # PNG y-axis is top-down; our convention is rho[ej, ei] with ej increasing UP
    # (matching grid: ej=0 is bottom). render flips ej axis so output looks "right".
    # So rho[0, 0]=0 should be at the BOTTOM-left of the output: row 0 of img = top.
    assert img[-1, 0] < 5    # bottom-left pixel ≈ 0 (black)
    assert img[-1, 1] > 250  # bottom-right pixel ≈ 255 (white)


def test_binary_png_thresholds_at_half(tmp_path: Path) -> None:
    rho = np.array([[0.4, 0.6]])
    out = tmp_path / "bin.png"
    binary_png(rho, out, threshold=0.5, upscale=1)
    img = np.array(Image.open(out).convert("L"))
    assert img[-1, 0] == 0
    assert img[-1, 1] == 255


def test_density_png_with_port_overlay_runs(tmp_path: Path) -> None:
    """Smoke test: density_png accepts ports + grid kwargs without erroring.
    Visual correctness is not asserted — just confirms the API works."""
    problem = wli_z_stage_testbed()
    grid = Grid2D(80.0, 80.0, 2.0)
    rho = np.full((grid.nely, grid.nelx), 0.5)
    out = tmp_path / "with_ports.png"
    density_png(rho, out, problem=problem, grid=grid, upscale=4)
    img = Image.open(out)
    assert img.size[0] >= grid.nelx * 4
