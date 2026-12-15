"""bridge_compound_v0 spec — SCAFFOLD-TIER ONLY.

Two angled compound-parallelogram arms converging on a central output bar,
targeting 2:1 geometric amplification (input y → output y, sign="same").

Design sketch reference:
  docs/superpowers/specs/2026-05-15-gen3-m5-scaffold-tier-exploration-design.md

Implementation plan reference:
  docs/superpowers/plans/2026-05-15-gen3-m5-scaffold-tier-exploration.md (Task M5-1)

**SCAFFOLD-TIER ONLY.**  No canonical-pool promotion is authorised under this
plan.  The family is research-tier; refined-fidelity credibility has not been
established.  See plan §0 stop conditions and hard caveats before modifying.

Topology (60 × 60 × 3 mm Al6061-T6 domain):
  - mount:            bottom band  y ∈ [0,  6].
  - input:            central pad  x ∈ [25, 35], y ∈ [6,  12].
  - arm_left_lower:   left lower carrier  x ∈ [5,  20], y ∈ [12, 30].
  - arm_left_upper:   left upper carrier  x ∈ [15, 30], y ∈ [30, 48].
  - arm_right_lower:  right lower carrier x ∈ [40, 55], y ∈ [12, 30].
  - arm_right_upper:  right upper carrier x ∈ [30, 45], y ∈ [30, 48].
  - output:           top-centre bar      x ∈ [20, 40], y ∈ [50, 60].

Note: although this spec is conceptually inspired by compound_parallelogram_v0b,
the dedicated factory (_build_bridge_compound_v0, added in Task M5-2) uses
lower-level primitives directly — it does NOT delegate to the v0b factory.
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


BRIDGE_COMPOUND_V0_ENABLED_COMPOSITES: tuple[str, ...] = ("bridge_compound",)


def bridge_compound_v0_spec() -> FlexureProblemSpec:
    """Return the bridge_compound_v0 problem spec (SCAFFOLD-TIER ONLY).

    2:1 geometric amplification: 5 N input at the central pad → output bar
    moves roughly twice as far in y.

    parasitic_limits, rigid_body_limits, and fabrication values mirror
    compound_parallelogram_v0b (the closest existing analog) with the
    parasitic forbidden_dof adjusted for the intended y-DOF output.
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)

    return FlexureProblemSpec(
        name="bridge_compound_v0",
        domain_width_mm=60.0,
        domain_height_mm=60.0,
        plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input",           Region(25.0,  6.0, 35.0, 12.0), "input"),
            PassiveBodySpec("arm_left_lower",  Region( 5.0, 12.0, 20.0, 30.0), "carrier"),
            PassiveBodySpec("arm_left_upper",  Region(15.0, 30.0, 30.0, 48.0), "carrier"),
            PassiveBodySpec("arm_right_lower", Region(40.0, 12.0, 55.0, 30.0), "carrier"),
            PassiveBodySpec("arm_right_upper", Region(30.0, 30.0, 45.0, 48.0), "carrier"),
            PassiveBodySpec("output",          Region(20.0, 50.0, 40.0, 60.0), "output"),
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
                ratio_input_to_output=2.0,
                sign="same",
                tolerance_pct=20.0,
            ),
        ),
        # Mirror v0b values — parasitic x-displacement forbidden at the output.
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
