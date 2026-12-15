"""Tests for the gate-only fail-closed deformation contract (C3)."""
from __future__ import annotations

import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.gate_deformation import (
    SolvedDeformation,
    deform_members_for_gate,
)
from flexure_designer_gen3.builder.manufacturability_gate import GateFailure


def _solvable():
    """The single fixed-guided blade cantilever — verified to reach linear_fe.

    Mirrors examples._SINGLE_BLADE_CANTILEVER exactly: a spring-steel blade
    clamped at its left end (mount), driven at the free tip (input), output read
    at the tip. fe_preview returns preview_model=="linear_fe" for it.
    """
    blade_params = {
        "length_mm": 30.0,
        "thickness_mm": 0.5,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }
    return Composition(
        envelope=EnvelopeRect(width_mm=80.0, height_mm=40.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=0.0, y_mm=20.0),
            Anchor(id="drive", role="input", x_mm=30.0, y_mm=20.0,
                   force_n=1.0, max_stroke_mm=0.1, force_axis="y"),
            Anchor(id="readout", role="output", x_mm=30.0, y_mm=20.0,
                   motion_axis="y"),
        ),
        modules=(
            ModuleInstance(
                instance_id="blade",
                module_id="fixed_guided_blade",
                x_mm=0.0,
                y_mm=20.0,
                rotation_deg=0.0,
                parameters=blade_params,
                label="blade",
            ),
        ),
    )


def test_deform_returns_solved_for_a_solvable_mechanism():
    out = deform_members_for_gate(_solvable(), 0.1)
    assert isinstance(out, SolvedDeformation)
    assert out.member_polys
    for poly in out.member_polys.values():
        assert poly is not None and not poly.is_empty


def test_deform_fails_closed_on_unsolvable_placement_only():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),  # no mount/input anchors
        modules=(ModuleInstance("a", "fixed_guided_blade", 10.0, 10.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),),
        label="floating")
    out = deform_members_for_gate(comp, 0.1)
    assert isinstance(out, GateFailure)
    assert out.check_id == "deformation" and out.severity == "error"
