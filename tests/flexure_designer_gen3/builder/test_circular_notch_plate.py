"""Circular notch: stepped beam model vs plate FEA of the cut blank (issue #23).

Tolerance: the beam model's moment and transverse-force compliance within 5 % of the plate value.
Specimen and loads: ``notch_plate_check`` (blocks of length T = t + 2 r at both ends, one face clamped,
the other loaded; plane stress, E = 200 GPa, nu = 0.3, 3 mm deep, t = 1 mm unless stated).
Beam: 16 stepped segments over the same block-notch-block profile.

Result (docs/experiments/2026-12-19-circular-notch.md): passes for r/t = 10, 15, 20; fails for
r/t <= 7, where the beam model is too stiff (about 19 % at r/t = 1).
"""

import pytest

from flexure_designer_gen3.builder.notch_plate_check import (
    beam_specimen_profile,
    circular_notch_plate_compliance,
)
from flexure_designer_gen3.builder.variable_section import stepped_compliance, stepped_segments

E, NU, DEPTH = 200_000.0, 0.3, 3.0
TOL = 0.05
N_SEG = 16


def _errors(r_over_t, t=1.0, elements_across=8.0):
    r = r_over_t * t
    block = t + 2 * r
    C = stepped_compliance(
        stepped_segments(beam_specimen_profile(r, t, block), N_SEG), E_mpa=E, depth_mm=DEPTH
    )
    plate = circular_notch_plate_compliance(
        r, t, block_mm=block, E_mpa=E, poisson=NU, depth_mm=DEPTH, elements_across=elements_across
    )
    return C[2, 2] / plate.moment_compliance - 1.0, C[1, 1] / plate.force_compliance - 1.0, plate


def test_plate_setup_reproduces_beam_theory_on_a_plain_bar():
    """Same clamp, face loads and mesh on a 10 mm x 1 mm bar: within 0.1 % of L / (E I)."""
    import numpy as np
    import scipy.sparse.linalg as spla
    from shapely.geometry import box

    from flexure_designer_gen3.builder import notch_plate_check as npc
    from flexure_designer_gen3.builder import realized_mesh

    L, t = 10.0, 1.0
    pts, conn = realized_mesh.graded_mesh(
        box(0, -t / 2, L, t / 2), realized_mesh.FlexureMeshSpec(elements_across=8, min_size_mm=0.01)
    )
    n = len(pts)
    D = E / (1 - NU**2) * np.array([[1, NU, 0], [NU, 1, 0], [0, 0, (1 - NU) / 2]])
    K = realized_mesh.assemble_stiffness(pts, conn, D, DEPTH).tocsc()
    I = DEPTH * t**3 / 12
    f = npc._consistent_face_load(
        pts, npc._face_edges(pts, conn, L), lambda y: (-y / I * DEPTH, 0.0), n
    )
    assert -(f[0::2] * pts[:, 1]).sum() == pytest.approx(1.0)  # unit moment, no net force
    fixed = np.nonzero(np.abs(pts[:, 0]) < 1e-7)[0]
    free = np.setdiff1d(np.arange(2 * n), np.concatenate([2 * fixed, 2 * fixed + 1]))
    u = np.zeros(2 * n)
    u[free] = spla.spsolve(K[free][:, free], f[free])
    assert f @ u == pytest.approx(L / (E * I), rel=1e-3)


def test_beam_within_tolerance_at_r_over_t_10():
    em, ef, _ = _errors(10.0)
    assert abs(em) < TOL and abs(ef) < TOL, (em, ef)


def test_beam_too_stiff_at_r_over_t_1_expected_failure():
    """The case that must fail: a short, deep notch is not a beam. The stepped model is ~19 % too stiff."""
    em, ef, _ = _errors(1.0)
    assert em < -0.15 and ef < -0.15, (em, ef)


@pytest.mark.slow
def test_plate_mesh_converged_and_pass_range():
    """Full table: plate mesh 4 / 8 / 16 elements across the neck agree within 0.5 %; the pass/fail
    split at 5 % is r/t >= 10 pass, r/t <= 7 fail."""
    passing, failing = [], []
    for rt in (0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0):
        em8, ef8, p8 = _errors(rt, elements_across=8.0)
        _, _, p4 = _errors(rt, elements_across=4.0)
        _, _, p16 = _errors(rt, elements_across=16.0)
        for p in (p4, p8):
            assert p.moment_compliance == pytest.approx(p16.moment_compliance, rel=5e-3)
            assert p.force_compliance == pytest.approx(p16.force_compliance, rel=5e-3)
        (passing if max(abs(em8), abs(ef8)) < TOL else failing).append(rt)
    assert passing == [10.0, 15.0, 20.0]
    assert failing == [0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0]


@pytest.mark.slow
def test_result_does_not_depend_on_scale():
    """t = 0.4 mm (a typical cut neck) gives the same relative error as t = 1 mm."""
    em1, ef1, _ = _errors(10.0, t=1.0)
    em4, ef4, _ = _errors(10.0, t=0.4)
    assert em4 == pytest.approx(em1, abs=2e-3)
    assert ef4 == pytest.approx(ef1, abs=2e-3)
