"""Phase B — first precise reducer. Pins that a reduction lever + a compliant
coupler + a parallel-guided output stage achieves precision-grade output
(parasitic ≪ 1%, tilt ≪ the bare lever) while preserving the reduction ratio.

Recipe (composable from current primitives):
  reduction lever (long input arm, short output arm)
    -> thin VERTICAL compliant coupler blade (transmits Y, decouples X + tilt)
    -> rigid stage bar
    -> parallel PAIR of horizontal guide blades (constrain X + rotation)
Measured with the linear precision yardstick (nm regime is linear).
"""
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.precision import precision_report
import flexure_designer_gen3.builder  # registration


def build_precision_reducer(coupler_t=0.2, coupler_len=6.0, guide_L=30.0,
                            guide_t=0.4, stage_h=6.0):
    Lout = (72.0, 19.0)
    Sb = (72.0, Lout[1] + coupler_len)   # stage bottom = coupler top
    St = (72.0, Sb[1] + stage_h)         # stage top = output
    lev = ModuleInstance(instance_id="lev", module_id="lever", x_mm=70.0, y_mm=15.0,
        rotation_deg=0.0, parameters={"input_arm_mm": 50.0, "output_arm_mm": 2.0,
        "hinge_length_mm": 4.0, "hinge_thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    coupler = ModuleInstance(instance_id="cpl", module_id="fixed_guided_blade",
        x_mm=Lout[0], y_mm=Lout[1], rotation_deg=90.0,
        parameters={"length_mm": coupler_len, "thickness_mm": coupler_t,
                    "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    stage = ModuleInstance(instance_id="stg", module_id="rigid_link_straight",
        x_mm=Sb[0], y_mm=Sb[1], rotation_deg=90.0,
        parameters={"length_mm": stage_h, "link_width_mm": 4.0})
    gA = ModuleInstance(instance_id="gA", module_id="fixed_guided_blade",
        x_mm=Sb[0] + guide_L, y_mm=Sb[1], rotation_deg=180.0,
        parameters={"length_mm": guide_L, "thickness_mm": guide_t, "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    gB = ModuleInstance(instance_id="gB", module_id="fixed_guided_blade",
        x_mm=St[0] + guide_L, y_mm=St[1], rotation_deg=180.0,
        parameters={"length_mm": guide_L, "thickness_mm": guide_t, "out_of_plane_thickness_mm": 3.0, "n_seg": 8})
    return Composition(
        envelope=EnvelopeRect(width_mm=160.0, height_mm=90.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=70.0, y_mm=15.0),
            Anchor(id="drive", role="input", x_mm=20.0, y_mm=19.0, force_n=1.0, max_stroke_mm=0.005, force_axis="y"),
            Anchor(id="gmA", role="mount", x_mm=Sb[0] + guide_L, y_mm=Sb[1]),
            Anchor(id="gmB", role="mount", x_mm=St[0] + guide_L, y_mm=St[1]),
            Anchor(id="readout", role="output", x_mm=St[0], y_mm=St[1], motion_axis="y"),
        ),
        modules=(lev, coupler, stage, gA, gB),
    )


def test_precision_reducer_is_precise():
    r = precision_report(build_precision_reducer())
    assert r.ok, r.note
    assert 20.0 < r.reduction_ratio < 30.0, r.reduction_ratio   # ~25:1 preserved
    assert r.parasitic_frac < 0.01, r.parasitic_frac            # << the bare lever's 100%
    assert r.tilt_rad_per_mm < 0.02, r.tilt_rad_per_mm          # << the bare lever's 0.5


def test_compliant_coupler_beats_bare_reduction_lever():
    """The compliant-coupler + guided-stage recipe is ~100x better than a bare
    reduction lever on both parasitic and tilt (the core Phase-B result)."""
    from tests.flexure_designer_gen3.builder.test_precision import _lever
    bare = precision_report(_lever(50, 2, drive_long=True))
    precise = precision_report(build_precision_reducer())
    assert precise.parasitic_frac < bare.parasitic_frac / 50.0
    assert precise.tilt_rad_per_mm < bare.tilt_rad_per_mm / 20.0
