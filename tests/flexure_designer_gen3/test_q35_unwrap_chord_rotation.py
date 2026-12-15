"""Regression test for the Q35 unwrap-aliasing artifact at the atan2
branch cut (docs/experiments/artifacts/2026-05-15-q35-v0b-diagnosis.txt).

Background
----------
``_element_corotational_state`` computes the diagnostic
``alpha_unwrapped = beta_n - beta_0`` directly. When an element's initial
chord points along -x (``beta_0 = atan2(0, -1) = +pi``), the chord sits
exactly on the atan2 branch cut. The wli-style compound_parallelogram
blade is the live reproducer: its lower-left blade runs from x=34 to
x=0.3 along y=19.75, so ``dx0 < 0``, ``dy0 = 0``, ``beta_0 = +pi``. Under
finite-stroke load the blade barely rotates physically, but tiny signed-
zero fluctuations of ``dyn`` flip ``beta_n`` between +pi and -pi (on
opposite sides of the branch cut). The diagnostic-only
``alpha_raw = beta_n - beta_0`` then reports ``+/- 2*pi`` despite zero
physical rotation, causing ``surrogate_q35_unwrapped_warn`` to fire on
every v0b candidate.

Fix (Q35-v0b, 2026-05-15): the H4
``compute_max_element_rotation_diagnostic`` now reconstructs
``max_abs_unwrapped_chord_rotation_rad`` as a per-element cumulative sum
of ``_wrap_pi(beta_n_k - beta_n_{k-1})``, which is robust to the branch
cut. The wrapped ``alpha`` used in force/tangent assembly is unchanged.
"""
from __future__ import annotations

import math

from flexure_designer_gen3 import nonlinear, nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.compound_parallelogram_v0b import (
    compound_parallelogram_v0b_spec,
)
from flexure_designer_gen3.families import _build_compound_parallelogram_v0b
from flexure_designer_gen3.finite_stroke_surrogate import run_finite_stroke_surrogate


def test_q35_unwrap_branch_cut_artifact_suppressed_on_v0b():
    """On compound_parallelogram_v0b, ``beta_0 = +pi`` exactly on the
    lower_left_blade. The pre-fix
    ``max_abs_unwrapped_chord_rotation_rad`` reads 2*pi (boundary
    aliasing). Post-fix the cumulative-delta-wrap accumulator stays
    well below the 1.0-rad Q35 warn threshold for a small-stroke run.
    """
    spec = compound_parallelogram_v0b_spec()
    cand = _build_compound_parallelogram_v0b("compound_parallelogram", spec)
    compiled = compile_candidate(spec, cand)

    # Sanity: the offending element's beta_0 must be exactly on the
    # branch cut so this regression has the reproducer it claims.
    model = nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )
    target = next(
        e for e in model.elements
        if e.name == "stage_compound_parallelogram__lower_left_blade_00"
    )
    nodes_by_name = {n.name: n for n in model.nodes}
    na = nodes_by_name[target.node_a]
    nb = nodes_by_name[target.node_b]
    beta_0 = math.atan2(nb.y_mm - na.y_mm, nb.x_mm - na.x_mm)
    assert abs(abs(beta_0) - math.pi) < 1e-12, (
        f"reproducer drifted: lower_left_blade beta_0={beta_0} no longer "
        f"on the atan2 branch cut"
    )

    surrogate = run_finite_stroke_surrogate(spec, compiled, n_steps=20)
    assert surrogate.reached is True
    assert surrogate.converged is True

    # Post-fix: cumulative-delta-wrap accumulator stays below the Q35
    # threshold. Pre-fix this read 2*pi ~= 6.283, far above 1.0.
    assert (
        surrogate.max_abs_unwrapped_chord_rotation_rad is not None
        and surrogate.max_abs_unwrapped_chord_rotation_rad < 1.0
    ), (
        f"branch-cut aliasing not suppressed: unwrapped chord rotation = "
        f"{surrogate.max_abs_unwrapped_chord_rotation_rad}"
    )

    # Post-fix (theta_bar extension, 2026-05-15): same cumulative-delta-wrap
    # pattern applied to theta_a_bar / theta_b_bar. Pre-fix this read 2*pi
    # ~= 6.283; post-fix the accumulator stays well below 1.0 rad.
    assert (
        surrogate.max_abs_unwrapped_theta_bar_rad is not None
        and surrogate.max_abs_unwrapped_theta_bar_rad < 1.0
    ), (
        f"theta_bar branch-cut aliasing not suppressed: "
        f"{surrogate.max_abs_unwrapped_theta_bar_rad}"
    )

    # With BOTH chord and theta_bar fixes in place the OR'd warn flag
    # must be False for this small-stroke compound_parallelogram_v0b run.
    assert surrogate.q35_unwrapped_warn is False, (
        f"q35_unwrapped_warn still True after both fixes: "
        f"chord={surrogate.max_abs_unwrapped_chord_rotation_rad}, "
        f"theta_bar={surrogate.max_abs_unwrapped_theta_bar_rad}"
    )

    # The kinematic and stress payload must be untouched by the fix.
    assert surrogate.finite_transform_signed_ratio is not None
    assert abs(surrogate.finite_transform_signed_ratio - 1.0) < 0.05


def test_q35_unwrap_branch_cut_artifact_synthetic_minimal():
    """Synthetic minimal: a -x-pointing blade with its distal node
    grounded so it stays on the branch cut. Constructs the model
    directly (no spec/compiler) to be independent of family wiring.

    Pre-fix the unwrapped field reads near +/- 2*pi for ANY non-zero
    distal rotation; post-fix it stays below 0.5 rad for small loads.
    """
    # Blade with chord from (1, 0) to (-1, 0), beta_0 = +pi exactly.
    # Apply a tiny moment at node_b; physical rotation stays sub-rad.
    L = 2.0
    A = 1.0
    I = 0.01
    E = 1.0e5
    nodes = (
        nonlinear.NonlinearNode(
            name="a", x_mm=1.0, y_mm=0.0, role="mount", fixed=True
        ),
        nonlinear.NonlinearNode(
            name="b", x_mm=-1.0, y_mm=0.0, role="output", fixed=False
        ),
    )
    elements = (
        nonlinear.CorotationalBeamElement(
            name="seg",
            node_a="a",
            node_b="b",
            E_mpa=E,
            area_mm2=A,
            inertia_mm4=I,
            length_mm=L,
            family="parallel_blade",
            blade_count=1,
        ),
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes,
        elements=elements,
        input_port="a",
        output_port="b",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )

    # Drive a tiny tip moment that keeps the chord essentially along -x.
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    result = verify_finite_stroke(
        model,
        input_dof=("a", 2),
        output_dof=("b", 2),
        target_output_stroke_mm=0.001,
        base_loads={"b": (0.0, 0.0, 1.0e-4)},
        fixed_dofs=[("a", 0), ("a", 1), ("a", 2)],
        n_steps=10,
    )
    assert result.converged is True
    # Post-fix: cumulative-delta-wrap stays close to zero for this load.
    assert result.max_abs_unwrapped_chord_rotation_rad < 0.5, (
        f"branch-cut aliasing not suppressed: got "
        f"{result.max_abs_unwrapped_chord_rotation_rad}, expected << 1.0"
    )
    # Post-fix (theta_bar extension, 2026-05-15): theta_bar accumulator
    # also stays close to zero for small loads on the branch-cut blade.
    assert result.max_abs_unwrapped_theta_bar_rad < 0.5, (
        f"theta_bar branch-cut aliasing not suppressed: got "
        f"{result.max_abs_unwrapped_theta_bar_rad}, expected << 1.0"
    )


def test_q35_positive_control_real_rotation_trips_warning():
    """Positive control: a genuinely accumulating chord rotation must
    still trip the Q35 unwrapped-warn threshold under the cumulative-
    delta-wrap estimator.

    Without this test, a future over-suppression bug (e.g., someone
    replaces the cumulative-delta accumulator with `_wrap_pi(...)` that
    collapses real large rotations) could pass the existing
    branch-cut-artifact-suppression tests silently.

    Construction: a flexible cantilever beam initially pointing in +x
    (beta_0 = 0, no branch-cut issue) under tip moment large enough to
    drive the chord through > 1.0 rad of physical rotation.

    Tuned values: target_output_stroke_mm=3.0 (tip theta target),
    n_steps=50.  Achieved cumulative chord rotation ≈ 1.50 rad.
    """
    from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

    L = 1.0
    A = 1.0
    I = 0.01
    E = 1.0e5

    nodes = (
        nonlinear.NonlinearNode(
            name="a", x_mm=0.0, y_mm=0.0, role="mount", fixed=True
        ),
        nonlinear.NonlinearNode(
            name="b", x_mm=L, y_mm=0.0, role="output", fixed=False
        ),
    )
    elements = (
        nonlinear.CorotationalBeamElement(
            name="seg",
            node_a="a",
            node_b="b",
            E_mpa=E,
            area_mm2=A,
            inertia_mm4=I,
            length_mm=L,
            family="parallel_blade",
            blade_count=1,
        ),
    )
    model = nonlinear.NonlinearModel(
        nodes=nodes,
        elements=elements,
        input_port="a",
        output_port="b",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )

    # Drive a large tip moment by targeting tip-theta = 3.0 rad.
    # The scale_target mechanism uses the linear tip-theta response to
    # compute the required moment — beta_0 = 0 for +x chord, no branch-
    # cut issue; the cumulative-delta accumulator must record a genuine
    # large rotation.  output_dof=('b', 2) is the theta DOF so the
    # target_output_stroke_mm controls the angular stroke.
    result = verify_finite_stroke(
        model,
        input_dof=("a", 2),
        output_dof=("b", 2),
        target_output_stroke_mm=3.0,
        base_loads={"b": (0.0, 0.0, 1.0)},
        fixed_dofs=[("a", 0), ("a", 1), ("a", 2)],
        n_steps=50,
    )
    assert result.converged is True, (
        "large-rotation cantilever did not converge; tune target or n_steps"
    )
    assert result.max_abs_unwrapped_chord_rotation_rad > 1.0, (
        f"positive control failed: cumulative chord rotation = "
        f"{result.max_abs_unwrapped_chord_rotation_rad} rad; expected > 1.0. "
        f"Either the load is too small or the accumulator is over-suppressing."
    )
    # Upper bound guards against regression to raw beta_n - beta_0 (which
    # would give a multi-period value for a large-rotation run).
    assert result.max_abs_unwrapped_chord_rotation_rad < 5.0, (
        f"chord rotation suspiciously large = "
        f"{result.max_abs_unwrapped_chord_rotation_rad}; check that the "
        f"accumulator did not regress to raw beta_n - beta_0."
    )
    # The wrapped per-step diagnostic warn flag must also fire.
    assert result.max_abs_element_rotation_warn is True, (
        f"max_abs_element_rotation_warn should be True for chord rotation "
        f"{result.max_abs_unwrapped_chord_rotation_rad} rad > 1.0"
    )
