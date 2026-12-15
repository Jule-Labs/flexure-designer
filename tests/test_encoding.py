from pathlib import Path

from shapely.geometry import Polygon

from flexure_designer.encoding import (
    Candidate,
    Hole,
    Slot,
    apply_cuts,
    candidate_to_polygon,
    mirror_cuts,
)
from flexure_designer.geometry import plate_polygon
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_slot_to_polygon_area() -> None:
    s = Slot(center=(0.0, 0.0), length=10.0, width=2.0, angle_deg=0.0)
    poly = s.to_polygon()
    assert isinstance(poly, Polygon)
    # Capsule = rectangle body (L-W)xW + full circle at ends (radius W/2)
    # = (10-2)*2 + π*1² = 16 + π
    expected = (10 - 2) * 2 + 3.14159 * 1**2
    assert abs(poly.area - expected) < 0.05


def test_hole_to_polygon_area() -> None:
    h = Hole(center=(0.0, 0.0), radius=2.0)
    assert abs(h.to_polygon().area - 3.14159 * 4) < 0.01


def test_apply_cuts_subtracts_area() -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    plate = plate_polygon(spec)
    cand = Candidate(cuts=[Hole(center=(40.0, 40.0), radius=5.0)])
    result = apply_cuts(plate, cand.cuts)
    assert result.area < plate.area
    assert plate.area - result.area > 70  # ~78.5 (π·25)


def test_mirror_cuts_y_axis() -> None:
    cuts = [Slot(center=(60.0, 50.0), length=8.0, width=1.0, angle_deg=0.0)]
    mirrored = mirror_cuts(cuts, axis="y", at=40.0)
    assert len(mirrored) == 1
    # Reflected x: 40 - (60 - 40) = 20
    assert abs(mirrored[0].center[0] - 20.0) < 1e-9
    assert abs(mirrored[0].center[1] - 50.0) < 1e-9


def test_candidate_to_polygon_full_pipeline() -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    cand = Candidate(cuts=[Slot(center=(50.0, 40.0), length=20.0, width=1.0, angle_deg=0.0)])
    plate = plate_polygon(spec)
    poly = candidate_to_polygon(cand, plate, symmetry=spec.symmetry)
    assert poly.area < plate.area
    # With y-symmetry at x=40, mirrored slot at x=30 → both sides cut.
    # Capsule area = (L-W)*W + π*(W/2)² = 19*1 + π*0.25
    expected_total_cut_area = 2 * ((20 - 1) * 1 + 3.14159 * 0.5**2)
    assert abs((plate.area - poly.area) - expected_total_cut_area) < 1.0


def test_candidate_json_roundtrip(tmp_path):
    """Cuts must round-trip through JSON without loss."""
    cand = Candidate(
        cuts=[
            Slot(center=(50.0, 40.0), length=20.0, width=1.5, angle_deg=90.0),
            Hole(center=(40.0, 60.0), radius=2.5),
            Slot(center=(30.0, 25.0), length=12.5, width=0.8, angle_deg=15.5),
        ]
    )
    p = tmp_path / "cand.json"
    cand.to_json(p)
    loaded = Candidate.from_json(p)
    assert len(loaded.cuts) == 3
    assert isinstance(loaded.cuts[0], Slot)
    assert loaded.cuts[0].center == (50.0, 40.0)
    assert loaded.cuts[0].angle_deg == 90.0
    assert isinstance(loaded.cuts[1], Hole)
    assert loaded.cuts[1].radius == 2.5
    assert isinstance(loaded.cuts[2], Slot)
    assert loaded.cuts[2].angle_deg == 15.5
