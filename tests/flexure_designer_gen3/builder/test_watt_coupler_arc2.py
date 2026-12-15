"""Arc 2 evidence pins — WATT coupler counter-rotation probe.

Hardens two Codex-flagged gaps:

1. The counter-rotation probe (``_body_rotation`` in
   ``scripts/experiments/watt_coupler_smoke.py``) had only a prose claim that it
   "measures sign correctly". The fast test below feeds it a SYNTHETIC pure
   rigid-body rotation field (both + and - theta) and asserts it recovers the
   signed angle — so the sign convention is durably pinned, not asserted in a
   docstring.

2. The Step-C honest-negative finding (the decisive compliant crossed Watt does
   NOT counter-rotate; the two secondary links rotate SAME sign) had no
   regression pin. The slow test builds the decisive case and asserts
   ``counter_rotating is False`` with ``sign(theta_L) == sign(theta_R)``. A
   future change that accidentally makes the embodiment counter-rotate will FAIL
   this test, alerting us that the Step-C verdict in
   ``docs/experiments/artifacts/2026-06-17-arc2-watt.json`` has moved.

Durable artifact: ``docs/experiments/artifacts/2026-06-17-arc2-watt.json``.

Import convention mirrors ``tests/test_nrrr_multichain_experiment.py`` (add the
scripts dir to ``sys.path``). ``watt_coupler_smoke`` does a bare sibling import
(``from watt_rrr_chain_smoke import ...``), so ``scripts/experiments`` itself —
not just ``scripts`` — must be on the path.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

_REPO = Path(__file__).resolve().parents[3]
_SCRIPTS_EXP = _REPO / "scripts" / "experiments"
if str(_SCRIPTS_EXP) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_EXP))

from watt_coupler_smoke import (  # noqa: E402
    _body_rotation,
    build_watt_pair,
    probe_counter_rotation,
)


# ---------------------------------------------------------------------------
# FAST: synthetic rigid-rotation recovery (pins the probe's sign convention).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("theta", [3.0e-5, -3.0e-5, 1.2e-4, -1.2e-4])
def test_body_rotation_recovers_synthetic_rigid_rotation(theta):
    """Build a synthetic pure rigid-body rotation displacement field about a
    known centre ``c`` and confirm ``_body_rotation`` recovers ``theta`` with
    the correct sign and magnitude.

    For an infinitesimal in-plane rotation, the displacement of a point at
    ``r`` about centre ``c`` is ``u = theta * (zhat x (r - c))`` i.e.
    ``ux = -theta * (y - cy)``, ``uy = +theta * (x - cx)``. ``_body_rotation``
    samples two patches at ``(cx +/- half_w, cy)`` and computes
    ``(uy_R - uy_L) / (2*half_w)``, which is exactly ``theta`` for this field.
    """
    cx, cy = 50.0, 50.0
    half_w = 9.0

    # A grid of points that includes the two sample patches the probe reads.
    # ``_resolve_patch`` picks the nearest cluster of nodes to the query point,
    # so a dense small grid around each sample location is sufficient.
    xs = np.linspace(cx - 2 * half_w, cx + 2 * half_w, 25)
    ys = np.linspace(cy - 5.0, cy + 5.0, 11)
    gx, gy = np.meshgrid(xs, ys)
    points = np.column_stack([gx.ravel(), gy.ravel()])

    # Rigid-body rotation field about (cx, cy).
    dx = points[:, 0] - cx
    dy = points[:, 1] - cy
    ux = -theta * dy
    uy = +theta * dx
    u = np.empty(2 * len(points))
    u[0::2] = ux
    u[1::2] = uy

    recovered = _body_rotation(points, u, cx, cy, half_w=half_w)

    # Correct sign.
    assert math.copysign(1.0, recovered) == math.copysign(1.0, theta)
    # Correct magnitude (this is exact for a pure rotation field; tol is slack).
    assert recovered == pytest.approx(theta, rel=1e-6, abs=1e-12)


# ---------------------------------------------------------------------------
# SLOW: pin the Step-C honest-negative (decisive Watt does NOT counter-rotate).
# ---------------------------------------------------------------------------
@pytest.mark.slow
def test_watt_compliant_crossed_does_not_counter_rotate():
    """The decisive Arc-2 Watt embodiment — two mirrored RRR chains tied by a
    COMPLIANT blade-hinge coupler in the crossed (anti-parallelogram, mirror_y)
    configuration — does NOT counter-rotate its two secondary links. Both rotate
    the SAME sign. This is the Step-C honest-negative; a future change that
    accidentally produces opposite rotation will fail here.

    Measured (2026-06-17, controller-verified; see
    docs/experiments/artifacts/2026-06-17-arc2-watt.json):
        theta_L          = -9.696692370739723e-05
        theta_R          = -9.694168020519639e-05
        counter_rotating = False
        mag_ratio        = 0.9997396689382761
    """
    comp, info = build_watt_pair(
        arm_dx=10.0, arm_dy=18.0, cross=True,
        coupler_kind="compliant", mirror_y=True,
    )
    cr = probe_counter_rotation(comp, info["rcc_remote"])
    assert "error" not in cr, cr

    tl = cr["theta_L"]
    tr = cr["theta_R"]
    assert math.isfinite(tl) and math.isfinite(tr)

    # Step-C negative: NOT counter-rotating, same sign.
    assert cr["counter_rotating"] is False
    assert math.copysign(1.0, tl) == math.copysign(1.0, tr)

    # Magnitudes near-equal (mirror symmetry) — sanity, not the headline.
    assert cr["mag_ratio"] > 0.9
