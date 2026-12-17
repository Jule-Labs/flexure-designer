"""Formula reference data (docs/formulas/flexure_formulas.json) and independent checks.

1. The file is consistent: every expression uses only math names and its declared variables,
   every entry has a citation, and every worked example evaluates to its stated value.
2. The hinge closed forms are re-derived by numerical integration of the compliance integrals
   (Lobontiu 2020, Eq. 2.6) and checked at their known limits.
3. Flexure Designer's beam frame, buckling, co-rotational and plate solvers are compared with the
   formulas on several geometries. Each case is allowed the error the source states (or the stated
   discretisation allowance). Known disagreements are expected failures that name the issue.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest
from scipy.integrate import quad

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "scripts"


def _load():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "flexure_formulas", SCRIPTS / "flexure_formulas.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["flexure_formulas"] = mod
    spec.loader.exec_module(mod)
    return mod


ff = _load()
TABLE = ff.formulas()


def test_schema_is_consistent():
    assert ff.validate(ff.load()) == []
    assert 15 <= len(TABLE) <= 40


@pytest.mark.parametrize("fid", sorted(TABLE))
def test_worked_example(fid):
    assert ff.example_error(TABLE[fid]) < 1e-5


@pytest.mark.parametrize(
    "expr", ["__import__('os')", "E.real", "(lambda: 1)()", "open('x')", "x[0]"]
)
def test_expressions_are_restricted(expr):
    with pytest.raises((ValueError, SyntaxError)):
        ff.expression_names(expr)


# ---------------------------------------------------------------------------
# Closed forms against numerical integration of the compliance integrals
# ---------------------------------------------------------------------------

E, W = 200e9, 0.01


def _integrals(thickness, length):
    """Fixed-free member, origin at the free end: (C_ux_Fx, C_uy_Fy, C_theta_M)."""

    def inertia(x):
        return W * thickness(x) ** 3 / 12

    kw = {"limit": 400}
    return (
        quad(lambda x: 1 / (E * W * thickness(x)), 0, length, **kw)[0],
        quad(lambda x: x * x / (E * inertia(x)), 0, length, **kw)[0],
        quad(lambda x: 1 / (E * inertia(x)), 0, length, **kw)[0],
    )


def _circle(r, t):
    return lambda x: t + 2 * (r - math.sqrt(max(r * r - (x - r) ** 2, 0.0)))


def _ellipse(a, b, t):
    return lambda x: t + 2 * b * (1 - math.sqrt(max(1 - ((x - a) / a) ** 2, 0.0)))


def _fillet(length, r, t):
    def f(x):
        c = r if x < r else (length - r if x > length - r else None)
        return t if c is None else t + 2 * (r - math.sqrt(max(r * r - (x - c) ** 2, 0.0)))

    return f


def _ev(fid, **kw):
    return ff.evaluate(TABLE[fid], kw)


@pytest.mark.parametrize("r,t", [(5e-3, 0.5e-3), (2e-3, 1e-3), (3e-3, 0.2e-3)])
def test_circular_notch_matches_integrals(r, t):
    cux, cuy, cth = _integrals(_circle(r, t), 2 * r)
    args = {"E": E, "w": W, "t": t, "r": r}
    assert _ev("circular_notch_axial_compliance", **args) == pytest.approx(cux, rel=1e-4)
    assert _ev("circular_notch_deflection_compliance", **args) == pytest.approx(cuy, rel=1e-4)
    assert _ev("circular_notch_rotation_compliance", **args) == pytest.approx(cth, rel=1e-6)
    # Yong et al. state that the full Paros-Weisbord form equals Lobontiu's.
    assert _ev("circular_notch_rotation_compliance_paros_weisbord", **args) == pytest.approx(
        cth, rel=1e-9
    )


@pytest.mark.parametrize("a,b,t", [(8e-3, 3e-3, 0.5e-3), (5e-3, 1e-3, 0.3e-3)])
def test_elliptical_notch_matches_integral(a, b, t):
    cth = _integrals(_ellipse(a, b, t), 2 * a)[2]
    got = _ev("elliptical_notch_rotation_compliance", E=E, w=W, t=t, a=a, b=b)
    assert got == pytest.approx(cth, rel=1e-6)


@pytest.mark.parametrize("length,r,t", [(10e-3, 2e-3, 0.5e-3), (6e-3, 1e-3, 0.3e-3)])
def test_corner_filleted_matches_integral(length, r, t):
    cth = _integrals(_fillet(length, r, t), length)[2]
    got = _ev("corner_filleted_rotation_compliance", E=E, w=W, t=t, l=length, r=r)
    assert got == pytest.approx(cth, rel=1e-6)


def test_leaf_matches_integrals():
    cux, cuy, cth = _integrals(lambda x: 0.5e-3, 10e-3)
    args = {"E": E, "w": W, "t": 0.5e-3, "l": 10e-3}
    assert _ev("leaf_hinge_axial_compliance", **args) == pytest.approx(cux, rel=1e-9)
    assert _ev("leaf_hinge_deflection_compliance", **args) == pytest.approx(cuy, rel=1e-9)
    assert _ev("leaf_hinge_rotation_compliance", **args) == pytest.approx(cth, rel=1e-9)


def test_limits_between_hinge_shapes():
    t, r = 0.5e-3, 2e-3
    circ = _ev("circular_notch_rotation_compliance", E=E, w=W, t=t, r=r)
    # Corner-filleted hinge: l = 2r is the circular notch, r -> 0 is the leaf.
    assert _ev("corner_filleted_rotation_compliance", E=E, w=W, t=t, l=2 * r, r=r) == pytest.approx(
        circ
    )
    leaf = _ev("leaf_hinge_rotation_compliance", E=E, w=W, t=t, l=8e-3)
    assert _ev(
        "corner_filleted_rotation_compliance", E=E, w=W, t=t, l=8e-3, r=1e-9
    ) == pytest.approx(leaf)
    # An ellipse with equal semi-axes is the circle.
    assert _ev("elliptical_notch_rotation_compliance", E=E, w=W, t=t, a=r, b=r) == pytest.approx(
        circ
    )
    # The thin Paros-Weisbord form is the limit of the exact one as t/r -> 0.
    thin_ratio = _ev("circular_notch_rotation_compliance_thin", E=E, w=W, t=1e-6, r=1e-3) / _ev(
        "circular_notch_rotation_compliance", E=E, w=W, t=1e-6, r=1e-3
    )
    assert thin_ratio == pytest.approx(1.0, abs=2e-3)
    # Fixed-guided leaf: 12EI/L^3; the parallelogram has two, the double parallelogram is half that.
    k = _ev("fixed_guided_beam_stiffness", E=E, w=W, t=t, L=0.03)
    assert _ev("parallelogram_transverse_stiffness", E=E, w=W, t=t, L=0.03) == pytest.approx(2 * k)
    assert _ev("double_parallelogram_transverse_stiffness", E=E, w=W, t=t, L=0.03) == pytest.approx(
        k
    )
    # At zero offset the parallelogram axial stiffness is that of two bars (2EA/L).
    kx0 = _ev("parallelogram_axial_stiffness", E=E, w=W, t=t, L=0.03, Y=0.0)
    assert kx0 == pytest.approx(2 * E * W * t / 0.03)


# ---------------------------------------------------------------------------
# Flexure Designer cross-checks
# ---------------------------------------------------------------------------


def _params():
    for c in ff.checks():
        marks = ()
        if c.issue:
            marks = pytest.mark.xfail(
                strict=True, reason=f"known disagreement, see issue #{c.issue}"
            )
        yield pytest.param(c, id=f"{c.formula}:{c.label}", marks=marks)


@pytest.mark.parametrize("check", _params())
def test_flexure_designer_agrees_within_stated_accuracy(check):
    row = ff.run_check(check, TABLE)
    assert row["ok"], (
        f"{check.formula} [{check.label}]: formula {row['formula_value']:.6g}, "
        f"Flexure Designer {row['fd_value']:.6g}, difference {100 * row['rel_error']:+.2f} % "
        f"> allowed {100 * check.tolerance:.3g} % ({check.basis})"
    )
