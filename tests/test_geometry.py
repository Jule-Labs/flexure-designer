from pathlib import Path

from flexure_designer.geometry import (
    design_domain,
    fixed_hole_polygons,
    plate_polygon,
    region_polygon,
)
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_plate_polygon_area() -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    plate = plate_polygon(spec)
    assert plate.area == 80 * 80  # 80 x 80 mm


def test_design_domain_excludes_fixed_zones_and_holes() -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    domain = design_domain(spec)
    plate = plate_polygon(spec)
    # Domain must be inside plate, smaller than plate.
    assert plate.contains(domain.buffer(-1e-9))
    assert domain.area < plate.area
    # Domain must NOT contain any region/hole interior.
    for name in ("fixed_mount", "moving_platform", "actuator_pad"):
        r = region_polygon(spec, name)
        assert domain.intersection(r).area < 1e-6, f"{name} still in domain"
    for h in fixed_hole_polygons(spec):
        assert domain.intersection(h).area < 1e-6
    allowed = region_polygon(spec, "actuator_allowed_area")
    assert domain.contains(allowed.buffer(-1e-9))
