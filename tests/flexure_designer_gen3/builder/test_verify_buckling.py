"""Regression tests for verify_buckling (builder-level buckling margin).

Contracts exercised
-------------------
(a) CLAMPED-CLAMPED EULER BENCHMARK (direct model, n_seg=16)
    λ must match the analytic 4π²EI/L² within 5%.
    Controller-verified: n_seg=16 → λ=69.42 N vs Euler 68.54 N = 1.29% error.

(b) TENSION CASE → load_factor=None / stable=True
    Tensile reference load → K_g is positive semi-definite (stiffens) →
    no positive eigenvalue exists → load_factor=None, stable=True.

(c) BUILDER COMPOSITION — verify_buckling(comp) round-trip
    Over the 'single_blade_cantilever' example (simplest real composition):
    - BucklingVerdict returned with no exception.
    - to_dict() contains no Inf/NaN; JSON round-trip clean.
    - n_nodes > 0.

(d) XFAIL-STRICT PIN — snap-through divergence
    A pre-arched clamped-clamped beam under axial compression past λ with a
    transverse perturbation: the LOAD-CONTROLLED CR solver does NOT converge
    through the limit point.  Marked xfail(strict=True) so a future arc-length
    solver that resolves the limit-point traversal flags XPASSED.

    Mirrors the bridge_amplifier symmetry-cancellation xfail pattern.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model
from flexure_designer_gen3.buckling import compute_buckling_load_factor
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.buckling_check import BucklingVerdict, verify_buckling


# ---------------------------------------------------------------------------
# Shared beam parameters (clamped-clamped column)
# ---------------------------------------------------------------------------

_E_MPA = 200_000.0
_T_MM = 0.5
_H_MM = 3.0
_A_MM2 = _H_MM * _T_MM
_I_MM4 = _H_MM * _T_MM ** 3 / 12.0
_L_MM = 60.0


def _euler_cc() -> float:
    """4π²EI/L² — analytic Euler load for a clamped-clamped column."""
    return 4.0 * math.pi ** 2 * _E_MPA * _I_MM4 / (_L_MM ** 2)


def _build_cc_beam() -> NonlinearModel:
    """Single-element horizontal clamped-clamped beam.

    Construction pattern copied verbatim from the validated
    test_buckling.py to ensure API-compatibility.
    """
    nodes = (
        NonlinearNode(name="base", x_mm=0.0, y_mm=0.0, role="mount", fixed=True),
        NonlinearNode(name="tip",  x_mm=_L_MM, y_mm=0.0, role="output", fixed=False),
    )
    elem = CorotationalBeamElement(
        name="col",
        node_a="base",
        node_b="tip",
        E_mpa=_E_MPA,
        area_mm2=_A_MM2,
        inertia_mm4=_I_MM4,
        length_mm=_L_MM,
        family="blade",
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


_CC_FIXED = [
    # Base: fully clamped (all 3 DOFs).
    ("base", 0), ("base", 1), ("base", 2),
    # Tip: clamped in transverse (y, DOF 1) and rotation (rz, DOF 2).
    # Tip axial DOF 0 (x) is LEFT FREE so the compressive Fx load can do work.
    ("tip",  1), ("tip",  2),
]


# ---------------------------------------------------------------------------
# (a) Clamped-clamped Euler benchmark
# ---------------------------------------------------------------------------


def test_cc_buckling_matches_euler_within_5pct():
    """Clamped-clamped λ must match 4π²EI/L² within 5%.

    Controller-verified: n_seg=16 → λ=69.42 N vs Euler 68.54 N = 1.29%.
    This is the physics accuracy pin for the buckling module at this
    configuration; it MUST remain within 5% to confirm no regression in
    the geometric-stiffness assembly.
    """
    n_seg = 16
    base = _build_cc_beam()
    model = refine_nonlinear_model(base, n_seg)

    # Axial compressive unit load at the free tip (−x direction).
    loads = {"tip": (-1.0, 0.0, 0.0)}

    result = compute_buckling_load_factor(model, loads=loads, fixed_dofs=_CC_FIXED)

    euler = _euler_cc()

    assert result.load_factor is not None, (
        f"Expected a positive λ for clamped-clamped compression; "
        f"got None. notes={result.notes}"
    )
    pct_err = abs(result.load_factor - euler) / euler * 100.0
    assert pct_err < 5.0, (
        f"λ={result.load_factor:.4f} N deviates {pct_err:.2f}% from "
        f"Euler 4π²EI/L²={euler:.4f} N (tolerance 5%). "
        f"notes={result.notes}"
    )


# ---------------------------------------------------------------------------
# (b) Tension case → load_factor=None / stable=True
# ---------------------------------------------------------------------------


def test_tension_case_stable():
    """Tensile axial load → K_g stabilises → load_factor=None → stable=True.

    The geometric stiffness under tension is positive semi-definite; no
    positive eigenvalue of K_m φ = −λ K_g φ exists.  The function must
    return load_factor=None and the BucklingVerdict stable=True.
    """
    n_seg = 16
    base = _build_cc_beam()
    model = refine_nonlinear_model(base, n_seg)

    # Tensile unit load (+x direction).
    loads = {"tip": (+1.0, 0.0, 0.0)}

    result = compute_buckling_load_factor(model, loads=loads, fixed_dofs=_CC_FIXED)

    assert result.load_factor is None, (
        f"Expected load_factor=None for tension case; "
        f"got {result.load_factor}. notes={result.notes}"
    )
    assert result.status == "tension_dominated"
    assert result.notes, "notes field must be non-empty for the None case"


# ---------------------------------------------------------------------------
# (c) Builder composition — verify_buckling round-trip
# ---------------------------------------------------------------------------


def test_verify_buckling_builder_comp_round_trip():
    """verify_buckling over 'single_blade_cantilever' returns a well-formed verdict.

    Checks:
    - BucklingVerdict returned (no exception).
    - to_dict() contains no Inf/NaN sentinel values.
    - JSON round-trip clean (all values serialisable).
    - n_nodes > 0 (FE model was actually built).
    - load_factor type consistency: float or None, not Inf.
    """
    comp = get_example("single_blade_cantilever")
    verdict = verify_buckling(comp)

    assert isinstance(verdict, BucklingVerdict), (
        f"Expected BucklingVerdict; got {type(verdict)}"
    )
    assert verdict.n_nodes > 0, "FE model has zero nodes — lowering may have failed"

    # Type consistency.
    if verdict.load_factor is not None:
        assert isinstance(verdict.load_factor, float)
        assert math.isfinite(verdict.load_factor), (
            f"load_factor={verdict.load_factor} is not finite"
        )

    # to_dict must be JSON-serialisable with no Inf/NaN.
    d = verdict.to_dict()
    json_str = json.dumps(d)   # raises if not serialisable
    roundtrip = json.loads(json_str)

    # No Inf/NaN in numeric fields.
    for key in ("load_factor", "buckling_load_n"):
        val = roundtrip.get(key)
        if val is not None:
            assert math.isfinite(val), (
                f"to_dict()[{key!r}]={val} is not finite after JSON round-trip"
            )

    # buckles and stable are consistent.
    assert isinstance(verdict.has_buckling_root, bool)
    assert isinstance(verdict.safe_under_declared_load, bool)
    assert isinstance(verdict.stable, bool)
    # buckles and stable are mutually exclusive when load_factor is not None.
    if verdict.load_factor is not None:
        # A finite positive load_factor → has_buckling_root=True, stable=False.
        assert verdict.has_buckling_root == (verdict.load_factor > 0.0)
        # safe iff the critical factor is >= 1 (here >0 means a root exists)
        assert verdict.safe_under_declared_load == (verdict.load_factor >= 1.0)
        assert not verdict.stable
    else:
        # A missing factor is safe only for a verified negative spectrum.
        assert not verdict.has_buckling_root
        assert verdict.safe_under_declared_load == verdict.stable
        assert verdict.stable == (verdict.status == "tension_dominated")


# ---------------------------------------------------------------------------
# (d) XFAIL-STRICT — snap-through / limit-point divergence
# ---------------------------------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason=(
        "The LOAD-CONTROLLED Newton-Raphson solver diverges at the snap-through "
        "limit point of a pre-arched clamped-clamped beam under axial compression "
        "past λ — by design, it cannot trace the negative-stiffness post-buckle "
        "branch. This xfail PINS that documented inability of the load-controlled "
        "path; it is PERMANENT (this test exercises the load-controlled solver, "
        "NOT arc-length). Arc-length continuation (Crisfield) is now implemented "
        "SEPARATELY — nonlinear_arc_length.solve_arc_length, which DOES trace the "
        "snap-through (see test_arc_length.py + docs/experiments/"
        "2026-06-17-arc-length-continuation.md). Use that for bistable/snap-through; "
        "the load-controlled solver here remains divergent at the limit point. "
        "See docs/experiments/2026-06-17-buckling-margin-verifier.md NON-CLAIMS "
        "for the fidelity partitioning. Mirrors the bridge_amplifier xfail pattern."
    ),
)
def test_snap_through_requires_arc_length_continuation():
    """Pre-arched clamped-clamped beam: load-controlled CR diverges at limit point.

    Construction: n_seg=16 clamped-clamped beam with a small initial
    lateral arch (nodes at y = sin(πx/L) × arch_mm).  Under an axial
    compressive load at 1.5 × λ_euler plus a small transverse perturbation,
    the beam will attempt to snap through.  The load-controlled CR solver
    must NOT converge through the limit point.

    The expected behavior (which makes this test FAIL, triggering xfail):
    the CR solver returns converged=True at intermediate steps but loses
    convergence at or before the snap-through load.  We assert converged=True
    through the whole trajectory — this assertion FAILS because the solver
    diverges, which is exactly the documented inability.

    A future arc-length continuation implementation that traces through the
    limit point would produce converged=True throughout, making the assertion
    pass — and thus XPASS, which strict=True correctly surfaces.
    """
    from flexure_designer_gen3.nonlinear_corotational import solve_corotational
    from flexure_designer_gen3.nonlinear_linear_solve import _build_dof_map

    # Build a pre-arched clamped-clamped beam.
    # Arch: nodes at y = arch_mm × sin(π × k/n_seg)
    arch_mm = 0.5  # small initial curvature

    n_seg = 16
    nodes = []
    for k in range(n_seg + 1):
        x = _L_MM * k / n_seg
        y = arch_mm * math.sin(math.pi * k / n_seg)
        name = f"n{k}"
        fixed = k == 0 or k == n_seg
        role = "mount" if fixed else "interior"
        nodes.append(NonlinearNode(name=name, x_mm=x, y_mm=y, role=role, fixed=fixed))

    elements = []
    for k in range(n_seg):
        na, nb = nodes[k], nodes[k + 1]
        dx = nb.x_mm - na.x_mm
        dy = nb.y_mm - na.y_mm
        L_e = math.hypot(dx, dy)
        elements.append(CorotationalBeamElement(
            name=f"e{k}",
            node_a=na.name,
            node_b=nb.name,
            E_mpa=_E_MPA,
            area_mm2=_A_MM2,
            inertia_mm4=_I_MM4,
            length_mm=L_e,
            family="blade",
            blade_count=1,
        ))

    model = NonlinearModel(
        nodes=tuple(nodes),
        elements=tuple(elements),
        input_port="n0",
        output_port=f"n{n_seg}",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )

    euler = _euler_cc()
    # Apply 1.5× the Euler load (compressive = −x) plus a tiny transverse push.
    # Both ends are clamped; tip Fx drives compression, small Fy is the perturbation.
    load_x = -1.5 * euler          # compressive, well past λ
    load_y_perturb = 0.01 * euler  # small transverse perturbation

    base_loads = {
        f"n{n_seg}": (load_x, load_y_perturb, 0.0),
    }
    # Clamped-clamped BCs: base fully clamped; tip clamped in y+rz,
    # tip x left free so the compressive Fx load can do work.
    fixed_dofs = [
        (nodes[0].name, 0), (nodes[0].name, 1), (nodes[0].name, 2),
        (nodes[-1].name, 1), (nodes[-1].name, 2),
    ]

    # Run the load-controlled CR solver with enough steps to reach the limit.
    cr = solve_corotational(
        model,
        base_loads=base_loads,
        fixed_dofs=fixed_dofs,
        n_steps=20,
        max_iter=40,
    )

    # This assertion is EXPECTED TO FAIL (triggering xfail):
    # the load-controlled solver diverges at/before the snap-through limit
    # point; converged=False is the correct and documented outcome.
    # A future arc-length solver would produce converged=True here → XPASS.
    assert cr.converged, (
        f"CR solver diverged at the snap-through limit point as expected "
        f"(documented inability — arc-length continuation required). "
        f"failure_reason={cr.failure_reason!r}"
    )


def test_buckling_unavailable_without_input_or_on_solver_failure(monkeypatch):
    from dataclasses import replace

    from flexure_designer_gen3.builder.architectures import get_builder

    guide = get_builder("fact_y_guide")({})
    missing = replace(guide, anchors=tuple(a for a in guide.anchors if a.role != "input"))
    unloaded = verify_buckling(missing)
    assert unloaded.status == "no_load"
    assert not unloaded.stable and not unloaded.safe_under_declared_load

    def fail(*args):
        raise RuntimeError("no convergence")

    monkeypatch.setattr("scipy.linalg.eig", fail)
    failed = verify_buckling(guide)
    assert failed.status == "solver_failed"
    assert not failed.stable and not failed.safe_under_declared_load


def test_buckling_factor_uses_declared_stroke():
    from dataclasses import replace

    from flexure_designer_gen3.builder.architectures import get_builder

    guide = get_builder("fact_y_guide")({})
    first = verify_buckling(guide)
    larger = replace(guide, anchors=tuple(
        replace(a, max_stroke_mm=a.max_stroke_mm * 2) if a.role == "input" else a
        for a in guide.anchors))
    second = verify_buckling(larger)
    assert first.reference_force_n > 1
    assert second.reference_force_n == pytest.approx(first.reference_force_n * 2)
    assert second.load_factor == pytest.approx(first.load_factor / 2)
    assert first.buckling_load_n == pytest.approx(second.buckling_load_n)
    assert first.reference_moment_n_mm == 0 and first.buckling_moment_n_mm is None


def test_buckling_extreme_compression_and_all_fixed():
    model = refine_nonlinear_model(_build_cc_beam(), 16)
    loads = {"tip": (-1e10, 0.0, 0.0)}
    result = compute_buckling_load_factor(model, loads, _CC_FIXED)
    assert 0 < result.load_factor < 1e-6
    fixed = [(node.name, i) for node in model.nodes for i in range(3)]
    result = compute_buckling_load_factor(model, loads, fixed)
    assert result.status == "not_evaluated" and result.load_factor is None


def test_rotational_input_reports_only_moment():
    from dataclasses import replace

    from flexure_designer_gen3.builder.architectures import get_builder

    guide = get_builder("fact_y_guide")({})
    rotational = replace(guide, anchors=tuple(
        replace(a, force_axis="theta", force_n=2) if a.role == "input" else a
        for a in guide.anchors))
    result = verify_buckling(rotational)
    assert result.reference_force_n == 0 and result.buckling_load_n is None
    assert result.reference_moment_n_mm == 2
    assert result.buckling_moment_n_mm == pytest.approx(result.load_factor * 2)
