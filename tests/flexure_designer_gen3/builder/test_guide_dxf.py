import io

import ezdxf
import pytest
from shapely.geometry import Polygon

from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes
from flexure_designer_gen3.builder.guide_dxf import read_plate


def test_nominal_roundtrip_asymmetric_hole():
    source = Polygon([(0, 0), (12, 0), (12, 9), (0, 9)], [[(2, 1), (5, 1), (4, 4), (2, 3)]])
    result = read_plate(geometry_to_dxf_bytes(source))
    assert result.area == pytest.approx(source.area)
    assert result.bounds == source.bounds
    assert list(result.interiors[0].coords)[:-1] == list(source.interiors[0].coords)[:-1]


def _dxf_bytes(doc):
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


@pytest.mark.parametrize("base", [(10, 0, 0), (0, -2, 0), (0, 0, 3)])
def test_rejects_shifted_insertion_base(base):
    source = Polygon([(0, 0), (12, 0), (0, 9)])
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(source).decode()))
    doc.header["$INSBASE"] = base
    with pytest.raises(ValueError, match="insertion base"):
        read_plate(_dxf_bytes(doc))


def test_omitted_insertion_base_keeps_model_origin():
    source = Polygon([(0, 0), (12, 0), (0, 9)])
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(source).decode()))
    del doc.header["$INSBASE"]
    assert read_plate(_dxf_bytes(doc)).equals(source)


def test_rejects_non_mm():
    doc = ezdxf.new(dxfversion="R2000", units=ezdxf.units.IN)
    doc.modelspace().add_lwpolyline(
        [(0, 0), (2, 0), (0, 2)], close=True, dxfattribs={"layer": "CUT"}
    )
    with pytest.raises(ValueError, match="millimetres"):
        read_plate(_dxf_bytes(doc))


def test_rejects_open_and_extra_entities():
    doc = ezdxf.new(dxfversion="R2000", units=ezdxf.units.MM)
    doc.modelspace().add_lwpolyline([(0, 0), (2, 0), (0, 2)], dxfattribs={"layer": "CUT"})
    with pytest.raises(ValueError, match="closed"):
        read_plate(_dxf_bytes(doc))
    doc.modelspace()[0].closed = True
    doc.modelspace().add_line((0, 0), (1, 1))
    with pytest.raises(ValueError, match="Only CUT"):
        read_plate(_dxf_bytes(doc))


def test_rejects_missing_drawing_units():
    doc = ezdxf.new(dxfversion="R2000", units=ezdxf.units.MM)
    doc.modelspace().add_lwpolyline(
        [(0, 0), (2, 0), (0, 2)], close=True, dxfattribs={"layer": "CUT"}
    )
    del doc.header["$INSUNITS"]
    with pytest.raises(ValueError, match="millimetres"):
        read_plate(_dxf_bytes(doc))


@pytest.mark.parametrize("hidden", ["off", "frozen", "opening"])
def test_rejects_hidden_cuts(hidden):
    plate = Polygon([(0, 0), (12, 0), (12, 9), (0, 9)], [[(2, 1), (5, 1), (4, 4), (2, 3)]])
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(plate).decode()))
    layer = doc.layers.get("CUT")
    if hidden == "off":
        layer.off()
    elif hidden == "frozen":
        layer.freeze()
    else:
        doc.modelspace()[1].dxf.invisible = 1

    with pytest.raises(ValueError, match="visible"):
        read_plate(_dxf_bytes(doc))


def test_locked_cut_layer_remains_visible():
    plate = Polygon([(0, 0), (12, 0), (12, 9), (0, 9)])
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(plate).decode()))
    doc.layers.get("CUT").lock()
    assert read_plate(_dxf_bytes(doc)).equals(plate)


@pytest.mark.parametrize("ring", ["exterior", "opening"])
def test_rejects_zero_length_cut_segments(ring):
    plate = Polygon([(0, 0), (12, 0), (12, 9), (0, 9)], [[(2, 1), (5, 1), (4, 4)]])
    doc = ezdxf.read(io.StringIO(geometry_to_dxf_bytes(plate).decode()))
    outer, opening = doc.modelspace()
    if ring == "exterior":
        outer.insert(1, outer[0])
    else:
        opening.append(opening[0])  # Already closed by the polyline flag.

    with pytest.raises(ValueError, match="zero-length"):
        read_plate(_dxf_bytes(doc))


def test_short_nonzero_edge_is_preserved():
    plate = Polygon([(0, 0), (1e-10, 0), (12, 0), (12, 9), (0, 9)])
    result = read_plate(geometry_to_dxf_bytes(plate))
    assert list(result.exterior.coords) == list(plate.exterior.coords)
