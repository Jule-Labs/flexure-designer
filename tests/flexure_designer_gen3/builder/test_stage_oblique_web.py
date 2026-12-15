from itertools import pairwise
from math import dist

import numpy as np
import pytest
from shapely import LineString, box
from shapely.affinity import rotate, translate

from flexure_designer_gen3.builder import realized_mesh
from flexure_designer_gen3.builder.stage_layout import _Assembly

WEB_WIDTH = 0.18126344402833366
ANGLE = 50.19364744483815
OFFSET = (3.5500586367382385, 8.34816107223234)


def _assembly(angle, landing, *, shift=(0, 0), reverse=False):
    def world(shape):
        return translate(rotate(shape, angle, origin=(0, 0)), *OFFSET)

    half = landing / 2
    assembly = _Assembly(4)
    assembly.blocks["base"] = [world(box(-4, -half, 0, half))]
    assembly.blocks["seat"] = [world(translate(box(10, -half, 14, half), *shift))]
    ends = tuple(world(LineString([(0, 0), (10, 0)])).coords)
    owners = ("base", "seat")
    if reverse:
        ends = ends[::-1]
        owners = owners[::-1]
    assembly.bar(*ends, WEB_WIDTH, web=owners)
    return assembly, world


@pytest.mark.parametrize("angle", [12.4, -72.3, ANGLE])
@pytest.mark.parametrize("landing", [WEB_WIDTH, 3.0])
def test_oblique_web_has_full_thickness_and_clean_corners(angle, landing):
    assembly, world = _assembly(angle, landing, reverse=angle < 0)
    plate, bodies = assembly.shape(drives=())
    assert plate.is_valid
    assert not plate.interiors
    assert len(plate.exterior.coords) == (5 if landing == WEB_WIDTH else 13)
    assert plate.area == pytest.approx(sum(p.area for p in bodies.values()) + 10 * WEB_WIDTH)
    half = WEB_WIDTH / 2
    assert plate.buffer(1e-6).covers(world(box(0, -half, 10, half)))
    for x in (0.001, 5, 9.999):
        section = world(LineString([(x, -1), (x, 1)]))
        assert plate.intersection(section).length == pytest.approx(WEB_WIDTH, abs=3e-7)

    assert assembly.minimum == WEB_WIDTH
    assert len(assembly.elements) == 4
    assert all(e.family == "web" and e.area_mm2 == 4 * WEB_WIDTH for e in assembly.elements)
    assert [dist(a, b) for a, b in pairwise(assembly.nodes)] == pytest.approx([2.5] * 4)


@pytest.mark.parametrize("shift", [(0, 0.02), (0.001, 0), (-0.001, 0)])
def test_oblique_web_rejects_partial_detached_or_inset_landings(shift):
    assembly, _ = _assembly(ANGLE, WEB_WIDTH, shift=shift)
    with pytest.raises(ValueError, match="Web does not terminate at the intended face"):
        assembly.shape(drives=())


def test_oblique_web_rejects_unrelated_crossing_body():
    assembly, world = _assembly(ANGLE, 3)
    assembly.blocks["obstacle"] = [world(box(4, -0.5, 6, 0.5))]
    with pytest.raises(ValueError, match="Web crosses a different body"):
        assembly.shape(drives=())


@pytest.mark.parametrize(("across", "bulk"), [(4, 2.0), (7, 1.4)])
@pytest.mark.parametrize("landing", [WEB_WIDTH, 3.0])
def test_oblique_plate_mesh_covers_clean_outline(across, bulk, landing):
    assembly, _ = _assembly(ANGLE, landing)
    plate, _ = assembly.shape(drives=())
    points, conn = realized_mesh.graded_mesh(
        plate, realized_mesh.FlexureMeshSpec(elements_across=across, bulk_size_mm=bulk)
    )
    assert realized_mesh._MESH_NOTES["boundary_split"]
    a, b, c = np.moveaxis(points[conn[:, :3]], 1, 0)
    u, v = b - a, c - a
    areas = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) / 2
    assert np.all(areas > 0)
    assert areas.sum() == pytest.approx(plate.area)
