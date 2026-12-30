"""DXF export checks for linear taper plates (#51)."""

from io import StringIO

import ezdxf
import numpy as np
import pytest
from shapely.geometry import Polygon

from flexure_designer_gen3.builder.taper_plate import taper_band_warnings, taper_plate_dxf
from flexure_designer_gen3.builder.variable_section import LinearTaperProfile


@pytest.mark.parametrize("start,end", [(1.2, 0.6), (0.6, 1.2), (0.6, 0.6)])
def test_cut_contours_preserve_exact_taper(start, end):
    data = taper_plate_dxf(LinearTaperProfile(20, start, end))
    doc = ezdxf.read(StringIO(data.decode()))
    assert doc.units == ezdxf.units.MM
    entities = list(doc.modelspace())
    assert len(entities) == 3
    assert all(e.dxftype() == "LWPOLYLINE" and e.closed and e.dxf.layer == "CUT" for e in entities)
    rings = [Polygon(e.get_points("xy")) for e in entities]
    lower, frame, upper = sorted(rings, key=lambda ring: ring.centroid.y)
    outer = max(start, end) / 2 + 2
    assert frame.bounds == pytest.approx((-5, -outer - 5, 25, outer + 5))
    assert lower.distance(upper) == pytest.approx(min(start, end))
    for sign, slot in ((1, upper), (-1, lower)):
        assert slot.equals(
            Polygon(
                [(0, sign * start / 2), (20, sign * end / 2), (20, sign * outer), (0, sign * outer)]
            )
        )


@pytest.mark.parametrize("start,end", [(0.599, 1.2), (1.2, 0.599)])
def test_thin_endpoint_controls_web_limit(start, end):
    profile = LinearTaperProfile(20, start, end)
    with pytest.raises(ValueError, match="blade thickness"):
        taper_plate_dxf(profile)
    assert taper_plate_dxf(profile, min_feature_mm=0.5)
    assert taper_plate_dxf(profile, process="wire_edm")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"slot_mm": 0.5},
        {"margin_mm": 0.5},
        {"min_slot_mm": 2.1},
        {"slot_mm": float("nan")},
        {"margin_mm": float("inf")},
        {"process": "fdm"},
    ],
)
def test_rejects_invalid_plate_dimensions_or_process(kwargs):
    with pytest.raises(ValueError):
        taper_plate_dxf(LinearTaperProfile(20, 1.0, 1.0), **kwargs)


def test_short_slot_must_also_meet_slot_floor():
    with pytest.raises(ValueError, match="slot length"):
        taper_plate_dxf(LinearTaperProfile(0.5, 1, 1))


@pytest.mark.parametrize("start,end,field", [
    (0.199, 1.2, "thickness_start_mm"),
    (1.2, 0.199, "thickness_end_mm"),
    (0.2, 2.001, "thickness_end_mm"),
])
def test_exact_endpoint_band_is_independent_of_process_floor(start, end, field):
    profile = LinearTaperProfile(20, start, end)
    (warning,) = taper_band_warnings(profile, "fixed_guided_blade")
    assert warning.startswith(field + "=")
    assert "[0.2, 2] mm" in warning
    assert taper_plate_dxf(profile, min_feature_mm=0.15)


def test_taper_reference_length_and_inclusive_limits():
    short = LinearTaperProfile(5, 0.2, 2)
    assert taper_band_warnings(short, "fixed_guided_blade") == ()
    (warning,) = taper_band_warnings(short, "fixed_fixed_blade")
    assert "length_mm=5" in warning and "[10, 160] mm" in warning
    with pytest.raises(ValueError, match="blade thickness"):
        taper_plate_dxf(short, process="laser")
    with pytest.raises(ValueError, match="reference"):
        taper_band_warnings(short, "lever")


@pytest.mark.parametrize("reference", ["fixed_guided_blade", "fixed_fixed_blade"])
@pytest.mark.parametrize("depth", [1.0, 20.0, np.int64(3), np.float32(3)])
def test_plate_depth_stock_limits_are_inclusive(reference, depth):
    profile = LinearTaperProfile(20, 0.6, 1.2)
    assert taper_band_warnings(
        profile, reference, out_of_plane_thickness_mm=depth
    ) == ()


@pytest.mark.parametrize("reference", ["fixed_guided_blade", "fixed_fixed_blade"])
@pytest.mark.parametrize("depth", [0.9, 20.1])
def test_out_of_stock_plate_depth_warns_after_endpoint_warnings(reference, depth):
    profile = LinearTaperProfile(20, 0.1, 0.1)
    warnings = taper_band_warnings(
        profile, reference, out_of_plane_thickness_mm=depth
    )

    assert [warning.split("=")[0] for warning in warnings] == [
        "thickness_start_mm", "thickness_end_mm", "out_of_plane_thickness_mm"
    ]
    assert warnings[:-1] == taper_band_warnings(profile, reference)
    assert "[1, 20] mm" in warnings[-1]


@pytest.mark.parametrize("reference", ["fixed_guided_blade", "fixed_fixed_blade"])
@pytest.mark.parametrize("depth", [0, -1, float("nan"), float("inf"), True, np.bool_(True)])
def test_invalid_plate_depth_is_rejected(reference, depth):
    with pytest.raises(ValueError):
        taper_band_warnings(
            LinearTaperProfile(20, 0.6, 1.2),
            reference,
            out_of_plane_thickness_mm=depth,
        )
