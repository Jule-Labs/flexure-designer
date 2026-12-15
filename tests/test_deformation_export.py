"""Tests for the drag-to-deform export pipeline.

Covers:
- ``AnalysisResult.displacement_field`` is populated when ``is_top_n=True`` and
  is omitted otherwise (parity with the stress-field plumbing in Item 2).
- Anchor (clamped) nodes have exactly zero displacement.
- The CLI helper ``_write_deformation_json`` round-trips its payload through
  JSON without losing array shapes.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from flexure_designer.analysis import evaluate_candidate
from flexure_designer.cli import _write_deformation_json
from flexure_designer.optimizer import seed_parallel_double_blade
from flexure_designer.spec import load_spec


EXAMPLE_SPEC = Path(__file__).resolve().parent.parent / "examples" / "toy-z-flexure.yaml"


@pytest.fixture(scope="module")
def spec_and_candidate():
    spec = load_spec(str(EXAMPLE_SPEC))
    cand = seed_parallel_double_blade(spec)
    return spec, cand


def test_displacement_field_extracted_top_n(spec_and_candidate):
    spec, cand = spec_and_candidate
    result = evaluate_candidate(cand, spec, target_mesh_size=2.0, is_top_n=True)
    assert result.displacement_field is not None
    assert result.point_coords is not None
    # Shape: (N, 2)
    assert result.displacement_field.shape == (result.point_coords.shape[0], 2)
    # Field cannot be all zeros — the FEA solve under unit force must move
    # something.
    mag2 = np.sum(result.displacement_field ** 2, axis=1)
    assert mag2.max() > 0.0
    # Finite values everywhere.
    assert np.all(np.isfinite(result.displacement_field))


def test_displacement_field_not_extracted_normal_eval(spec_and_candidate):
    spec, cand = spec_and_candidate
    result = evaluate_candidate(cand, spec, target_mesh_size=2.0, is_top_n=False)
    assert result.displacement_field is None


def test_displacement_field_zero_at_anchor(spec_and_candidate):
    """Nodes inside the fixed_mount region are clamped — the FEA solve writes
    zero into those DOFs, so the displacement-field rows for those nodes must
    be exactly zero.

    We use the same polygon-containment selection the FEA solver uses, so the
    test mirrors the actual clamping decision (rather than a y-zone proxy).
    """
    from flexure_designer.analysis import _nodes_in_region
    from flexure_designer.geometry import region_polygon

    spec, cand = spec_and_candidate
    result = evaluate_candidate(cand, spec, target_mesh_size=2.0, is_top_n=True)
    assert result.point_coords is not None
    assert result.displacement_field is not None

    fixed_poly = region_polygon(spec, "fixed_mount")
    anchor_idx = _nodes_in_region(
        result.point_coords, fixed_poly, float(spec.fab.min_web_thickness)
    )
    # At least one anchor node should exist on a 2 mm mesh.
    assert anchor_idx.size > 0
    anchor_disp = result.displacement_field[anchor_idx]
    # Strict zero (the FEA initialises u with np.zeros and only writes free DOFs).
    assert np.all(anchor_disp == 0.0)


def test_deformation_json_round_trip(spec_and_candidate, tmp_path):
    spec, cand = spec_and_candidate
    out = tmp_path / "deformation.json"
    _write_deformation_json(cand, spec, mesh_size=2.0, out_path=out)
    assert out.exists()

    data = json.loads(out.read_text())
    # Required keys
    for key in (
        "point_coords",
        "triangle_indices",
        "displacement_field",
        "stress_field_mpa",
        "unit_force_n",
        "actuator_dof",
        "intended_dof",
        "plate_outline",
    ):
        assert key in data, f"missing {key}"

    points = np.array(data["point_coords"])
    tris = np.array(data["triangle_indices"])
    disp = np.array(data["displacement_field"])
    stress = np.array(data["stress_field_mpa"])
    assert points.shape[1] == 2
    assert tris.shape[1] == 3
    assert disp.shape == points.shape
    assert stress.shape[0] == tris.shape[0]
    # Sanity on metadata
    assert data["actuator_dof"] in ("x", "y", "theta_z")
    assert data["intended_dof"] in ("x", "y", "theta_z")
    assert data["unit_force_n"] > 0
    assert len(data["plate_outline"]) >= 3
