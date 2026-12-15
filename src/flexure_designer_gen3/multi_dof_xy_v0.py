"""Multi-DOF XY v0 problem-spec fixture (Day 90 Template-2 first experiment).

A minimal multi-DOF (XY translation) flexure-problem fixture used to
exercise the DSL → compiler → score-composite plumbing for a spec with
``len(motion_transforms) == 2``. This is **not** a real architecture
template (no canonical pool, no family contract); it exists so we can
prove the smallest possible XY spec can parse + compile + score without
silently collapsing into a single-DOF code path.

Day 90 status: scaffold only. The spec is intentionally minimal:
- Two MotionTransforms (input.x → output.x at 1:1 and input.y → output.y at 1:1).
- Two MotionTargets (one per output dof, both 0.5 mm).
- Empty ``parasitic_limits`` and ``rigid_body_limits`` to sidestep cross-
  coupling decisions until the user resolves Q-MD-2.
- Single load case driving input.x only (drives one axis at a time;
  driving both simultaneously requires Q-MD-1 + a richer load_case
  language).

This fixture deliberately reuses the ``compound_only`` composite family
as the "candidate" because it's the simplest existing builder; the
compiled candidate is **not expected** to actually solve the XY
problem. The point is to exercise the spec/compiler/score plumbing,
not to discover an XY architecture. A real multi-DOF family is its
own design question (Q-MD-3).

Layout (60×60 mm, mirrors ``parallel_guide_v0`` for simplicity):
- mount band along bottom (y ∈ [0, 6]).
- input pad as a small rectangle below output platform.
- output platform along top (y ∈ [50, 60]).
- single load case driving input port in +x (force=5 N).
- 1:1 input-to-output translation on BOTH x and y; same sign;
  10% target tolerance, 5% transform tolerance.

See the Day 90 experiment log for the four design questions surfaced
by this scaffold (Q-MD-1 through Q-MD-4).
"""
from __future__ import annotations

from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    PassiveBodySpec,
    Region,
)


# Day 90: enabled-composites whitelist for the multi-DOF XY scaffold.
# We pick the two simplest existing families so ``build_composite_candidate``
# can produce *some* candidate without depending on a multi-DOF-aware
# layout. None of these families actually solve the XY problem — that's
# a Q-MD-3 design question. This whitelist exists so the spec can be
# wired through the existing driver entry points for diagnostic runs.
MULTI_DOF_XY_V0_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_only",
    "parallel_guide",
)


def multi_dof_xy_v0_spec() -> FlexureProblemSpec:
    """Return the multi-DOF XY v0 problem spec.

    60×60×3 mm Al6061T6 domain. Two MotionTransforms (one per axis),
    two MotionTargets (one per output dof). No parasitic limits / no
    rigid-body limits in v0 — those decisions are deferred to Q-MD-2.
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)
    input_pad = Region(25.0, 6.0, 35.0, 12.0)
    output_platform = Region(0.0, 50.0, 60.0, 60.0)

    return FlexureProblemSpec(
        name="multi_dof_xy_v0",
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
            # Day 90 v0: drive input.x only. Driving both axes simultaneously
            # requires a load-case language extension AND a kinematic_quality
            # aggregation rule (Q-MD-1).
            LoadCaseSpec(name="prod", forces=(("input", "x", 5.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="x", target_mm=0.500, band_pct=10.0),
            MotionTarget(port="output", dof="y", target_mm=0.500, band_pct=10.0),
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
        # Day 90 v0: sidestep cross-coupling decisions. Q-MD-2 is the
        # design question for whether parasitic limits should be per-output
        # or unified, and what the right values are for an XY spec.
        parasitic_limits=(),
        rigid_body_limits=(),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
    )
