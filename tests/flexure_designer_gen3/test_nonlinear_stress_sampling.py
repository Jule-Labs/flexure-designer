"""Tests for nonlinear_stress_sampling — Phase 0.2 Track B prerequisite.

Tests use synthetic two-node single-element models and hand-crafted
``CorotationalResult`` objects (never a real solve) to verify each field
formula in isolation.  No external fixtures required.

Test inventory
--------------
1. output_shape       — len(samples) == len(model.elements)
2. pure_axial         — axial extension only; bending stress ≈ 0
3. pure_rigid_rot     — rigid-body rotation; both stress proxies ≈ 0
4. bending_closed_form — known moment; stress matches M·c/I
5. volume_formula     — volume_mm3 == area_mm2 * length_mm (every sample)
6. zero_step          — step 0 (zero displacements) → all stresses and
                        strain energy = 0
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_corotational import CorotationalResult
from flexure_designer_gen3.nonlinear_stress_sampling import (
    ElementStressSample,
    sample_element_stresses,
)


# ---------------------------------------------------------------------------
# Helper builders
# ---------------------------------------------------------------------------


def _make_horizontal_element(
    L: float = 10.0,
    E: float = 200_000.0,
    area: float = 1.0,
    inertia: float = 1.0 / 12.0,
    name: str = "body__elem",
    family: str = "bridge",
) -> tuple[NonlinearModel, dict[str, tuple[int, int, int]]]:
    """Build a trivial 2-node 1-element model along the x-axis.

    Returns the model and a ``dof_map`` dict suitable for building a
    :class:`CorotationalResult`.  DOF layout (6 DOFs total):
        node_a → (0, 1, 2)   [ux_a, uy_a, th_a]
        node_b → (3, 4, 5)   [ux_b, uy_b, th_b]
    """
    node_a = NonlinearNode(name="node_a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True)
    node_b = NonlinearNode(name="node_b", x_mm=L, y_mm=0.0, role="output", fixed=False)
    elem = CorotationalBeamElement(
        name=name,
        node_a="node_a",
        node_b="node_b",
        E_mpa=E,
        area_mm2=area,
        inertia_mm4=inertia,
        length_mm=L,
        family=family,
        blade_count=1,
    )
    model = NonlinearModel(
        nodes=(node_a, node_b),
        elements=(elem,),
        input_port="node_b",
        output_port="node_b",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    dof_map: dict[str, tuple[int, int, int]] = {
        "node_a": (0, 1, 2),
        "node_b": (3, 4, 5),
    }
    return model, dof_map


def _make_cr(
    u: np.ndarray,
    dof_map: dict[str, tuple[int, int, int]],
    include_zero_step: bool = True,
) -> CorotationalResult:
    """Wrap a displacement vector into a minimal :class:`CorotationalResult`.

    ``trajectory[0]`` is zeros; ``trajectory[1]`` is ``u``.
    ``step_index=1`` addresses the loaded state; ``step_index=0`` is
    undeformed.
    """
    zero = np.zeros_like(u)
    trajectory = [zero, u]
    return CorotationalResult(
        displacements_mm=u,
        trajectory=trajectory,
        converged=True,
        iterations_per_step=[1],
        residual_norm_per_step=[0.0],
        converged_at_step=0,
        failure_reason="",
        dof_map=dof_map,
    )


# ---------------------------------------------------------------------------
# Test 1: output shape
# ---------------------------------------------------------------------------


def test_output_shape_matches_elements() -> None:
    """``len(samples) == len(model.elements)`` for a single-element model."""
    model, dof_map = _make_horizontal_element()
    u = np.zeros(6)
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)
    assert len(samples) == len(model.elements)
    assert len(samples) == 1


def test_output_shape_multi_element() -> None:
    """Shape still consistent for a two-element model (extra coverage)."""
    node_a = NonlinearNode(name="node_a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True)
    node_b = NonlinearNode(name="node_b", x_mm=5.0, y_mm=0.0, role="carrier", fixed=False)
    node_c = NonlinearNode(name="node_c", x_mm=10.0, y_mm=0.0, role="output", fixed=False)
    elem1 = CorotationalBeamElement(
        name="body__e1", node_a="node_a", node_b="node_b",
        E_mpa=200_000.0, area_mm2=1.0, inertia_mm4=1.0 / 12.0,
        length_mm=5.0, family="bridge", blade_count=1,
    )
    elem2 = CorotationalBeamElement(
        name="body__e2", node_a="node_b", node_b="node_c",
        E_mpa=200_000.0, area_mm2=1.0, inertia_mm4=1.0 / 12.0,
        length_mm=5.0, family="bridge", blade_count=1,
    )
    model = NonlinearModel(
        nodes=(node_a, node_b, node_c),
        elements=(elem1, elem2),
        input_port="node_c",
        output_port="node_c",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    dof_map = {"node_a": (0, 1, 2), "node_b": (3, 4, 5), "node_c": (6, 7, 8)}
    u = np.zeros(9)
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)
    assert len(samples) == 2


# ---------------------------------------------------------------------------
# Test 2: pure axial load — bending ≈ 0
# ---------------------------------------------------------------------------


def test_pure_axial_load_zero_bending() -> None:
    """Axial extension (node_b displaced in +x only) → bending stress ≈ 0.

    No rotations, no transverse displacement → theta_a_bar = theta_b_bar = 0
    and bending moments are zero.  Axial stress should equal |N|/A.
    """
    L = 10.0
    E = 200_000.0
    A = 2.0
    model, dof_map = _make_horizontal_element(L=L, E=E, area=A, inertia=A / 12.0)

    delta_x = 0.05  # mm axial extension
    # u = [ux_a, uy_a, th_a, ux_b, uy_b, th_b]
    u = np.array([0.0, 0.0, 0.0, delta_x, 0.0, 0.0])
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)

    s = samples[0]

    # Bending stress must be essentially zero.
    assert abs(s.bending_stress_top_mpa) < 1e-6
    assert abs(s.bending_stress_bottom_mpa) < 1e-6
    assert s.max_bending_stress_proxy_mpa < 1e-6

    # Axial force: EA/L * delta_x  (u_bar ≈ delta_x for small displacement
    # along horizontal element; corotational L_n - L_0 ≈ delta_x)
    u_bar_approx = delta_x  # exact because element is horizontal and uy=0
    N_expected = (E * A / L) * u_bar_approx
    sigma_axial_expected = abs(N_expected) / A

    # The corotational u_bar for a horizontal element with pure x-extension
    # equals exactly delta_x (L_n - L_0 = sqrt((L+dx)^2) - L ≈ dx for small dx).
    # Compare with relative tolerance.
    assert abs(s.axial_stress_proxy_mpa - sigma_axial_expected) / max(sigma_axial_expected, 1e-12) < 1e-5


# ---------------------------------------------------------------------------
# Test 3: pure rigid-body rotation — both stresses ≈ 0
# ---------------------------------------------------------------------------


def test_pure_rigid_rotation_zero_stresses() -> None:
    """Rigid-body rotation (both nodes rotate by same angle) → zero stresses.

    For a rigid rotation by angle ``phi`` about the origin:
        node_a (at origin): displacement = 0
        node_b (at (L,0)): new position = (L*cos(phi), L*sin(phi))
            ux_b = L*(cos(phi) - 1), uy_b = L*sin(phi)
        Both nodal rotations: th_a = th_b = phi

    After the corotational decomposition, u_bar = 0 (chord length
    unchanged), theta_a_bar = theta_b_bar = 0 (rotations equal to
    rigid-body rotation alpha = phi), so all local deformation vanishes.
    """
    L = 10.0
    E = 200_000.0
    A = 1.0
    I = 1.0 / 12.0
    model, dof_map = _make_horizontal_element(L=L, E=E, area=A, inertia=I)

    phi = 0.3  # rad rigid rotation
    ux_b = L * (math.cos(phi) - 1.0)
    uy_b = L * math.sin(phi)
    u = np.array([0.0, 0.0, phi, ux_b, uy_b, phi])
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)

    s = samples[0]

    assert abs(s.bending_stress_top_mpa) < 1e-6, (
        f"bending_top={s.bending_stress_top_mpa} expected ~0"
    )
    assert abs(s.axial_stress_proxy_mpa) < 1e-6, (
        f"axial={s.axial_stress_proxy_mpa} expected ~0"
    )
    assert abs(s.strain_energy_nmm) < 1e-9, (
        f"strain_energy={s.strain_energy_nmm} expected ~0"
    )


# ---------------------------------------------------------------------------
# Test 4: bending closed-form
# ---------------------------------------------------------------------------


def test_bending_closed_form() -> None:
    """Known end-rotation → stress matches M·c/I to 1e-6 relative.

    Apply only a nodal rotation at node_a (theta_a nonzero, ux=uy=0
    everywhere, theta_b = 0).  In the corotational frame for a horizontal
    element with no transverse displacement:
        alpha = 0  (no chord rotation)
        theta_a_bar = theta_a
        theta_b_bar = theta_b = 0
        u_bar = 0

    Local moments:
        M_a = (4 EI/L) * theta_a_bar + (2 EI/L) * theta_b_bar
            = 4 EI/L * theta_a
        M_b = (2 EI/L) * theta_a_bar + (4 EI/L) * theta_b_bar
            = 2 EI/L * theta_a

    Peak moment = |M_a|.
    c = sqrt(3 * I / A).
    Expected stress = peak_M * c / I.
    """
    L = 10.0
    E = 200_000.0
    A = 1.0
    I = 1.0 / 12.0
    model, dof_map = _make_horizontal_element(L=L, E=E, area=A, inertia=I)

    theta_a = 0.01  # rad
    u = np.array([0.0, 0.0, theta_a, 0.0, 0.0, 0.0])
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)

    s = samples[0]

    EI_L = E * I / L
    M_a = 4.0 * EI_L * theta_a
    # M_b = 2.0 * EI_L * theta_a   (smaller; M_a is peak)
    c = math.sqrt(3.0 * I / A)
    expected_stress = M_a * c / I

    rel_err = abs(s.max_bending_stress_proxy_mpa - expected_stress) / max(expected_stress, 1e-12)
    assert rel_err < 1e-6, (
        f"max_bending_stress_proxy={s.max_bending_stress_proxy_mpa:.6g} "
        f"expected={expected_stress:.6g}  rel_err={rel_err:.2e}"
    )

    # Axial should be ~0 (no axial deformation).
    assert abs(s.axial_stress_proxy_mpa) < 1e-6


# ---------------------------------------------------------------------------
# Test 5: volume formula
# ---------------------------------------------------------------------------


def test_volume_formula() -> None:
    """``volume_mm3 == area_mm2 * length_mm`` for every sample."""
    L = 15.0
    A = 3.5
    model, dof_map = _make_horizontal_element(L=L, area=A)
    u = np.zeros(6)
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)
    for s in samples:
        assert s.volume_mm3 == pytest.approx(A * L, rel=1e-12)


# ---------------------------------------------------------------------------
# Test 6: step_index=0 (zero displacements) → zero stresses and energy
# ---------------------------------------------------------------------------


def test_zero_step_all_zeros() -> None:
    """step_index=0 (all-zero displacements) → stresses and strain energy = 0."""
    model, dof_map = _make_horizontal_element()
    u = np.array([0.1, 0.0, 0.05, 0.2, 0.01, -0.03])  # loaded step (not used)
    cr = _make_cr(u, dof_map)

    # step_index=0 is the all-zero initial state regardless of the loaded step.
    samples = sample_element_stresses(model, cr, step_index=0)
    s = samples[0]

    assert abs(s.bending_stress_top_mpa) < 1e-12
    assert abs(s.bending_stress_bottom_mpa) < 1e-12
    assert abs(s.max_bending_stress_proxy_mpa) < 1e-12
    assert abs(s.axial_stress_proxy_mpa) < 1e-12
    assert abs(s.strain_energy_nmm) < 1e-12


# ---------------------------------------------------------------------------
# Test 7: body_name / element_id / segment_id derivation
# ---------------------------------------------------------------------------


def test_name_derivation_with_double_underscore() -> None:
    """body_name uses everything before '__' when name contains '__'."""
    model, dof_map = _make_horizontal_element(name="flexure_body__seg_1_of_3")
    u = np.zeros(6)
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=0)
    s = samples[0]
    assert s.body_name == "flexure_body"
    assert s.element_id == "flexure_body__seg_1_of_3"
    assert s.segment_id == "flexure_body__seg_1_of_3"


def test_name_derivation_without_double_underscore() -> None:
    """body_name falls back to elem.family when name has no '__'."""
    model, dof_map = _make_horizontal_element(name="simplename", family="lever")
    u = np.zeros(6)
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=0)
    s = samples[0]
    assert s.body_name == "lever"
    assert s.element_id == "simplename"


# ---------------------------------------------------------------------------
# Test 8: fiber_extreme_at_peak sign convention
# ---------------------------------------------------------------------------


def test_fiber_extreme_at_peak() -> None:
    """fiber_extreme_at_peak is 'top' for any non-zero bending (M_peak > 0)."""
    model, dof_map = _make_horizontal_element()
    theta_a = 0.01
    u = np.array([0.0, 0.0, theta_a, 0.0, 0.0, 0.0])
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)
    s = samples[0]
    # bending_stress_top_mpa >= 0 always (it's max(|Ma|,|Mb|)*c/I which is ≥ 0)
    assert s.bending_stress_top_mpa >= 0.0
    assert s.fiber_extreme_at_peak == "top"
    # bottom is negative counterpart
    assert s.bending_stress_bottom_mpa == pytest.approx(-s.bending_stress_top_mpa)


# ---------------------------------------------------------------------------
# Test 9: centroid in deformed configuration
# ---------------------------------------------------------------------------


def test_deformed_centroid() -> None:
    """Centroid is the midpoint of deformed node positions."""
    L = 10.0
    model, dof_map = _make_horizontal_element(L=L)
    ux_a, uy_a = 0.1, 0.2
    ux_b, uy_b = 0.5, -0.3
    u = np.array([ux_a, uy_a, 0.0, ux_b, uy_b, 0.0])
    cr = _make_cr(u, dof_map)
    samples = sample_element_stresses(model, cr, step_index=1)
    s = samples[0]

    # node_a undeformed at (0, 0), node_b at (L, 0)
    cx_expected = 0.5 * ((0.0 + ux_a) + (L + ux_b))
    cy_expected = 0.5 * ((0.0 + uy_a) + (0.0 + uy_b))
    assert s.centroid_xy_deformed_mm[0] == pytest.approx(cx_expected, rel=1e-12)
    assert s.centroid_xy_deformed_mm[1] == pytest.approx(cy_expected, rel=1e-12)
