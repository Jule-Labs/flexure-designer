"""Scott-Russell v0 problem-spec fixture (Day 93 first-experiment).

The Scott-Russell linkage is a three-link planar mechanism that converts
axial translation (input, +y) into transverse translation (output, +x)
via rotation of a single rigid arm about a grounded midpoint pivot.
Unlike the Day 90 bridge_amplifier (mirror-symmetric V-pair, failed by
cancellation), the Scott-Russell layout is asymmetric by construction:
a single arm tilted off-axis ensures the transverse components reinforce
rather than cancel.

Kinematic background (Lobontiu, *Compliant Mechanisms*, 2002, §6.4):

    δ_out_x / δ_in_y  =  tan(α)

where α is the arm angle measured from the axial (+y) direction.
For α ≈ 73.3° (chord vector (20, 6)), tan(α) ≈ 3.36, giving an
ideal-rigid 3.4× amplification.  After 70–90% finite-compliance
reduction, the predicted realised band is [2.35, 3.02].

v0 scope (60×60 mm domain):
- 6-body / 7-edge composite family `scott_russell`.
- Three compliant blades: `ground_pivot` (grounded rotational pivot at
  arm midpoint), `axial_slider` (P_in translation along +y), and
  `transverse_slider` (P_out translation along +x).
- Four rigid couplers: `arm_in_half`, `arm_out_half` (rigid arm halves),
  `input_stem` (input pad to P_in carrier), `output_stem` (P_out carrier
  to output platform).
- No FAMILY_GATE_POLICY entry, no canonical pool tier, no NSGA-II
  search.  Pure factory + compile + finite-stroke verifier.

Authorship: Day 93, 2026-05-10.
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


# Day 93: allow-list pointing at the new ``scott_russell`` composite family
# declared in ``architecture.py`` / ``families.py``.  The driver consumes
# this constant when the user resolves
# ``--spec-module flexure_designer_gen3.scott_russell_v0``.
SCOTT_RUSSELL_V0_ENABLED_COMPOSITES: tuple[str, ...] = ("scott_russell",)


def scott_russell_v0_spec() -> FlexureProblemSpec:
    """Return the Scott-Russell v0 problem spec.

    60×60×3 mm Al6061T6 domain.  Input pad off-axis (centred at x=20,
    not domain centre x=30) to break mirror symmetry at the BC level —
    the central design commitment inherited from the Day 90 bridge
    failure analysis.

    Forces:
    - Input pad at (15, 0)–(25, 6) receives +y force of 5 N.
    - Output platform at (45, 28)–(55, 40) reads +x displacement.

    Motion transform:
    - ratio_input_to_output = 1/3  (3:1 amplification; output 3× larger)
    - sign = "opposite"  (+y input → −x output: CCW arm rotation about the
      midpoint pivot drives P_out in the −x direction)
    - tolerance_pct = 15%  (wider than WLI v0; first-experiment latitude)

    Parasitic limit:
    - max_ratio = 0.10 for output_y / output_x — wider than parallel_guide's
      0.01 because the slider blades will admit non-trivial axial bleed on
      the output until tuned.

    Target stroke: 0.30 mm (same as bridge_amplifier_v0 for apples-to-apples
    comparison).

    Matches Section 5 of the saturated design sketch:
    ``docs/superpowers/specs/2026-05-10-gen3-scott-russell-family-design-sketch.md``
    """
    mount = Region(0.0, 54.0, 60.0, 60.0)          # top band
    input_pad = Region(15.0, 0.0, 25.0, 6.0)        # bottom-LEFT (off-axis)
    output_platform = Region(45.0, 28.0, 55.0, 40.0)  # mid-right

    return FlexureProblemSpec(
        name="scott_russell_v0",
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
            MotionTarget(port="output", dof="x", target_mm=0.30, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="x",
                ratio_input_to_output=1.0 / 3.0,
                sign="opposite",  # +y input → −x output via CCW arm rotation
                tolerance_pct=15.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(
                port="output",
                intended_dof="x",
                forbidden_dof="y",
                max_ratio=0.10,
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
