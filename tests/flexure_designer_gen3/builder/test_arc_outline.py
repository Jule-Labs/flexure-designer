"""DXF outline topology for circular arc blades."""

import math
from io import StringIO

import ezdxf
import pytest

from flexure_designer_gen3.builder.arc_blade import ArcBlade


@pytest.mark.parametrize("sweep", [90, -90, 180, -180, 7.5, -12.0])
def test_outline_is_closed_mm_cut_band_with_two_offset_arcs(sweep):
    doc = ezdxf.read(StringIO(ArcBlade(20, sweep, 0.4).outline_dxf_bytes().decode()))
    assert doc.header["$INSUNITS"] == ezdxf.units.MM
    entities = list(doc.modelspace())
    assert len(entities) == 1
    (outline,) = entities
    assert outline.dxftype() == "LWPOLYLINE"
    assert outline.closed
    assert outline.dxf.layer == "CUT"

    virtual = list(outline.virtual_entities())
    arcs = [entity for entity in virtual if entity.dxftype() == "ARC"]
    lines = [entity for entity in virtual if entity.dxftype() == "LINE"]
    assert len(arcs) == 2
    assert len(lines) == 2

    expected_center = (0, 20 if sweep > 0 else -20)
    for arc, radius in zip(sorted(arcs, key=lambda a: a.dxf.radius), [19.8, 20.2], strict=True):
        assert tuple(arc.dxf.center)[:2] == pytest.approx(expected_center)
        assert arc.dxf.radius == pytest.approx(radius)
        span = (arc.dxf.end_angle - arc.dxf.start_angle) % 360
        assert span == pytest.approx(abs(sweep))

    # Check the two face midpoints against the analytic centreline ends.
    angle = math.radians(abs(sweep))
    tip = (20 * math.sin(angle), expected_center[1] * (1 - math.cos(angle)))
    faces = sorted(lines, key=lambda line: abs(line.dxf.start.y + line.dxf.end.y))
    for face, expected in zip(faces, [(0, 0), tip], strict=True):
        a, b = face.dxf.start, face.dxf.end
        assert a.distance(b) == pytest.approx(0.4)
        assert tuple((a + b) / 2)[:2] == pytest.approx(expected)


@pytest.mark.parametrize("blade", [ArcBlade(1e308, 180, 1e307), ArcBlade(20, 5e-324, 0.4)])
def test_unrepresentable_outline_is_rejected(blade):
    with pytest.raises(ValueError, match="DXF outline"):
        blade.outline_dxf_bytes()
