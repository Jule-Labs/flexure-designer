"""The browser build's mesher (web/py/flexure_web/mesher.py) against gmsh and theory.

The browser build replaces gmsh at runtime only; these tests run on the desktop
install, where both meshers are available.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web" / "py"))

from flexure_web import mesher  # noqa: E402

from flexure_designer import analysis  # noqa: E402
from flexure_designer_gen3.builder import realized_mesh as rm  # noqa: E402


def _plate_with_slot_and_hole():
    outer = box(0, 0, 30, 12)
    # Two slots leave a 0.8 mm strip (y 5.2 to 6.0) between them.
    slots = box(4, 4.0, 26, 5.2).union(box(4, 6.0, 26, 7.2))
    return outer.difference(slots).difference(Point(27.5, 9.5).buffer(1.2, 16))


def _edges(conn):
    tri = conn[:, :3]
    return np.unique(np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]),
                             axis=1), axis=0)


@pytest.mark.parametrize("size", [0.25, 0.5, 1.0])
def test_uniform_mesh_covers_the_polygon_and_conforms_to_its_outline(size):
    polygon = _plate_with_slot_and_hole()
    points, tris = mesher.mesh_polygon(polygon, size)
    assert points.shape[1] == 2 and tris.shape[1] == 3 and tris.dtype == np.int64
    p = points[tris]
    signed = 0.5 * ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                    - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
    assert np.all(signed > 0)  # counter-clockwise, no degenerate triangles
    assert signed.sum() == pytest.approx(polygon.area, rel=1e-9)
    # Every node lies in the closed polygon; no triangle crosses the outline.
    assert np.all(shapely.distance(polygon, shapely.points(points)) < 1e-9)
    centroids = p.mean(axis=1)
    assert np.all(shapely.contains_xy(polygon, centroids[:, 0], centroids[:, 1]))
    lengths = np.hypot(*(points[_edges(tris)[:, 0]] - points[_edges(tris)[:, 1]]).T)
    assert lengths.max() <= 1.5 * size
    # Conformity may split the 0.8 mm ligaments' outline below the size; no slivers.
    assert lengths.min() >= 0.1 * size


def test_keystone_compliance_matches_gmsh():
    """The double-blade keystone of tests/test_analysis.py, at its 0.3 mm mesh."""
    pytest.importorskip("gmsh")
    polygon = analysis.parallel_double_blade_polygon(
        L=40.0, w=1.0, blade_spacing=30.0, anchor_height=8.0, platform_height=8.0)
    material = analysis.PlaneStressMaterial(young_modulus_gpa=2.0, poisson_ratio=0.41,
                                            thickness=5.0)

    def compliance(mesh):
        points, tris = mesh(polygon, 0.3)
        return analysis._solve_plane_stress_full(
            polygon=polygon, material=material, anchor_y_max=8.0, load_y_min=48.0,
            load_direction=(1.0, 0.0), points=points, triangles=tris)["compliance"]

    gmsh_c = compliance(analysis._mesh_polygon_with_gmsh)
    web_c = compliance(mesher.mesh_polygon)
    assert web_c == pytest.approx(gmsh_c, rel=0.03)


@pytest.mark.parametrize("order", [1, 2])
def test_graded_mesh_has_the_gmsh_layout(order):
    polygon = _plate_with_slot_and_hole()
    spec = rm.FlexureMeshSpec(elements_across=4.0, element_order=order, bulk_size_mm=1.5,
                              min_size_mm=0.05)
    points, conn = mesher.graded_mesh_once(polygon, spec)
    assert conn.shape[1] == (3 if order == 1 else 6)
    if order == 2:  # mid-edge nodes of (0-1), (1-2), (2-0), on the straight edges
        for k, (a, b) in enumerate([(0, 1), (1, 2), (2, 0)]):
            mid = 0.5 * (points[conn[:, a]] + points[conn[:, b]])
            assert np.allclose(points[conn[:, 3 + k]], mid)
    p = points[conn[:, :3]]
    area = 0.5 * ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
                  - (p[:, 2, 0] - p[:, 0, 0]) * (p[:, 1, 1] - p[:, 0, 1]))
    assert np.all(area > 0) and area.sum() == pytest.approx(polygon.area, rel=1e-9)
    edges = _edges(conn)
    # Refinement keeps new points 0.75 of the size floor (min_size_mm) from others.
    lengths = np.hypot(*(points[edges[:, 0]] - points[edges[:, 1]]).T)
    assert lengths.min() >= 0.74 * 0.05 and lengths.max() <= 1.0 * 1.5 + 1e-9
    # The 0.8 mm strip gets about the requested elements across (0.8 / 4 = 0.2 mm).
    near = p.mean(axis=1)
    ligament = (near[:, 1] > 5.2) & (near[:, 1] < 6.0) & (near[:, 0] > 8) & (near[:, 0] < 22)
    assert ligament.sum() > 100
    longest = np.hypot(*(np.roll(p, -1, axis=1) - p).reshape(-1, 2).T).reshape(-1, 3).max(1)
    assert np.median(longest[ligament]) < 0.3


def test_quadratic_cantilever_matches_timoshenko():
    """As tests/flexure_designer_gen3/builder/test_realized_mesh.py, with this mesher."""
    t, length = 0.4, 4.0
    spec = rm.FlexureMeshSpec(elements_across=2.0, element_order=2, bulk_size_mm=t,
                              min_size_mm=t / 64)
    points, conn = mesher.graded_mesh_once(box(0.0, 0.0, length, t), spec)
    material = analysis.PlaneStressMaterial(200.0, 0.3, 3.0)
    K = rm.assemble_stiffness(points, conn, material.D, material.thickness)
    fixed = np.nonzero(points[:, 0] < 1e-9)[0]
    loaded = np.nonzero(points[:, 0] > length - 1e-9)[0]
    w = np.zeros(len(points))
    w[loaded] = 1.0 / len(loaded)
    u = rm._Factor(K, fixed).solve(w, (0.0, 1.0))
    inertia = 3.0 * t**3 / 12.0
    exact = length**3 / (3 * 200e3 * inertia) + length / ((5 / 6) * (200e3 / 2.6) * 3.0 * t)
    assert float(u[2 * loaded + 1].mean()) / exact == pytest.approx(1.0, abs=0.02)
