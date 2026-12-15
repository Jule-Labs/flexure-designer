"""T1 tests: twin_input_dof resolution and dual_drive_loads in lowering.py.

Covers:
1. mirror(build_guide(...)) lowers with twin_input_dof not None; node position
   is the x-reflection of the primary input anchor about the mirror axis.
2. Non-mirrored composition: twin_input_dof is None; dual_drive_loads raises ValueError.
3. Load dicts: common mode same-sign on both nodes; differential opposite-sign;
   magnitudes equal.
4. Sanity solve: linear solve under common-mode vs differential-mode loads on a
   mirrored y-guide — common produces finite on-axis output; differential on-axis
   motion is near-zero (< 5% of common).
5. Existing lowering behavior unchanged: regression guard via the same
   lower_composition_to_model call pattern.

Design sketch: docs/superpowers/specs/2026-06-11-dual-actuator-drive-mode-design.md §3, §6-T1
"""
from __future__ import annotations

import math

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger module registration

from flexure_designer_gen3.builder.lowering import (
    LoweredModel,
    _SNAP_TOL_MM,
    dual_drive_loads,
    lower_composition_to_model,
)
from flexure_designer_gen3.builder.mirror import mirror, mirror_twin_input_position
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

# ---------------------------------------------------------------------------
# Shared geometry
# ---------------------------------------------------------------------------

_GUIDE_PARAMS = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
}


def _make_mirrored_guide():
    """Return (primary_comp, mirrored_comp, lowered_mirrored)."""
    primary = build_guide(_GUIDE_PARAMS, motion_axis="y")
    mirrored = mirror(primary)
    lo = lower_composition_to_model(mirrored)
    return primary, mirrored, lo


def _make_single_guide():
    """Return (comp, lowered) for a non-mirrored y-guide."""
    comp = build_guide(_GUIDE_PARAMS, motion_axis="y")
    lo = lower_composition_to_model(comp)
    return comp, lo


# ---------------------------------------------------------------------------
# Test 1 — twin_input_dof is not None for a mirrored guide
# ---------------------------------------------------------------------------

class TestTwinInputDOFResolution:
    """LoweredModel.twin_input_dof is populated for mirror compositions."""

    def test_twin_input_dof_not_none(self):
        """mirror(build_guide(...)) lowers with twin_input_dof not None."""
        _primary, _mirrored, lo = _make_mirrored_guide()
        assert lo.twin_input_dof is not None, (
            "twin_input_dof is None for a mirrored guide composition. "
            "Check that has_twin_modules detection (mir_ prefix) works and "
            "that _node_at finds the reflected input position in survivor_pos."
        )

    def test_twin_input_dof_is_pair(self):
        """twin_input_dof is a (str, int) pair."""
        _primary, _mirrored, lo = _make_mirrored_guide()
        tid = lo.twin_input_dof
        assert isinstance(tid, tuple) and len(tid) == 2, (
            f"Expected (node_name, dof_idx) pair, got {tid!r}"
        )
        node, dof_idx = tid
        assert isinstance(node, str) and node != "", (
            f"twin node name is empty or not a string: {node!r}"
        )
        assert isinstance(dof_idx, int) and dof_idx in (0, 1, 2), (
            f"twin dof_idx not in {{0,1,2}}: {dof_idx!r}"
        )

    def test_twin_input_node_position_is_reflected(self):
        """twin_input_dof node sits at the geometric reflection of the primary input.

        mirror.py default: axis_x = output anchor x.
        Reflected twin input x = 2 * axis_x - primary_input_x; y unchanged.
        The node must be within _SNAP_TOL_MM of that reflected position.
        """
        primary, _mirrored, lo = _make_mirrored_guide()

        # Recover primary input anchor and mirror axis.
        primary_in = next(a for a in primary.anchors if a.role == "input")
        primary_out = next(a for a in primary.anchors if a.role == "output")
        axis_x = primary_out.x_mm

        # Expected twin position (same as mirror_twin_input_position).
        expected_x = 2.0 * axis_x - primary_in.x_mm
        expected_y = primary_in.y_mm

        # Confirm via the public helper.
        helper_x, helper_y = mirror_twin_input_position(primary, axis_x_mm=axis_x)
        assert abs(helper_x - expected_x) < 1e-9
        assert abs(helper_y - expected_y) < 1e-9

        # The resolved FE node must be near that position.
        twin_node, _dof = lo.twin_input_dof
        # Recover node position from the merged model.
        node_obj = next(n for n in lo.model.nodes if n.name == twin_node)
        dist = math.hypot(node_obj.x_mm - expected_x, node_obj.y_mm - expected_y)
        assert dist <= _SNAP_TOL_MM, (
            f"twin_input_dof node '{twin_node}' is at ({node_obj.x_mm:.4f}, {node_obj.y_mm:.4f}), "
            f"but reflected position is ({expected_x:.4f}, {expected_y:.4f}). "
            f"Distance {dist:.4f} mm > snap tolerance {_SNAP_TOL_MM} mm."
        )

    def test_twin_dof_axis_matches_primary_input(self):
        """twin_input_dof dof index matches the primary input dof index."""
        _primary, _mirrored, lo = _make_mirrored_guide()
        _, primary_dof_idx = lo.input_dof
        _, twin_dof_idx = lo.twin_input_dof
        assert twin_dof_idx == primary_dof_idx, (
            f"Twin dof_idx {twin_dof_idx} != primary dof_idx {primary_dof_idx}; "
            "both inputs should drive the same motion axis."
        )

    def test_twin_node_is_in_merged_model(self):
        """twin_input_dof node name appears in the merged FE model."""
        _primary, _mirrored, lo = _make_mirrored_guide()
        twin_node, _ = lo.twin_input_dof
        node_names = {n.name for n in lo.model.nodes}
        assert twin_node in node_names, (
            f"twin_input_dof node '{twin_node}' not found in merged model nodes. "
            f"Available: {sorted(node_names)}"
        )


# ---------------------------------------------------------------------------
# Test 2 — Non-mirrored composition: twin_input_dof is None
# ---------------------------------------------------------------------------

class TestNonMirroredComposition:
    """Non-mirrored composition produces twin_input_dof=None."""

    def test_single_guide_twin_dof_is_none(self):
        """Non-mirrored y-guide: twin_input_dof is None."""
        _comp, lo = _make_single_guide()
        assert lo.twin_input_dof is None, (
            f"Expected twin_input_dof=None for a non-mirrored guide, got {lo.twin_input_dof!r}"
        )

    def test_dual_drive_loads_raises_on_non_mirror(self):
        """dual_drive_loads on a non-mirrored lowered model raises ValueError."""
        _comp, lo = _make_single_guide()
        with pytest.raises(ValueError, match="twin_input_dof is None"):
            dual_drive_loads(lo, mode="common")

    def test_dual_drive_loads_raises_differential_too(self):
        """ValueError for differential mode on non-mirrored model."""
        _comp, lo = _make_single_guide()
        with pytest.raises(ValueError, match="twin_input_dof is None"):
            dual_drive_loads(lo, mode="differential")


# ---------------------------------------------------------------------------
# Test 3 — Load dict correctness: signs and magnitudes
# ---------------------------------------------------------------------------

class TestDualDriveLoads:
    """dual_drive_loads produces correct load dicts."""

    def setup_method(self):
        self.primary, self.mirrored, self.lo = _make_mirrored_guide()

    def test_common_mode_has_two_entries(self):
        """common mode load dict has exactly two entries."""
        ld = dual_drive_loads(self.lo, mode="common")
        assert len(ld) == 2, f"Expected 2 load entries, got {len(ld)}: {list(ld.keys())}"

    def test_differential_mode_has_two_entries(self):
        """differential mode load dict has exactly two entries."""
        ld = dual_drive_loads(self.lo, mode="differential")
        assert len(ld) == 2, f"Expected 2 load entries, got {len(ld)}: {list(ld.keys())}"

    def test_common_mode_same_sign(self):
        """Common mode: forces at both nodes have the same sign on the input axis."""
        ld = dual_drive_loads(self.lo, mode="common")
        _, dof_idx = self.lo.input_dof
        forces = [v[dof_idx] for v in ld.values()]
        assert len(forces) == 2
        # Both non-zero and same sign.
        assert forces[0] != 0.0 and forces[1] != 0.0, f"Forces are zero: {forces}"
        assert forces[0] * forces[1] > 0, (
            f"Common mode forces have opposite signs: {forces}. Expected same sign."
        )

    def test_differential_mode_opposite_sign(self):
        """Differential mode: forces at both nodes have opposite signs on the input axis."""
        ld = dual_drive_loads(self.lo, mode="differential")
        _, dof_idx = self.lo.input_dof
        forces = [v[dof_idx] for v in ld.values()]
        assert forces[0] != 0.0 and forces[1] != 0.0, f"Forces are zero: {forces}"
        assert forces[0] * forces[1] < 0, (
            f"Differential mode forces have same sign: {forces}. Expected opposite sign."
        )

    def test_magnitudes_equal(self):
        """Both nodes carry the same force magnitude for common and differential."""
        for mode in ("common", "differential"):
            ld = dual_drive_loads(self.lo, mode=mode)
            _, dof_idx = self.lo.input_dof
            forces = [abs(v[dof_idx]) for v in ld.values()]
            assert len(forces) == 2
            assert abs(forces[0] - forces[1]) < 1e-12, (
                f"Magnitudes differ in mode={mode!r}: {forces}"
            )

    def test_magnitude_parameter_scales_forces(self):
        """magnitude parameter scales both force entries proportionally."""
        mag = 3.7
        ld = dual_drive_loads(self.lo, mode="common", magnitude=mag)
        _, dof_idx = self.lo.input_dof
        forces = [abs(v[dof_idx]) for v in ld.values()]
        for f in forces:
            assert abs(f - mag) < 1e-10, (
                f"Expected force magnitude {mag}, got {f} (mode=common, magnitude={mag})"
            )

    def test_both_nodes_in_model(self):
        """Both load-dict nodes exist in the merged FE model."""
        ld = dual_drive_loads(self.lo, mode="common")
        node_names = {n.name for n in self.lo.model.nodes}
        for n in ld:
            assert n in node_names, (
                f"Load node '{n}' not in merged model. Available: {sorted(node_names)}"
            )

    def test_primary_node_is_primary_input(self):
        """primary input node appears in the load dict."""
        ld = dual_drive_loads(self.lo, mode="common")
        primary_node, _ = self.lo.input_dof
        assert primary_node in ld, (
            f"Primary input node '{primary_node}' missing from load dict. Keys: {list(ld)}"
        )

    def test_twin_node_is_twin_input(self):
        """twin_input_dof node appears in the load dict."""
        ld = dual_drive_loads(self.lo, mode="common")
        twin_node, _ = self.lo.twin_input_dof
        assert twin_node in ld, (
            f"Twin input node '{twin_node}' missing from load dict. Keys: {list(ld)}"
        )


# ---------------------------------------------------------------------------
# Test 4 — Sanity linear solve: common vs differential mode decomposition
# ---------------------------------------------------------------------------

class TestModeDecompositionPhysics:
    """Physical sanity: common-mode → finite on-axis output; differential → near-zero.

    Uses a mirrored y-axis parallel guide (symmetric by construction).
    Prediction (design sketch §5):
      - Common mode (+F, +F): both blades push stage the same way → output_y finite.
      - Differential (+ F, -F): opposite loads cancel → output_y ≈ 0 (symmetric guide).

    Reports the two on-axis displacement numbers as the first physical mode-decomposition
    evidence for the mirrored guide.
    """

    def setup_method(self):
        self.primary, self.mirrored, self.lo = _make_mirrored_guide()
        self.ms = getattr(self.lo.model, "pivot_moment_springs", ()) or ()

    def _solve(self, loads):
        return solve_linear_frame(
            self.lo.model,
            loads=loads,
            fixed_dofs=self.lo.fixed_dofs,
            moment_springs=self.ms,
        )

    def test_common_mode_output_is_finite(self):
        """Common-mode solve: output on-axis displacement is finite and non-zero."""
        ld_common = dual_drive_loads(self.lo, mode="common", magnitude=1.0)
        res = self._solve(ld_common)

        out_node, out_dof_idx = self.lo.output_dof
        u_out_common = res.displacements_mm[res.dof_map[out_node][out_dof_idx]]

        print(
            f"\n[mode decomposition — common] "
            f"output_y = {u_out_common:.6e} mm  (should be finite/non-zero)"
        )
        assert math.isfinite(u_out_common), f"Common-mode output is not finite: {u_out_common}"
        assert abs(u_out_common) > 1e-9, (
            f"Common-mode output is essentially zero ({u_out_common:.3e}). "
            "Stage should translate under common-mode loading."
        )

    def test_differential_mode_output_near_zero(self):
        """Differential-mode solve: output on-axis motion < 5% of common.

        For a perfectly symmetric mirrored guide, differential loads cancel
        exactly → zero on-axis stage translation.  In practice, floating-point
        will give a very small residual.

        This is the first physical mode-decomposition evidence: asserts the
        symmetric cancellation that is the whole point of the mirror operator.
        """
        ld_common = dual_drive_loads(self.lo, mode="common", magnitude=1.0)
        ld_diff = dual_drive_loads(self.lo, mode="differential", magnitude=1.0)

        res_common = self._solve(ld_common)
        res_diff = self._solve(ld_diff)

        out_node, out_dof_idx = self.lo.output_dof
        u_out_common = res_common.displacements_mm[res_common.dof_map[out_node][out_dof_idx]]
        u_out_diff = res_diff.displacements_mm[res_diff.dof_map[out_node][out_dof_idx]]

        print(
            f"\n[mode decomposition — PHYSICAL EVIDENCE]\n"
            f"  common-mode   output_y = {u_out_common:.6e} mm\n"
            f"  differential  output_y = {u_out_diff:.6e} mm\n"
            f"  |diff| / |common| = {abs(u_out_diff) / max(abs(u_out_common), 1e-30):.4e}"
        )

        # Primary assertion: common must be non-zero (from test_common_mode above).
        assert abs(u_out_common) > 1e-9, (
            f"Common-mode output is zero; cannot compute ratio."
        )

        ratio = abs(u_out_diff) / abs(u_out_common)
        assert ratio < 0.05, (
            f"SYMMETRY BROKEN: differential on-axis output ({u_out_diff:.3e}) "
            f"is {ratio*100:.1f}% of common ({u_out_common:.3e}). "
            "Expected < 5% for a symmetric mirrored guide. "
            "Check mirror reflection correctness or port fusion."
        )

    def test_mode_decomposition_report(self):
        """Evidence-only test: print both numbers and the cancellation ratio (always passes)."""
        ld_common = dual_drive_loads(self.lo, mode="common", magnitude=1.0)
        ld_diff = dual_drive_loads(self.lo, mode="differential", magnitude=1.0)

        res_common = self._solve(ld_common)
        res_diff = self._solve(ld_diff)

        out_node, out_dof_idx = self.lo.output_dof
        u_common = res_common.displacements_mm[res_common.dof_map[out_node][out_dof_idx]]
        u_diff = res_diff.displacements_mm[res_diff.dof_map[out_node][out_dof_idx]]

        if abs(u_common) > 1e-30:
            ratio = abs(u_diff) / abs(u_common)
            print(
                f"\n[T1 physical evidence summary]\n"
                f"  mirrored y-guide, unit load at each input (magnitude=1.0 N)\n"
                f"  common-mode  on-axis (y) output: {u_common:.6e} mm\n"
                f"  differential on-axis (y) output: {u_diff:.6e} mm\n"
                f"  |diff| / |common| ratio:         {ratio:.4e}  (target < 0.05)\n"
                f"  symmetry-cancellation confirmed:  {ratio < 0.05}"
            )
        assert True  # Evidence-only; hard assertions are in the tests above.


# ---------------------------------------------------------------------------
# Test 5 — Existing lowering behavior unchanged (regression guard)
# ---------------------------------------------------------------------------

class TestExistingLoweringUnchanged:
    """Regression guard: existing single-input fields on LoweredModel are unchanged."""

    def test_single_guide_fields_intact(self):
        """Non-mirrored guide: input_dof, output_dof, base_loads, fixed_dofs all populated."""
        comp, lo = _make_single_guide()
        in_node, in_dof = lo.input_dof
        out_node, out_dof = lo.output_dof
        assert in_node != "", "input_node is empty"
        assert out_node != "", "output_node is empty"
        assert in_dof in (0, 1, 2)
        assert out_dof in (0, 1, 2)
        assert len(lo.base_loads) == 1, (
            f"Expected 1 base_loads entry, got {len(lo.base_loads)}"
        )
        assert in_node in lo.base_loads
        assert len(lo.fixed_dofs) > 0, "fixed_dofs should be non-empty"

    def test_mirrored_guide_primary_fields_intact(self):
        """Mirrored guide: input_dof, output_dof, base_loads, fixed_dofs are unchanged."""
        _primary, _mirrored, lo = _make_mirrored_guide()
        in_node, in_dof = lo.input_dof
        out_node, out_dof = lo.output_dof
        assert in_node != "", "input_node is empty after mirroring"
        assert out_node != "", "output_node is empty after mirroring"
        # base_loads still has exactly the primary input node (single entry).
        assert len(lo.base_loads) == 1, (
            f"base_loads grew after twin addition: {list(lo.base_loads.keys())}"
        )
        assert in_node in lo.base_loads, (
            f"primary input node '{in_node}' missing from base_loads"
        )

    def test_lowered_model_is_frozen(self):
        """LoweredModel is a frozen dataclass — mutation raises."""
        _comp, lo = _make_single_guide()
        with pytest.raises((AttributeError, TypeError)):
            lo.twin_input_dof = ("x", 0)  # type: ignore[misc]
