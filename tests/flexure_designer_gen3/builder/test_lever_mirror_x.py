"""Tests for lever mirror_x support (T1 of the mirror-operator design).

Covers:
- Outline equivalence: mirrored outline is the true vertical mirror of the
  non-mirrored outline at the instance's world origin.
- Port-role swap: input port moves to +x side, output port to -x side.
- Kinematic sign: mirrored lever still inverts (same magnitude, same sign).
- Dict round-trip: ModuleInstance(mirror_x=True) survives to_dict/from_dict;
  old dicts without the key load as False.
"""
from __future__ import annotations

import math

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — trigger registration


from flexure_designer_gen3.builder.composition import (
    ModuleInstance,
    _module_from_dict,
    _module_to_dict,
)
from flexure_designer_gen3.builder.modules.lever import _analysis, _geometry, _kinematic


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DEFAULT_PARAMS = {
    "input_arm_mm": 8.0,
    "output_arm_mm": 24.0,
    "hinge_length_mm": 4.0,
    "hinge_thickness_mm": 0.5,
    "out_of_plane_thickness_mm": 3.0,
    "n_seg": 8,
}


def _outline_points(
    world_x: float = 0.0,
    world_y: float = 0.0,
    rotation_deg: float = 0.0,
    mirror_x: bool = False,
    params: dict | None = None,
) -> list[tuple[float, float]]:
    """Return all outline points from _geometry as a flat sorted list."""
    p = params if params is not None else _DEFAULT_PARAMS
    geo = _geometry(p, world_x, world_y, rotation_deg=rotation_deg, mirror_x=mirror_x)
    pts: list[tuple[float, float]] = []
    for ring in geo["outline"]:
        pts.extend(ring)
    return pts


def _pts_to_set(pts: list[tuple[float, float]]) -> frozenset[tuple[float, float]]:
    """Round points to 6 decimal places and collect as frozenset (order-free)."""
    return frozenset((round(x, 6), round(y, 6)) for (x, y) in pts)


def _mirror_pts(pts: list[tuple[float, float]], axis_x: float) -> list[tuple[float, float]]:
    """Reflect points in the vertical line x = axis_x."""
    return [(2.0 * axis_x - x, y) for (x, y) in pts]


# ---------------------------------------------------------------------------
# Test 1: outline equivalence (mirrored == true vertical mirror of normal)
# ---------------------------------------------------------------------------

class TestOutlineEquivalence:
    def test_mirrored_outline_equals_vertical_mirror_at_origin(self) -> None:
        """At origin (cx=0, cy=0), mirrored outline = x → -x of non-mirrored."""
        normal_pts = _outline_points(0.0, 0.0, mirror_x=False)
        mirrored_pts = _outline_points(0.0, 0.0, mirror_x=True)

        expected = _mirror_pts(normal_pts, axis_x=0.0)

        assert _pts_to_set(mirrored_pts) == _pts_to_set(expected), (
            "Mirrored outline does not equal the true vertical mirror (x → -x) "
            f"of the normal outline.\n"
            f"  normal:   {sorted(normal_pts)[:5]}... ({len(normal_pts)} pts)\n"
            f"  mirrored: {sorted(mirrored_pts)[:5]}...\n"
            f"  expected: {sorted(expected)[:5]}..."
        )

    def test_mirrored_outline_equals_vertical_mirror_at_offset(self) -> None:
        """At world origin (cx=40, cy=10), mirrored outline = x → 80-x of normal."""
        cx, cy = 40.0, 10.0
        normal_pts = _outline_points(cx, cy, mirror_x=False)
        mirrored_pts = _outline_points(cx, cy, mirror_x=True)

        expected = _mirror_pts(normal_pts, axis_x=cx)

        assert _pts_to_set(mirrored_pts) == _pts_to_set(expected), (
            f"Mirrored outline at ({cx},{cy}) does not equal vertical mirror "
            f"(x → {2*cx}-x).\n"
            f"  normal (first 3):   {sorted(normal_pts)[:3]}\n"
            f"  mirrored (first 3): {sorted(mirrored_pts)[:3]}\n"
            f"  expected (first 3): {sorted(expected)[:3]}"
        )

    def test_input_arm_bbox_flips_to_plus_x_side(self) -> None:
        """Input arm bbox flips from [cx-ia, cx] to [cx, cx+ia] when mirrored.

        Per spec §2: input-arm bbox flips from [cx−ia, cx] to [cx, cx+ia].
        """
        cx = 50.0
        cy = 10.0
        a = _DEFAULT_PARAMS["input_arm_mm"]  # 8.0

        # Normal: input arm ring is outline[1]
        geo_normal = _geometry(_DEFAULT_PARAMS, cx, cy, mirror_x=False)
        input_ring_normal = geo_normal["outline"][1]
        x_vals_normal = [p[0] for p in input_ring_normal]
        x_min_n, x_max_n = min(x_vals_normal), max(x_vals_normal)

        # Mirrored: input arm ring is still outline[1]
        geo_mirrored = _geometry(_DEFAULT_PARAMS, cx, cy, mirror_x=True)
        input_ring_mirrored = geo_mirrored["outline"][1]
        x_vals_mirrored = [p[0] for p in input_ring_mirrored]
        x_min_m, x_max_m = min(x_vals_mirrored), max(x_vals_mirrored)

        # Normal: input arm spans [cx - a, cx] (approximately)
        assert x_min_n < cx <= x_max_n + 1e-9, (
            f"Normal: input arm x-bbox expected [{cx-a:.1f}, {cx:.1f}], got [{x_min_n:.4f}, {x_max_n:.4f}]"
        )
        assert abs(x_min_n - (cx - a)) < 0.1, (
            f"Normal: input arm left edge expected {cx - a:.1f}, got {x_min_n:.4f}"
        )

        # Mirrored: input arm spans [cx, cx + a] (approximately)
        assert x_min_m >= cx - 1e-9, (
            f"Mirrored: input arm should be entirely to the right of cx={cx}, got x_min={x_min_m:.4f}"
        )
        assert abs(x_max_m - (cx + a)) < 0.1, (
            f"Mirrored: input arm right edge expected {cx + a:.1f}, got {x_max_m:.4f}"
        )

    def test_hinge_y_position_unchanged(self) -> None:
        """Hinge stays on the SAME y side (below the pivot) regardless of mirror_x.

        Per spec §2: the reflection swaps left/right, not up/down.
        """
        cx, cy = 0.0, 0.0
        geo_normal = _geometry(_DEFAULT_PARAMS, cx, cy, mirror_x=False)
        geo_mirrored = _geometry(_DEFAULT_PARAMS, cx, cy, mirror_x=True)

        # Hinge ring is outline[0] — y-coords must be the same
        hinge_y_normal = sorted(p[1] for p in geo_normal["outline"][0])
        hinge_y_mirrored = sorted(p[1] for p in geo_mirrored["outline"][0])

        assert len(hinge_y_normal) == len(hinge_y_mirrored)
        for yn, ym in zip(hinge_y_normal, hinge_y_mirrored):
            assert abs(yn - ym) < 1e-9, (
                f"Hinge y-coordinate changed under mirror_x: normal={yn:.6f}, mirrored={ym:.6f}"
            )


# ---------------------------------------------------------------------------
# Test 2: port-role swap
# ---------------------------------------------------------------------------

class TestPortRoleSwap:
    def test_input_port_moves_to_plus_x_side_in_analysis(self) -> None:
        """When mirror_x=True, the input port moves from -x to +x side of pivot."""
        cx, cy = 40.0, 10.0
        a = _DEFAULT_PARAMS["input_arm_mm"]   # 8.0
        h = _DEFAULT_PARAMS["hinge_length_mm"]  # 4.0

        frag_normal = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=False)
        frag_mirrored = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=True)

        def _port_world(frag, port_id):
            for t in frag.port_terminals:
                if t.port_id == port_id:
                    return (t.world_x_mm, t.world_y_mm)
            raise KeyError(port_id)

        # Normal: input at (cx - a, cy + h)
        in_normal = _port_world(frag_normal, "input")
        assert abs(in_normal[0] - (cx - a)) < 1e-6, (
            f"Normal input port x expected {cx - a:.1f}, got {in_normal[0]:.6f}"
        )

        # Mirrored: input at (cx + a, cy + h)
        in_mirrored = _port_world(frag_mirrored, "input")
        assert abs(in_mirrored[0] - (cx + a)) < 1e-6, (
            f"Mirrored input port x expected {cx + a:.1f}, got {in_mirrored[0]:.6f}"
        )

        # y-coord should be the same for both (h above the world_y)
        assert abs(in_normal[1] - (cy + h)) < 1e-6
        assert abs(in_mirrored[1] - (cy + h)) < 1e-6

    def test_output_port_moves_to_minus_x_side_in_analysis(self) -> None:
        """When mirror_x=True, the output port moves from +x to -x side of pivot."""
        cx, cy = 40.0, 10.0
        b = _DEFAULT_PARAMS["output_arm_mm"]  # 24.0
        h = _DEFAULT_PARAMS["hinge_length_mm"]  # 4.0

        frag_normal = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=False)
        frag_mirrored = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=True)

        def _port_world(frag, port_id):
            for t in frag.port_terminals:
                if t.port_id == port_id:
                    return (t.world_x_mm, t.world_y_mm)
            raise KeyError(port_id)

        # Normal: output at (cx + b, cy + h)
        out_normal = _port_world(frag_normal, "output")
        assert abs(out_normal[0] - (cx + b)) < 1e-6, (
            f"Normal output port x expected {cx + b:.1f}, got {out_normal[0]:.6f}"
        )

        # Mirrored: output at (cx - b, cy + h)
        out_mirrored = _port_world(frag_mirrored, "output")
        assert abs(out_mirrored[0] - (cx - b)) < 1e-6, (
            f"Mirrored output port x expected {cx - b:.1f}, got {out_mirrored[0]:.6f}"
        )

        # y-coord should be the same (h above the world_y)
        assert abs(out_normal[1] - (cy + h)) < 1e-6
        assert abs(out_mirrored[1] - (cy + h)) < 1e-6

    def test_port_positions_are_true_vertical_mirror_of_each_other(self) -> None:
        """World port positions of mirrored lever = x → 2*cx - x of normal."""
        cx, cy = 40.0, 10.0

        frag_normal = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=False)
        frag_mirrored = _analysis(_DEFAULT_PARAMS, world_x_mm=cx, world_y_mm=cy, mirror_x=True)

        normal_ports = {t.port_id: (t.world_x_mm, t.world_y_mm) for t in frag_normal.port_terminals}
        mirrored_ports = {t.port_id: (t.world_x_mm, t.world_y_mm) for t in frag_mirrored.port_terminals}

        for pid in ("base", "input", "output"):
            nx, ny = normal_ports[pid]
            mx_, my = mirrored_ports[pid]
            expected_x = 2.0 * cx - nx
            assert abs(mx_ - expected_x) < 1e-6, (
                f"Port {pid!r}: mirrored x={mx_:.6f}, expected {expected_x:.6f} (normal x={nx:.6f})"
            )
            assert abs(my - ny) < 1e-6, (
                f"Port {pid!r}: y changed under mirror_x — normal y={ny:.6f}, mirrored y={my:.6f}"
            )


# ---------------------------------------------------------------------------
# Test 3: kinematic sign (mirrored lever still inverts, same magnitude)
# ---------------------------------------------------------------------------

class TestKinematicSign:
    def test_kinematic_output_sign_unchanged_by_mirror(self) -> None:
        """_kinematic output_displacement_mm same for mirror_x=True and False."""
        input_val = 0.1  # mm
        result_normal = _kinematic(input_val, _DEFAULT_PARAMS, mirror_x=False)
        result_mirrored = _kinematic(input_val, _DEFAULT_PARAMS, mirror_x=True)

        out_n = result_normal["output_displacement_mm"]
        out_m = result_mirrored["output_displacement_mm"]

        assert abs(out_n - out_m) < 1e-10, (
            f"Kinematic output changed under mirror_x: normal={out_n:.6f}, mirrored={out_m:.6f}"
        )

    def test_kinematic_output_inverts(self) -> None:
        """Both normal and mirrored levers invert (output sign opposite to input)."""
        input_val = 0.1  # positive input
        a = _DEFAULT_PARAMS["input_arm_mm"]
        b = _DEFAULT_PARAMS["output_arm_mm"]

        for mirror in (False, True):
            result = _kinematic(input_val, _DEFAULT_PARAMS, mirror_x=mirror)
            out = result["output_displacement_mm"]
            assert out < 0, (
                f"mirror_x={mirror}: lever must invert (output < 0 for positive input), "
                f"got output_displacement_mm={out:.6f}"
            )
            # Check magnitude: |out| ≈ (b/a) * input_val
            expected_mag = (b / a) * input_val
            assert abs(abs(out) - expected_mag) < 0.01, (
                f"mirror_x={mirror}: magnitude mismatch — expected {expected_mag:.4f}, "
                f"got {abs(out):.4f}"
            )

    def test_motion_transform_sign_in_analysis(self) -> None:
        """Fragment motion_transform declares sign='opposite' for both mirror states."""
        for mirror in (False, True):
            frag = _analysis(_DEFAULT_PARAMS, mirror_x=mirror)
            assert len(frag.motion_transforms) == 1
            mt = frag.motion_transforms[0]
            assert mt["sign"] == "opposite", (
                f"mirror_x={mirror}: motion_transform sign expected 'opposite', "
                f"got {mt['sign']!r}"
            )

    def test_motion_transform_magnitude_unchanged_by_mirror(self) -> None:
        """ratio_input_to_output is the same for mirrored and normal lever."""
        a = _DEFAULT_PARAMS["input_arm_mm"]
        b = _DEFAULT_PARAMS["output_arm_mm"]
        expected_ratio = a / b

        for mirror in (False, True):
            frag = _analysis(_DEFAULT_PARAMS, mirror_x=mirror)
            mt = frag.motion_transforms[0]
            ratio = mt["ratio_input_to_output"]
            assert abs(ratio - expected_ratio) < 1e-10, (
                f"mirror_x={mirror}: ratio_input_to_output expected {expected_ratio:.6f}, "
                f"got {ratio:.6f}"
            )


# ---------------------------------------------------------------------------
# Test 4: dict round-trip
# ---------------------------------------------------------------------------

class TestDictRoundTrip:
    def _make_instance(self, mirror_x: bool) -> ModuleInstance:
        return ModuleInstance(
            instance_id="lev_mir",
            module_id="lever",
            x_mm=40.0,
            y_mm=10.0,
            rotation_deg=0.0,
            parameters=dict(_DEFAULT_PARAMS),
            mirror_x=mirror_x,
        )

    def test_mirror_x_true_survives_round_trip(self) -> None:
        """ModuleInstance(mirror_x=True) → to_dict → from_dict preserves mirror_x=True."""
        inst = self._make_instance(mirror_x=True)
        d = _module_to_dict(inst)
        assert d.get("mirror_x") is True, (
            f"to_dict did not include mirror_x=True: {d}"
        )
        restored = _module_from_dict(d)
        assert restored.mirror_x is True, (
            f"from_dict did not restore mirror_x=True: mirror_x={restored.mirror_x!r}"
        )

    def test_mirror_x_false_survives_round_trip(self) -> None:
        """ModuleInstance(mirror_x=False) → to_dict → from_dict preserves mirror_x=False."""
        inst = self._make_instance(mirror_x=False)
        d = _module_to_dict(inst)
        assert d.get("mirror_x") is False
        restored = _module_from_dict(d)
        assert restored.mirror_x is False

    def test_old_dict_without_mirror_x_loads_as_false(self) -> None:
        """A dict without the mirror_x key (old format) deserializes to mirror_x=False."""
        old_dict = {
            "instance_id": "lev_old",
            "module_id": "lever",
            "x_mm": 10.0,
            "y_mm": 5.0,
            "rotation_deg": 0.0,
            "parameters": {"input_arm_mm": 8.0},
            "sign_flip": False,
            # mirror_x intentionally absent
        }
        inst = _module_from_dict(old_dict)
        assert inst.mirror_x is False, (
            f"Old dict without mirror_x key should default to False, got {inst.mirror_x!r}"
        )

    def test_mirror_x_field_in_to_dict_output(self) -> None:
        """to_dict always emits the mirror_x key."""
        for val in (True, False):
            inst = self._make_instance(mirror_x=val)
            d = _module_to_dict(inst)
            assert "mirror_x" in d, f"mirror_x key missing from to_dict output: {d.keys()}"
