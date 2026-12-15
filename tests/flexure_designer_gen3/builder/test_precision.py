"""Phase A — precision yardstick. Pins the precision_report metrics against the
lever's known linear-solve values (forward 3x amplify; 25:1 reduction)."""
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.precision import precision_report
import flexure_designer_gen3.builder  # registration


def _lever(long_arm, short_arm, drive_long):
    """A single lever. drive_long=True drives the long arm (reduction); the lever
    `input` port sits at -input_arm, `output` at +output_arm."""
    BASE = (70.0, 15.0)
    P = (70.0, 19.0)
    inp = long_arm if drive_long else short_arm
    out = short_arm if drive_long else long_arm
    return Composition(
        envelope=EnvelopeRect(width_mm=160.0, height_mm=80.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=BASE[0], y_mm=BASE[1]),
            Anchor(id="drive", role="input", x_mm=P[0] - inp, y_mm=P[1],
                   force_n=1.0, max_stroke_mm=0.01, force_axis="y"),
            Anchor(id="readout", role="output", x_mm=P[0] + out, y_mm=P[1],
                   motion_axis="y"),
        ),
        modules=(ModuleInstance(
            instance_id="lev", module_id="lever", x_mm=BASE[0], y_mm=BASE[1],
            rotation_deg=0.0,
            parameters={"input_arm_mm": inp, "output_arm_mm": out,
                        "hinge_length_mm": 4.0, "hinge_thickness_mm": 0.5,
                        "out_of_plane_thickness_mm": 3.0, "n_seg": 8}),),
    )


def test_forward_lever_precision():
    r = precision_report(_lever(24, 8, drive_long=False))   # 3x amplification
    assert r.ok, r.note
    assert abs(r.reduction_ratio - 0.3333) < 0.03           # in/out = 1/3
    assert abs(r.parasitic_frac - 0.083) < 0.02             # ~8% off-axis
    assert r.tilt_rad_per_mm > 0.0


def test_reduction_lever_is_precision_poor():
    r = precision_report(_lever(50, 2, drive_long=True))    # 25:1 reduction
    assert r.ok, r.note
    assert abs(r.reduction_ratio - 25.0) < 1.0
    assert abs(r.parasitic_frac - 1.0) < 0.1                # catastrophic ~100%


def test_shorter_output_arm_tilts_more():
    """Relative check: reducing harder (shorter output arm) increases both
    parasitic and tilt — the precision problem the roadmap is built around."""
    fwd = precision_report(_lever(24, 8, drive_long=False))   # output arm 24 mm
    red = precision_report(_lever(50, 2, drive_long=True))    # output arm 2 mm
    assert red.parasitic_frac > fwd.parasitic_frac
    assert red.tilt_rad_per_mm > fwd.tilt_rad_per_mm
