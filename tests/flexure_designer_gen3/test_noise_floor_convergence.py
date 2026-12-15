"""Noise-floor convergence acceptance (2026-06-12, WLI 2-DOF arc Phase 1).

Models with rigid stubs carry K-diag ratios ~1e6, giving the co-rotational
``f_int`` evaluation an eps-cancellation residual plateau (measured ~1e-6 N on
the mirrored guide, ~1e-4 N on the mirrored 100:1 reducer). Under small
applied loads — the dual-drive / compliant-guide regime — ``tol_rel *
||f_ext||`` lands BELOW that plateau and the solver used to report
line-search-exhausted "divergence" while the Newton correction was already at
machine epsilon (||delta||_inf ~ 5e-15 mm measured).

The fix (nonlinear_corotational.py): a step is accepted as converged when the
Newton correction is below displacement resolution (1 pm absolute, or 1e-6
relative to the state) AND the residual is a small fraction of the force
scale; plateau-like line-search exhaustions tolerate a bounded number of
stall iterations so Newton can reach the delta-collapse that proves
convergence. Genuine divergence (large relative residual / physically large
delta) fails exactly as before.

Probe evidence: /tmp probes 2026-06-12, summarized in
docs/experiments/2026-06-12-wli-2dof-phase1-noise-floor-convergence.md.
"""

from __future__ import annotations

import math

import pytest

from flexure_designer_gen3.builder.dual_drive import (
    DualDriveSpec,
    verify_dual_drive,
)
from flexure_designer_gen3.builder.lowering import (
    dual_drive_loads,
    lower_composition_to_model,
)
from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree
from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_corotational import solve_corotational
from flexure_designer_gen3.nonlinear_finite_stroke import verify_finite_stroke

_GUIDE = {"blade_len_mm": 30.0, "blade_t_mm": 0.4, "span_mm": 16.0, "motion_axis": "y"}
_LEVER = {"input_arm_mm": 100.0, "output_arm_mm": 1.0, "hinge_len_mm": 5.0, "hinge_t_mm": 0.5}


def _mirrored_guide():
    return expand_tree(Node(op="mirror", outer=Leaf(kind="guide", params=_GUIDE)))


def _mirrored_100x():
    return expand_tree(
        Node(
            op="mirror",
            outer=Node(
                op="nest_chained",
                outer=Leaf(kind="lever", params=_LEVER),
                inner=Leaf(kind="guide", params=_GUIDE),
                coupler_len_mm=6.0,
                coupler_t_mm=0.2,
            ),
        )
    )


def _lowered(comp):
    lo = lower_composition_to_model(comp)
    fixed = list(
        dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(lo.model)))
    )
    springs = get_pivot_moment_springs(lo.model)
    return lo, fixed, springs


class TestNoiseFloorAcceptance:
    """Small-load coupled solves on stub-heavy models converge honestly."""

    def test_mirrored_guide_dual_common_converges(self):
        comp = _mirrored_guide()
        lo, _, _ = _lowered(comp)
        ld = dual_drive_loads(lo, mode="common", magnitude=1.0)
        fs = verify_finite_stroke(
            lo.model,
            input_dof=lo.input_dof,
            output_dof=lo.output_dof,
            target_output_stroke_mm=0.05,
            base_loads=ld,
            fixed_dofs=lo.fixed_dofs,
        )
        assert fs.converged, "mirrored guide under dual common-mode must converge"

    def test_mirrored_100x_dual_common_converges_small_strokes(self):
        """Reduced-target runs (the historically failing regime) converge and
        the coupled ratio trends toward the linear value as stroke shrinks.

        2026-06-13: after the shared-module dedupe these targets briefly
        regressed at stall budget 3 (non-monotonic convergence band — a
        stall-budget cliff, not physics); noise_floor_max_stall_iters was
        raised to 6 and the original targets are restored. Probe:
        −96.47 @ 0.02 → −99.13 @ 0.005, monotonic toward linear 100:1.
        """
        comp = _mirrored_100x()
        lo, _, _ = _lowered(comp)
        ld = dual_drive_loads(lo, mode="common", magnitude=1.0)
        ratios = []
        for tgt in (0.02, 0.005):
            fs = verify_finite_stroke(
                lo.model,
                input_dof=lo.input_dof,
                output_dof=lo.output_dof,
                target_output_stroke_mm=tgt,
                base_loads=ld,
                fixed_dofs=lo.fixed_dofs,
            )
            assert fs.converged, f"dual common at target {tgt} mm must converge"
            assert not math.isnan(fs.finite_transform_signed_ratio)
            ratios.append(abs(fs.finite_transform_signed_ratio))
        # Smaller stroke -> closer to the linear 100:1 (nonlinear softening
        # shrinks with stroke). Probe (2026-06-13): 99.13 @ 0.005 -> 99.69 @ 0.002.
        assert ratios[1] > ratios[0]
        assert 90.0 < ratios[0] < 105.0
        assert 95.0 < ratios[1] < 105.0

    def test_mirrored_100x_nsteps_invariance(self):
        """Fidelity stability: same target, n_steps 20 vs 40 agree to <0.1%.
        Guards against the acceptance criterion returning a path-dependent
        (i.e. wrong) equilibrium."""
        comp = _mirrored_100x()
        lo, _, _ = _lowered(comp)
        ld = dual_drive_loads(lo, mode="common", magnitude=1.0)
        vals = []
        for ns in (20, 40):
            fs = verify_finite_stroke(
                lo.model,
                input_dof=lo.input_dof,
                output_dof=lo.output_dof,
                target_output_stroke_mm=0.05,
                base_loads=ld,
                fixed_dofs=lo.fixed_dofs,
                n_steps=ns,
            )
            assert fs.converged
            vals.append(fs.finite_transform_signed_ratio)
        assert vals[0] == pytest.approx(vals[1], rel=1e-3)

    def test_verify_dual_drive_g1_gate(self):
        """Arc gate G1: verify_dual_drive on the mirrored 100:1 — coupled
        common mode converges and the coupled gain is within 10% of the
        linear prediction."""
        comp = _mirrored_100x()
        res = verify_dual_drive(comp, DualDriveSpec(target_z_per_input_mm=0.01))
        assert res.ok
        assert res.common_mode_converged
        assert res.common_mode_ratio is not None
        lin_ratio = 1.0 / res.linear_report.z_gain_common
        assert abs(res.common_mode_ratio) == pytest.approx(lin_ratio, rel=0.10)

    def test_noise_floor_steps_reported(self):
        """Provenance: steps accepted via the noise-floor criterion are
        recorded on the CR result (honesty surface for downstream audits)."""
        comp = _mirrored_guide()
        lo, fixed, springs = _lowered(comp)
        ld = dual_drive_loads(lo, mode="common", magnitude=0.14)
        cr = solve_corotational(
            lo.model, loads=ld, fixed_dofs=fixed, moment_springs=springs
        )
        assert cr.converged
        assert len(cr.noise_floor_steps) > 0
        assert all(0 <= s < 20 for s in cr.noise_floor_steps)


class TestGenuineDivergenceStillFails:
    """Negative control: the acceptance criterion must NOT rescue real
    divergence. NOTE: huge ON-AXIS overload is NOT a divergence case — the
    guide blades go taut axially and the CR solver finds that genuine
    equilibrium (verified identical on the pre-fix solver). A huge
    TRANSVERSE load (perpendicular to the guide's motion axis) drives a
    genuine geometric divergence instead."""

    def test_transverse_overload_still_fails(self):
        """Use the mirrored 100:1 chained reducer (lever→guide) as the divergence
        fixture.  The deduped mirrored guide (after v3 Track B dropping inner twin
        blades) converges under x-crush because the surviving blades are axially
        loaded and find a taut equilibrium.  The mirrored 100x model has a more
        complex geometry (lever hinges + coupler + guide blades) that genuinely
        diverges under the same 1e6 N transverse crush.  Confirmed 2026-06-13:
        converged=False, reason='step 1: line search exhausted ...'.
        """
        comp = _mirrored_100x()
        lo, fixed, springs = _lowered(comp)
        in_node = lo.input_dof[0]
        ld = {in_node: (1.0e6, 0.0, 0.0)}  # x-crush on a y-motion reducer
        cr = solve_corotational(
            lo.model, loads=ld, fixed_dofs=fixed, moment_springs=springs
        )
        assert not cr.converged, (
            "1e6 N transverse crush must still report honest divergence "
            f"(got converged with reason={cr.failure_reason!r})"
        )
        assert "line search exhausted" in cr.failure_reason
