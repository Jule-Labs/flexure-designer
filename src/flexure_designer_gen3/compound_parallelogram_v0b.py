"""Q-CP-1 Option B-bilateral compound_parallelogram spec (5 architecture
bodies: 1 mount + 2 grounded_reaction junctions + input + output).

See docs/superpowers/specs/2026-05-13-gen3-q-cp-1-option-b-rigid-link-mount-anchor-design-sketch.md Rev 3.

At the spec level, the mount is anonymous (Region in FlexureProblemSpec.mounts);
PassiveBodySpec.role is restricted to {"input", "carrier", "output",
"grounded_reaction"}. The architecture-level RigidBodyNode role="mount" is
what the compiler uses to apply the Dirichlet boundary condition
(`fixed = body.role == "mount"`).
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


COMPOUND_PARALLELOGRAM_V0B_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_parallelogram",
)


def compound_parallelogram_v0b_spec() -> FlexureProblemSpec:
    """Return the Option B-bilateral compound_parallelogram v0b problem spec.

    Layout (60×60×3 mm Al6061T6 domain):
    - mount: bottom band (y ∈ [0, 6]).
    - junction_left: grounded_reaction at left side (x ∈ [0, 10], y ∈ [6, 12]).
    - junction_right: grounded_reaction at right side (x ∈ [50, 60], y ∈ [6, 12]).
    - input: small pad below output (x ∈ [25, 35], y ∈ [6, 12]).
    - output: top platform (y ∈ [50, 60]).

    physical_blade_spacing=True (the M4 v0 compiler path).
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)
    junction_left = Region(0.0, 6.0, 10.0, 12.0)
    junction_right = Region(50.0, 6.0, 60.0, 12.0)
    input_pad = Region(25.0, 6.0, 35.0, 12.0)
    output_platform = Region(0.0, 50.0, 60.0, 60.0)

    return FlexureProblemSpec(
        name="compound_parallelogram_v0b",
        domain_width_mm=60.0,
        domain_height_mm=60.0,
        plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("junction_left", junction_left, "grounded_reaction"),
            PassiveBodySpec("junction_right", junction_right, "grounded_reaction"),
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_platform, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "y", 5.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.500, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=1.0,
                sign="same",
                tolerance_pct=5.0,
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
        physical_blade_spacing=True,
    )
