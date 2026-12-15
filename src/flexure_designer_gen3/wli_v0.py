"""WLI Z-stage v0 problem-spec fixture.

Default reduction split: 100:1 fully on-board (composite families enabled).
Off-board lever variant is a v1 follow-up.
"""
from __future__ import annotations

from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    ParasiticLimit,
    PassiveBodySpec,
    Region,
    RigidBodyLimit,
)


# Q36 (closed 2026-05-08, option A architecture breadth): stage-B
# composite families are re-enabled in the WLI v0 production driver
# behind four contract gates per family (compile smoke, H2 magnitude
# smoke, H5 witness sign_ok smoke, search smoke) — see
# ``tests/flexure_designer_gen3/test_wli_v0_family_scope.py``. Stage-B
# lever layout itself landed in task #214; family-aware witness signs
# landed in task #218. The whitelist is driver-scoped (the architecture
# library still registers all five composites unconditionally for
# generic library use).
#
# Top-level sign for ``compound_then_lever`` is parameter-band
# conditional. The seed parameters of that family produce a single net
# kinematic inversion (top-level "opposite") that disagrees with the
# WLI spec's ``motion_transforms[0].sign = "same"``. However, the
# Day 34 production search (archive
# ``runs_gen3/wli_v0/20260508T002022Z/``) did not surface that
# mismatch in practice: all 96 ``compound_then_lever`` LE candidates
# from Day 34 produced positive top-level signed_ratio with
# ``transform_input_to_output_sign_ok = 1.0``. The WLI spec keeps
# ``sign="same"``; if a future production parameter band samples into
# the negative-signed-ratio basin, those candidates would correctly
# fail ``finite_transform_sign_ok`` (and that is the intended
# behaviour — see ``docs/OPEN_DESIGN_QUESTIONS.md`` Q37a). Witness-
# stage signs are emitted family-aware via ``COMPOSITE_WITNESS_SIGNS``
# (task #218); the live witness-stage sign-mismatch question is Q37b.
WLI_V0_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_only",
    "lever_then_compound",
    "stacked_compound",
    "compound_then_lever",
    "lever_then_lever",
)


def wli_v0_spec() -> FlexureProblemSpec:
    """Return the WLI v0 problem spec.

    80x80x5 mm Al6061T6 domain, mount band at bottom, passive output
    platform at top, single input port for off-board actuator coupling.
    Target: 10 um output stroke under 100:1 reduction from input.
    """
    mount = Region(0.0, 0.0, 80.0, 8.0)
    output_platform = Region(0.0, 72.0, 80.0, 80.0)
    input_pad = Region(35.0, 8.0, 45.0, 14.0)

    return FlexureProblemSpec(
        name="wli_v0",
        domain_width_mm=80.0,
        domain_height_mm=80.0,
        plate_thickness_mm=5.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_platform, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "y", 75.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.010, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=100.0,
                sign="same",
                tolerance_pct=20.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(port="output", intended_dof="y", forbidden_dof="x", max_ratio=0.01),
        ),
        rigid_body_limits=(
            RigidBodyLimit(port="output", max_tilt_to_stroke_rms=0.5),
        ),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
    )
