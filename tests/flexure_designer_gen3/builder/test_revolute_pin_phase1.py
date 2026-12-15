"""Regression tests for revolute-pin Phase 1 beam-fidelity hypothesis test.

Pins two findings from ``scripts/experiments/revolute_pin_phase1.py``
(2026-06-17):

1. MOMENT-RELEASE CONNECTIVITY: the high-EA/low-EI connector element gives
   truly independent θ DOFs on either side of the joint.
   Test: two collinear fixed-fixed beams with a midspan moment-release connector.
   Metric: theta_L and theta_R at the joint have OPPOSITE signs (not shared).
   Measured: theta_L/theta_R = -1.0000 (exact by symmetry).

2. WATT COUNTER-ROTATION: kept as a FLAWED-SURROGATE RECORD only (NOT a result).

RETRACTION (Codex P1, 2026-06-17): the moment-release connector is NOT a true pin.
In a beam element transverse translational stiffness IS the bending stiffness (EI),
so the near-zero-EI connector LEAKS transverse translation (Δuy ~ 66000 mm across a
pin pair vs Δux ~ 1e-8) — it ties only the axial direction.
test_pin_surrogate_leaks_transverse_translation pins this flaw. The corrected
penalty-MPC re-test showed the ideal-pin WATT linkage is a NEAR-MECHANISM →
linear-static FE is ill-conditioned (garbage magnitudes), so the counter-rotation
sign is NOT rigorous proof — it merely restates the textbook antiparallelogram
kinematic. Whether a buildable, finite-stiffness, REALIZED pin unblocks WATT is
UNANSWERED (needs a kinematic mobility analysis or the fab-model). The WATT/PARA
tests below pin the SURROGATE'S behavior so a change is noticed; they are NOT a
WATT-unblock claim. See the experiment doc RETRACTION + Corrected-test sections.

Artifact: ``docs/experiments/artifacts/2026-06-17-revolute-pin-phase1.json``
Experiment: ``docs/experiments/2026-06-17-revolute-pin-phase1.md``
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

_REPO = Path(__file__).resolve().parents[3]
_SCRIPTS_EXP = _REPO / "scripts" / "experiments"
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from flexure_designer_gen3.nonlinear import (  # noqa: E402
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)
from flexure_designer_gen3.nonlinear_linear_solve import (  # noqa: E402
    solve_linear_frame,
)

# ---------------------------------------------------------------------------
# Shared helpers (mirrors revolute_pin_phase1.py)
# ---------------------------------------------------------------------------
_E_MPA = 200_000.0
_OOP_MM = 10.0
_T_BLADE_MM = 0.5
_A_BLADE = _OOP_MM * _T_BLADE_MM
_I_BLADE = _OOP_MM * _T_BLADE_MM ** 3 / 12.0
_RIGID_RATIO = 1000.0
_A_RIGID = _A_BLADE * _RIGID_RATIO
_I_RIGID = _I_BLADE * _RIGID_RATIO

# Moment-release connector: high EA, near-zero EI (research approximation)
_EPSILON_MM = 0.5
_EA_PIN = 1e6
_EI_PIN = 1e-6
_A_PIN_MM2 = _EA_PIN / _E_MPA
_I_PIN_MM4 = _EI_PIN / _E_MPA


def _node(name, x, y, role="carrier"):
    return NonlinearNode(name=name, x_mm=x, y_mm=y, role=role, fixed=False)


def _blade_elem(name, na, nb, length):
    return CorotationalBeamElement(
        name=name, node_a=na, node_b=nb,
        E_mpa=_E_MPA, area_mm2=_A_BLADE, inertia_mm4=_I_BLADE,
        length_mm=length, family="blade", blade_count=1,
    )


def _rigid_elem(name, na, nb, length):
    return CorotationalBeamElement(
        name=name, node_a=na, node_b=nb,
        E_mpa=_E_MPA, area_mm2=_A_RIGID, inertia_mm4=_I_RIGID,
        length_mm=length, family="rigid_stub", blade_count=1,
    )


def _pin_elem(name, na, nb):
    """Moment-release connector. RESEARCH APPROXIMATION — see module docstring."""
    return CorotationalBeamElement(
        name=name, node_a=na, node_b=nb,
        E_mpa=_E_MPA, area_mm2=_A_PIN_MM2, inertia_mm4=_I_PIN_MM4,
        length_mm=_EPSILON_MM, family="blade", blade_count=1,
    )


def _model(nodes, elements, input_port, output_port):
    return NonlinearModel(
        nodes=tuple(nodes), elements=tuple(elements),
        input_port=input_port, output_port=output_port,
        motion_transforms=(), witness_motion_transforms=(),
        mode="parametric", model_warnings=(),
    )


def _solve(model, loads, fixed_dofs):
    result = solve_linear_frame(model, loads=loads, fixed_dofs=fixed_dofs)
    dof_map = result.dof_map
    u = result.displacements_mm
    return {n: {"ux": float(u[ix]), "uy": float(u[iy]), "theta": float(u[it])}
            for n, (ix, iy, it) in dof_map.items()}


# ---------------------------------------------------------------------------
# TEST 1: WELD produces shared θ (= 0 by symmetry for fixed-fixed midspan load)
# ---------------------------------------------------------------------------

def test_weld_joint_theta_zero_by_symmetry():
    """Two collinear fixed-fixed beams, midspan transverse load.

    WELD at midspan → single shared θ DOF. By symmetry (symmetric structure,
    symmetric load), the midspan rotation is ZERO.
    Measured: theta_joint = 0.0 (exact, double precision).
    """
    L = 20.0
    nodes = [_node("n0", 0.0, 0.0), _node("n1", L, 0.0), _node("n2", 2*L, 0.0)]
    elements = [_blade_elem("bL", "n0", "n1", L), _blade_elem("bR", "n1", "n2", L)]
    model = _model(nodes, elements, "n0", "n2")
    nd = _solve(
        model,
        loads={"n1": (0.0, 1.0, 0.0)},
        fixed_dofs=[("n0", 0), ("n0", 1), ("n0", 2), ("n2", 0), ("n2", 1), ("n2", 2)],
    )
    theta_joint = nd["n1"]["theta"]
    # By symmetry the midspan θ is exactly 0.
    assert theta_joint == pytest.approx(0.0, abs=1e-15), (
        f"weld joint theta should be 0 by symmetry, got {theta_joint}"
    )


# ---------------------------------------------------------------------------
# TEST 2: MOMENT-RELEASE gives opposite-sign θ at the joint
# ---------------------------------------------------------------------------

def test_moment_release_joint_theta_opposite_sign():
    """Two collinear fixed-fixed beams joined by a moment-release connector.

    Under a symmetric midspan transverse load, the LEFT side of the joint
    rotates CW and the RIGHT side rotates CCW (or vice versa) — OPPOSITE signs.

    This is the hallmark of TRUE θ-independence: each beam bends as a
    clamped-pinned segment and rotates independently.

    Measured (2026-06-17): theta_L = +4.800e-3 rad, theta_R = -4.800e-3 rad,
    theta_L / theta_R = -1.0000 (exact by symmetry).

    A future change that accidentally couples the θ DOFs (e.g. merging the pin
    nodes via the union-find) would make theta_L = theta_R = 0 (weld behavior)
    and fail this test.
    """
    L = 20.0
    eps = _EPSILON_MM
    nodes = [
        _node("n0", 0.0, 0.0),
        _node("n1_L", L, 0.0),
        _node("n1_R", L + eps, 0.0),
        _node("n2", 2*L + eps, 0.0),
    ]
    elements = [
        _blade_elem("bL", "n0", "n1_L", L),
        _pin_elem("pin", "n1_L", "n1_R"),
        _blade_elem("bR", "n1_R", "n2", L),
    ]
    model = _model(nodes, elements, "n0", "n2")
    nd = _solve(
        model,
        loads={"n1_L": (0.0, 0.5, 0.0), "n1_R": (0.0, 0.5, 0.0)},
        fixed_dofs=[("n0", 0), ("n0", 1), ("n0", 2), ("n2", 0), ("n2", 1), ("n2", 2)],
    )
    theta_L = nd["n1_L"]["theta"]
    theta_R = nd["n1_R"]["theta"]

    # Must be nonzero (beam actually bends).
    assert abs(theta_L) > 1e-10, f"theta_L should be nonzero, got {theta_L}"
    assert abs(theta_R) > 1e-10, f"theta_R should be nonzero, got {theta_R}"

    # Must be OPPOSITE sign (θ independence).
    assert math.copysign(1.0, theta_L) != math.copysign(1.0, theta_R), (
        f"theta_L ({theta_L:+.4e}) and theta_R ({theta_R:+.4e}) should have "
        f"opposite signs (independent θ DOFs), but they share the same sign."
    )

    # Symmetric setup → equal magnitudes (within 1% due to eps offset).
    ratio = abs(theta_L / theta_R)
    assert ratio == pytest.approx(1.0, rel=0.01), (
        f"|theta_L| / |theta_R| = {ratio:.4f}, expected ~1.0 (symmetric case)"
    )

    # Pin the measured values (2026-06-17). A change that alters these by
    # more than 1% signals a structural model change.
    assert theta_L == pytest.approx(4.800e-3, rel=0.01), (
        f"theta_L = {theta_L:.4e}, expected ~4.800e-3 rad"
    )
    assert theta_R == pytest.approx(-4.800e-3, rel=0.01), (
        f"theta_R = {theta_R:.4e}, expected ~-4.800e-3 rad"
    )


# ---------------------------------------------------------------------------
# TEST 3: WATT 4-bar — parallelogram control gives same-sign rotation
# ---------------------------------------------------------------------------

def _build_watt_fourbar(crossed: bool):
    """Build the Watt 4-bar linkage (mirrors revolute_pin_phase1._build_watt_fourbar)."""
    W = 80.0
    H = 30.0
    cx = W / 2.0
    eps = _EPSILON_MM

    portL_y = H
    portR_y = -H if crossed else H

    def _rlen(xa, ya, xb, yb):
        return math.hypot(xb - xa, yb - ya)

    nodes = [
        _node("gnd_L", 0.0, 0.0, "mount"),
        _node("portL_arm", 0.0, portL_y),
        _node("portL_cpl", eps, portL_y),
        _node("gnd_R", W, 0.0, "mount"),
        _node("portR_arm", W, portR_y),
        _node("portR_cpl", W + eps, portR_y),
    ]
    centre_y = 0.5 * (portL_y + portR_y)
    nodes += [
        _node("centre_L", cx, centre_y),
        _node("centre_R", cx + eps, centre_y),
    ]
    elements = [
        _rigid_elem("secL", "gnd_L", "portL_arm", _rlen(0, 0, 0, portL_y)),
        _pin_elem("pin_portL", "portL_arm", "portL_cpl"),
        _rigid_elem("secR", "gnd_R", "portR_arm", _rlen(W, 0, W, portR_y)),
        _pin_elem("pin_portR", "portR_arm", "portR_cpl"),
        _pin_elem("pin_centre", "centre_L", "centre_R"),
        _rigid_elem("linkL", "portL_cpl", "centre_L",
                    _rlen(eps, portL_y, cx, centre_y)),
        _rigid_elem("linkR", "portR_cpl", "centre_R",
                    _rlen(W + eps, portR_y, cx + eps, centre_y)),
    ]
    model = _model(nodes, elements, "portL_arm", "portR_arm")
    fixed_dofs = [
        ("gnd_L", 0), ("gnd_L", 1),   # pin L ground (xy fixed, θ free)
        ("gnd_R", 0), ("gnd_R", 1),   # pin R ground (xy fixed, θ free)
    ]
    return model, fixed_dofs


def test_watt_fourbar_parallelogram_same_sign():
    """Parallelogram (non-crossed) 4-bar: secondary arms rotate in the SAME direction.

    This is the control case. The moment-release joints should propagate the
    drive moment through the linkage with same-sign output.
    """
    model, fixed_dofs = _build_watt_fourbar(crossed=False)
    nd = _solve(model, loads={"portL_arm": (0.0, 0.0, 1.0)}, fixed_dofs=fixed_dofs)
    theta_L = nd["portL_arm"]["theta"]
    theta_R = nd["portR_arm"]["theta"]

    assert abs(theta_L) > 1e-6, f"theta_L should be nonzero, got {theta_L}"
    assert abs(theta_R) > 1e-6, f"theta_R should be nonzero, got {theta_R}"
    # Same sign.
    assert math.copysign(1.0, theta_L) == math.copysign(1.0, theta_R), (
        f"PARA control: theta_L ({theta_L:+.4e}) and theta_R ({theta_R:+.4e}) "
        f"should have the SAME sign."
    )
    # Nearly equal magnitude (symmetric geometry).
    ratio = abs(theta_L / theta_R)
    assert ratio == pytest.approx(1.0, rel=0.02), (
        f"PARA control: |theta_L| / |theta_R| = {ratio:.4f}, expected ~1.0"
    )


# ---------------------------------------------------------------------------
# TEST 4: WATT 4-bar — antiparallelogram (crossed) gives OPPOSITE-sign rotation
# ---------------------------------------------------------------------------

def test_watt_fourbar_antiparallelogram_counter_rotates():
    """FLAWED-SURROGATE RECORD — NOT a validated WATT result (Codex P1, 2026-06-17).

    Pins the OBSERVED behavior of the flawed Phase-1 surrogate (crossed routing →
    opposite-sign θ). BUT the high-EA/near-zero-EI connector is NOT a true pin: it
    LEAKS transverse translation (see test_pin_surrogate_leaks_transverse_translation),
    so this counter-rotation is NOT evidence a TRUE assembled pin unblocks WATT. The
    corrected penalty-MPC re-test showed the ideal-pin linkage is a near-mechanism →
    the linear-static solve is ill-conditioned (garbage magnitudes ~1e5+ rad). The
    opposite sign merely restates the textbook antiparallelogram kinematic; it is
    NOT a rigorous beam-fidelity proof. Kept as a regression on the surrogate's
    behavior, not as a WATT-unblock claim. See the experiment doc RETRACTION +
    Corrected-test sections.
    """
    model, fixed_dofs = _build_watt_fourbar(crossed=True)
    nd = _solve(model, loads={"portL_arm": (0.0, 0.0, 1.0)}, fixed_dofs=fixed_dofs)
    theta_L = nd["portL_arm"]["theta"]
    theta_R = nd["portR_arm"]["theta"]

    assert abs(theta_L) > 1e-6, f"theta_L should be nonzero, got {theta_L}"
    assert abs(theta_R) > 1e-6, f"theta_R should be nonzero, got {theta_R}"

    # OPPOSITE sign — the headline finding.
    assert math.copysign(1.0, theta_L) != math.copysign(1.0, theta_R), (
        f"WATT anti-para: theta_L ({theta_L:+.4e}) and theta_R ({theta_R:+.4e}) "
        f"should have OPPOSITE signs (counter-rotating). "
        f"If they are same-sign, the Watt mechanism is NOT unblocked."
    )

    # Magnitude ratio close to 1 (imperfect due to eps offset).
    ratio = abs(theta_L / theta_R)
    assert ratio == pytest.approx(1.0, rel=0.05), (
        f"WATT anti-para: |theta_L| / |theta_R| = {ratio:.4f}, expected ~1.0"
    )


# ---------------------------------------------------------------------------
# TEST 5: the durable lesson — the surrogate is NOT a true pin (leaks transverse)
# ---------------------------------------------------------------------------

def test_pin_surrogate_leaks_transverse_translation():
    """The high-EA/near-zero-EI connector is NOT a true pin: it leaks TRANSVERSE
    translation (Codex P1, 2026-06-17). A true pin must keep BOTH ux and uy of the
    two joined nodes ~coincident and release only relative θ. In a beam element
    transverse stiffness IS the bending stiffness (EI), so near-zero EI releases
    transverse translation too.

    This pins the FLAW as a permanent regression: the relative transverse (uy) slip
    across a pin pair is HUGE compared to the axial (ux) slip. Until a true-pin
    mechanism (translational MPC / moment-release with finite transverse stiffness)
    is implemented, the surrogate must NOT be treated as a validated pin, and the
    WATT counter-rotation it produces is NOT a true-pin result.
    """
    model, fixed_dofs = _build_watt_fourbar(crossed=True)
    nd = _solve(model, loads={"portL_arm": (0.0, 0.0, 1.0)}, fixed_dofs=fixed_dofs)
    d_ux = abs(nd["portL_arm"]["ux"] - nd["portL_cpl"]["ux"])  # axial — tied
    d_uy = abs(nd["portL_arm"]["uy"] - nd["portL_cpl"]["uy"])  # transverse — leaks
    # Axial tie holds; transverse slip is many orders larger → NOT a pin.
    assert d_uy > 1.0, f"expected large transverse leak, got Δuy={d_uy:.3e}"
    assert d_uy > 1e6 * (d_ux + 1e-30), (
        f"surrogate should leak transverse: Δuy={d_uy:.3e} not >> Δux={d_ux:.3e}. "
        f"If this fails because Δuy is now small, a TRUE pin may have been implemented "
        f"— revisit the WATT conclusion."
    )
