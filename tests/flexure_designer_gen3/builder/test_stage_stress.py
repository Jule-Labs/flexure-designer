import numpy as np
import pytest
from shapely import box

from flexure_designer.analysis import PlaneStressMaterial
from flexure_designer_gen3.builder import realized_mesh
from flexure_designer_gen3.builder.stage_stress import neck_stress


def _triangle(corners):
    corners = np.asarray(corners, dtype=float)
    midpoints = (corners + np.roll(corners, -1, axis=0)) / 2
    return np.vstack((corners, midpoints))


@pytest.mark.parametrize("winding", [(0, 1, 2, 3, 4, 5), (0, 2, 1, 5, 4, 3)])
def test_affine_stress_includes_engineering_shear_and_opposite_normal_signs(winding):
    points = _triangle(((0, 2), (1, 2), (0, 2.5)))
    connectivity = np.array([winding])
    material = PlaneStressMaterial(200, 0.3, 4)
    stress = np.array([170, -87, 67])
    ex, ey, gxy = np.linalg.solve(material.D, stress)
    displacement = points @ np.array([[ex, 0.7 * gxy], [0.3 * gxy, ey]]) + [1, -3]

    result = neck_stress(
        points, connectivity, material, displacement, [((0, 2.25), (1, 2.25), 0.5, 0.5, 0)]
    )

    sx, sy, txy = stress
    assert result["neck_stress"] == pytest.approx(np.sqrt(sx**2 - sx * sy + sy**2 + 3 * txy**2))
    assert result["stress_web"] == 1
    x, y = result["stress_xy"]
    assert 0 <= x <= 1 and 2 <= y <= 2.5


def test_stock_region_covers_roots_and_shoulders_and_excludes_midspan_and_pads():
    # Each small triangle carries a different uniform tensile stress in MPa.
    sites = ((-0.1, 3.0), (1.3, 3.35), (5.0, 3.0), (0.25, 4.0), (1.3, 6.35))
    stresses = np.array([190, 75, 1200, 1500, 220])
    points = np.vstack([_triangle(((x, y), (x + 0.02, y), (x, y + 0.02))) for x, y in sites])
    connectivity = np.arange(len(points)).reshape(-1, 6)
    material = PlaneStressMaterial(200, 0.3, 4)
    displacement = points * np.repeat(stresses / material.E_mpa, 6)[:, None] * [1, -0.3]
    webs = [((0, y), (10, y), 0.4, 1.4, 1) for y in (3, 6)]

    root = neck_stress(points, connectivity, material, displacement, webs[:1])
    assert root["neck_stress"] == pytest.approx(190)
    assert root["stress_xy"][0] < 0
    result = neck_stress(points, connectivity, material, displacement, webs)
    assert result["neck_stress"] == pytest.approx(220)
    assert result["stress_web"] == 2
    assert result["stress_xy"] == pytest.approx((1.31, 6.36), abs=0.02)

    with pytest.raises(RuntimeError, match="no stress samples for web 2"):
        neck_stress(
            points,
            connectivity,
            material,
            displacement,
            [webs[0], ((0, 20), (10, 20), 0.4, 0.4, 0)],
        )


def test_manufactured_quadratic_displacement_on_graded_plate_mesh():
    points, connectivity, _ = realized_mesh._graded_mesh_with_retry(
        box(0, 2, 4, 2.5),
        realized_mesh.FlexureMeshSpec(elements_across=4, bulk_size_mm=1),
        [],
    )
    material = PlaneStressMaterial(200, 0.3, 4)
    x, y = points.T
    coefficient = 1e-4
    # Uniaxial sigma_xx = E * coefficient * x with zero transverse/shear stress.
    displacement = coefficient * np.column_stack(
        ((x**2 + material.poisson_ratio * y**2) / 2, -material.poisson_ratio * x * y)
    )
    result = neck_stress(
        points, connectivity, material, displacement, [((0, 2.25), (4, 2.25), 0.5, 0.5, 0)]
    )

    assert result["neck_stress"] == pytest.approx(material.E_mpa * coefficient * 4)
    assert result["stress_xy"][0] == pytest.approx(4)
