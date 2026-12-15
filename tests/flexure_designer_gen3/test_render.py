"""Smoke tests for Gen 3 render module."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.render import render_architecture_png, render_density_png
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def test_render_architecture_png_smoke(tmp_path):
    candidate = build_composite_candidate("lever_then_compound")
    spec = wli_v0_spec()
    out = tmp_path / "arch.png"
    render_architecture_png(candidate, spec, out)
    assert out.exists()
    assert out.stat().st_size > 0
    img = Image.open(out)
    assert img.format == "PNG"


def test_render_density_png_smoke(tmp_path):
    spec = wli_v0_spec()
    nely, nelx = 80, 80
    rho = np.full((nely, nelx), 0.4)
    out = tmp_path / "density.png"
    render_density_png(rho, out)
    assert out.exists()
    assert out.stat().st_size > 0
    img = Image.open(out)
    assert img.format == "PNG"
