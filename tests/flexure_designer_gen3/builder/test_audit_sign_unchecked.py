"""Issue #20: inverting compositions without a declared transform are not failed on sign.

Fixture: a seesaw.  One notch hinge (0.6 mm x 2 mm neck, 6061-T6, 3 mm deep) stands
vertically on the mount; a rigid beam sits on it.  The input pushes the beam in +y at
a = 20 mm left of the hinge; the output is read in y at b = 40 mm right of it.

Independent check (lever rule, small rotation about the notch centre): the output
moves -b/a = -2.0 times the input.  The notch centre is 5 mm below the beam axis, so
the pivot is not exactly on the line through the two points, but at 0.2 mm input
(0.57 deg) that offset changes the ratio by far less than 5 %.

No module here declares a kinematic transform (notch_hinge and rigid_island are
1:1 / pass-through in the PRBM walk), so lowering inserts the synthetic same-sign
witness.  Before the fix the audit compared the FE sign against that assumption
and reported audit-failed.
"""
from __future__ import annotations

import math

import flexure_designer_gen3.builder  # noqa: F401 - trigger registration
from flexure_designer_gen3.builder import audit as audit_mod
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

A_MM = 20.0
B_MM = 40.0


def _seesaw(stroke_mm: float = 0.2) -> Composition:
    hinge = ModuleInstance(
        instance_id="h", module_id="notch_hinge", x_mm=60.0, y_mm=20.0, rotation_deg=90.0,
        parameters={"notch_thickness_mm": 0.6, "notch_length_mm": 2.0, "lug_length_mm": 4.0,
                    "fillet_radius_mm": 0.5, "out_of_plane_thickness_mm": 3.0,
                    "material": "Al6061T6"},
    )
    # notch port_b lands at (60, 30) = bottom-centre of the 80 x 6 beam centred at (60, 33)
    beam = ModuleInstance(
        instance_id="beam", module_id="rigid_island", x_mm=60.0, y_mm=33.0, rotation_deg=0.0,
        parameters={"width_mm": 2.0 * B_MM, "height_mm": 6.0},
        extra_snap_points=({"id": "in", "local_x_mm": -A_MM, "local_y_mm": 0.0},
                           {"id": "out", "local_x_mm": B_MM, "local_y_mm": 0.0}),
    )
    anchors = (
        Anchor(id="g", role="mount", x_mm=60.0, y_mm=20.0),
        Anchor(id="i", role="input", x_mm=60.0 - A_MM, y_mm=33.0, force_axis="y",
               force_n=1.0, max_stroke_mm=stroke_mm),
        Anchor(id="o", role="output", x_mm=60.0 + B_MM, y_mm=33.0, motion_axis="y"),
    )
    return Composition(envelope=EnvelopeRect(width_mm=140.0, height_mm=60.0),
                       anchors=anchors, modules=(hinge, beam))


def test_inverting_seesaw_without_lever_is_not_failed_on_sign():
    r = audit_composition(_seesaw())
    assert r.coupled_converged is True, r.coupled_failure_reason
    amp = 1.0 / r.coupled_signed_ratio
    # hand calculation: -b/a = -2
    assert math.isclose(amp, -B_MM / A_MM, rel_tol=0.05), amp
    assert r.coupled_sign_ok is None
    assert any("sign check was not applied" in w for w in r.composition_warnings)
    assert r.badge == "audit-valid", (r.badge, r.coupled_failure_reason)


def test_declared_gain_still_fails_on_sign_mismatch(monkeypatch):
    """Case that must still fail: when the PRBM walk DOES declare a transform and
    it says same-sign (+1), an inverting FE result is a real contradiction."""
    real = audit_mod._composition_kinematics

    def declared_same_sign(comp, stroke):
        kin = dict(real(comp, stroke))
        kin["gain"] = 1.0
        kin["gain_declared"] = True
        return kin

    monkeypatch.setattr(audit_mod, "_composition_kinematics", declared_same_sign)
    r = audit_composition(_seesaw())
    assert r.coupled_converged is True
    assert r.coupled_sign_ok is False
    assert r.badge == "audit-failed"


def test_prbm_walk_reports_whether_gain_is_declared():
    kin = audit_mod._composition_kinematics(_seesaw(), 0.2)
    assert kin["ok"] and kin["gain"] == 1.0 and kin["gain_declared"] is False
