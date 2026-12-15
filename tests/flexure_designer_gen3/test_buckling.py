"""Tests for the linearized buckling load factor module.

Contracts exercised
-------------------
a.  ANALYTIC BENCHMARK — fixed-free Euler column, n_seg=8 refinement.
    Expected: load_factor ≈ P_cr = π²EI / (4L²) within 5 percent.

b.  TENSION CASE — same column geometry but tensile reference load.
    Expected: load_factor is None (tension stabilises; no buckling root).

c.  RETURN-TYPE CONTRACT — BucklingResult fields are populated correctly
    for both cases (no missing attributes, correct None pattern).

Design choices documented
-------------------------
*   The column is built directly as a NonlinearModel (no family compiler).
*   A single-element column (n_seg=1) gives O(L²) buckling load but with
    only 2 nodes and 3 free DOFs it converges to about 12 EI/L² (the
    beam-column 1-element result) rather than π²EI/(4L²) ≈ 2.47 EI/L².
    Refining to n_seg=8 brings the error comfortably inside 5 percent.
*   Element section properties: spring steel (E=200 GPa), blade t=0.5 mm,
    plate h=10 mm.  A=h·t=5 mm², I=h·t³/12≈0.0104 mm⁴.
*   Column length: L=50 mm (vertical, from y=0 to y=50).
*   Applied compressive load: P=1 N downward (Fy=-1) at the free tip.
    Buckling occurs at λ×P → load_factor ≈ P_cr/P.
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
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.buckling import BucklingResult, compute_buckling_load_factor


# ---------------------------------------------------------------------------
# Column parameters (shared)
# ---------------------------------------------------------------------------

# Material: spring steel
_E_MPA = 200_000.0     # MPa (= 200 GPa)

# Section: a slender blade (t=0.5 mm in-plane, h=10 mm plate thickness)
_T_MM = 0.5            # in-plane blade thickness
_H_MM = 10.0           # plate thickness
_A_MM2 = _H_MM * _T_MM                        # 5.0 mm²
_I_MM4 = _H_MM * _T_MM**3 / 12.0              # ≈ 0.10417 mm⁴

# Column length
_L_MM = 50.0           # mm


def _analytic_euler_fixed_free_P_cr() -> float:
    """Return π²EI / (4L²) for the column parameters above."""
    return math.pi**2 * _E_MPA * _I_MM4 / (4.0 * _L_MM**2)


# ---------------------------------------------------------------------------
# Model builder
# ---------------------------------------------------------------------------


def _build_column_model() -> NonlinearModel:
    """Build a single-element vertical column: fixed base, free tip.

    Node layout
    -----------
    ``base`` at (0, 0) — clamped (all 3 DOFs fixed).
    ``tip``  at (0, L_MM) — free.

    The element runs bottom-to-top (node_a=base, node_b=tip).
    """
    nodes = (
        NonlinearNode(name="base", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        NonlinearNode(name="tip",  x_mm=0.0, y_mm=_L_MM, role="output", fixed=False),
    )
    elem = CorotationalBeamElement(
        name="col",
        node_a="base",
        node_b="tip",
        E_mpa=_E_MPA,
        area_mm2=_A_MM2,
        inertia_mm4=_I_MM4,
        length_mm=_L_MM,
        family="parallel_blade",
        blade_count=1,
    )
    return NonlinearModel(
        nodes=nodes,
        elements=(elem,),
        input_port="base",
        output_port="tip",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


# Fixed DOFs: clamp the base node (all 3 DOFs).
_FIXED_DOFS = [("base", 0), ("base", 1), ("base", 2)]


# ---------------------------------------------------------------------------
# Test a: analytic Euler fixed-free benchmark
# ---------------------------------------------------------------------------


def test_euler_fixed_free_buckling_within_5pct():
    """Linearized buckling factor must match P_cr = π²EI/(4L²) within 5 pct.

    We refine the single-element column to n_seg=8 segments so the FEM
    spatial discretisation is accurate enough.  A unit compressive load
    (Fy=-1 N) is applied at the free tip; the returned load_factor should
    equal P_cr (since P_ref = 1 N).
    """
    n_seg = 8
    base_model = _build_column_model()
    model = refine_nonlinear_model(base_model, n_seg)

    # Compressive unit load at the free tip (downward = -y direction).
    loads = {"tip": (0.0, -1.0, 0.0)}

    result = compute_buckling_load_factor(
        model,
        loads=loads,
        fixed_dofs=_FIXED_DOFS,
        moment_springs=None,
    )

    P_cr_analytic = _analytic_euler_fixed_free_P_cr()

    # Assertions on return type.
    assert isinstance(result, BucklingResult)
    assert result.load_factor is not None, (
        f"Expected a positive buckling load factor; got None. notes={result.notes}"
    )
    assert result.mode_shape is not None
    assert result.n_modes_checked > 0

    # Accuracy check: within 5 percent of the analytic value.
    # load_factor ≈ P_cr / P_ref = P_cr (since P_ref = 1 N).
    pct_error = abs(result.load_factor - P_cr_analytic) / P_cr_analytic * 100.0
    assert pct_error < 5.0, (
        f"Buckling load factor {result.load_factor:.4f} N deviates "
        f"{pct_error:.2f}% from analytic P_cr={P_cr_analytic:.4f} N "
        f"(tolerance 5%). notes={result.notes}"
    )

    # Mode shape sanity: it should be non-trivial (contains lateral motion
    # at free DOFs — the column deflects sideways in the first buckling mode).
    tip_ux_dof_in_full = 3 * 0  # 'base' is node 0 but that's fixed
    # The refined model has many nodes.  The tip node is the LAST original
    # node (index 1 in the base model), but after refinement interior nodes
    # are appended at the end.  The tip node 'tip' retains its position in
    # the original nodes list (index 1 → global DOF index 3,4,5), so the
    # mode shape at DOF index 3 (ux of tip) should be non-negligible.
    # More robustly: the mode shape should have at least one non-zero entry.
    assert np.any(np.abs(result.mode_shape) > 1e-10), (
        "Mode shape is unexpectedly all-zero."
    )


# ---------------------------------------------------------------------------
# Test b: tension case → no buckling root
# ---------------------------------------------------------------------------


def test_tension_column_returns_None_load_factor():
    """Tensile axial load stabilises K_g → no positive buckling eigenvalue.

    Under a tensile (upward = +y) load the geometric stiffness K_g has the
    opposite sign: it stiffens the column.  Mathematically the smallest
    positive root of K_m φ = −λ K_g φ does not exist (all real eigenvalues
    are negative).  The function must return load_factor=None and provide
    an explanatory note.
    """
    n_seg = 8
    base_model = _build_column_model()
    model = refine_nonlinear_model(base_model, n_seg)

    # Tensile unit load at the free tip (upward = +y direction).
    loads = {"tip": (0.0, +1.0, 0.0)}

    result = compute_buckling_load_factor(
        model,
        loads=loads,
        fixed_dofs=_FIXED_DOFS,
        moment_springs=None,
    )

    assert isinstance(result, BucklingResult)
    assert result.load_factor is None, (
        f"Expected load_factor=None for tension case; got {result.load_factor}. "
        f"notes={result.notes}"
    )
    assert result.mode_shape is None
    # Notes should mention tension or no positive root.
    assert result.notes, "notes field must be non-empty for the None case"


# ---------------------------------------------------------------------------
# Test c: return-type contract
# ---------------------------------------------------------------------------


def test_buckling_result_fields_populated():
    """BucklingResult has the correct field types for a compression case."""
    n_seg = 4  # fewer segments; accuracy not checked here, just types
    base_model = _build_column_model()
    model = refine_nonlinear_model(base_model, n_seg)

    loads = {"tip": (0.0, -1.0, 0.0)}
    result = compute_buckling_load_factor(
        model,
        loads=loads,
        fixed_dofs=_FIXED_DOFS,
    )

    assert isinstance(result.load_factor, float)
    assert isinstance(result.mode_shape, np.ndarray)
    assert isinstance(result.n_modes_checked, int)
    assert isinstance(result.notes, str)
    # Mode shape has the right DOF count.
    n_dof_expected = 3 * len(model.nodes)
    assert result.mode_shape.shape == (n_dof_expected,)
