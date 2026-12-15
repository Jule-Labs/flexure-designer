"""Tests for true rotational (theta_z) actuator/intended-DOF support in
``analysis.evaluate_candidate``.

Background: previously ``_dof_to_unit_vector("theta_z")`` returned ``(0, 1)``,
silently aliasing rotation to a Y-translation force. This test suite exercises
the new ``_apply_dof_load`` / ``_measure_dof_displacement`` helpers via
``evaluate_candidate`` on a symmetric thin-blade spec configured with
``intended_dof: theta_z`` and ``actuator_dof: theta_z``.

Units sanity:
    * ``intended_compliance`` for a translational DOF is mm/N.
    * ``intended_compliance`` for theta_z is rad/(N·mm).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
import yaml

from flexure_designer.analysis import (
    PlaneStressMaterial,
    _apply_dof_load,
    _measure_dof_displacement,
    evaluate_candidate,
)
from flexure_designer.encoding import Candidate
from flexure_designer.spec import Spec


# ---------------------------------------------------------------------------
# Helpers — build a theta_z spec from the toy fixture by overriding motion DOF
# ---------------------------------------------------------------------------

def _build_theta_z_spec(tmp_path: Path) -> Spec:
    """Return a Spec identical to the toy fixture but with theta_z motion."""
    src = Path("tests/fixtures/toy-flexure.yaml")
    with src.open() as f:
        data = yaml.safe_load(f)
    data["motion"]["intended_dof"] = "theta_z"
    data["motion"]["actuator_dof"] = "theta_z"
    # Stroke for theta_z is in radians; pick a small angle.
    data["motion"]["target_stroke"] = 0.01
    out = tmp_path / "theta_z_spec.yaml"
    with out.open("w") as f:
        yaml.safe_dump(data, f)
    from flexure_designer.spec import load_spec
    return load_spec(out)


# ---------------------------------------------------------------------------
# Unit tests — _apply_dof_load / _measure_dof_displacement
# ---------------------------------------------------------------------------

def test_apply_dof_load_translational_x_matches_legacy():
    """For x-translation, _apply_dof_load must distribute force evenly."""
    points = np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]])
    f = np.zeros(2 * 3)
    _apply_dof_load("x", np.array([0, 1, 2]), points, 3.0, f)
    # 3 N spread over 3 nodes => 1 N each in x direction
    expected_fx = [1.0, 1.0, 1.0]
    expected_fy = [0.0, 0.0, 0.0]
    assert np.allclose(f[0::2], expected_fx)
    assert np.allclose(f[1::2], expected_fy)


def test_apply_dof_load_theta_z_zero_net_force_unit_moment():
    """theta_z load must produce zero net force and the requested net moment
    around the loaded-region centroid."""
    # 4 nodes on a unit square centred at the origin
    points = np.array([
        [-1.0, -1.0],
        [ 1.0, -1.0],
        [ 1.0,  1.0],
        [-1.0,  1.0],
    ])
    f = np.zeros(2 * 4)
    _apply_dof_load("theta_z", np.array([0, 1, 2, 3]), points, 1.0, f)

    # Net force = 0
    fx_total = f[0::2].sum()
    fy_total = f[1::2].sum()
    assert abs(fx_total) < 1e-12
    assert abs(fy_total) < 1e-12

    # Net moment about origin (which is the centroid) = 1.0 N·mm
    # M = sum(x * Fy - y * Fx)
    M = 0.0
    for i, (x, y) in enumerate(points):
        M += x * f[2 * i + 1] - y * f[2 * i]
    assert abs(M - 1.0) < 1e-12


def test_apply_dof_load_theta_z_scales_linearly():
    """A 5 N·mm input moment must produce 5x the nodal forces of a 1 N·mm input."""
    points = np.array([[-1.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    f1 = np.zeros(2 * 3)
    f5 = np.zeros(2 * 3)
    idx = np.array([0, 1, 2])
    _apply_dof_load("theta_z", idx, points, 1.0, f1)
    _apply_dof_load("theta_z", idx, points, 5.0, f5)
    assert np.allclose(f5, 5.0 * f1)


def test_measure_dof_displacement_theta_z_recovers_pure_rotation():
    """Apply a synthetic rigid-body rotation to a node set and verify the
    fitted theta matches."""
    points = np.array([
        [-1.0, -1.0],
        [ 1.0, -1.0],
        [ 1.0,  1.0],
        [-1.0,  1.0],
    ])
    theta_true = 0.123  # rad
    # Centroid is origin. Rigid rotation: u = (-y*theta, x*theta)
    u = np.zeros(2 * 4)
    for i, (x, y) in enumerate(points):
        u[2 * i]     = -y * theta_true
        u[2 * i + 1] =  x * theta_true
    theta_fit = _measure_dof_displacement(
        "theta_z", np.array([0, 1, 2, 3]), points, u
    )
    assert abs(theta_fit - theta_true) < 1e-12


def test_measure_dof_displacement_x_returns_average():
    points = np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]])
    u = np.array([0.5, 0.0, 0.7, 0.0, 0.9, 0.0])
    val = _measure_dof_displacement("x", np.array([0, 1, 2]), points, u)
    assert abs(val - 0.7) < 1e-12  # mean of 0.5, 0.7, 0.9


# ---------------------------------------------------------------------------
# Integration tests — evaluate_candidate with theta_z motion
# ---------------------------------------------------------------------------

def test_evaluate_candidate_theta_z_finite_and_positive(tmp_path):
    """A symmetric flexure with theta_z motion must yield a finite, positive
    intended_compliance (rad / N·mm)."""
    spec = _build_theta_z_spec(tmp_path)
    assert spec.motion.intended_dof == "theta_z"
    assert spec.motion.actuator_dof == "theta_z"

    cand = Candidate(cuts=[])  # blank plate (no cuts) — fully solid
    result = evaluate_candidate(cand, spec, target_mesh_size=2.5)

    assert math.isfinite(result.intended_compliance), (
        f"intended_compliance must be finite for theta_z; got "
        f"{result.intended_compliance!r}"
    )
    assert result.intended_compliance > 0.0, (
        f"intended_compliance must be strictly positive; got "
        f"{result.intended_compliance!r}"
    )


def test_evaluate_candidate_theta_z_solid_plate_order_of_magnitude(tmp_path):
    """Sanity check the rad/(N·mm) compliance of a solid 80x80x5 PETG plate
    rotated about its centre.

    Closed-form torsional rotation of a thin plate is not the same problem
    (this is plane stress, not plate torsion), but the in-plane rotational
    compliance under a centroidal moment can be bounded by considering the
    plate as a rigid disk on an elastic foundation. Empirically a 80x80
    PETG plate with E=2 GPa should give a *very small* rotational compliance
    (the plate is stiff in plane); we just assert it is below a generous
    1e-3 rad/(N·mm) bound — orders of magnitude smaller than the
    translational compliance of a thin-blade flexure.
    """
    spec = _build_theta_z_spec(tmp_path)
    cand = Candidate(cuts=[])
    result = evaluate_candidate(cand, spec, target_mesh_size=2.5)

    # rad/(N·mm) — for a near-rigid 80x80x5 PETG plate this should be tiny.
    assert result.intended_compliance < 1e-3, (
        f"Solid-plate theta_z compliance unexpectedly large: "
        f"{result.intended_compliance:.3e} rad/(N·mm)"
    )


def test_evaluate_candidate_theta_z_handcalc_disk(tmp_path):
    """Compare the FEA rotational compliance of a solid plate to a coarse
    hand calculation.

    For a uniform centroidal in-plane moment applied to a thin plate that is
    only constrained at a small mounting region, the plate rotates roughly
    rigidly. We don't have a tight analytical reference (the toy fixture has
    an asymmetric anchor at y=0..8 only), so we instead compare two specs
    differing by a 5x scale of E and assert compliance scales by 1/5x.
    """
    import yaml as _yaml

    src = Path("tests/fixtures/toy-flexure.yaml")
    with src.open() as f:
        base = _yaml.safe_load(f)
    base["motion"]["intended_dof"] = "theta_z"
    base["motion"]["actuator_dof"] = "theta_z"
    base["motion"]["target_stroke"] = 0.01

    p1 = tmp_path / "spec_E_2.yaml"
    base["plate"]["material"]["young_modulus_gpa"] = 2.0
    with p1.open("w") as f:
        _yaml.safe_dump(base, f)

    p5 = tmp_path / "spec_E_10.yaml"
    base["plate"]["material"]["young_modulus_gpa"] = 10.0
    with p5.open("w") as f:
        _yaml.safe_dump(base, f)

    from flexure_designer.spec import load_spec
    spec_low = load_spec(p1)
    spec_high = load_spec(p5)

    cand = Candidate(cuts=[])
    r_low = evaluate_candidate(cand, spec_low, target_mesh_size=2.5)
    r_high = evaluate_candidate(cand, spec_high, target_mesh_size=2.5)

    # Compliance is inversely proportional to E. Ratio should be ~5.
    ratio = r_low.intended_compliance / r_high.intended_compliance
    assert abs(ratio - 5.0) / 5.0 < 0.05, (
        f"Expected 5x compliance ratio when E goes 10/2; got {ratio:.3f}"
    )
