"""Arc P evidence pin — Scott-Russell compact straddle-pivot honest-negative.

RE-PINNED 2026-11-10 (history kept below, June text untouched). The June pin said "gain < 1
(0.994): not an amplifier". That reading came from the realized-FEA anchor READOUT, which averaged
|u| over a 1.5 mm disc around each anchor and so diluted the rigid arm's far-end displacement
(unsigned, swallowing ground / near-pivot nodes). The corrected readout (signed rigid-body fit over
the anchor's own host body, evaluated at the anchor point; arm fit residual ~6e-6) reads
``realized_gain_output_over_input = 1.3648`` for the SAME geometry. The mount-pad fix of the same
day changes nothing here (every mount sits on a blade root; the plate WKT is unchanged). So the
corrected truth is: the compact straddle Scott-Russell DOES amplify, by ~1.36x -- but that is far
below the design intent (ideal tan(alpha) ~ 3.36, Day-93 beam-audit amp ~ 2.13), the output is
NOT a straight line (parasitic 4.07 >> 0.5) and the mechanism does not articulate
(``reason="not_articulating"``). The pin below now asserts that corrected, still-negative picture.

A Codex review flagged that the Arc-P headline numbers lacked a durable JSON
artifact + a regression pin (the campaign contract requires both). The artifact
is ``docs/experiments/artifacts/2026-06-17-arcP-scott-russell.json``; this file
is the regression pin.

The Arc-P finding is a NEGATIVE scoped to the compact builder embodiments: the
compiled Scott-Russell straddle-pivot does NOT amplify (it translates ~1:1) and
its output does NOT trace a straight line (large parasitic ratio). The slow test
below builds that decisive embodiment and asserts the SIGN of the negative:

  * gate_manufacturability(wire_edm) passes (the part is buildable — the finding
    is about KINEMATICS, not manufacturability);
  * (JUNE 2026, superseded) realized_gain_output_over_input < 1.0 — it is NOT an amplifier.
    Now: gain pinned at 1.417 +- 3 % (converged default; was 1.365 +- 5 % on the legacy mesh) and asserted to stay below the design intent (2.13);
  * realized_parasitic_ratio > 0.5 — the output is NOT a clean straight line.

Measured (2026-06-17, controller-verified; see the artifact; gain affected by the readout defect):
    gate_manufacturability.passed     = True
    realized_gain_output_over_input   = 0.9941121030474406   (< 1, not amplifying)
    realized_parasitic_ratio          = 4.007744081144776    (>> 0.5, not straight)
    dof_ok                            = False
    articulation                      = 42.70150304965473    (< ART_THRESH 50)
    verify_realized.ok                = False (reason="not_articulating")

Import convention mirrors tests/flexure_designer_gen3/builder/test_watt_coupler_arc2.py
(add ``scripts/experiments`` itself to ``sys.path``; the smoke does bare sibling
imports). The ``slow`` marker is registered in pyproject.toml.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
_SCRIPTS_EXP = _REPO / "scripts" / "experiments"
if str(_SCRIPTS_EXP) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_EXP))

import flexure_designer_gen3.builder  # noqa: F401,E402  (registers primitives)
from flexure_designer_gen3.builder.manufacturability_gate import (  # noqa: E402
    gate_manufacturability,
)
from flexure_designer_gen3.builder.realized_fea import verify_realized  # noqa: E402

from scott_russell_smoke import build_scott_russell  # noqa: E402


@pytest.mark.slow
def test_scott_russell_compact_straddle_is_not_an_amplifier():
    """The compact straddle-pivot Scott-Russell embodiment is manufacturable but
    does NOT amplify and does NOT straighten — the Arc-P honest-negative.

    Asserts the SIGN of the negative, not the exact magnitudes, so the pin is
    robust to small mesh/solver drift while still catching a real regression
    (an accidental amplifier, or an accidental straight-line output).
    """
    comp, _info = build_scott_russell(
        {"pivot_style": "straddle", "pivot_blade_len_mm": 12.0}
    )

    # Manufacturable: the finding is kinematic, not a build failure.
    gate = gate_manufacturability(comp, "wire_edm")
    assert gate.passed is True, [f.message for f in gate.failures]

    vr = verify_realized(comp, "wire_edm", target_ratio=None)
    gain = vr.realized_gain_output_over_input
    parasitic = vr.realized_parasitic_ratio
    assert gain is not None and parasitic is not None, (gain, parasitic)

    # Converged default (2026-11-11): gain 1.4166 at 8 across, 1.4169 at 16 (legacy CST mesh, 2026-11-10
    # readout: 1.3648; June, diluted readout: 0.994). Modest amplification, far below the design intent
    # -- pin the measurement with a tolerance and the "still well short of intent" claim, so a real
    # move of the verdict fails loudly here. (The converged mesher needs its retry at 8 across on this
    # plate: gmsh cannot mesh it at exactly 8 or 16 -- see test_realized_mesh.)
    # Ground-clamp fix (2026-11-11, docs/experiments/2026-11-11-realized-fea-ground-clamp.md): the mount
    # discs no longer clamp flexure nodes, gain 1.4166 -> 1.262 (n=8). Old pin 1.417 +- 3 %.
    assert gain == pytest.approx(1.262, rel=0.03), f"gain moved: {gain!r}"
    assert gain < 0.75 * 2.13, "claimed to be far below the Day-93 beam-audit amp (~2.13) / ideal 3.36"
    assert vr.ok is False and vr.reason == "not_articulating", (vr.ok, vr.reason)

    # NOT a clean straight line. Measured ~4.01; >> 0.5 means heavily parasitic.
    assert parasitic > 0.5, f"expected parasitic>0.5 (not straight), got {parasitic!r}"
