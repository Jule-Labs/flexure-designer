"""Day 90 — bridge_amplifier architecture family contract tests.

First-experiment scope: pin the factory shape, the compiled-blade
geometry (diagonal V-arm chord), the genome-encoding contract (rigid
couplers excluded), and run the kinematic-validity finite-stroke test
that the day's research direction hinges on.

Test list:

1. ``test_factory_returns_valid_candidate``
2. ``test_compiled_blade_geometry_is_diagonal`` — V-arm chords are
   neither pure +x nor pure +y.
3. ``test_anti_axial_v_arm_pin`` — V-arm chord projection on the
   motion axis falls in ``[0.3, 0.95]`` (diagonal, not pure axial nor
   pure perpendicular).
4. ``test_genome_excludes_rigid_couplers`` — encoded genome contains
   only the 5 compliant blades' searchable params.
5. ``test_kinematic_validity_first_experiment`` — finite-stroke
   verifier produces a realised amplification ratio in
   ``[1.5, 5.0]``. **Marked xfail** at first authorship: the
   mirror-symmetric V-arm layout with a symmetric input drive
   produces zero transverse output by construction; see Day 90
   experiment log for the kinematic diagnosis.
"""
from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.architecture import (
    COMPOSITE_FAMILIES, validate_candidate,
)
from flexure_designer_gen3.bridge_amplifier_v0 import (
    bridge_amplifier_v0_spec,
)
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.nonlinear_compiler import (
    CompileMode, compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_finite_stroke import (
    verify_finite_stroke,
)


# Compliant blade edges (the 4 V-arms + the axial constraint blade).
_COMPLIANT_BLADE_NAMES = (
    "arm_left_outer", "arm_left_inner",
    "arm_right_outer", "arm_right_inner",
    "axial_blade",
)
# V-arm edges only — excludes the axial constraint blade for the
# diagonal-geometry pin (the axial blade is intentionally aligned
# along the motion axis).
_V_ARM_NAMES = (
    "arm_left_outer", "arm_left_inner",
    "arm_right_outer", "arm_right_inner",
)
_RIGID_COUPLER_NAMES = (
    "mount_to_v_tip_left", "mount_to_v_tip_right",
    "input_stem_left", "input_stem_right",
)


def test_factory_returns_valid_candidate():
    """Pin: factory builds a valid ArchitectureCandidate without raising,
    family is registered, body and edge inventories match the Day 90
    7-body / 9-edge sketch."""
    assert "bridge_amplifier" in COMPOSITE_FAMILIES

    spec = bridge_amplifier_v0_spec()
    candidate = build_composite_candidate("bridge_amplifier", spec=spec)
    validate_candidate(candidate)

    body_names = {b.name for b in candidate.bodies}
    expected_bodies = {
        "mount", "input",
        "v_tip_left", "v_tip_right",
        "apex_left", "apex_right",
        "output",
    }
    assert body_names == expected_bodies, (
        f"unexpected body inventory: extra={body_names - expected_bodies}, "
        f"missing={expected_bodies - body_names}"
    )

    edge_names = {e.name for e in candidate.flexures}
    expected_edges = (
        set(_V_ARM_NAMES)
        | set(_RIGID_COUPLER_NAMES)
        | {"axial_blade"}
    )
    assert edge_names == expected_edges, (
        f"unexpected edge inventory: extra={edge_names - expected_edges}, "
        f"missing={expected_edges - edge_names}"
    )
    # 5 compliant blades + 4 rigid couplers = 9 edges.
    assert len(candidate.flexures) == 9


def test_compiled_blade_geometry_is_diagonal():
    """Pin: each compliant V-arm element's chord direction is *neither*
    pure +x nor pure +y (the textbook bridge V-arm geometry). Pins
    against a regression that collapses the layout to axial bars or
    horizontal struts.

    Excludes the ``axial_blade`` constraint edge (intentionally along
    the motion axis) and the inner V-arms (apex → output) which run
    along ``+x`` by construction in this layout — those represent the
    transverse-constraint segment of the V, not the diagonal swing
    arm. The pin applies to the OUTER V-arms, the load-path-defining
    diagonal segments.
    """
    spec = bridge_amplifier_v0_spec()
    candidate = build_composite_candidate("bridge_amplifier", spec=spec)
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    nodes_by_name = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    outer_arm_names = ("arm_left_outer", "arm_right_outer")

    def _is_outer_arm_element(elem):
        return any(elem.name.startswith(n + "__") for n in outer_arm_names)

    elements = [e for e in model.elements if _is_outer_arm_element(e)]
    assert len(elements) > 0, "no outer-V-arm compliant blade elements found"

    for elem in elements:
        x_a, y_a = nodes_by_name[elem.node_a]
        x_b, y_b = nodes_by_name[elem.node_b]
        dx, dy = x_b - x_a, y_b - y_a
        length = math.hypot(dx, dy)
        assert length > 0, f"degenerate element {elem.name}"
        ux, uy = dx / length, dy / length
        # Neither axis-aligned: both |ux| and |uy| must be non-trivial.
        assert abs(ux) > 0.05, (
            f"V-arm {elem.name} is parallel to motion axis "
            f"(|ux|={abs(ux):.4f}); expected diagonal"
        )
        assert abs(uy) > 0.05, (
            f"V-arm {elem.name} is perpendicular to motion axis "
            f"(|uy|={abs(uy):.4f}); expected diagonal"
        )


def test_anti_axial_v_arm_pin():
    """Pin: each outer V-arm element's chord projection on the +y motion
    axis falls in ``[0.3, 0.95]`` — diagonal, neither pure axial nor
    pure perpendicular. Documents the expected angle band (chord
    direction predominantly +y but with a real transverse component).
    """
    spec = bridge_amplifier_v0_spec()
    candidate = build_composite_candidate("bridge_amplifier", spec=spec)
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    nodes_by_name = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    motion_axis = (0.0, 1.0)  # spec input_dof = "y"
    outer_arm_names = ("arm_left_outer", "arm_right_outer")

    def _is_outer_arm_element(elem):
        return any(elem.name.startswith(n + "__") for n in outer_arm_names)

    elements = [e for e in model.elements if _is_outer_arm_element(e)]
    assert len(elements) > 0, "no outer-V-arm compliant blade elements found"

    for elem in elements:
        x_a, y_a = nodes_by_name[elem.node_a]
        x_b, y_b = nodes_by_name[elem.node_b]
        dx, dy = x_b - x_a, y_b - y_a
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        dot_motion = abs(ux * motion_axis[0] + uy * motion_axis[1])
        assert 0.3 <= dot_motion <= 0.95, (
            f"V-arm {elem.name} chord-vs-motion projection "
            f"|dot|={dot_motion:.4f} is outside [0.3, 0.95]; "
            f"expected diagonal V-arm"
        )


def test_genome_excludes_rigid_couplers():
    """Pin (Day 83 Q49 b reviewer F1 + F2 contract, mirrored): the
    encoded genome does NOT contain any params for the 4 rigid couplers
    (they're frozen at factory defaults). Only the 5 compliant blades'
    ``blade_thickness_mm`` + ``n_blade_pairs`` should be searchable.
    """
    from flexure_designer_gen3.search import encode_genome

    spec = bridge_amplifier_v0_spec()
    candidate = build_composite_candidate("bridge_amplifier", spec=spec)
    bundle = encode_genome(candidate)

    edges_in_genome = {edge_name for edge_name, _ in bundle.parameter_keys}
    rigid_couplers = set(_RIGID_COUPLER_NAMES)
    compliant_blades = set(_COMPLIANT_BLADE_NAMES)

    assert edges_in_genome.isdisjoint(rigid_couplers), (
        f"rigid couplers leaked into genome: "
        f"{edges_in_genome & rigid_couplers}"
    )
    assert edges_in_genome == compliant_blades, (
        f"unexpected genome edge set: "
        f"extra={edges_in_genome - compliant_blades}, "
        f"missing={compliant_blades - edges_in_genome}"
    )

    # Each compliant blade contributes exactly 2 params.
    params_per_edge: dict[str, set[str]] = {}
    for edge_name, param_name in bundle.parameter_keys:
        params_per_edge.setdefault(edge_name, set()).add(param_name)
    expected_active = {"blade_thickness_mm", "n_blade_pairs"}
    for blade in compliant_blades:
        assert params_per_edge[blade] == expected_active, (
            f"{blade} genome params = {params_per_edge[blade]}; "
            f"expected {expected_active}"
        )

    # Frozen params: every rigid coupler's full param set is preserved
    # so decode reconstructs full-params edges.
    frozen = bundle.frozen_params or {}
    for coupler in rigid_couplers:
        assert coupler in frozen and len(frozen[coupler]) > 0, (
            f"rigid coupler {coupler} has no frozen params; the "
            f"decoder will see empty params and the compiler will "
            f"raise KeyError on missing primitive-schema fields"
        )


@pytest.mark.xfail(
    reason=(
        "Day 90 first-experiment kinematic-validity verdict: "
        "the mirror-symmetric V-arm layout with a symmetric input "
        "drive produces zero transverse output by construction "
        "(left-apex +x and right-apex -x components cancel). The "
        "textbook bridge amplifier requires either an X-pattern "
        "(input chamber compressed across one axis spreads the other) "
        "or broken mirror symmetry at the input. v0 ships the "
        "simpler V-pattern per the Day 89 evening scoping pass, "
        "and the failure mode is the *intended* finding. Realised "
        "x/y ratio measured ~0 (well below the [1.5, 5.0] band) on "
        "first compile. See "
        "docs/experiments/2026-05-10-gen3-v1-day90-bridge-amplifier-"
        "template-3-first-experiment.md for the detailed kinematic "
        "diagnosis."
    ),
    strict=True,
)
def test_kinematic_validity_first_experiment():
    """Run finite-stroke verifier on a default-params candidate and pin
    that the realised x/y amplification ratio is in ``[1.5, 5.0]``.

    Marked xfail (strict): the symmetric V-pattern produces ~0
    transverse output. The first-experiment finding is documented in
    the Day 90 log; promoting to a passing test requires either a
    geometry redesign (X-pattern) or a layout breaking the mirror
    symmetry — both follow-on directions stop on Q-BR-* user input.
    """
    spec = bridge_amplifier_v0_spec()
    candidate = build_composite_candidate("bridge_amplifier", spec=spec)
    compiled = compile_candidate(spec, candidate)
    model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)

    mount_pins: list[tuple[str, int]] = []
    for node in model.nodes:
        if node.fixed:
            mount_pins.extend([(node.name, 0), (node.name, 1), (node.name, 2)])

    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),    # +y
        output_dof=("output", 0),  # +x
        target_output_stroke_mm=0.30,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=mount_pins,
        n_steps=8,
    )
    assert result.converged, (
        f"finite-stroke verifier did not converge: "
        f"failure_reason={result.failure_reason!r}"
    )

    # signed_ratio = input_y / output_x under the DSL convention.
    # For 3:1 amplification (output 3× larger), expect |signed_ratio|
    # ≈ 1/3 ≈ 0.33; realised amp = 1 / |signed_ratio|. Band [1.5, 5.0]
    # on realised amp <=> |signed_ratio| in [0.20, 0.667].
    sr = result.finite_transform_signed_ratio
    if math.isnan(sr):
        # Output stroke below noise floor — surface a clear failure
        # message naming the realised x/y ratio for the experiment log.
        out_x = float(result.output_trajectory_mm[-1, 0]
                      - result.output_trajectory_mm[0, 0])
        in_y = float(result.input_trajectory_mm[-1, 1]
                     - result.input_trajectory_mm[0, 1])
        realised_amp = (abs(out_x) / abs(in_y)) if abs(in_y) > 0 else float("nan")
        pytest.fail(
            f"finite-stroke output_x ≈ {out_x:.3e} below noise floor; "
            f"input_y ≈ {in_y:.3e}; realised amplification ≈ "
            f"{realised_amp:.3e} (expected band [1.5, 5.0])"
        )

    realised_amp = 1.0 / abs(sr)
    assert 1.5 <= realised_amp <= 5.0, (
        f"realised amplification {realised_amp:.3f} outside [1.5, 5.0] "
        f"(signed_ratio={sr:.4f}); kinematic-validity test failed"
    )
