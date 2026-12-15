"""Parallel-guide v0 problem-spec fixture (Day 66 second-template bring-up).

A simple 2D linear-stage flexure: input y-translation directly drives
output y-translation at 1:1 ratio with parasitic-x suppression. The
target use case is a parallel-blade four-bar guide for a precision
linear positioner — fundamentally different from WLI v0's +100:1
reduction, so this template stresses the workbench's template-agnosticism
without relying on the existing canonical-pool surface.

Day 66 status: bring-up only. The spec instantiates and compiles
through the existing architecture grammar (compound_only family is
the natural fit), but no canonical pool has been promoted yet.
Verification + diagnose + refine artifacts must materialize before
any pool-tier promotion (per reviewer Day 64 packet recommendation).

Layout (60×60 mm):
- mount band along bottom (y ∈ [0, 6]).
- input pad as a small rectangle below output platform.
- output platform along top (y ∈ [50, 60]).
- single load case driving input port in +y.
- 1:1 input-to-output translation; same sign; 5% tolerance.
- parasitic-x suppression on output (max ratio 0.01 — same as WLI v0).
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


# Day 81 (Q49 b): switched from natural-guide whitelist to dedicated
# parallel_guide composite family. Day 71-73 refined-fidelity audit
# showed compound_only + stacked_compound route input force through
# axial bars (5742 MPa axial across all 10 audited candidates, 0/10
# clear gates). The new parallel_guide family expresses a textbook
# 4-bar parallelogram with horizontal blades (chord perpendicular to
# motion_axis); see docs/superpowers/specs/2026-05-10-gen3-parallel-
# guide-family-design-sketch.md and
# docs/superpowers/plans/2026-05-10-gen3-q49-parallel-guide-family.md.
PARALLEL_GUIDE_V0_ENABLED_COMPOSITES: tuple[str, ...] = (
    "parallel_guide",
)

# Day 89: x-stroke variant uses the same composite-family allow-list — the
# parallel_guide factory generalizes by motion-axis internally, so the same
# family is the natural fit.
PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES: tuple[str, ...] = (
    "parallel_guide",
)


def parallel_guide_v0_spec() -> FlexureProblemSpec:
    """Return the parallel-guide v0 problem spec.

    60×60×3 mm Al6061T6 domain, single-axis 1:1 linear guide.
    Target: 0.500 mm output stroke; input drives output directly.
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)
    input_pad = Region(25.0, 6.0, 35.0, 12.0)
    output_platform = Region(0.0, 50.0, 60.0, 60.0)

    return FlexureProblemSpec(
        name="parallel_guide_v0",
        domain_width_mm=60.0,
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
    )


def parallel_guide_v0_x_spec() -> FlexureProblemSpec:
    """Return the parallel-guide v0 x-stroke problem spec (Day 89).

    Mirror of :func:`parallel_guide_v0_spec` rotated 90°: motion axis is
    +x, mount on the left edge, output platform on the right edge. Same
    domain, same material, same fabrication limits — only the axis-
    sensitive geometry and motion fields differ. The companion factory
    in :func:`flexure_designer_gen3.families._build_parallel_guide`
    rotates the body region_hints accordingly so the compliant blade
    chord ends up perpendicular to the motion axis regardless of axis.

    Used to validate that the parallel_guide family is genuinely axis-
    general, not a y-stroke special case.
    """
    mount = Region(0.0, 0.0, 6.0, 60.0)
    input_pad = Region(6.0, 25.0, 12.0, 35.0)
    output_platform = Region(50.0, 0.0, 60.0, 60.0)

    return FlexureProblemSpec(
        name="parallel_guide_v0_x",
        domain_width_mm=60.0,
        domain_height_mm=60.0,
        plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_platform, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "x", 5.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="x", target_mm=0.500, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="x",
                output_port="output",
                output_dof="x",
                ratio_input_to_output=1.0,
                sign="same",
                tolerance_pct=5.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(port="output", intended_dof="x", forbidden_dof="y", max_ratio=0.01),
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
