"""DXF exporter — writes plate outline + cut polygons as closed LWPolylines."""

from __future__ import annotations

from pathlib import Path

import ezdxf
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from flexure_designer.encoding import Candidate
from flexure_designer.geometry import realize_candidate
from flexure_designer.spec import Spec


def _add_polygon(msp, poly: Polygon) -> None:
    msp.add_lwpolyline(list(poly.exterior.coords), close=True)
    for interior in poly.interiors:
        msp.add_lwpolyline(list(interior.coords), close=True)


def _add_geom(msp, geom: BaseGeometry) -> None:
    if isinstance(geom, Polygon):
        _add_polygon(msp, geom)
    elif hasattr(geom, "geoms"):
        for g in geom.geoms:
            if isinstance(g, Polygon):
                _add_polygon(msp, g)


def export_candidate_dxf(candidate: Candidate, spec: Spec, out_path: Path | str) -> None:
    out = Path(out_path)
    final = realize_candidate(candidate, spec)
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    msp = doc.modelspace()
    _add_geom(msp, final)
    doc.saveas(out)
