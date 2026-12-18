"""Blade depth to 20 mm, checked against an independent plate solve (#41).

Provenance: Kirchhoff plate theory with the 12-term polynomial rectangular bending element.
No code is shared with the beam solver.
"""

import numpy as np
import pytest

from flexure_designer_gen3.builder.audit import _audit_module
from flexure_designer_gen3.builder.composition import ModuleInstance
from flexure_designer_gen3.builder.modules import fixed_guided_blade

_TERMS = ((0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2),
          (3, 0), (2, 1), (1, 2), (0, 3), (3, 1), (1, 3))


def _row(dx, dy, x, y):
    """The (dx, dy) derivative of each polynomial term at (x, y)."""
    out = []
    for a, b in _TERMS:
        c = 1.0
        for k in range(dx):
            c *= a - k
        for k in range(dy):
            c *= b - k
        out.append(c * x ** (a - dx) * y ** (b - dy) if c else 0.0)
    return out


def _element(a, b, nu):
    corners = ((0, 0), (a, 0), (a, b), (0, b))
    shape = np.linalg.inv(np.array(
        [_row(dx, dy, x, y) for x, y in corners for dx, dy in ((0, 0), (1, 0), (0, 1))]))
    material = np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]]) / (1 - nu**2)
    points, weights = np.polynomial.legendre.leggauss(3)
    k = np.zeros((12, 12))
    for x, wx in zip((points + 1) * a / 2, weights * a / 2):
        for y, wy in zip((points + 1) * b / 2, weights * b / 2):
            curvature = np.array(
                [_row(2, 0, x, y), _row(0, 2, x, y), 2 * np.array(_row(1, 1, x, y))]) @ shape
            k += wx * wy * curvature.T @ material @ curvature
    return k


def _plate_over_beam(depth, length, nu, nx=24, ny=10):
    """Guided-end stiffness of the plate divided by 12EI/L^3. Thickness cancels."""
    element = _element(length / nx, depth / ny, nu)
    n = 3 * (nx + 1) * (ny + 1)
    k = np.zeros((n, n))
    node = np.arange((nx + 1) * (ny + 1)).reshape(nx + 1, ny + 1)
    for i in range(nx):
        for j in range(ny):
            nodes = (node[i, j], node[i + 1, j], node[i + 1, j + 1], node[i, j + 1])
            dofs = np.concatenate([3 * m + np.arange(3) for m in nodes])
            k[np.ix_(dofs, dofs)] += element
    edge = 3 * (ny + 1)
    free = np.arange(edge, n - edge)
    u = np.zeros(n)
    u[n - edge::3] = 1.0  # translate the guided end without rotation
    u[free] = np.linalg.solve(k[np.ix_(free, free)], -(k @ u)[free])
    return float((k @ u)[n - edge::3].sum()) / (12 * depth / length**3)


def test_plate_has_the_two_known_limits_and_is_converged():
    assert _plate_over_beam(10, 30, 0.0) == pytest.approx(1.0, abs=1e-6)  # no Poisson effect
    assert _plate_over_beam(3000, 30, 0.3) == pytest.approx(1 / (1 - 0.3**2), rel=1e-3)
    assert _plate_over_beam(20, 30, 0.4) == pytest.approx(
        _plate_over_beam(20, 30, 0.4, nx=12, ny=6), rel=2e-3)


@pytest.mark.parametrize("length,nu,expected", [
    (5, 0.30, (1.038, 1.087, 1.092, 1.095)),
    (30, 0.30, (1.009, 1.038, 1.055, 1.076)),
    (100, 0.30, (1.007, 1.014, 1.021, 1.038)),
    (5, 0.40, (1.068, 1.165, 1.175, 1.183)),
    (30, 0.40, (1.017, 1.068, 1.101, 1.144)),
    (100, 0.40, (1.012, 1.024, 1.037, 1.068)),
])
def test_published_table(length, nu, expected):
    """The table in docs/experiments/2026-12-17-blade-depth.md."""
    got = [_plate_over_beam(depth, length, nu) for depth in (1, 6, 10, 20)]
    assert got == pytest.approx(expected, abs=0.001)


@pytest.mark.parametrize("depth", [6.0, 10.0, 20.0])
def test_blade_audit_is_within_the_plate_bound(depth):
    """The beam FE is softer than the plate, by less than 1 / (1 - nu^2)."""
    length, thickness, youngs, nu = 30.0, 0.8, 2100.0, 0.40  # petg in the registry
    audit = fixed_guided_blade._audit(
        {"length_mm": length, "thickness_mm": thickness, "out_of_plane_thickness_mm": depth,
         "material": "petg"}, target_output_stroke_mm=0.025)
    assert audit["converged"]
    beam = audit["scale_target_N"] / audit["actual_output_stroke_mm"]
    plate = _plate_over_beam(depth, length, nu) * youngs * depth * (thickness / length) ** 3
    assert 1.0 < plate / beam < 1 / (1 - nu**2)
    assert audit["bending_stress_proxy_in_plane_mpa"] == pytest.approx(
        3 * youngs * thickness * 0.025 / length**2, rel=0.01)  # no depth in this formula


@pytest.mark.parametrize("module_id,end", [("fixed_guided_blade", 30.0), ("fixed_fixed_blade", 60.0)])
def test_band_covers_printed_depths_and_still_ends(module_id, end):
    def depth_warnings(depth):
        result = _audit_module(ModuleInstance("blade", module_id, 0.0, 0.0, 0.0, {
            "length_mm": end, "thickness_mm": 0.8, "out_of_plane_thickness_mm": depth}))
        return [m for m in result.issues if "out_of_plane_thickness_mm" in m]

    assert not depth_warnings(10.0) and not depth_warnings(20.0)
    assert depth_warnings(21.0) and depth_warnings(0.8)
