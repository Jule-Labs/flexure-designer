"""Regression for the IN-LINE articulation gate (2026-06-18).

The orthogonal-push articulation metric false-negatives IN-LINE mechanisms (input
axis == output axis with a legitimate cross-axis response — e.g. a displacement
INVERTER, whose symmetric levers route an orthogonal push to the output axis too,
so articulation reads ~32 < ART_THRESH=50 despite being a real, clean mechanism).
The additive directionality gate (|out_along|/|out_perp| under the intended load,
read from the same realized solve) unblocks these WITHOUT changing any verdict the
articulation gate already passes.

Pins:
  (a) the synthesized ground-structure INVERTER (a committed fixture) now reads
      verify_realized ok=True / dof_ok=True (it read not_articulating before the fix);
  (b) the additive gate did NOT flip the known-bad fixtures (rigid guided_reducer,
      lone serpentine strand) — they stay dof_ok=False (covered by test_realized_fea
      + test_serpentine; re-pinned here for the rigid reducer as the safety anchor).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.realized_fea import verify_realized

_FIXTURE = Path(__file__).parent / "fixtures" / "ground_structure_inverter.json"



@pytest.mark.slow
def test_inline_inverter_now_articulates():
    """The synthesized in-line displacement inverter passes verify_realized via the
    directionality gate (it false-negatived on orthogonal-push articulation).

    Pinned on the LEGACY mesh (``flexure_mesh=False``) on purpose: this is the reading the gate
    thresholds (ART_THRESH / DIR_THRESH) were calibrated against. The converged default reads the same
    fixture below the threshold -- see the next test and
    docs/experiments/2026-11-11-realized-fea-converged-default.md."""
    comp = composition_from_dict(json.loads(_FIXTURE.read_text()))
    v = verify_realized(comp, "wire_edm", flexure_mesh=False)
    assert v.ok, f"in-line inverter should pass, got reason={v.reason}"
    assert v.dof_ok, "in-line inverter dof_ok must be True via the directionality gate"


@pytest.mark.slow
def test_inline_inverter_converged_default_reads_below_the_directionality_threshold():
    """FINDING pin (2026-11-11), not an endorsement: under the converged default the in-line inverter
    reads articulation ~31 and directionality ~37 (both < 50), so ``dof_ok`` is False and the verdict is
    ``not_articulating``; the legacy mesh reads directionality ~770. The ratio is the same (-1.00). The
    converged reading is level-stable (directionality 30 / 31 / 37 / 37 / 34 at 2 / 4 / 8 / 16 / 32
    across), so it is not mesh error: the thresholds were calibrated on the old readout. Thresholds are
    deliberately NOT re-tuned here (decision pending, Q-REALIZED-MESH-CONVERGENCE). When that is decided
    this pin and the one above change together."""
    comp = composition_from_dict(json.loads(_FIXTURE.read_text()))
    v = verify_realized(comp, "wire_edm")
    d = v.realized_readout_detail
    assert v.realized_ratio_in_over_out_signed == pytest.approx(-1.0, abs=0.05)
    assert v.ok is False and v.reason == "not_articulating" and v.dof_ok is False
    assert 20.0 < d["articulation"] < 50.0 and 20.0 < d["directionality"] < 50.0


@pytest.mark.slow
def test_rigid_carry_still_fails_the_additive_gate():
    """SAFETY: the additive directionality gate must NOT pass a rigid carry — a
    known-rigid guided_reducer stays dof_ok=False (it fails BOTH metrics)."""
    from flexure_designer_gen3.builder.compact_reducer import (
        build_guided_reducer,
        GUIDED_DEFAULT_PARAMS,
    )

    comp = build_guided_reducer({**GUIDED_DEFAULT_PARAMS, "min_feature_mm": 0.4})
    v = verify_realized(comp, "wire_edm")
    assert v.dof_ok is False, "rigid guided_reducer must stay dof_ok=False"


def test_directionality_uses_mean_absolute_not_signed_means():
    """P1 guard (Codex 2026-06-18): _directionality must use MEAN-ABSOLUTE component
    magnitudes, NOT signed patch means — else an output patch that rotates/shears
    (antisymmetric perpendicular motion) cancels in the signed mean and reads a
    spuriously huge directionality that could false-pass a bad in-line mechanism.

    Fast unit test (synthetic solve, no FEA): a patch moving coherently ALONG x but
    with antisymmetric +y/-y (a rotating/shearing perpendicular field) must read
    directionality ~1 (well below DIR_THRESH), not ~1e30.
    """
    import numpy as np
    from flexure_designer_gen3.builder.realized_fea import _directionality, DIR_THRESH

    out_idx = np.array([0, 1])
    u = np.zeros(4)
    u[0] = u[2] = 1.0          # both nodes move +x (coherent ALONG the output axis)
    u[1], u[3] = +1.0, -1.0    # antisymmetric +y / -y (rotating PERP — cancels signed)
    d = _directionality({"u": u}, {"output_axis": "x", "output_idx": out_idx})
    assert d < DIR_THRESH, f"rotating-patch directionality {d} must be < DIR_THRESH (not a false-pass)"
    assert d == pytest.approx(1.0, abs=0.05), f"expected ~1 (mean-abs), got {d}"


def test_directionality_high_for_clean_inline_output():
    """A clean in-line output (coherent ALONG, ~0 PERP) reads directionality >> DIR_THRESH."""
    import numpy as np
    from flexure_designer_gen3.builder.realized_fea import _directionality, DIR_THRESH

    out_idx = np.array([0, 1])
    u = np.zeros(4)
    u[0] = u[2] = -1.0         # coherent along x (e.g. inversion)
    u[1] = u[3] = 1e-5         # negligible perp
    d = _directionality({"u": u}, {"output_axis": "x", "output_idx": out_idx})
    assert d > DIR_THRESH, f"clean in-line output directionality {d} must be >> DIR_THRESH"
