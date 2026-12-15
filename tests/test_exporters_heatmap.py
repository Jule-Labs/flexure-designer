"""Tests for the stress-heatmap renderer + AnalysisResult stress-field plumbing."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from flexure_designer.analysis import evaluate_candidate
from flexure_designer.exporters.heatmap_svg import (
    _viridis_rgb,
    render_candidate_with_stress_svg,
)
from flexure_designer.optimizer import seed_parallel_double_blade
from flexure_designer.spec import load_spec


EXAMPLE_SPEC = Path(__file__).resolve().parent.parent / "examples" / "toy-z-flexure.yaml"


@pytest.fixture(scope="module")
def spec_and_candidate():
    spec = load_spec(str(EXAMPLE_SPEC))
    cand = seed_parallel_double_blade(spec)
    return spec, cand


def test_stress_field_extracted_when_is_top_n(spec_and_candidate):
    spec, cand = spec_and_candidate
    result = evaluate_candidate(
        cand, spec, target_mesh_size=2.0, is_top_n=True
    )
    assert result.stress_field_mpa is not None
    assert result.triangle_indices is not None
    assert result.point_coords is not None
    # Per-triangle stress array length matches triangle count
    assert result.stress_field_mpa.shape == (result.triangle_indices.shape[0],)
    # All non-negative (von Mises is a magnitude)
    assert np.all(result.stress_field_mpa >= 0.0)
    # Triangle indices should reference valid points
    assert result.triangle_indices.shape[1] == 3
    assert int(result.triangle_indices.max()) < result.point_coords.shape[0]


def test_stress_field_not_extracted_when_normal_eval(spec_and_candidate):
    spec, cand = spec_and_candidate
    result = evaluate_candidate(
        cand, spec, target_mesh_size=2.0, is_top_n=False
    )
    assert result.stress_field_mpa is None
    assert result.triangle_indices is None
    assert result.point_coords is None
    # peak_stress_mpa should still be populated as before
    assert np.isfinite(result.peak_stress_mpa)


def test_render_heatmap_svg_writes_polygons(spec_and_candidate, tmp_path):
    spec, cand = spec_and_candidate
    # Synthetic 2-triangle mesh + uniform stress
    point_coords = np.array(
        [
            [0.0, 0.0],
            [10.0, 0.0],
            [10.0, 10.0],
            [0.0, 10.0],
        ],
        dtype=float,
    )
    triangle_indices = np.array(
        [
            [0, 1, 2],
            [0, 2, 3],
        ],
        dtype=np.int64,
    )
    stress_field_mpa = np.array([42.0, 42.0], dtype=float)

    out = tmp_path / "heatmap.svg"
    render_candidate_with_stress_svg(
        candidate=cand,
        spec=spec,
        stress_field_mpa=stress_field_mpa,
        triangle_indices=triangle_indices,
        point_coords=point_coords,
        output_path=out,
        max_stress_mpa=100.0,
    )
    assert out.exists()
    text = out.read_text()
    polygons = re.findall(r'<polygon[^>]*fill="rgb\(\d+,\d+,\d+\)"', text)
    assert len(polygons) >= 2
    # Sanity-check the colormap shim
    r0, g0, b0 = _viridis_rgb(0.0)
    r1, g1, b1 = _viridis_rgb(1.0)
    assert (r0, g0, b0) == (68, 1, 84)
    assert (r1, g1, b1) == (253, 231, 37)
