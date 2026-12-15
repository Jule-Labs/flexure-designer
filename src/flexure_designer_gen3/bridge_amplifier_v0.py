"""Bridge-amplifier v0 problem-spec fixture (Day 90 third-template bring-up).

A textbook bridge displacement amplifier converts an axial input motion
(e.g. ``+y``) into a transverse output motion (e.g. ``+x``) via two
angled "V" arms whose apex bodies are tied to a moving output platform.

For the v0 layout chosen here (see ``_build_bridge_amplifier`` in
``families.py``) the V arms run from outboard mount-corner v_tips at
roughly ``(10, 58)`` / ``(70, 58)`` down to apex bodies flanking the
output platform at ``(30, 30)`` / ``(50, 30)``. The implied chord
direction makes ``arm_angle ≈ 36°`` from the motion-axis (``+y``),
giving a kinematic-limit amplification ratio of roughly ``1/tan(36°) ≈
1.4`` per arm-pair — though *symmetric* drive (input pushing both
apexes upward at once) cancels the transverse component by design and
produces ``0`` x-output. See the Day 90 experiment log for the
geometry-vs-spec analysis and the kinematic-validity test verdict.

Day 90 status: **first experiment**. Pure factory + compile + finite-
stroke verifier. No NSGA-II search, no canonical-pool entry, no
``FAMILY_GATE_POLICY`` policy — those wait until the kinematic-validity
test confirms a non-trivial output ratio and a reviewer second-look
authorizes promotion.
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


# Day 90 (Q-BR-x): allow-list pointing at the new ``bridge_amplifier``
# composite family declared in ``architecture.py`` /
# ``families.py``. The driver consumes this constant when the user
# resolves ``--spec-module flexure_designer_gen3.bridge_amplifier_v0``.
BRIDGE_AMPLIFIER_V0_ENABLED_COMPOSITES: tuple[str, ...] = (
    "bridge_amplifier",
)


def bridge_amplifier_v0_spec() -> FlexureProblemSpec:
    """Return the bridge-amplifier v0 problem spec.

    80×60×3 mm Al6061T6 domain. Input pad at the bottom-centre pushes
    +y; output platform in the middle-centre reads +x. Target a 3:1
    geometric amplification (output 3× larger than input), encoded via
    ``ratio_input_to_output = 1/3``. ``parasitic_limits`` block the +y
    cross-coupling on the output port, ``rigid_body_limits`` cap output
    tilt.
    """
    mount = Region(0.0, 54.0, 80.0, 60.0)
    input_pad = Region(35.0, 0.0, 45.0, 6.0)
    output_platform = Region(30.0, 25.0, 50.0, 35.0)

    return FlexureProblemSpec(
        name="bridge_amplifier_v0",
        domain_width_mm=80.0,
        domain_height_mm=60.0,
        plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_platform, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "y", 5.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="x", target_mm=0.30, band_pct=10.0),
        ),
        motion_transforms=(
            # 3:1 amplification — output 3× larger than input. The DSL's
            # ``ratio_input_to_output`` convention is ``input/output``
            # (cf. WLI v0 100:1 reduction encoded as ratio=100.0 because
            # output is 100× SMALLER than input). For 3:1 amplification
            # the input is 3× SMALLER than the output, so
            # ratio_input_to_output = 1/3.
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="x",
                ratio_input_to_output=1.0 / 3.0,
                sign="same",
                tolerance_pct=10.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(
                port="output",
                intended_dof="x",
                forbidden_dof="y",
                max_ratio=0.05,
            ),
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
