"""V2(a) testbed factories. Part 1 hosts only the compound-parallelogram testbed."""
from __future__ import annotations

from flexure_designer_next.experiments import aluminum_6061_t6
from flexure_designer_next.multi_port_problem import (
    AppliedForce,
    LoadCase,
    Measurement,
    MultiPortProblem,
    ObjectiveTerm,
)
from flexure_designer_next.problem import Port, Region


def compound_parallelogram_testbed(
    *,
    target_stroke_mm: float = 0.010,
    force_n: float = 75.0,
    cross_coupling_max: float = 0.01,
    stroke_band_pct: float = 10.0,
    intermediate_band_pct: float = 15.0,
) -> MultiPortProblem:
    """V2(a)-foundation testbed: 4-port compound parallelogram on 80×80×5 mm Al.

    Ports:
      - mount         : bottom band (Dirichlet)
      - input_actuator: narrow centered band just above mount; force is applied here
      - intermediate  : mid-domain band; measurement-only (NOT fixed)
      - output        : top band; measurement-only

    The four-port configuration forces the optimizer to build a load path
    actuator → intermediate → output to satisfy per-port stroke targets.
    """
    domain_w = 80.0
    domain_h = 80.0
    mount_band_h = 8.0
    actuator_band = Region(32.0, 10.0, 48.0, 14.0)
    intermediate_band = Region(0.0, 36.0, domain_w, 44.0)
    output_band = Region(0.0, 72.0, domain_w, domain_h)
    mount_region = Region(0.0, 0.0, domain_w, mount_band_h)

    ports = (
        Port("mount", mount_region, "y"),
        Port("input_actuator", actuator_band, "y"),
        Port("intermediate", intermediate_band, "y"),
        Port("output", output_band, "y"),
    )

    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(AppliedForce(port="input_actuator", dof="y", force_n=force_n),),
        ),
    )

    measurements = (
        Measurement("output_y_mean", "prod", "output", "y", "mean"),
        Measurement("output_x_mean", "prod", "output", "x", "mean"),
        Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        Measurement("intermediate_y_mean", "prod", "intermediate", "y", "mean"),
        Measurement("intermediate_x_mean", "prod", "intermediate", "x", "mean"),
        Measurement("intermediate_tilt_T", "prod", "intermediate", "y", "tilt_T"),
    )

    objective_terms = (
        ObjectiveTerm(
            name="output_stroke",
            kind="stroke_band",
            measurements=("output_y_mean",),
            target=target_stroke_mm,
            band_pct=stroke_band_pct,
            cap=None,
            weight=1e6,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="intermediate_stroke",
            kind="stroke_band",
            measurements=("intermediate_y_mean",),
            target=target_stroke_mm / 2.0,
            band_pct=25.0,
            cap=None,
            weight=1e6,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="intermediate_output_relation",
            kind="linear_relation_band",
            measurements=("intermediate_y_mean", "output_y_mean"),
            coefficients=(1.0, -0.5),
            target=0.0,
            band_pct=None,
            cap=None,
            weight=1e6,
            normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="output_cc",
            kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None,
            band_pct=None,
            cap=cross_coupling_max,
            weight=1.0,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="intermediate_cc",
            kind="cross_coupling",
            measurements=("intermediate_x_mean", "intermediate_y_mean"),
            target=None,
            band_pct=None,
            cap=cross_coupling_max,
            weight=1.0,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_tilt",
            kind="tilt_normalized",
            measurements=("output_tilt_T",),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.0,
            normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="intermediate_tilt",
            kind="tilt_normalized",
            measurements=("intermediate_tilt_T",),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.0,
            normalization_scale=target_stroke_mm / 2.0,
        ),
        ObjectiveTerm(
            name="volume",
            kind="volume",
            measurements=(),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.5,
            normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        passive_solid_regions=(actuator_band, intermediate_band, output_band),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
    )


def bridge_amplifier_testbed(
    *,
    target_stroke_mm: float = 0.010,
    force_n: float = 75.0,
    cross_coupling_max: float = 0.01,
    output_stroke_band_pct: float = 10.0,
    input_stroke_band_pct: float = 25.0,
    K_reduction: float = 10.0,
) -> MultiPortProblem:
    """V2(a)-testbeds bridge amplifier (motion REDUCER, K=K_reduction).

    Domain 80×80×5 mm. Two corner mount blocks at bottom. Input pad bottom-center
    (between mounts), output pad top-center. Same-sign motion (input UP → output UP).
    K_reduction = input_stroke / output_stroke.

    Force at input pushes UP; SIMP discovers the topology that satisfies
    `input - K * output = 0` while hitting absolute stroke targets at each port.
    """
    domain_w = 80.0
    domain_h = 80.0

    # Mount: two corner blocks at the bottom
    mount_left = Region(0.0, 0.0, 20.0, 8.0)
    mount_right = Region(60.0, 0.0, 80.0, 8.0)

    # Input: bottom-center band between mounts (passive solid)
    input_band = Region(32.0, 0.0, 48.0, 8.0)
    # Output: top-center band (passive solid)
    output_band = Region(32.0, 72.0, 48.0, 80.0)

    ports = (
        Port("input", input_band, "y"),
        Port("output", output_band, "y"),
    )

    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(AppliedForce(port="input", dof="y", force_n=force_n),),
        ),
    )

    measurements = (
        Measurement("output_y_mean", "prod", "output", "y", "mean"),
        Measurement("output_x_mean", "prod", "output", "x", "mean"),
        Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        Measurement("input_y_mean", "prod", "input", "y", "mean"),
        Measurement("input_x_mean", "prod", "input", "x", "mean"),
        Measurement("input_tilt_T", "prod", "input", "y", "tilt_T"),
    )

    objective_terms = (
        ObjectiveTerm(
            name="output_stroke",
            kind="stroke_band",
            measurements=("output_y_mean",),
            target=target_stroke_mm,
            band_pct=output_stroke_band_pct,
            cap=None,
            weight=1e6,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_stroke",
            kind="stroke_band",
            measurements=("input_y_mean",),
            target=target_stroke_mm * K_reduction,
            band_pct=input_stroke_band_pct,
            cap=None,
            weight=1e6,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_output_relation",
            kind="linear_relation_band",
            measurements=("input_y_mean", "output_y_mean"),
            coefficients=(1.0, -K_reduction),
            target=0.0,
            band_pct=None,
            cap=None,
            weight=1e6,
            normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="output_cc",
            kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None,
            band_pct=None,
            cap=cross_coupling_max,
            weight=1.0,
            normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_tilt",
            kind="tilt_normalized",
            measurements=("output_tilt_T",),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.0,
            normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="input_tilt",
            kind="tilt_normalized",
            measurements=("input_tilt_T",),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.0,
            normalization_scale=target_stroke_mm * K_reduction,
        ),
        ObjectiveTerm(
            name="volume",
            kind="volume",
            measurements=(),
            target=None,
            band_pct=None,
            cap=None,
            weight=0.5,
            normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount_left, mount_right),
        fixed_void_regions=(),
        passive_solid_regions=(input_band, output_band),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
    )


def bridge_amplifier_testbed_inverted(
    *,
    target_stroke_mm: float = 0.010,
    force_n: float = 75.0,
    cross_coupling_max: float = 0.01,
    output_stroke_band_pct: float = 10.0,
    input_stroke_band_pct: float = 25.0,
    K_reduction: float = 10.0,
) -> MultiPortProblem:
    """V2(a)-testbeds bridge amplifier — INVERTED variant.

    Same K=10 reduction objective as bridge_amplifier_testbed(), but with
    input/output roles flipped: mounts at TOP corners, input pad at TOP-center
    (between mounts), output pad at BOTTOM-center. Force at input pushes UP.

    Tested as a fail-handling follow-up after the canonical bridge orientation
    produced an architectural fail (output collapsed). The hypothesis: bridges
    are mechanically amplifiers at canonical orientation, and a SIMP-natural
    reducer topology may emerge in the inverted orientation.
    """
    domain_w = 80.0
    domain_h = 80.0

    # Mount: two corner blocks at the TOP
    mount_left = Region(0.0, 72.0, 20.0, 80.0)
    mount_right = Region(60.0, 72.0, 80.0, 80.0)

    # Input: top-center band BETWEEN mounts (passive solid)
    input_band = Region(32.0, 72.0, 48.0, 80.0)
    # Output: bottom-center band (passive solid)
    output_band = Region(32.0, 0.0, 48.0, 8.0)

    ports = (
        Port("input", input_band, "y"),
        Port("output", output_band, "y"),
    )

    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(AppliedForce(port="input", dof="y", force_n=force_n),),
        ),
    )

    measurements = (
        Measurement("output_y_mean", "prod", "output", "y", "mean"),
        Measurement("output_x_mean", "prod", "output", "x", "mean"),
        Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        Measurement("input_y_mean", "prod", "input", "y", "mean"),
        Measurement("input_x_mean", "prod", "input", "x", "mean"),
        Measurement("input_tilt_T", "prod", "input", "y", "tilt_T"),
    )

    objective_terms = (
        ObjectiveTerm(
            name="output_stroke", kind="stroke_band",
            measurements=("output_y_mean",),
            target=target_stroke_mm, band_pct=output_stroke_band_pct,
            cap=None, weight=1e6, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_stroke", kind="stroke_band",
            measurements=("input_y_mean",),
            target=target_stroke_mm * K_reduction, band_pct=input_stroke_band_pct,
            cap=None, weight=1e6, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_output_relation", kind="linear_relation_band",
            measurements=("input_y_mean", "output_y_mean"),
            coefficients=(1.0, -K_reduction),
            target=0.0, band_pct=None, cap=None,
            weight=1e6, normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="output_cc", kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None, band_pct=None, cap=cross_coupling_max,
            weight=1.0, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_tilt", kind="tilt_normalized",
            measurements=("output_tilt_T",),
            target=None, band_pct=None, cap=None,
            weight=0.0, normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="input_tilt", kind="tilt_normalized",
            measurements=("input_tilt_T",),
            target=None, band_pct=None, cap=None,
            weight=0.0, normalization_scale=target_stroke_mm * K_reduction,
        ),
        ObjectiveTerm(
            name="volume", kind="volume",
            measurements=(),
            target=None, band_pct=None, cap=None,
            weight=0.5, normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount_left, mount_right),
        fixed_void_regions=(),
        passive_solid_regions=(input_band, output_band),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
    )


def lever_amplifier_testbed(
    *,
    target_stroke_mm: float = 0.010,
    force_n: float = 75.0,
    cross_coupling_max: float = 0.01,
    output_stroke_band_pct: float = 10.0,
    input_stroke_band_pct: float = 25.0,
    K_reduction: float = 10.0,
) -> MultiPortProblem:
    """V2(a)-testbeds lever amplifier (motion REDUCER, K=K_reduction).

    Domain 100×40×5 mm. Full left-edge mount (Dirichlet pivot). Output port near
    mount (short arm ≈ 8.5 mm), input port at far end (long arm ≈ 92 mm).
    Geometric ratio ≈ 10.8, providing 5% headroom over the K=10 relation.
    Same-sign motion (input UP → output UP).
    """
    domain_w = 100.0
    domain_h = 40.0

    mount = Region(0.0, 0.0, 6.0, 40.0)
    output_band = Region(6.0, 14.0, 11.0, 26.0)   # 5x12, center x=8.5
    input_band = Region(84.0, 12.0, 100.0, 28.0)  # 16x16, center x=92

    ports = (
        Port("input", input_band, "y"),
        Port("output", output_band, "y"),
    )

    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(AppliedForce(port="input", dof="y", force_n=force_n),),
        ),
    )

    measurements = (
        Measurement("output_y_mean", "prod", "output", "y", "mean"),
        Measurement("output_x_mean", "prod", "output", "x", "mean"),
        Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
        Measurement("input_y_mean", "prod", "input", "y", "mean"),
        Measurement("input_x_mean", "prod", "input", "x", "mean"),
        Measurement("input_tilt_T", "prod", "input", "y", "tilt_T"),
    )

    objective_terms = (
        ObjectiveTerm(
            name="output_stroke", kind="stroke_band",
            measurements=("output_y_mean",),
            target=target_stroke_mm, band_pct=output_stroke_band_pct,
            cap=None, weight=1e6, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_stroke", kind="stroke_band",
            measurements=("input_y_mean",),
            target=target_stroke_mm * K_reduction, band_pct=input_stroke_band_pct,
            cap=None, weight=1e6, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="input_output_relation", kind="linear_relation_band",
            measurements=("input_y_mean", "output_y_mean"),
            coefficients=(1.0, -K_reduction),
            target=0.0, band_pct=None, cap=None,
            weight=1e6, normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="output_cc", kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None, band_pct=None, cap=cross_coupling_max,
            weight=1.0, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_tilt", kind="tilt_normalized",
            measurements=("output_tilt_T",),
            target=None, band_pct=None, cap=None,
            weight=0.0, normalization_scale=target_stroke_mm,
        ),
        ObjectiveTerm(
            name="input_tilt", kind="tilt_normalized",
            measurements=("input_tilt_T",),
            target=None, band_pct=None, cap=None,
            weight=0.0, normalization_scale=target_stroke_mm * K_reduction,
        ),
        ObjectiveTerm(
            name="volume", kind="volume",
            measurements=(),
            target=None, band_pct=None, cap=None,
            weight=0.5, normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount,),
        fixed_void_regions=(),
        passive_solid_regions=(output_band, input_band),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
    )


def free_compound_testbed(
    *,
    target_stroke_mm: float = 0.010,
    force_n: float = 75.0,
    cross_coupling_max: float = 0.01,
    output_stroke_band_pct: float = 10.0,
    tilt_weight: float = 0.0,
) -> MultiPortProblem:
    """V2(a)-extras free-domain compound discovery testbed.

    Domain 80×80×5 mm Al. Mount band at bottom (fixed solid, y=0..8). Output band
    at top (passive solid, y=72..80). NO intermediate carrier, NO actuator pad —
    SIMP must discover any multi-tier compound topology on its own from the
    objective alone.

    Force is applied AT the output port (V1 wli_z_stage_testbed convention) — there
    is no separate input port. The Z-stage is the output; the actuator pushes the
    stage up; SIMP designs the flexure paths between mount and output.

    Research question: does passive_solid output + tilt_normalized weighted >0
    drive SIMP toward compound discovery without prescribed topology hints?
    """
    domain_w = 80.0
    domain_h = 80.0

    mount_band = Region(0.0, 0.0, domain_w, 8.0)
    output_band = Region(0.0, 72.0, domain_w, domain_h)

    ports = (
        Port("output", output_band, "y"),
    )

    load_cases = (
        LoadCase(
            name="prod",
            applied_forces=(AppliedForce(port="output", dof="y", force_n=force_n),),
        ),
    )

    measurements = (
        Measurement("output_y_mean", "prod", "output", "y", "mean"),
        Measurement("output_x_mean", "prod", "output", "x", "mean"),
        Measurement("output_tilt_T", "prod", "output", "y", "tilt_T"),
    )

    objective_terms = (
        ObjectiveTerm(
            name="output_stroke", kind="stroke_band",
            measurements=("output_y_mean",),
            target=target_stroke_mm, band_pct=output_stroke_band_pct,
            cap=None, weight=1e6, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_cc", kind="cross_coupling",
            measurements=("output_x_mean", "output_y_mean"),
            target=None, band_pct=None, cap=cross_coupling_max,
            weight=1.0, normalization_scale=None,
        ),
        ObjectiveTerm(
            name="output_tilt", kind="tilt_normalized",
            measurements=("output_tilt_T",),
            target=None, band_pct=None, cap=None,
            weight=tilt_weight,
            normalization_scale=target_stroke_mm,  # Q23 fixed normalization
        ),
        ObjectiveTerm(
            name="volume", kind="volume",
            measurements=(),
            target=None, band_pct=None, cap=None,
            weight=0.5, normalization_scale=None,
        ),
    )

    return MultiPortProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        ports=ports,
        fixed_solid_regions=(mount_band,),
        fixed_void_regions=(),
        passive_solid_regions=(output_band,),
        load_cases=load_cases,
        objective_terms=objective_terms,
        measurements=measurements,
        target_stroke_mm=target_stroke_mm,
    )
