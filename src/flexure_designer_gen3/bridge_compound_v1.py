"""bridge_compound_v1 spec module: M5 diagnostic probe for 2:1 amplification via M2 toggle-bridge.

See docs/superpowers/specs/2026-05-15-gen3-m5-bridge-compound-v1-wiring-design-sketch.md
(commit 3983251, Rev 3, post second reviewer recheck).

**Status:** SCAFFOLD-TIER ONLY — diagnostic probe for P-α (parametric-modal) mechanism
validation. Narrow scope: measure realized amplification and sign; no search, no GCP.
Stop gate: M5-v1-2.5 (review-gated policy entry in canonical_seed_pool.py).

**Physical convention (user Q1 confirmation):**
- Physical gain G = 2.0 (2:1 amplification).
- DSL convention: `MotionTransform.ratio_input_to_output = 0.5` per interpretation α.
- Source: nonlinear_finite_stroke.py:752 computes `signed_ratio = final_in / final_out`.

**Mechanism M2 (toggle-bridge differential input):**
- Toggle stage (symmetric bilateral): input pad at center, two rigid links to arm bases.
- Bridge stage (symmetric V-arm): arm bases at bilateral horizontal span, apex rises.
- Gain composition: G = tan(θ_toggle) · cot(θ_bridge) = (y_in − 6) / (y_apex − 6).
- For G = 2 in 60×60 with y_apex = 18.5: y_in = 31, angles 45° (toggle) and 26.57° (bridge).

**Parallel-blade guide architecture (per reviewer F3):**
Explicit grounded anchor bodies at same y-coordinates as input/output pads enable
horizontal-chord parallel_blade y-only guides (blade stiff in x, compliant in y).
This matches the production parallel_guide_v0 anchor pattern (anchor_input/anchor_output
at same y as the guided bodies) and avoids conflicting mount constraints.

**All coordinates from design sketch §6 (compact y_apex=18.5 configuration):**
- Mount: y ∈ [0, 6].
- Arm bases: y = 6, x = 5 (left) and 55 (right) ⇒ 25 mm half-span.
- Output bar (apex): centroid (30, 18.5) ⇒ 12.5 mm above bases, cot(θ_bridge) = 2.0.
- Input pad: centroid (30, 31) ⇒ 25 mm above bases, tan(θ_toggle) = 1.0.
- Anchor bodies at same y-band as guided bodies.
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


BRIDGE_COMPOUND_V1_ENABLED_COMPOSITES: tuple[str, ...] = ("bridge_compound_v1",)


def bridge_compound_v1_spec() -> FlexureProblemSpec:
    """Return the bridge_compound_v1 problem spec: M5 v1 2:1 amplifier diagnostic probe.

    Layout (60×60×3 mm Al6061T6 domain):
    - mount: bottom band (y ∈ [0, 6]).
    - input: central input pad (x ∈ [25, 35], y ∈ [28, 34]) — centroid (30, 31).
    - output: output bar above input (x ∈ [20, 40], y ∈ [16, 22]) — centroid (30, 19).
    - arm_left_base: left bridge arm base (x ∈ [2, 8], y ∈ [6, 9]) — centroid (5, 7.5).
    - arm_right_base: right bridge arm base (x ∈ [52, 58], y ∈ [6, 9]) — centroid (55, 7.5).
    - anchor_input: grounded anchor at same y as input (x ∈ [4, 12], y ∈ [28, 34]) — centroid (8, 31).
    - anchor_output: grounded anchor at same y as output (x ∈ [4, 12], y ∈ [16, 22]) — centroid (8, 19).

    Mechanism M2 (toggle-bridge):
    - Toggle: symmetric bilateral rigid links from input pad to arm bases (45° nominal).
    - Bridge: symmetric V-arm from bases to apex at (30, 18.5) (26.57° nominal).
    - Realized gain G_M2 = tan(45°) · cot(26.57°) = 1.0 · 2.0 = 2.0.
    - DSL ratio_input_to_output = 0.5.

    physical_blade_spacing=True (M4 v0 compiler path).
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)
    input_pad = Region(25.0, 28.0, 35.0, 34.0)
    output_bar = Region(20.0, 16.0, 40.0, 22.0)
    arm_left_base = Region(2.0, 6.0, 8.0, 9.0)
    arm_right_base = Region(52.0, 6.0, 58.0, 9.0)
    anchor_input = Region(4.0, 28.0, 12.0, 34.0)
    anchor_output = Region(4.0, 16.0, 12.0, 22.0)

    return FlexureProblemSpec(
        name="bridge_compound_v1",
        domain_width_mm=60.0,
        domain_height_mm=60.0,
        plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_bar, "output"),
            PassiveBodySpec("arm_left_base", arm_left_base, "carrier"),
            PassiveBodySpec("arm_right_base", arm_right_base, "carrier"),
            PassiveBodySpec("anchor_input", anchor_input, "grounded_reaction"),
            PassiveBodySpec("anchor_output", anchor_output, "grounded_reaction"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "y", 5.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.500, band_pct=20.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=0.5,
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
        physical_blade_spacing=True,
    )
