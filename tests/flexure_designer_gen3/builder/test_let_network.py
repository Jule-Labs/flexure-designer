"""Independent network check for a symmetric LET joint."""

import numpy as np
import pytest

from flexure_designer_gen3.builder.let_joint import let_joint


def _network_reference(kt: float, kb: float, moment: float) -> tuple[float, float]:
    """Assemble two parallel kt-kb-kt paths using nodal equilibrium."""
    # Nodes: ground, two internal nodes per path, and shared output.
    k = np.zeros((6, 6), dtype=float)
    paths = ((1, 2), (3, 4))
    edges = []
    for first, second in paths:
        edges.extend(((0, first, kt), (first, second, kb), (second, 5, kt)))
    for a, b, stiffness in edges:
        k[a, a] += stiffness
        k[b, b] += stiffness
        k[a, b] -= stiffness
        k[b, a] -= stiffness
    free = np.arange(1, 6)
    rhs = np.zeros(5)
    rhs[-1] = moment
    theta = np.linalg.solve(k[np.ix_(free, free)], rhs)
    full = np.zeros(6)
    full[free] = theta
    reaction = (k @ full)[0]
    return float(full[5]), float(reaction)


@pytest.mark.parametrize(
    "geometry,moment",
    [
        ((8.0, 0.8, 5.0, 1.1, 0.35, 200000.0, 77000.0), 0.1),
        ((12.0, 0.55, 7.0, 0.9, 0.5, 70000.0, 26000.0), -0.1),
        ((4.5, 1.3, 9.0, 0.65, 0.25, 115000.0, 42000.0), 0.02),
    ],
)
def test_let_joint_matches_independently_assembled_spring_network(geometry, moment):
    lt, wt, lb, wb, thickness, young, shear = geometry
    result = let_joint(
        torsion_length_mm=lt,
        torsion_width_mm=wt,
        bending_length_mm=lb,
        bending_width_mm=wb,
        thickness_mm=thickness,
        young_mpa=young,
        shear_mpa=shear,
        moment_n_mm=moment,
    )
    expected_angle, expected_reaction = _network_reference(
        result["torsion_stiffness_n_mm_per_rad"],
        result["bending_stiffness_n_mm_per_rad"],
        moment,
    )
    assert result["rotation_rad"] == pytest.approx(expected_angle, rel=1e-10)
    assert result["reaction_n_mm"] == pytest.approx(expected_reaction, rel=1e-10)
