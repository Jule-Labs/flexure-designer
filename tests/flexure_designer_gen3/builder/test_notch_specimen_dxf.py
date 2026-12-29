"""Readback checks for analytic elliptical notch specimen DXF outlines."""

import math
from io import StringIO

import ezdxf
import pytest
from shapely.geometry import LineString, Polygon

from flexure_designer_gen3.builder.notch_plate_check import elliptical_specimen_polygon
from flexure_designer_gen3.builder.notch_specimen_dxf import notch_specimen_dxf
from flexure_designer_gen3.builder.variable_section import EllipticalNotchProfile


@pytest.mark.parametrize("a", [1.5, 3, 6])
def test_notch_specimen_dxf_readback_matches_analytic_outline(a):
    profile = EllipticalNotchProfile(a, 3, 1)
    doc = ezdxf.read(StringIO(notch_specimen_dxf(profile, block_mm=7).decode("utf-8")))
    assert doc.header["$INSUNITS"] == ezdxf.units.MM

    entities = list(doc.modelspace())
    assert len(entities) == 8
    assert all(entity.dxf.layer == "CUT" for entity in entities)
    assert sum(entity.dxftype() == "LINE" for entity in entities) == 6
    assert sum(entity.dxftype() == "ELLIPSE" for entity in entities) == 2

    # DXF entity order is the clockwise cut path, including the closing join.
    outline = []
    for entity in entities:
        if entity.dxftype() == "LINE":
            vertices = (entity.dxf.start, entity.dxf.end)
        else:
            vertices = entity.flattening(1e-5)
        part = [(v.x, v.y) for v in vertices]
        if outline:
            assert part[0] == pytest.approx(outline[-1], abs=1e-9)
        outline.extend(part if not outline else part[1:])
    assert outline[-1] == pytest.approx(outline[0], abs=1e-9)
    blank = Polygon(outline[:-1])
    assert blank.is_valid and not blank.exterior.is_ccw
    plate_blank = elliptical_specimen_polygon(profile, block_mm=7)
    # The plate helper facets each circular quadrant into 256 segments. At the
    # largest axial scale (a=6, b=3), its maximum sagitta is about 2.9e-5 mm;
    # the DXF readback adds at most the 1e-5 mm ellipse flattening tolerance.
    assert blank.boundary.hausdorff_distance(plate_blank.boundary) <= 5e-5
    assert blank.area == pytest.approx(7 * (2 * a + 14) - math.pi * a * 3, rel=1e-5)
    assert blank.bounds == pytest.approx((-7, -3.5, 2 * a + 7, 3.5))
    for x in (0, a / 2, a, 2 * a):
        cut = blank.intersection(LineString([(x, -4), (x, 4)]))
        assert cut.length == pytest.approx(profile.thickness_at(x), abs=5e-5)


@pytest.mark.parametrize("block", [0, -1, True, math.nan, math.inf, 1e-30])
def test_invalid_or_collapsed_block(block):
    with pytest.raises(ValueError):
        notch_specimen_dxf(EllipticalNotchProfile(6, 3, 1), block_mm=block)


@pytest.mark.parametrize("radii", [(1e-12, 3), (6, 1e-12), (1e308, 1e308)])
def test_unrepresentable_dimensions(radii):
    with pytest.raises(ValueError, match="DXF"):
        notch_specimen_dxf(EllipticalNotchProfile(*radii, 1), block_mm=7)
