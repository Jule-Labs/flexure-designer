"""Regression for verify_modal — realized-continuum modal (Q-DYN-1).

Pins the BEHAVIOR + order of magnitude (NOT a brittle exact Hz):
  * n_modes finite, positive frequencies returned (sorted ascending);
  * f1 within a loose factor-of-2 band of the (1/2pi) sqrt(k/m) static oracle;
  * payload scaling: doubling payload_kg lowers f1 by ~sqrt(2) (the cleanest
    physics invariant — f1 ~ 1/sqrt(m)).

Slow-marked: the realized FEA meshes ~40-60k nodes (a few seconds per solve).
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from flexure_designer.analysis import _solve_plane_stress_full
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.modal_realized import (
    _DEFAULT_MATERIAL,
    _DEFAULT_MESH_SIZE,
    _acquire_manufacturable_geometry,
    _assemble_lumped_mass,
    _mesh_solid,
    _resolve_patch,
    verify_modal,
)

pytestmark = pytest.mark.slow


def _oracle_f1(comp, axis, payload_kg, process="wire_edm"):
    """(1/2pi) sqrt(k/m) using a static unit-load probe at the payload patch and
    m = payload + ~1/3 structural mass. Returns Hz."""
    mat = _DEFAULT_MATERIAL
    polygon, fail = _acquire_manufacturable_geometry(comp, process)
    assert fail is None and polygon is not None
    points, triangles = _mesh_solid(polygon, _DEFAULT_MESH_SIZE)
    points = np.asarray(points, dtype=float)

    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(
        np.concatenate([_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts])
    )
    payload = next(a for a in comp.anchors if a.role == "output")
    payload_idx = _resolve_patch(points, payload.x_mm, payload.y_mm)

    ld = (1.0, 0.0) if axis == "x" else (0.0, 1.0)
    res = _solve_plane_stress_full(
        polygon,
        mat,
        fixed_indices=mount_idx,
        loaded_indices=payload_idx,
        load_direction=ld,
        load_total_n=1.0,
        points=points,
        triangles=triangles,
    )
    comp_dofs = 2 * payload_idx if axis == "x" else 2 * payload_idx + 1
    disp = float(np.mean(np.abs(res["u"][comp_dofs])))
    k = 1.0 / disp  # N/mm

    node_mass = _assemble_lumped_mass(
        points, triangles, density_tonne_per_mm3=7850.0 * 1e-12, depth_mm=mat.thickness
    )
    m_tonne = payload_kg * 1e-3 + float(node_mass.sum()) / 3.0
    return (1.0 / (2.0 * math.pi)) * math.sqrt(k / m_tonne)


def test_verify_modal_returns_finite_positive_frequencies():
    comp = get_example("parallel_guide")
    v = verify_modal(comp, payload_kg=0.5, n_modes=4)
    assert v.ok, v.reason
    assert len(v.frequencies_hz) == 4
    assert all(math.isfinite(f) and f > 0.0 for f in v.frequencies_hz)
    # Sorted ascending (lowest mode first).
    assert list(v.frequencies_hz) == sorted(v.frequencies_hz)
    assert len(v.mode_dominant_axis) == len(v.frequencies_hz)
    assert all(ax in ("x", "y") for ax in v.mode_dominant_axis)
    assert v.n_nodes and v.n_nodes > 1000
    # JSON round-trips strictly (no Infinity/NaN).
    import json

    json.dumps(v.to_dict(), allow_nan=False)


def test_verify_modal_f1_within_oracle_band():
    comp = get_example("parallel_guide")
    v = verify_modal(comp, payload_kg=0.5, n_modes=3)
    assert v.ok, v.reason
    f1 = v.frequencies_hz[0]
    oracle = _oracle_f1(comp, v.mode_dominant_axis[0], 0.5)
    # Loose factor-of-2 band: static k and modal participation are the same order.
    # For an ASYMMETRIC mode (parallel_guide) the static probe over-stiffens, so
    # oracle > modal (~1.4); for a clean SYMMETRIC translational mode they are
    # near-exact (see the 4-blade test, ~0.99). NOT a universal oracle >= modal
    # rule — pin order of magnitude, not exact.
    assert 0.5 <= oracle / f1 <= 2.0, f"oracle={oracle:.1f} modal={f1:.1f}"


def test_verify_modal_payload_scaling_inverse_sqrt():
    """Cleanest physics invariant: f1 ~ 1/sqrt(payload). Doubling payload lowers
    f1 by ~sqrt(2)."""
    comp = get_example("parallel_guide")
    f1_a = verify_modal(comp, payload_kg=0.5, n_modes=2).frequencies_hz[0]
    f1_b = verify_modal(comp, payload_kg=1.0, n_modes=2).frequencies_hz[0]
    ratio = f1_a / f1_b
    # Not exactly sqrt(2) because the structural mass also participates, but the
    # payload dominates for 0.5-1.0 kg vs the grams-scale structure, so it is
    # close. 10% band.
    assert 1.27 <= ratio <= 1.56, f"ratio={ratio:.4f} (expect ~{math.sqrt(2):.4f})"


def _build_four_blade_suspension():
    """Symmetric 4-blade suspension (no input — a pure mount): a central rigid
    stage held by two vertical blades grounded at the corners, payload at centre.
    Mirrors the smoke build; the clean symmetric translational mode makes the
    static-k oracle near-exact (oracle/modal ~ 0.99)."""
    from flexure_designer_gen3.builder.composition import (
        Anchor,
        Composition,
        EnvelopeRect,
        ModuleInstance,
    )

    blade = {"length_mm": 20.0, "thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0}
    xs = (10.0, 50.0)  # symmetric about x=30
    mounts = tuple(
        Anchor(id=f"base_{i}", role="mount", x_mm=x, y_mm=5.0)
        for i, x in enumerate(xs)
    )
    payload = Anchor(id="payload", role="output", x_mm=30.0, y_mm=25.0, motion_axis="x")
    blades = tuple(
        ModuleInstance(
            instance_id=f"blade_{i}",
            module_id="fixed_guided_blade",
            x_mm=x,
            y_mm=5.0,
            rotation_deg=90.0,
            parameters=blade,
            label=f"blade {i}",
        )
        for i, x in enumerate(xs)
    )
    stage = ModuleInstance(
        instance_id="stage",
        module_id="rigid_island",
        x_mm=30.0,
        y_mm=25.0,
        rotation_deg=0.0,
        parameters={"width_mm": 40.0, "height_mm": 10.0},
        label="payload stage",
    )
    return Composition(
        envelope=EnvelopeRect(width_mm=80.0, height_mm=60.0),
        anchors=(*mounts, payload),
        modules=(*blades, stage),
    )


def test_verify_modal_symmetric_oracle_near_exact():
    """The clean symmetric translational mode: static-k oracle and modal frequency
    agree to within ~5% (the decisive symmetric-case sanity pin, was smoke-only)."""
    comp = _build_four_blade_suspension()
    v = verify_modal(comp, payload_kg=0.5, n_modes=3)
    assert v.ok, v.reason
    f1 = v.frequencies_hz[0]
    oracle = _oracle_f1(comp, v.mode_dominant_axis[0], 0.5)
    # Near-exact for the symmetric mode: measured oracle/modal ~ 0.988.
    assert 0.93 <= oracle / f1 <= 1.07, f"oracle={oracle:.2f} modal={f1:.2f}"


def test_verify_modal_fails_closed_on_unresolved_patch():
    """A payload anchor placed off the meshed solid resolves to no nodes and fails
    closed at REASON_PATCH_UNRESOLVED (the mount/payload patch fail-closed branch)."""
    from dataclasses import replace

    from flexure_designer_gen3.builder.modal_realized import REASON_PATCH_UNRESOLVED

    comp = get_example("parallel_guide")
    # Move the output anchor far outside the envelope so no mesh node is near it.
    moved = tuple(
        replace(a, x_mm=10_000.0, y_mm=10_000.0) if a.role == "output" else a
        for a in comp.anchors
    )
    stranded = replace(comp, anchors=moved)
    v = verify_modal(stranded, payload_kg=0.5)
    assert not v.ok
    assert v.reason == REASON_PATCH_UNRESOLVED
    assert v.frequencies_hz == ()


def test_verify_modal_fails_closed_without_payload_anchor():
    """A composition with no output (payload) anchor fails closed BEFORE the
    expensive mesh."""
    comp = get_example("parallel_guide")
    # Drop the output anchor.
    from dataclasses import replace

    stripped = replace(
        comp, anchors=tuple(a for a in comp.anchors if a.role != "output")
    )
    v = verify_modal(stripped, payload_kg=0.5)
    assert not v.ok
    assert v.reason == "no_payload_anchor"
    assert v.frequencies_hz == ()
