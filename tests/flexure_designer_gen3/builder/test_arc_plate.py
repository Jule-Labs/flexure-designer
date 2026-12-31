"""Manufacturing plate DXF around a circular arc blade."""

import math
from io import StringIO

import ezdxf
import numpy as np
import pytest
from ezdxf import bbox

from flexure_designer_gen3.builder.arc_blade import ArcBlade
from flexure_designer_gen3.builder.arc_plate import arc_plate_dxf


def _read(blade, **kwargs):
    data = arc_plate_dxf(blade, **kwargs)
    return ezdxf.read(StringIO(data.decode()))


def _bounds(entities):
    ext = bbox.extents(entities)
    return (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)


@pytest.mark.parametrize("sweep", [60, -60, 120, -120, 180, -180])
def test_plate_has_mm_frame_and_two_native_arc_slots(sweep):
    blade = ArcBlade(20, sweep, 0.8)
    doc = _read(blade, slot_mm=2.0, margin_mm=5.0)
    assert doc.header["$INSUNITS"] == ezdxf.units.MM
    entities = list(doc.modelspace())
    assert len(entities) == 3
    assert all(e.dxftype() == "LWPOLYLINE" and e.closed and e.dxf.layer == "CUT" for e in entities)

    frame = next(e for e in entities if all(abs(v[2]) < 1e-12 for v in e.get_points("xyb")))
    slots = [e for e in entities if e is not frame]
    assert len(frame) == 4
    arc_pairs = []
    center = (0, math.copysign(blade.radius_mm, sweep))
    for slot in slots:
        virtual = list(slot.virtual_entities())
        arcs = [e for e in virtual if e.dxftype() == "ARC"]
        assert len(arcs) == 2
        ends = [e for e in virtual if e.dxftype() == "LINE"]
        assert len(ends) == 2
        assert all(e.dxf.start.distance(e.dxf.end) == pytest.approx(2) for e in ends)
        assert all(tuple(a.dxf.center)[:2] == pytest.approx(center) for a in arcs)
        for arc in arcs:
            span = (arc.dxf.end_angle - arc.dxf.start_angle) % 360
            assert span == pytest.approx(abs(sweep))
            mid_angle = math.radians(arc.dxf.start_angle + span / 2)
            assert math.cos(mid_angle) == pytest.approx(math.sin(math.radians(abs(sweep) / 2)))
        radii = sorted(a.dxf.radius for a in arcs)
        assert radii[1] - radii[0] == pytest.approx(2.0)
        arc_pairs.append(radii)

    inner, outer = sorted(arc_pairs)
    assert inner == pytest.approx((17.6, 19.6))
    assert outer == pytest.approx((20.4, 22.4))
    # Independent extrema of x = r sin(theta), y = 20 - r cos(theta).
    angle = math.radians(abs(sweep))
    right = 22.4 * math.sin(min(angle, math.pi / 2))
    top = 20 - (17.6 if abs(sweep) < 90 else 22.4) * math.cos(angle)
    low, high = (-2.4, top) if sweep > 0 else (-top, 2.4)
    assert _bounds([frame]) == pytest.approx((-5, low - 5, right + 5, high + 5))


@pytest.mark.parametrize(
    "blade,kwargs,message",
    [
        (ArcBlade(2, 90, 0.8), {}, "inner radius"),
        (ArcBlade(3, 10, 0.8), {}, "slot length"),
        (ArcBlade(20, 90, 0.8), {"slot_mm": 0.5}, "slot width"),
        (ArcBlade(20, 90, 0.8), {"margin_mm": 0.5}, "margin"),
        (ArcBlade(20, 90, 0.2), {"min_feature_mm": 0.3}, "blade thickness"),
        (ArcBlade(20, 90, 0.8), {"slot_mm": float("nan")}, "slot width"),
        (ArcBlade(20, 90, 0.8), {"margin_mm": 1e308}, "represent"),
    ],
)
def test_plate_refuses_invalid_dimensions(blade, kwargs, message):
    with pytest.raises(ValueError, match=message):
        arc_plate_dxf(blade, **kwargs)


def test_plate_applies_custom_process_limits():
    blade = ArcBlade(20, 90, 0.2)
    doc = _read(blade, slot_mm=0.2, margin_mm=0.2, min_feature_mm=0.1, min_slot_mm=0.1)
    assert len(list(doc.modelspace())) == 3


@pytest.mark.parametrize("process", ["fdm", "waterjet", "LASER", ""])
def test_plate_refuses_unsupported_process(process):
    with pytest.raises(ValueError):
        arc_plate_dxf(ArcBlade(20, 90, 0.8), process=process)


def test_wire_edm_accepts_web_and_slot_at_process_floor():
    doc = _read(ArcBlade(20, 90, 0.35), process="wire_edm", slot_mm=0.35, margin_mm=0.35)
    assert len(doc.modelspace()) == 3


def test_plate_accepts_numpy_real_dimensions_and_overrides():
    doc = _read(
        ArcBlade(20, 90, np.float64(0.8)),
        slot_mm=np.float64(2.0),
        margin_mm=np.float64(5.0),
        min_feature_mm=np.float64(0.6),
        min_slot_mm=np.float64(0.6),
    )
    assert len(list(doc.modelspace())) == 3


@pytest.mark.parametrize(
    "blade,kwargs",
    [
        (ArcBlade(20, 90, 0.8), {"slot_mm": True}),
        (ArcBlade(20, 90, 0.8), {"margin_mm": False}),
        (ArcBlade(20, 90, True), {}),
    ],
)
def test_plate_rejects_boolean_dimensions(blade, kwargs):
    with pytest.raises(ValueError):
        arc_plate_dxf(blade, **kwargs)
