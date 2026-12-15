"""H4 tests - finite-stroke continuation toward a target output stroke.

These tests freeze the H4 wrapper around H3's :func:`solve_corotational`.
The H4 driver does NOT re-solve from scratch per step; it computes a
single ``scale_target`` from a one-shot H2 linear pre-pass, then hands
the scaled load to H3 with ``n_steps`` increments. The trajectory and
final-state metrics come from the H3 result.

Pinned contracts exercised:

a. Cantilever load-continuation reaches approximately the target stroke
   on a clean fixture that stays well inside the linear regime.
b. Canonical 5:1 lever - finite transform ratio matches the geometric
   ratio at a SMALL target stroke (where geometric stiffening is
   minor); arc-error stays below the merged plan's 5% straightness floor.
c. Canonical 5:1 lever at LARGER target stroke - arc error is non-zero
   and well above ``tol_abs`` (pins the merged plan's "never report 0.0
   arc error as placeholder" contract).
d. Trajectory length / initial-zero / final-state contract.
e. Diverged continuation returns a partial trajectory with NaN ratios
   and arc error rather than fabricated values.
f. Artifact writers use the H0-pinned filename constants and produce
   well-formed payloads.
g. Stress proxy field is named ``stress_proxy_mpa`` (NOT
   ``max_stress_mpa``); regression test for nomenclature drift.
h. Pivot translational grounding and pivot moment-spring physics
   persist through every step of the continuation.
"""
from __future__ import annotations

import json
from dataclasses import fields as dataclass_fields, replace as dataclass_replace
from pathlib import Path

import numpy as np
import pytest

from flexure_designer_gen3 import nonlinear_compiler
from flexure_designer_gen3.compiler import compile_candidate
from flexure_designer_gen3.nonlinear import ARTIFACT_FILENAMES
from flexure_designer_gen3.nonlinear_finite_stroke import (
    FiniteStrokeResult,
    verify_finite_stroke,
    write_finite_stroke_artifacts,
)

from tests.flexure_designer_gen3._fixtures import (
    _build_canonical_lever_candidate,
    _build_canonical_lever_spec,
    _single_horizontal_cantilever,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_canonical_lever_model():
    spec = _build_canonical_lever_spec()
    cand = _build_canonical_lever_candidate()
    compiled = compile_candidate(spec, cand)
    return nonlinear_compiler.compile_nonlinear_model(
        compiled, mode=nonlinear_compiler.CompileMode.PARAMETRIC
    )


# ---------------------------------------------------------------------------
# (a) cantilever load continuation reaches target stroke
# ---------------------------------------------------------------------------


def test_h4_cantilever_load_continuation_reaches_target_stroke():
    """A clean horizontal cantilever, loaded transversely at the tip,
    continued toward 5% of length output stroke.

    Within 10%: the H4 driver picks ``scale_target`` from a linear
    pre-pass; geometric stiffening at 5% L tip deflection makes the
    actual final stroke a few percent smaller than the linear estimate,
    so we allow up to 10% under/overshoot. Trajectory must be the right
    length and contain no NaN translation entries.
    """
    L = 40.0
    model, _, _ = _single_horizontal_cantilever(L_mm=L, n_segments=4)
    target = 0.05 * L  # 2.0 mm

    result = verify_finite_stroke(
        model,
        input_dof=("root", 1),  # not actually load-relevant; tip is loaded
        output_dof=("tip", 1),
        target_output_stroke_mm=target,
        base_loads={"tip": (0.0, 1.0, 0.0)},  # unit transverse load -> direction only
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        n_steps=20,
    )
    assert result.converged is True
    assert result.output_trajectory_mm.shape == (21, 2)
    assert result.input_trajectory_mm.shape == (21, 2)
    # No NaNs in the position trajectories on a converged run.
    assert not np.any(np.isnan(result.output_trajectory_mm))
    assert not np.any(np.isnan(result.input_trajectory_mm))
    rel_err = abs(abs(result.final_output_stroke_mm) - target) / target
    assert rel_err < 0.10, (
        f"final output stroke {result.final_output_stroke_mm:.4e} mm "
        f"differs from target {target} mm by {rel_err:.3%}"
    )


# ---------------------------------------------------------------------------
# (b) canonical 5:1 lever - finite ratio matches geometric at small stroke
# ---------------------------------------------------------------------------


def test_h4_canonical_lever_finite_transform_matches_geometric_at_target_stroke():
    """At a small target output stroke (0.5 mm), the canonical 5:1 lever
    must show its geometric ratio with arc-error well under 5%.

    DSL convention (matches linear evaluator): finite_transform_ratio is
    abs(input/output). For a 5:1 motion-reducing lever, |in/out| = 0.2.
    Sign is negative (sign="opposite" in motion_transforms): the signed
    ratio is -0.2.
    """
    model = _build_canonical_lever_model()
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},  # +y direction; ratio sign is -0.2
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=20,
    )
    assert result.converged is True
    # Lever is motion-reducing (input/output = 0.2, sign opposite).
    assert result.finite_transform_sign_ok is True
    rel_err = abs(result.finite_transform_ratio - 0.2) / 0.2
    assert rel_err < 0.05, (
        f"finite_transform_ratio {result.finite_transform_ratio:.4f} "
        f"differs from geometric 0.2 by {rel_err:.3%}"
    )
    # Signed ratio is -0.2 because sign="opposite" (input and output move
    # in opposite y directions).
    assert result.finite_transform_signed_ratio < 0.0
    rel_err_signed = abs(
        result.finite_transform_signed_ratio - (-0.2)
    ) / 0.2
    assert rel_err_signed < 0.05, (
        f"finite_transform_signed_ratio {result.finite_transform_signed_ratio:.4f} "
        f"differs from geometric -0.2 by {rel_err_signed:.3%}"
    )
    assert result.arc_error_to_stroke_ratio < 0.05, (
        f"arc-error-to-stroke ratio {result.arc_error_to_stroke_ratio:.3e} "
        f"exceeds 5% straightness floor at small stroke"
    )


# ---------------------------------------------------------------------------
# (c) arc error is real, not a 0.0 placeholder
# ---------------------------------------------------------------------------


def test_h4_arc_error_is_real_not_placeholder():
    """At a larger target stroke (1.5 mm), the canonical lever's output
    trajectory exhibits a measurable arc. The reported arc error must
    be > 0 AND well above the absolute tolerance floor; this pins the
    merged plan's "never report 0.0 arc error as placeholder" contract.
    """
    model = _build_canonical_lever_model()
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=1.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=20,
    )
    assert result.converged is True
    tol_abs = result.solver_constants["tol_abs"]
    assert result.arc_error_to_stroke_ratio > 0.0, (
        "arc_error_to_stroke_ratio is 0.0 - placeholder anti-pattern"
    )
    assert result.arc_error_mm > tol_abs * 1000.0, (
        f"arc error {result.arc_error_mm:.3e} mm is suspiciously close to "
        f"the numerical noise floor (tol_abs={tol_abs:.3e})"
    )


# ---------------------------------------------------------------------------
# (d) trajectory contract: length n_steps + 1, initial zero, final matches
# ---------------------------------------------------------------------------


def test_h4_trajectory_records_full_path_with_initial_zero_state():
    """Trajectory[0] is the zero initial state; trajectory[-1] matches
    ``final_*_stroke_mm`` along the requested DOF axis.
    """
    L = 40.0
    model, _, _ = _single_horizontal_cantilever(L_mm=L, n_segments=2)
    n_steps = 10
    target = 0.02 * L  # 0.8 mm
    result = verify_finite_stroke(
        model,
        input_dof=("root", 1),
        output_dof=("tip", 1),
        target_output_stroke_mm=target,
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        n_steps=n_steps,
    )
    assert result.converged is True
    assert result.output_trajectory_mm.shape == (n_steps + 1, 2)
    assert result.input_trajectory_mm.shape == (n_steps + 1, 2)
    # Initial state is zero translation.
    assert np.allclose(result.output_trajectory_mm[0], np.zeros(2))
    assert np.allclose(result.input_trajectory_mm[0], np.zeros(2))
    # Final state matches the scalar metric along the y axis (output_dof
    # index = 1 -> y component).
    final_uy = float(result.output_trajectory_mm[-1, 1])
    assert final_uy == pytest.approx(
        result.final_output_stroke_mm, rel=1e-9, abs=1e-12
    )


# ---------------------------------------------------------------------------
# (e) diverged continuation returns partial trajectory with NaN-derived metrics
# ---------------------------------------------------------------------------


def test_h4_diverged_continuation_returns_partial_trajectory():
    """A pathological case forces the H3 solver to stop early. The H4
    wrapper must:

    * Set ``converged=False`` and populate ``failure_reason``.
    * Still return a trajectory of length ``n_steps + 1`` (the H3 solver
      pads with the last accepted state; H4 inherits that contract).
    * Report ``arc_error_to_stroke_ratio`` and ``finite_transform_ratio``
      as :data:`numpy.nan`, never 0.0 or fabricated, even when the
      diverged state has small but nonzero displacement.
    """
    L = 40.0
    model, _, _ = _single_horizontal_cantilever(L_mm=L, n_segments=2)
    # max_iter=1 + absurd target stroke (2.5x cantilever length) forces the
    # H3 line-search policy to exhaust its strict-descent budget on iter 1
    # and bail out. n_steps=5 respects the P3 minimum-trajectory contract
    # (post-2026-05-08 reviewer fix); divergence here comes from the
    # iteration cap, not the step count.
    n_steps = 5
    result = verify_finite_stroke(
        model,
        input_dof=("root", 1),
        output_dof=("tip", 1),
        target_output_stroke_mm=100.0,  # absurd: 2.5x the cantilever length
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        n_steps=n_steps,
        max_iter=1,
    )
    assert result.converged is False
    assert result.failure_reason is not None and len(result.failure_reason) > 0
    # H3 pads to n_steps+1; H4 inherits that.
    assert result.output_trajectory_mm.shape == (n_steps + 1, 2)
    # Metrics that depend on a valid final state are NaN, not 0.0.
    assert np.isnan(result.arc_error_to_stroke_ratio)
    assert np.isnan(result.finite_transform_ratio)
    assert np.isnan(result.finite_transform_signed_ratio)
    assert np.isnan(result.arc_error_mm)


# ---------------------------------------------------------------------------
# (f) artifact writers use H0 filename constants and produce well-formed payloads
# ---------------------------------------------------------------------------


def test_h4_writes_artifacts_with_h0_filename_constants(tmp_path):
    """The three H4 artifacts must land at the H0-pinned filenames and
    carry the expected contents.
    """
    L = 40.0
    model, _, _ = _single_horizontal_cantilever(L_mm=L, n_segments=2)
    n_steps = 10
    result = verify_finite_stroke(
        model,
        input_dof=("root", 1),
        output_dof=("tip", 1),
        target_output_stroke_mm=0.02 * L,
        base_loads={"tip": (0.0, 1.0, 0.0)},
        fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
        n_steps=n_steps,
    )
    paths = write_finite_stroke_artifacts(result, tmp_path)

    # Filenames match the H0 pinned constants exactly.
    assert paths["trajectory"].name == ARTIFACT_FILENAMES["trajectory"]
    assert paths["load_steps"].name == ARTIFACT_FILENAMES["load_steps"]
    assert paths["metrics"].name == ARTIFACT_FILENAMES["metrics"]
    for p in paths.values():
        assert p.exists()

    # Trajectory CSV header line.
    csv_text = paths["trajectory"].read_text().splitlines()
    expected_header = (
        "step,scale,input_x,input_y,output_x,output_y,residual_norm,iter_count"
    )
    assert csv_text[0] == expected_header
    # n_steps + 1 data rows + 1 header = n_steps + 2 lines.
    assert len(csv_text) == n_steps + 2

    # Metrics JSON has the required scalar fields.
    metrics = json.loads(paths["metrics"].read_text())
    required = {
        "converged",
        "failure_reason",
        "n_steps",
        "final_input_stroke_mm",
        "final_output_stroke_mm",
        "finite_transform_ratio",
        "finite_transform_signed_ratio",
        "finite_transform_sign_ok",
        "arc_error_mm",
        "arc_error_to_stroke_ratio",
        "stress_proxy_mpa",
        "scale_target",
        "solver_constants",
    }
    assert required.issubset(metrics.keys())

    # load_steps JSON has solver_constants and scale_target.
    load_steps = json.loads(paths["load_steps"].read_text())
    assert "solver_constants" in load_steps
    assert "scale_target" in load_steps
    assert "n_steps" in load_steps and load_steps["n_steps"] == n_steps
    sc = load_steps["solver_constants"]
    for key in (
        "tol_rel",
        "tol_abs",
        "max_iter",
        "n_steps",
        "line_search_max_backtrack",
    ):
        assert key in sc


# ---------------------------------------------------------------------------
# (g) stress proxy field is named correctly (regression for nomenclature drift)
# ---------------------------------------------------------------------------


def test_h4_stress_proxy_is_named_correctly():
    """Regression: the FiniteStrokeResult must carry ``stress_proxy_mpa``
    AND must NOT carry ``max_stress_mpa``. The latter is reserved for
    continuum von-Mises values (cf. project CLAUDE.md anti-pattern note
    on Day 21 mesh-artifact misreads).
    """
    field_names = {f.name for f in dataclass_fields(FiniteStrokeResult)}
    assert "stress_proxy_mpa" in field_names
    assert "max_stress_mpa" not in field_names


# ---------------------------------------------------------------------------
# (h) pivot constraints persist through continuation
# ---------------------------------------------------------------------------


def test_h4_pivot_constraints_persist_through_continuation():
    """On the canonical lever, after a finite-stroke run, pivot
    translation DOFs must read ~0 at every trajectory step (grounded),
    AND the pivot rotational DOF must be consistent with the moment
    spring response (finite, nonzero, with sign matching the signed
    moment carried by the lever arm).
    """
    model = _build_canonical_lever_model()
    grounded = nonlinear_compiler.get_pivot_grounded_dofs(model)
    springs = nonlinear_compiler.get_pivot_moment_springs(model)
    assert grounded, "canonical lever should have pivot grounded DOFs"
    assert springs, "canonical lever should have a pivot moment spring"

    n_steps = 10
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=n_steps,
    )
    assert result.converged is True

    pivot_node = grounded[0][0]  # all grounded entries share the pivot
    # The grounded DOFs are translational (ux, uy). Their values across
    # the trajectory must all be ~0. We pull from the input/output
    # trajectories indirectly: pivot's own translation is not in the
    # H4 result, but we can reach into the model via re-running CR (or
    # equivalently inspect the saved trajectory components on the pivot
    # node by reconstructing the dof_map). Simpler: trust the H3 result
    # via a direct reach into the underlying CR. We re-run with the
    # explicit accessor wiring and verify the pivot-translation rows.
    from flexure_designer_gen3.nonlinear_corotational import (
        solve_corotational,
    )

    fixed_dofs = [("mount", 0), ("mount", 1), ("mount", 2)]
    fixed_dofs.extend(grounded)
    cr = solve_corotational(
        model,
        loads={"input": (0.0, result.scale_target, 0.0)},
        fixed_dofs=fixed_dofs,
        moment_springs=springs,
        n_steps=n_steps,
    )
    assert cr.converged is True
    # Each pivot translation DOF must be ~0 across every step.
    for node_name, dof_idx in grounded:
        gi = cr.dof_map[node_name][dof_idx]
        for step_state in cr.trajectory:
            assert abs(step_state[gi]) < 1e-9, (
                f"pivot grounded DOF {node_name!r}[{dof_idx}] = "
                f"{step_state[gi]:.3e} not zero across continuation"
            )
    # Pivot theta is finite and nonzero at the final step (the moment
    # spring opposes pure-zero rotation under nonzero torque).
    pivot_theta_dof = cr.dof_map[pivot_node][2]
    pivot_theta = cr.trajectory[-1][pivot_theta_dof]
    assert np.isfinite(pivot_theta) and pivot_theta != 0.0


# ---------------------------------------------------------------------------
# (P2 fix) sign_ok is None (not False) when no motion_transforms record matches
# ---------------------------------------------------------------------------


def test_h4_sign_ok_is_none_when_motion_transform_lookup_fails():
    """When the model has no ``motion_transforms`` record matching the
    requested ``(input_dof, output_dof)`` tuple, ``sign_ok`` must be
    ``None`` (informational only / no expected-sign witness), NOT
    ``False``. A ``False`` here would silently fail-closed an H5
    ``TRUE_PASS`` gate against a candidate whose sign convention simply
    isn't enumerated in the model.
    """
    model = _build_canonical_lever_model()
    # Strip motion_transforms so the lookup cannot succeed for ANY DOF
    # tuple; the rest of the model (geometry, pivot wiring, springs) is
    # preserved so the CR run still converges and the ratio is non-NaN.
    stripped_model = dataclass_replace(model, motion_transforms=())

    result = verify_finite_stroke(
        stripped_model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=20,
    )
    assert result.converged is True
    # Ratio is well-defined (non-NaN) but no record exists -> tri-state None.
    assert not np.isnan(result.finite_transform_ratio)
    assert result.finite_transform_sign_ok is None, (
        f"expected sign_ok=None on missing motion_transforms record, "
        f"got {result.finite_transform_sign_ok!r}"
    )


# ---------------------------------------------------------------------------
# (P3 fix) caller-supplied DOFs that overlap pivot grounding are deduped
# ---------------------------------------------------------------------------


def test_h4_dedupes_caller_supplied_grounded_dofs():
    """If a caller passes a DOF that's also auto-grounded by the pivot,
    ``verify_finite_stroke`` must dedupe rather than emit a double-entry
    Dirichlet pin. Verification: the run converges and the canonical
    5:1 lever ratio is preserved.
    """
    model = _build_canonical_lever_model()
    grounded = nonlinear_compiler.get_pivot_grounded_dofs(model)
    assert grounded, "canonical lever should expose pivot grounded DOFs"

    # Explicitly pass one of the pivot-grounded DOFs in fixed_dofs; the
    # pivot accessor will append the same tuple, so without dedup we get
    # two copies.
    overlapping = grounded[0]  # (pivot_node_name, dof_idx)
    fixed_with_overlap = [
        ("mount", 0),
        ("mount", 1),
        ("mount", 2),
        overlapping,
    ]

    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=fixed_with_overlap,
        n_steps=20,
    )
    assert result.converged is True
    # Canonical lever ratio is preserved (the dedup did not corrupt the BC).
    # DSL convention: |input/output| = 0.2 for a 5:1 motion-reducing lever.
    rel_err = abs(result.finite_transform_ratio - 0.2) / 0.2
    assert rel_err < 0.05, (
        f"finite_transform_ratio {result.finite_transform_ratio:.4f} "
        f"differs from geometric 0.2 by {rel_err:.3%} after caller "
        f"supplied an overlapping grounded DOF"
    )


# ---------------------------------------------------------------------------
# (P1 regression) DSL ratio convention: input/output, not output/input
# ---------------------------------------------------------------------------


def test_h4_ratio_convention_matches_dsl_input_over_output():
    """Regression: H4 finite_transform_ratio uses DSL convention (input/output).

    The Gen 3 DSL field is ``MotionTransform.ratio_input_to_output`` and
    the linear evaluator emits ``transform_<in>_to_<out>_ratio =
    abs(input_disp / output_disp)``. H4 must match: pre-fix it returned
    ``output/input``, so the H5 verdict comparison was reciprocal-wrong.
    Reviewer caught this in code review packet 2026-05-08.

    Canonical lever has ``output_arm=25, input_arm=5`` -> input/output =
    1/5 = 0.2 (motion-reducing). Sign is "opposite" so signed ratio is
    negative.
    """
    model = _build_canonical_lever_model()
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.1,  # small stroke -> minimal nonlinearity
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=10,
    )
    assert result.converged is True
    # Magnitude metric matches DSL: |input/output| = 0.2 for 5:1 reducer.
    assert result.finite_transform_ratio == pytest.approx(0.2, rel=0.05)
    # Signed metric is negative because sign="opposite" in motion_transforms.
    assert result.finite_transform_signed_ratio == pytest.approx(-0.2, rel=0.05)
    # sign_ok stays True under the new convention (signed_ratio < 0,
    # expected_sign = -1, product > 0).
    assert result.finite_transform_sign_ok is True


# ---------------------------------------------------------------------------
# (P3 regression) verify_finite_stroke must enforce n_steps >= 5
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Q35 rotation diagnostic propagation (Day 36 reviewer Finding 3)
# ---------------------------------------------------------------------------


def test_h4_propagates_max_rotation_to_finite_stroke_result():
    """The four Q35 rotation-diagnostic fields must propagate from the
    underlying :class:`CorotationalResult` to the
    :class:`FiniteStrokeResult` returned by :func:`verify_finite_stroke`,
    with no recomputation.

    Run on the canonical 5:1 lever fixture; assert all four fields exist
    and are populated. The lever's max |alpha| is well below the 1.0 rad
    warn threshold at this stroke, so warn=False.
    """
    model = _build_canonical_lever_model()
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=10,
    )
    assert result.converged is True
    # Field presence on the result.
    assert hasattr(result, "max_abs_element_rotation_rad")
    assert hasattr(result, "max_abs_element_rotation_element_id")
    assert hasattr(result, "max_abs_element_rotation_step")
    assert hasattr(result, "max_abs_element_rotation_warn")
    # Population: finite, positive, identifies a real element from the
    # canonical lever geometry.
    assert np.isfinite(result.max_abs_element_rotation_rad)
    assert result.max_abs_element_rotation_rad > 0.0
    assert isinstance(result.max_abs_element_rotation_element_id, str)
    assert len(result.max_abs_element_rotation_element_id) > 0
    assert isinstance(result.max_abs_element_rotation_step, int)
    assert 0 <= result.max_abs_element_rotation_step <= result.n_steps
    # Lever at 0.5 mm output stroke is well inside the small-rotation regime.
    assert result.max_abs_element_rotation_warn is False


# ---------------------------------------------------------------------------
# Day 37 reviewer Finding 2: unwrapped Q35 propagation H3 -> H4
# ---------------------------------------------------------------------------


def test_h4_propagates_unwrapped_diagnostics():
    """The unwrapped Q35 diagnostic fields (chord + theta_bar, with their
    element-ids and steps) must be present on :class:`FiniteStrokeResult`
    and pass-through populated from the underlying CR result, not
    recomputed.
    """
    model = _build_canonical_lever_model()
    result = verify_finite_stroke(
        model,
        input_dof=("input", 1),
        output_dof=("output", 1),
        target_output_stroke_mm=0.5,
        base_loads={"input": (0.0, 1.0, 0.0)},
        fixed_dofs=[("mount", 0), ("mount", 1), ("mount", 2)],
        n_steps=10,
    )
    assert result.converged is True
    for name in (
        "max_abs_unwrapped_chord_rotation_rad",
        "max_abs_unwrapped_chord_rotation_element_id",
        "max_abs_unwrapped_chord_rotation_step",
        "max_abs_unwrapped_theta_bar_rad",
        "max_abs_unwrapped_theta_bar_element_id",
        "max_abs_unwrapped_theta_bar_step",
    ):
        assert hasattr(result, name), f"FiniteStrokeResult missing {name}"
    assert np.isfinite(result.max_abs_unwrapped_chord_rotation_rad)
    assert result.max_abs_unwrapped_chord_rotation_rad >= 0.0
    # Unwrapped >= wrapped (wrap can only decrease magnitude).
    assert (
        result.max_abs_unwrapped_chord_rotation_rad
        >= result.max_abs_element_rotation_rad - 1e-12
    )
    assert isinstance(result.max_abs_unwrapped_chord_rotation_element_id, str)
    assert isinstance(result.max_abs_unwrapped_chord_rotation_step, int)


def test_h4_rejects_too_short_trajectory():
    """Regression: P3 from H5 code-review packet 2026-05-08.

    The merged Phase H plan made ``n_steps >= 5`` mandatory because arc
    error needs interior samples; with only endpoints the perpendicular-
    deviation maximum can be 0.0 on a curved path. ``verify_finite_stroke``
    must refuse ``n_steps < 5`` at API entry rather than silently report
    a meaningless arc error.
    """
    L = 40.0
    model, _, _ = _single_horizontal_cantilever(L_mm=L, n_segments=2)
    with pytest.raises(ValueError, match="n_steps >= 5"):
        verify_finite_stroke(
            model,
            input_dof=("root", 1),
            output_dof=("tip", 1),
            target_output_stroke_mm=0.5,
            base_loads={"tip": (0.0, 1.0, 0.0)},
            fixed_dofs=[("root", 0), ("root", 1), ("root", 2)],
            n_steps=2,
        )
