"""Parametrized compound-parallelogram recipe (light; no search dependency).

build_compound(params) assembles an outer parallel-guide whose moving stage hosts a
nested inner parallel-guide via nest(). The geometric params are the search genome
(builder/compound_search.py searches them); the tuned result is frozen as
COMPOUND_PARALLELOGRAM_PARAMS (added in Phase 2 Task 2) and registered as a loadable
example. Spec: docs/superpowers/specs/2026-06-01-compound-search-phase2-design.md
"""
from __future__ import annotations

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.nest import nest

_CX, _Y0 = 20.0, 5.0
_OOP_MM, _N_SEG = 3.0, 8
DESIGN_STROKE_MM = 0.1

PARAM_KEYS = ("outer_blade_len_mm", "inner_blade_len_mm", "outer_blade_t_mm",
              "inner_blade_t_mm", "outer_span_mm", "inner_span_mm")
PARAM_BOUNDS = {
    "outer_blade_len_mm": (12.0, 32.0),
    "inner_blade_len_mm": (10.0, 30.0),
    "outer_blade_t_mm": (0.30, 1.00),
    "inner_blade_t_mm": (0.30, 1.00),
    "outer_span_mm": (16.0, 28.0),
    "inner_span_mm": (8.0, 18.0),
}
# Phase 1 de-risk: tilt of the symmetric auto-placed compound (the baseline to beat).
SYMMETRIC_BASELINE_TILT = 1.196e-4

# Frozen best from run_compound_search(pop_size=24, n_gen=12, seed=42), Phase 2 (2026-06-01).
# Achieved tilt 2.21e-7 rad/mm (540x below SYMMETRIC_BASELINE_TILT), parasitic 2.75e-6,
# bending 42.9 MPa, ratio 1.000. A long stiff outer guide + short compliant inner whose
# arc errors cancel. Registered as the "compound_parallelogram" example.
COMPOUND_PARALLELOGRAM_PARAMS = {
    "outer_blade_len_mm": 28.365535368429782,
    "inner_blade_len_mm": 10.732946030088925,
    "outer_blade_t_mm": 0.6232273595805534,
    "inner_blade_t_mm": 0.5395998437890882,
    "outer_span_mm": 16.077238335736112,
    "inner_span_mm": 13.711312987797392,
}


def _blade(iid, x, y, rot, L, t):
    return ModuleInstance(instance_id=iid, module_id="fixed_guided_blade", x_mm=x, y_mm=y,
                          rotation_deg=rot,
                          parameters={"length_mm": L, "thickness_mm": t,
                                      "out_of_plane_thickness_mm": _OOP_MM, "n_seg": _N_SEG},
                          label=iid)


def _island(iid, x, y, w):
    return ModuleInstance(instance_id=iid, module_id="rigid_island", x_mm=x, y_mm=y,
                          rotation_deg=0.0, parameters={"width_mm": w, "height_mm": 4.0}, label=iid)


def build_compound(params: dict, motion_axis: str = "x",
                   stage_platform_wh_mm: tuple[float, float] | None = None) -> Composition:
    """Compound parallelogram from geometric params (spec §3). ValueError on collision.

    motion_axis='x' (default, byte-identical to the original construction):
        Vertical blades, stage moves in x. Output force_axis/motion_axis="x".
    motion_axis='y':
        Horizontal blades, stage moves in y (the x-construction rotated 90°).
        Follows build_guide's y-branch style: blades at rot=180°, placed at
        (cx+L, y0 ± span/2); stage is a vertical rigid island at (cx, y0).
        Output force_axis/motion_axis="y".

    stage_platform_wh_mm=(W_x, H_y) (y-axis only; default None = the 4 mm bar above, byte-identical):
        The output stage (``stage2``) becomes a W_x x H_y rigid platform. Kinematics: ground -> two outer
        blades (horizontal, at y = +-outer_span/2) -> intermediate bar ``stage1`` -> two inner blades
        (horizontal, at y = +-inner_span/2, folded back toward ground) -> platform. The inner blade tips
        root on the platform's WEST edge (snap points), so the platform lies beyond the blade tips, between
        the outer blades in y (outer_span must exceed H_y by a clearance). Both pairs are parallelograms
        (moved in y, no rotation); the outer pair pulls the intermediate toward ground in x, the inner pair
        pulls the platform back toward the intermediate, so the arc errors cancel for equal lengths.
    """
    if stage_platform_wh_mm is not None and motion_axis != "y":
        raise ValueError("stage_platform_wh_mm is only supported for motion_axis='y'")
    ol, il = float(params["outer_blade_len_mm"]), float(params["inner_blade_len_mm"])
    ot, it = float(params["outer_blade_t_mm"]), float(params["inner_blade_t_mm"])
    os_, is_ = float(params["outer_span_mm"]), float(params["inner_span_mm"])
    if is_ > os_ - 2.0:
        raise ValueError(f"inner_span {is_} too wide for outer_span {os_} (collision)")

    if motion_axis == "x":
        yo = _Y0 + ol
        outer = Composition(
            envelope=EnvelopeRect(80.0, 80.0),
            anchors=(
                Anchor("mA", "mount", _CX - os_ / 2, _Y0), Anchor("mB", "mount", _CX + os_ / 2, _Y0),
                Anchor("oin", "input", _CX - os_ / 2, yo, force_n=1.0,
                       max_stroke_mm=DESIGN_STROKE_MM, force_axis="x"),
                Anchor("oout", "output", _CX + os_ / 2, yo, motion_axis="x"),
            ),
            modules=(_blade("bA", _CX - os_ / 2, _Y0, 90.0, ol, ot),
                     _blade("bB", _CX + os_ / 2, _Y0, 90.0, ol, ot),
                     _island("stage1", _CX, yo, os_)),
            label="outer guide",
        )
        yi = _Y0 + il
        inner = Composition(
            envelope=EnvelopeRect(60.0, 60.0),
            anchors=(
                Anchor("cmA", "mount", _CX - is_ / 2, _Y0), Anchor("cmB", "mount", _CX + is_ / 2, _Y0),
                Anchor("drive", "input", _CX - is_ / 2, yi, force_n=1.0,
                       max_stroke_mm=DESIGN_STROKE_MM, force_axis="x"),
                Anchor("readout", "output", _CX + is_ / 2, yi, motion_axis="x"),
            ),
            modules=(_blade("cA", _CX - is_ / 2, _Y0, 90.0, il, it),
                     _blade("cB", _CX + is_ / 2, _Y0, 90.0, il, it),
                     _island("stage2", _CX, yi, is_)),
            label="inner guide",
        )
        return nest(outer, inner, "stage1", placement=None)

    if motion_axis == "y":
        # Y-axis variant: blades horizontal (rot=180°), placed at (cx+L, y0 ± span/2).
        # Stage body is a vertical rigid island at (cx, y0).
        # Mirrors build_guide's y-branch style.
        outer = Composition(
            envelope=EnvelopeRect(2 * (_CX + ol) + 10.0, 2 * _Y0 + os_ + 20.0),
            anchors=(
                Anchor("mA", "mount", _CX + ol, _Y0 + os_ / 2),
                Anchor("mB", "mount", _CX + ol, _Y0 - os_ / 2),
                Anchor("oin", "input", _CX - 2.0, _Y0, force_n=1.0,
                       max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
                Anchor("oout", "output", _CX + 2.0, _Y0, motion_axis="y"),
            ),
            modules=(_blade("bA", _CX + ol, _Y0 + os_ / 2, 180.0, ol, ot),
                     _blade("bB", _CX + ol, _Y0 - os_ / 2, 180.0, ol, ot),
                     ModuleInstance("stage1", "rigid_island", _CX, _Y0, 0.0,
                                   {"width_mm": 4.0, "height_mm": os_}, label="stage1")),
            label="outer guide y",
        )
        if stage_platform_wh_mm is None:
            inner = Composition(
                envelope=EnvelopeRect(2 * (_CX + il) + 10.0, 2 * _Y0 + is_ + 20.0),
                anchors=(
                    Anchor("cmA", "mount", _CX + il, _Y0 + is_ / 2),
                    Anchor("cmB", "mount", _CX + il, _Y0 - is_ / 2),
                    Anchor("drive", "input", _CX - 2.0, _Y0, force_n=1.0,
                           max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
                    Anchor("readout", "output", _CX + 2.0, _Y0, motion_axis="y"),
                ),
                modules=(_blade("cA", _CX + il, _Y0 + is_ / 2, 180.0, il, it),
                         _blade("cB", _CX + il, _Y0 - is_ / 2, 180.0, il, it),
                         ModuleInstance("stage2", "rigid_island", _CX, _Y0, 0.0,
                                       {"width_mm": 4.0, "height_mm": is_}, label="stage2")),
                label="inner guide y",
            )
        else:
            pw, ph = float(stage_platform_wh_mm[0]), float(stage_platform_wh_mm[1])
            if is_ > ph - 2.0:
                raise ValueError(f"inner_span {is_} must be <= platform height {ph} - 2 (blade roots on the edge)")
            if os_ < ph + 2.0 * (1.0 + ot / 2.0):
                raise ValueError(f"outer_span {os_} leaves no clearance to platform height {ph}")
            # Inner frame (rotated 180 deg by nest): tips at x=_CX; platform centre one half-width beyond
            # them (inner-frame -x == final +x). Platform snap points (local +W/2) are the blade roots.
            inner = Composition(
                envelope=EnvelopeRect(2 * (_CX + il) + 10.0 + pw, 2 * _Y0 + ph + 20.0),
                anchors=(
                    Anchor("cmA", "mount", _CX + il, _Y0 + is_ / 2),
                    Anchor("cmB", "mount", _CX + il, _Y0 - is_ / 2),
                    # drive on the blade-root line (platform west edge, between the roots) so the
                    # input force has no x-lever about the blade line; readout at the far (east) edge.
                    Anchor("drive", "input", _CX, _Y0, force_n=1.0,
                           max_stroke_mm=DESIGN_STROKE_MM, force_axis="y"),
                    Anchor("readout", "output", _CX - pw, _Y0, motion_axis="y"),
                ),
                modules=(_blade("cA", _CX + il, _Y0 + is_ / 2, 180.0, il, it),
                         _blade("cB", _CX + il, _Y0 - is_ / 2, 180.0, il, it),
                         ModuleInstance("stage2", "rigid_island", _CX - pw / 2, _Y0, 0.0,
                                       {"width_mm": pw, "height_mm": ph}, label="stage2",
                                       extra_snap_points=(
                                           {"id": "rootA", "local_x_mm": pw / 2, "local_y_mm": is_ / 2},
                                           {"id": "rootB", "local_x_mm": pw / 2, "local_y_mm": -is_ / 2}))),
                label="inner guide y platform",
            )
        return nest(outer, inner, "stage1", placement=None)

    raise ValueError(f"motion_axis must be 'x' or 'y', got {motion_axis!r}")
