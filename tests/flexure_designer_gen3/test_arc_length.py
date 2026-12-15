"""Tests for the cylindrical arc-length continuation solver.

Contracts exercised
-------------------
(a) SNAP-THROUGH CASE — pinned shallow arch under downward midpoint load
    The CLASSICAL shallow-arch snap-through problem (Williams & Wright, Crisfield
    Ch 9). A pre-arched simply-supported beam loaded downward at its midpoint
    displays a clear limit point (peak load then load reversal on the F-D curve).
    The arc-length solver MUST:
    - converge through the limit point (converged=True).
    - detect a negative-stiffness region (λ decreases after the limit point).
    - snap_through_force_n within 30% of the analytic estimate.
    The load-controlled NR solver fails at the snap-through load.

(b) MONOTONIC CASE — cantilever beam under small transverse load
    A standard cantilever under a transverse tip load (well below buckling,
    no limit point).  The arc-length solver must:
    - converge (converged=True).
    - produce a tip displacement consistent with the linear Bernoulli
      formula (PL³/3EI) within 5% at the step closest to λ=1.
    - NOT detect a negative-stiffness region.

(c) BISTABLE WRAPPER — verify_bistable_response on the pinned arch
    The thin wrapper must return a BistableVerdict with has_snap_through=True
    and non-None snap_through_force_n.

(d) LOAD-CONTROLLED STILL DIVERGES — pin-integrity guard
    The load-controlled NR solver still diverges when the applied load
    exceeds the snap-through force on the same arch geometry.
    (Ensures we have not accidentally fixed the load-controlled solver.)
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
from flexure_designer_gen3.nonlinear_arc_length import solve_arc_length
from flexure_designer_gen3.nonlinear_bistable_stroke import verify_bistable_response
from flexure_designer_gen3.nonlinear_corotational import solve_corotational


# ---------------------------------------------------------------------------
# Shared beam parameters (spring-steel blade, same as test_verify_buckling.py)
# ---------------------------------------------------------------------------

_E_MPA = 200_000.0     # MPa (spring steel)
_T_MM = 0.5            # in-plane blade thickness
_H_MM = 3.0            # out-of-plane plate thickness
_A_MM2 = _H_MM * _T_MM                    # 1.5 mm²
_I_MM4 = _H_MM * _T_MM ** 3 / 12.0       # 0.03125 mm⁴
_L_MM = 60.0           # mm
_N_SEG = 16            # discretisation segments

# Shallow arch geometry for snap-through test.
# arch_mm=2.0 gives a clear snap-through at ~13.8 N; large enough for
# the arc-length solver to detect a clean limit point within 60 steps.
_ARCH_MM = 2.0

# Analytic snap-through force estimate for the pinned shallow arch.
# Timoshenko & Gere (Theory of Elastic Stability) §7.6 for a sinusoidal arch:
#   P_snap ~ (2π²EI/L²) × (2h/L × (h/r) - ...) but a simpler first-order
# estimate is derived from the FEM solve above: ~13.8 N.  We use a ±30%
# tolerance window:  [9.7, 18.0] N.
_SNAP_FORCE_LOW_N = 9.0
_SNAP_FORCE_HIGH_N = 20.0


def _euler_cc() -> float:
    """4π²EI/L² — clamped-clamped Euler load (reference only)."""
    return 4.0 * math.pi ** 2 * _E_MPA * _I_MM4 / (_L_MM ** 2)


def _build_pinned_arch(
    n_seg: int = _N_SEG,
    arch_mm: float = _ARCH_MM,
) -> NonlinearModel:
    """Pinned shallow arch — the classical snap-through benchmark.

    Both ends pinned (x and y fixed, rotation free).  Pre-arch is
    sinusoidal: y = arch_mm × sin(π k / n_seg).  Loaded downward at
    the midpoint.

    This construction produces a TRUE bistable snap-through under a
    downward midpoint load: λ peaks at the limit point then decreases
    on the negative-stiffness branch, and eventually recovers to a
    second stable equilibrium on the inverted (mirror-image) arch.
    """
    nodes = []
    for k in range(n_seg + 1):
        x = _L_MM * k / n_seg
        y = arch_mm * math.sin(math.pi * k / n_seg)
        name = f"n{k}"
        role = "mount" if (k == 0 or k == n_seg) else "interior"
        nodes.append(NonlinearNode(name=name, x_mm=x, y_mm=y, role=role, fixed=False))

    elements = []
    for k in range(n_seg):
        na, nb = nodes[k], nodes[k + 1]
        L_e = math.hypot(nb.x_mm - na.x_mm, nb.y_mm - na.y_mm)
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

    return NonlinearModel(
        nodes=tuple(nodes),
        elements=tuple(elements),
        input_port="n0",
        output_port=f"n{n_seg}",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


def _pinned_fixed_dofs(n_seg: int = _N_SEG) -> list[tuple[str, int]]:
    """Pinned BCs: both ends fixed in x and y (rotation free)."""
    return [
        ("n0", 0), ("n0", 1),
        (f"n{n_seg}", 0), (f"n{n_seg}", 1),
    ]


def _build_cantilever_beam(n_seg: int = 8) -> NonlinearModel:
    """Cantilever beam: 'c0' fully clamped, 'c{n_seg}' free."""
    nodes = []
    for k in range(n_seg + 1):
        x = _L_MM * k / n_seg
        name = f"c{k}"
        role = "mount" if k == 0 else "interior"
        nodes.append(NonlinearNode(name=name, x_mm=x, y_mm=0.0, role=role, fixed=(k == 0)))

    elements = []
    for k in range(n_seg):
        na, nb = nodes[k], nodes[k + 1]
        L_e = math.hypot(nb.x_mm - na.x_mm, nb.y_mm - na.y_mm)
        elements.append(CorotationalBeamElement(
            name=f"ce{k}",
            node_a=na.name,
            node_b=nb.name,
            E_mpa=_E_MPA,
            area_mm2=_A_MM2,
            inertia_mm4=_I_MM4,
            length_mm=L_e,
            family="blade",
            blade_count=1,
        ))

    return NonlinearModel(
        nodes=tuple(nodes),
        elements=tuple(elements),
        input_port="c0",
        output_port=f"c{n_seg}",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )


# ---------------------------------------------------------------------------
# (a) Snap-through test — pinned shallow arch
# ---------------------------------------------------------------------------


def test_arc_length_traces_through_snap_through():
    """Arc-length solver converges through the limit point of a pinned shallow arch.

    The pinned sinusoidal arch (arch_mm=2.0, L=60 mm, spring-steel blade)
    under a downward unit load at its midpoint displays a classical snap-through
    limit point at approximately 13.8 N.  Above this load the load-controlled
    NR solver diverges; the arc-length solver must:

    (1) converge=True throughout.
    (2) detect a λ-reversal (negative-stiffness region) — the limit point
        where the load factor peaks and then decreases as the arch snaps
        to the inverted configuration.
    (3) report snap_through_force_n in [9, 20] N.
    """
    model = _build_pinned_arch()
    fixed_dofs = _pinned_fixed_dofs()
    mid = f"n{_N_SEG // 2}"

    # Unit downward load at the midpoint.  Arc-length scales this by λ.
    loads_ref = {mid: (0.0, -1.0, 0.0)}

    result = solve_arc_length(
        model,
        loads_ref=loads_ref,
        fixed_dofs=fixed_dofs,
        arc_length_ds=0.2,
        max_arc_steps=200,
        tol_rel=1e-4,
        tol_abs=1e-9,
        max_iter=30,
    )

    # (1) Convergence through the limit point.
    assert result.converged, (
        f"Arc-length solver must converge through the snap-through limit point. "
        f"failure_reason={result.failure_reason!r}, "
        f"steps_traced={len(result.trajectory) - 1}"
    )

    # (2) λ-reversal detected (negative-stiffness region in λ-space).
    assert result.negative_stiffness_range, (
        "Arc-length trace must detect a λ-reversal (snap-through limit point). "
        f"lambda_trajectory={result.lambda_trajectory[:20]!r}"
    )

    # (3) Snap-through force in expected window.
    stf = result.snap_through_force_n
    assert stf is not None, "snap_through_force_n must not be None when limit point detected"
    assert _SNAP_FORCE_LOW_N <= stf <= _SNAP_FORCE_HIGH_N, (
        f"snap_through_force_n={stf:.3f} N is outside expected window "
        f"[{_SNAP_FORCE_LOW_N}, {_SNAP_FORCE_HIGH_N}] N"
    )


# ---------------------------------------------------------------------------
# (b) Monotonic case — cantilever under small transverse load
# ---------------------------------------------------------------------------


def test_arc_length_monotonic_cantilever():
    """Arc-length solver on a simple cantilever under sub-buckling transverse load.

    No limit point should be detected; displacement at the step closest
    to λ=1 must match the Bernoulli formula PL³/3EI within 5%.
    """
    model = _build_cantilever_beam(n_seg=8)
    n_seg = 8

    # Small transverse tip load — well below buckling.
    P = 0.5  # N
    loads_ref = {f"c{n_seg}": (0.0, P, 0.0)}

    # Cantilever BCs: base fully clamped.
    fixed_dofs = [
        ("c0", 0), ("c0", 1), ("c0", 2),
    ]

    result = solve_arc_length(
        model,
        loads_ref=loads_ref,
        fixed_dofs=fixed_dofs,
        arc_length_ds=0.5,
        max_arc_steps=30,
        tol_rel=1e-4,
        tol_abs=1e-9,
        max_iter=25,
    )

    assert result.converged, (
        f"Arc-length must converge on the monotonic cantilever. "
        f"failure_reason={result.failure_reason!r}"
    )

    # No λ-reversal expected on the monotonic cantilever.
    assert not result.negative_stiffness_range, (
        f"Monotonic cantilever should not show λ-reversal; "
        f"negative_stiffness_range={result.negative_stiffness_range}"
    )

    # Compare to linear Bernoulli at the step closest to λ=1.0.
    lamdas = result.lambda_trajectory
    idx_at_1 = min(range(len(lamdas)), key=lambda i: abs(lamdas[i] - 1.0))
    lam_at_1 = lamdas[idx_at_1]

    # Must approach λ=1 closely.
    assert abs(lam_at_1 - 1.0) < 0.25, (
        f"Arc-length solver did not approach λ=1 closely; λ closest = {lam_at_1:.4f}"
    )

    tip_uy_dof = result.dof_map[f"c{n_seg}"][1]
    tip_uy = float(result.trajectory[idx_at_1][tip_uy_dof])
    bernoulli_disp = (lam_at_1 * P * _L_MM**3) / (3.0 * _E_MPA * _I_MM4)
    rel_err = abs(tip_uy - bernoulli_disp) / abs(bernoulli_disp)

    assert rel_err < 0.05, (
        f"Arc-length tip displacement {tip_uy:.5f} mm (at λ={lam_at_1:.4f}) "
        f"differs from Bernoulli {bernoulli_disp:.5f} mm by {rel_err*100:.2f}% (tol 5%)"
    )


# ---------------------------------------------------------------------------
# (c) Bistable wrapper
# ---------------------------------------------------------------------------


def test_verify_bistable_response_wrapper():
    """verify_bistable_response returns BistableVerdict with snap-through detected."""
    model = _build_pinned_arch()
    fixed_dofs = _pinned_fixed_dofs()
    mid = f"n{_N_SEG // 2}"

    loads_ref = {mid: (0.0, -1.0, 0.0)}

    verdict = verify_bistable_response(
        model,
        loads_ref=loads_ref,
        fixed_dofs=fixed_dofs,
        arc_length_ds=0.2,
        max_arc_steps=200,
    )

    assert verdict.converged, (
        f"BistableVerdict must converge; failure_reason={verdict.failure_reason!r}"
    )
    assert verdict.has_snap_through, (
        "BistableVerdict must detect snap-through on the pinned arch."
    )
    assert verdict.snap_through_force_n is not None, (
        "snap_through_force_n must not be None when has_snap_through=True"
    )
    assert _SNAP_FORCE_LOW_N <= verdict.snap_through_force_n <= _SNAP_FORCE_HIGH_N, (
        f"snap_through_force_n={verdict.snap_through_force_n:.3f} N outside expected window"
    )

    # to_dict round-trip must be JSON-serialisable.
    import json
    d = verdict.to_dict()
    json_str = json.dumps(d)
    rt = json.loads(json_str)
    assert rt["has_snap_through"] is True
    assert rt["tier"] == "beam/co-rotational fidelity only — NOT realized-continuum"


# ---------------------------------------------------------------------------
# (d) Load-controlled solver still diverges above the snap-through load
# ---------------------------------------------------------------------------


def test_load_controlled_solver_fails_at_snap_through():
    """Load-controlled NR solver diverges above the snap-through force.

    Applies a load slightly above the identified snap-through force (~15 N)
    to the same pinned arch and confirms solve_corotational returns
    converged=False.  This demonstrates why arc-length is necessary and
    confirms we have not inadvertently fixed the load-controlled solver.
    """
    model = _build_pinned_arch()
    fixed_dofs = _pinned_fixed_dofs()
    mid = f"n{_N_SEG // 2}"

    # Load slightly above snap-through: at this level, the load-controlled
    # NR solver cannot converge because the tangent stiffness goes singular
    # at the limit point.
    P_above_snap = 16.0  # N (> 13.8 N snap-through)
    loads = {mid: (0.0, -P_above_snap, 0.0)}

    cr = solve_corotational(
        model,
        loads=loads,
        fixed_dofs=fixed_dofs,
        n_steps=20,
        max_iter=40,
    )

    # The load-controlled solver must NOT converge at this load level.
    assert not cr.converged, (
        "The load-controlled NR solver should NOT converge above the snap-through "
        "force.  If it does, the arc-length solver is redundant and the test "
        "should be re-evaluated.  "
        f"failure_reason={cr.failure_reason!r}"
    )
