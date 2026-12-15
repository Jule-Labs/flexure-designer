"""Compound-parallelogram v0 problem-spec fixture (M4.1 validation).

The M4 v0 compiler scaffold landed with a first-class compound_parallelogram
family (commit 2fe909c). This module provides the production-grade spec that
the M4.1 validation test consumes.

compound_parallelogram is a 1:1 carrier-class collinear translation device:
input y-translation drives output y-translation at 1:1 ratio with parasitic-x
suppression. Unlike the parallel_guide family (which routes force through
compliant blades), compound_parallelogram uses 4-blade parallelogram kinematics
with stiff perpendicular-pair carriers — same-axis load transmission suitable
for precision multi-axis systems.

Target use case: a general-purpose 1:1 linear guide when the parallel_guide
baseline's blade-stress profile doesn't match the mechanical envelope or when
4-blade distributed-load topologies are desirable.

M4.1 scope: validation spec only. The M4 v0 compiler is the ONLY path tested
in v0 (physical_blade_spacing=True hardwired). M5 (future) will introduce
bridge_compound_v0 as a distinct amplification family; keep this spec narrowly
focused on M4 v0's motion kinematic.

Layout (60×60 mm, matching parallel_guide_v0):
- mount band along bottom (y ∈ [0, 6]).
- input pad as a small rectangle below output platform.
- output platform along top (y ∈ [50, 60]).
- single load case driving input port in +y.
- 1:1 input-to-output translation; same sign; 5% tolerance.
- parasitic-x suppression on output (max ratio 0.01 — same as parallel_guide_v0).

Physical blade spacing (M1 2026-05-12): the M4 v0 compiler path requires
physical_blade_spacing=True so that each blade gets its own pair of endpoint
nodes offset perpendicular to the source→target chord, making blade_spacing_mm
physically meaningful in FEA. This is the ONLY path tested in M4 v0 validation;
future v1+ variants may relax this constraint.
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


COMPOUND_PARALLELOGRAM_V0_ENABLED_COMPOSITES: tuple[str, ...] = (
    "compound_parallelogram",
)


def compound_parallelogram_v0_spec() -> FlexureProblemSpec:
    """Return the compound-parallelogram v0 problem spec.

    60×60×3 mm Al6061T6 domain, single-axis 1:1 linear guide with
    4-blade parallelogram carrier. Target: 0.500 mm output stroke;
    input drives output directly at 1:1 ratio.

    Physical blade spacing is enabled (M4 v0 path) so blade_spacing_mm
    is physically meaningful in the FEA model.
    """
    mount = Region(0.0, 0.0, 60.0, 6.0)
    input_pad = Region(25.0, 6.0, 35.0, 12.0)
    output_platform = Region(0.0, 50.0, 60.0, 60.0)

    return FlexureProblemSpec(
        name="compound_parallelogram_v0",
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
        physical_blade_spacing=True,
    )
