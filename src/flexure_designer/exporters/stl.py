"""STL exporter — extrudes the candidate's 2D shape to the plate thickness."""

from __future__ import annotations

from pathlib import Path

import trimesh
from shapely.geometry import Polygon

from flexure_designer.encoding import Candidate
from flexure_designer.geometry import realize_candidate
from flexure_designer.spec import Spec


def _polygon_to_mesh(poly: Polygon, height: float) -> trimesh.Trimesh:
    """Triangulate a 2D polygon and extrude it linearly to `height`."""
    if poly.is_empty:
        return trimesh.Trimesh()
    return trimesh.creation.extrude_polygon(poly, height)


def export_candidate_stl(candidate: Candidate, spec: Spec, out_path: Path | str) -> None:
    out = Path(out_path)
    final_shape = realize_candidate(candidate, spec)
    mesh = _polygon_to_mesh(final_shape, spec.plate.thickness)
    mesh.export(out)
