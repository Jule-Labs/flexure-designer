"""WLI Z-stage ratio variants (Day 90: 50:1 and 200:1 sibling specs).

Day 90 first-template-variants pass: the workbench's WLI v0 100:1 template
is the worked example for the ``lever_then_lever`` family. A natural next
question is whether the same family — and the same canonical-seed pool's
seeded-refinement workflow — extends to neighbouring reduction targets
above and below the 100:1 sweet spot.

Two sibling specs added here:

- :func:`wli_50_1_spec` — 50:1 reduction. Easier target than 100:1; the
  hypothesis is that lever_then_lever architectures hit the band readily
  but the 25%-under-reach pattern observed at 100:1 (refined ratios 73-77
  vs 100 nominal) likely persists, suggesting refined ratios in the high
  30s for 50:1.
- :func:`wli_200_1_spec` — 200:1 reduction. Harder target. Doubling the
  reduction halves the output stroke at the same input force; expect
  refined ratios well below 200 (the scoping report predicts ~150).

Both specs are byte-identical to ``wli_v0_spec()`` outside of three
fields:

1. ``name`` (``"wli_50_1"`` / ``"wli_200_1"``)
2. ``motion_transforms[0].ratio_input_to_output`` (``50.0`` / ``200.0``)
3. ``motion_targets[0].target_mm`` (``0.020`` / ``0.005``) — preserves the
   1.0 mm input stroke contract that WLI v0 100:1 satisfies
   (``target_input = output_target * ratio = 0.010 * 100 = 0.020 * 50 =
   0.005 * 200 = 1.0``).

All other fields (domain, mounts, passive bodies, load forces, parasitic
limits, rigid-body limits, fabrication) are preserved from
``wli_v0_spec()`` so the only deliberate variable is the reduction-ratio
target.

Day 90 stop conditions:

- No canonical seed promotion. Bring-up evidence only.
- Driver smokes only; no full-scale production sweeps.
- Composite-family allow-list is identical to WLI v0 (lever_then_lever
  is the dominant family across the reduction-ratio spectrum).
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


# Day 90: identical to WLI_V0_ENABLED_COMPOSITES — the lever_then_lever
# family stays dominant across reduction targets in the 50:1-200:1 band,
# so the same allow-list applies.
WLI_50_1_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_only",
    "lever_then_compound",
    "stacked_compound",
    "compound_then_lever",
    "lever_then_lever",
)

WLI_200_1_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_only",
    "lever_then_compound",
    "stacked_compound",
    "compound_then_lever",
    "lever_then_lever",
)


def wli_50_1_spec() -> FlexureProblemSpec:
    """Return the WLI 50:1 problem spec.

    Mirror of :func:`flexure_designer_gen3.wli_v0.wli_v0_spec` with
    reduction ratio 50:1, output target 0.020 mm. Input stroke contract
    (``target_input = 0.020 * 50 = 1.0`` mm) matches WLI v0 100:1
    (``0.010 * 100 = 1.0`` mm) so input-side fabrication / load story
    transfers byte-identically.
    """
    mount = Region(0.0, 0.0, 80.0, 8.0)
    output_platform = Region(0.0, 72.0, 80.0, 80.0)
    input_pad = Region(35.0, 8.0, 45.0, 14.0)

    return FlexureProblemSpec(
        name="wli_50_1",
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
            MotionTarget(port="output", dof="y", target_mm=0.020, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=50.0,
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


def wli_200_1_spec() -> FlexureProblemSpec:
    """Return the WLI 200:1 problem spec.

    Mirror of :func:`flexure_designer_gen3.wli_v0.wli_v0_spec` with
    reduction ratio 200:1, output target 0.005 mm. Input stroke contract
    (``target_input = 0.005 * 200 = 1.0`` mm) matches WLI v0 100:1
    (``0.010 * 100 = 1.0`` mm) so input-side fabrication / load story
    transfers byte-identically.

    Day 90 scoping note: 200:1 is the harder direction; expect refined
    ratios well below 200 (scoping report predicts ~150 if the WLI v0
    25%-under-reach pattern persists).
    """
    mount = Region(0.0, 0.0, 80.0, 8.0)
    output_platform = Region(0.0, 72.0, 80.0, 80.0)
    input_pad = Region(35.0, 8.0, 45.0, 14.0)

    return FlexureProblemSpec(
        name="wli_200_1",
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
            MotionTarget(port="output", dof="y", target_mm=0.005, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=200.0,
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
