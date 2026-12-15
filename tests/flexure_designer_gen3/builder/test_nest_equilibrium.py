"""Regression tests for nesting-interface physics in the NEST operator.

These tests verify that force transfer across the nesting interface is
physically consistent after lowering a nested composition to a coupled FE
model. They are regression *tripwires*: tolerances are set at ~3× the
actually-measured values so a meaningful physics change is caught but
normal floating-point variation is not.

Measured baseline values are noted inline next to each assertion.

Fixtures and helper patterns mirror tests/flexure_designer_gen3/builder/test_nest.py
(the compound-parallelogram nested composition).
"""
from __future__ import annotations

import numpy as np
import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# ---------------------------------------------------------------------------
# Shared geometry helpers — identical to test_nest.py so we can re-use the
# same compound-parallelogram nested composition.
# ---------------------------------------------------------------------------

_BLADE = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}


def _blade(iid, x, y, rot, L=20.0):
    return ModuleInstance(
        instance_id=iid, module_id="fixed_guided_blade",
        x_mm=x, y_mm=y, rotation_deg=rot,
        parameters={"length_mm": L, **_BLADE}, label=iid,
    )


def _island(iid, x, y, w, h):
    return ModuleInstance(
        instance_id=iid, module_id="rigid_island",
        x_mm=x, y_mm=y, rotation_deg=0.0,
        parameters={"width_mm": w, "height_mm": h}, label=iid,
    )


def _outer():
    """Outer parallel guide: blades up, moving stage 'stage1' at (20, 25)."""
    return Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(
            Anchor(id="mA", role="mount", x_mm=10.0, y_mm=5.0),
            Anchor(id="mB", role="mount", x_mm=30.0, y_mm=5.0),
            Anchor(id="oin", role="input", x_mm=10.0, y_mm=25.0, force_n=1.0,
                   max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="oout", role="output", x_mm=30.0, y_mm=25.0, motion_axis="x"),
        ),
        modules=(
            _blade("bA", 10.0, 5.0, 90.0),
            _blade("bB", 30.0, 5.0, 90.0),
            _island("stage1", 20.0, 25.0, 20.0, 4.0),
        ),
        label="outer",
    )


def _prefolded_inner():
    """Inner parallel guide, pre-folded: blades down, stage 'stage2' at bottom."""
    return Composition(
        envelope=EnvelopeRect(40.0, 30.0),
        anchors=(
            Anchor(id="cmA", role="mount", x_mm=14.0, y_mm=23.0),
            Anchor(id="cmB", role="mount", x_mm=26.0, y_mm=23.0),
            Anchor(id="drive", role="input", x_mm=14.0, y_mm=3.0, force_n=1.0,
                   max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="readout", role="output", x_mm=26.0, y_mm=3.0, motion_axis="x"),
        ),
        modules=(
            _blade("cA", 14.0, 23.0, 270.0),
            _blade("cB", 26.0, 23.0, 270.0),
            _island("stage2", 20.0, 3.0, 12.0, 4.0),
        ),
        label="inner",
    )


def _build_nested_lowered():
    """Return (result_composition, LoweredModel, LinearFrameResult) for the
    standard compound-parallelogram nested composition used throughout these tests."""
    result = nest(_outer(), _prefolded_inner(), "stage1", placement=(0.0, 0.0, 0.0))
    lo = lower_composition_to_model(result)
    res = solve_linear_frame(
        lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    return result, lo, res


# ---------------------------------------------------------------------------
# Test (a): Post-solve nodal equilibrium — free-DOF residual is small.
#
# LinearFrameResult.reactions is K @ u - f (using the original, unconstrained K).
# At every FREE DOF this equals (internal forces) - (applied load), which must
# be zero at equilibrium.  If the interface merge in lowering.py introduces
# spurious stiffness or drops a coupling term, this residual blows up.
#
# Measured baseline: free-DOF residual norm ≈ 5.8e-8 N, max abs ≈ 4.1e-8 N
# (direct numpy solver, 126 DOFs).
# Tripwire tolerance: 1e-4 N (~4 orders of magnitude headroom).
# ---------------------------------------------------------------------------

def test_nodal_equilibrium_free_dof_residual():
    """After solve, K@u − f is negligible over all free DOFs.

    LinearFrameResult.reactions carries K@u − f (original K, before BC
    application).  For free DOFs this is the equilibrium residual; for
    constrained DOFs it is the support reaction.  We extract only the free
    DOFs and assert their norm is tiny.

    Measured baseline: free-DOF residual norm ≈ 5.8e-8 (max abs ≈ 4.1e-8).
    Tripwire: norm < 1e-4 N.
    """
    result, lo, res = _build_nested_lowered()

    # Identify fixed global DOF indices from lo.fixed_dofs.
    fixed_indices: set[int] = set()
    for node_name, dof_idx in lo.fixed_dofs:
        fixed_indices.add(res.dof_map[node_name][dof_idx])

    n_dof = len(res.reactions)
    free_residual = np.array([res.reactions[i] for i in range(n_dof)
                              if i not in fixed_indices])

    free_res_norm = float(np.linalg.norm(free_residual))
    free_res_max = float(np.max(np.abs(free_residual)))

    # Measured: norm ≈ 5.8e-8, max ≈ 4.1e-8.  Tripwire at 1e-4 (~4 orders margin).
    assert free_res_norm < 1e-4, (
        f"Free-DOF equilibrium residual norm too large: {free_res_norm:.3e} "
        f"(max abs: {free_res_max:.3e}).  Interface merge may have broken coupling."
    )


# ---------------------------------------------------------------------------
# Test (b): Off-axis load robustness — parasitic fraction is small.
#
# With a pure x-axis (on-axis) load applied at the inner input node, the
# output node's y-displacement (parasitic, off-axis) should be a tiny
# fraction of the on-axis x-displacement.  The compound parallelogram
# geometry largely cancels parasitic motion; the regression tests that this
# cancellation is preserved in the nested composition.
#
# output node = in_cB::n8 (the inner's readout port after lowering).
# Measured: on-axis output x ≈ 1.07e-1 mm, parasitic y ≈ 8.1e-5 mm,
#   parasitic fraction ≈ 7.5e-4.
# Tripwire: parasitic_frac < 5e-3 (3× margin on measured 7.5e-4, rounded up).
# ---------------------------------------------------------------------------

def test_off_axis_load_parasitic_fraction():
    """Parasitic (off-axis) output displacement is a small fraction of on-axis motion.

    Applies a unit x-axis load at the inner input node.  Verifies that the
    output node's y-displacement remains small relative to its x-displacement.
    A large parasitic fraction would indicate that the nesting interface
    couples the inner flexure to the outer in a way that destroys guidance.

    Measured baseline:
      - on-axis output x    ≈ 1.068e-1 mm
      - parasitic output y  ≈ 8.1e-5  mm
      - parasitic fraction  ≈ 7.5e-4
    Tripwire: < 5e-3.
    """
    result, lo, res = _build_nested_lowered()

    # The inner mechanism's output node after namespace prefixing is "in_cB::n8".
    # The input anchor lowered to "in_cA::n8" (x-axis load).
    out_dof_idx = res.dof_map["in_cB::n8"]
    out_x = float(res.displacements_mm[out_dof_idx[0]])   # on-axis (x)
    out_y = float(res.displacements_mm[out_dof_idx[1]])   # off-axis (y)

    assert abs(out_x) > 1e-9, "Output did not move under unit load — solve may have failed"

    parasitic_frac = abs(out_y / out_x)
    # Measured: 7.5e-4.  Tripwire at 5e-3 (>3× margin).
    assert parasitic_frac < 5e-3, (
        f"Parasitic fraction too large: {parasitic_frac:.3e} "
        f"(on-axis: {out_x:.3e} mm, off-axis: {out_y:.3e} mm).  "
        f"Expected < 5e-3 (measured baseline ≈ 7.5e-4)."
    )


# ---------------------------------------------------------------------------
# Test (c): Coupling sanity — loading the inner produces nonzero reaction at
# the outer's ground anchors (force flows inner → outer → ground).
#
# The outer guide is grounded at bA::n0 and bB::n0.  With a unit x-load on
# the inner input, both ground nodes must carry nonzero x-reactions.  A zero
# reaction at a ground would indicate the inner is isolated from the outer —
# i.e. the interface merge failed silently.
#
# The sum of all x-reactions at the grounds must equal −1 N (global x-force
# balance).  Each ground carries −0.5 N by the symmetric geometry.
#
# Measured: bA::n0 x-reaction = −0.5 N, bB::n0 x-reaction = −0.5 N.
# Tripwire: each ground |x-reaction| > 0.1 N; sum residual < 1e-4 N.
# ---------------------------------------------------------------------------

def test_coupling_sanity_ground_reactions():
    """Applied inner load produces nonzero reaction at the outer ground anchors.

    Verifies that the nesting merge actually couples inner and outer — if the
    snap-point grounding in lowering.py silently disconnects, the outer blade
    roots carry zero reaction while the inner floats free.

    Also checks global force balance: sum of all x-reactions at grounded nodes
    equals −1 N (the applied unit x-load).

    Measured baseline:
      - bA::n0 x-reaction ≈ −0.500 N
      - bB::n0 x-reaction ≈ −0.500 N
      - sum x-reactions   ≈ −1.000 N (applied load balanced)
    Tripwire: each |x-reaction| > 0.1 N; global balance residual < 1e-4 N.
    """
    result, lo, res = _build_nested_lowered()

    # Collect x-reactions at every grounded DOF.
    x_reactions: dict[str, float] = {}
    for node_name, dof_idx in lo.fixed_dofs:
        if dof_idx == 0:  # x-DOF
            gi = res.dof_map[node_name][0]
            x_reactions[node_name] = float(res.reactions[gi])

    # Both outer blade roots must carry reaction force.
    assert "bA::n0" in x_reactions, "bA::n0 not in fixed x-DOFs — outer not grounded?"
    assert "bB::n0" in x_reactions, "bB::n0 not in fixed x-DOFs — outer not grounded?"

    # Each ground carries a meaningful share of the load.
    # Measured: ~−0.5 N each.  Tripwire: |x-reaction| > 0.1 N.
    assert abs(x_reactions["bA::n0"]) > 0.1, (
        f"bA::n0 x-reaction too small: {x_reactions['bA::n0']:.3e} N "
        f"(expected ~0.5 N; inner→outer coupling may be broken)"
    )
    assert abs(x_reactions["bB::n0"]) > 0.1, (
        f"bB::n0 x-reaction too small: {x_reactions['bB::n0']:.3e} N "
        f"(expected ~0.5 N; inner→outer coupling may be broken)"
    )

    # Global x-force balance: sum of all x-reactions + applied x-load ≈ 0.
    # Applied x-load = 1.0 N (base_loads has Fx=1.0 at inner input node).
    total_x_reaction = sum(x_reactions.values())
    applied_x = 1.0
    balance_residual = abs(total_x_reaction + applied_x)
    # Measured balance: sum ≈ −1.000 N, residual ≈ 6.6e-8.
    # Tripwire: < 1e-4 N.
    assert balance_residual < 1e-4, (
        f"Global x-force balance residual too large: {balance_residual:.3e} N "
        f"(sum x-reactions: {total_x_reaction:.6e} N, applied: {applied_x:.1f} N)"
    )
