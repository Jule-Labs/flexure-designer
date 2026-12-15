"""Tests for the serial-kinematic XY flexure stage builder (builder/xy_stage.py).

Objective success criterion (per the build brief): the default stage must
produce ACQUIRABLE manufacturable geometry AND pass the manufacturability gate
with no fail/error-severity findings (warn-level findings are acceptable), and
expose the three named anchors (drive_x, drive_y, xy_out) plus ground mounts.
"""
import flexure_designer_gen3.builder  # noqa: F401 — registers the modules

from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability
from flexure_designer_gen3.builder.realized_fea import _acquire_manufacturable_geometry
from flexure_designer_gen3.builder.xy_stage import build_xy_stage


def test_xy_stage_acquirable_and_gate_passes():
    c = build_xy_stage({})

    poly, reason = _acquire_manufacturable_geometry(c, "wire_edm")
    assert reason is None, f"geometry not acquirable: {reason}"
    assert poly is not None

    g = gate_manufacturability(c, "wire_edm", make_overlay=False)
    blocking = [f.to_dict() for f in g.failures
                if f.to_dict().get("severity") in ("fail", "error")]
    assert g.passed, f"gate failed: {blocking}"


def test_xy_stage_has_named_anchors_and_mounts():
    c = build_xy_stage({})
    by_id = {a.id: a for a in c.anchors}

    # The three named anchors with their declared axes.
    assert by_id["drive_x"].role == "input" and by_id["drive_x"].force_axis == "x"
    assert by_id["drive_y"].role == "input" and by_id["drive_y"].force_axis == "y"
    assert by_id["xy_out"].role == "output" and by_id["xy_out"].motion_axis == "x"

    # At least two ground mounts (the X-blade clamped ends).
    mounts = [a for a in c.anchors if a.role == "mount"]
    assert len(mounts) >= 2
