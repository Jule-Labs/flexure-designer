"""Tests for the NEST operator (builder/nest.py).

Reproduces the folded compound-parallelogram from the 2026-05-31 spike: an inner
parallel-guide grounded to an outer guide's moving stage. The kinematic signature of
a working compound is the intermediate (host) stage floating to ~0.5 of the output.
"""
from dataclasses import replace

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance,
)
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.nest import nest
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

_BLADE = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}


def _blade(iid, x, y, rot, L=20.0):
    return ModuleInstance(instance_id=iid, module_id="fixed_guided_blade",
                          x_mm=x, y_mm=y, rotation_deg=rot,
                          parameters={"length_mm": L, **_BLADE}, label=iid)


def _island(iid, x, y, w, h):
    return ModuleInstance(instance_id=iid, module_id="rigid_island",
                          x_mm=x, y_mm=y, rotation_deg=0.0,
                          parameters={"width_mm": w, "height_mm": h}, label=iid)


def _outer():
    """Outer guide: blades up, host 'stage1' at (20,25); its own I/O is dropped on nest."""
    return Composition(
        envelope=EnvelopeRect(60.0, 60.0),
        anchors=(
            Anchor(id="mA", role="mount", x_mm=10.0, y_mm=5.0),
            Anchor(id="mB", role="mount", x_mm=30.0, y_mm=5.0),
            Anchor(id="oin", role="input", x_mm=10.0, y_mm=25.0, force_n=1.0,
                   max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="oout", role="output", x_mm=30.0, y_mm=25.0, motion_axis="x"),
        ),
        modules=(_blade("bA", 10.0, 5.0, 90.0), _blade("bB", 30.0, 5.0, 90.0),
                 _island("stage1", 20.0, 25.0, 20.0, 4.0)),
        label="outer",
    )


def _prefolded_inner():
    """Inner, already folded: blades down, mounts on top at (14,23)/(26,23), stage2 at (20,3)."""
    return Composition(
        envelope=EnvelopeRect(40.0, 30.0),
        anchors=(
            Anchor(id="cmA", role="mount", x_mm=14.0, y_mm=23.0),
            Anchor(id="cmB", role="mount", x_mm=26.0, y_mm=23.0),
            Anchor(id="drive", role="input", x_mm=14.0, y_mm=3.0, force_n=1.0,
                   max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="readout", role="output", x_mm=26.0, y_mm=3.0, motion_axis="x"),
        ),
        modules=(_blade("cA", 14.0, 23.0, 270.0), _blade("cB", 26.0, 23.0, 270.0),
                 _island("stage2", 20.0, 3.0, 12.0, 4.0)),
        label="inner",
    )


def _natural_inner():
    """Inner, un-folded: blades up, mounts at bottom (14,5)/(26,5), stage2 at top (20,25)."""
    return Composition(
        envelope=EnvelopeRect(40.0, 30.0),
        anchors=(
            Anchor(id="cmA", role="mount", x_mm=14.0, y_mm=5.0),
            Anchor(id="cmB", role="mount", x_mm=26.0, y_mm=5.0),
            Anchor(id="drive", role="input", x_mm=14.0, y_mm=25.0, force_n=1.0,
                   max_stroke_mm=0.1, force_axis="x"),
            Anchor(id="readout", role="output", x_mm=26.0, y_mm=25.0, motion_axis="x"),
        ),
        modules=(_blade("cA", 14.0, 5.0, 90.0), _blade("cB", 26.0, 5.0, 90.0),
                 _island("stage2", 20.0, 25.0, 12.0, 4.0)),
        label="inner",
    )


def _solve(result):
    lo = lower_composition_to_model(result)
    res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                             moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
    return res, lo


def test_nest_grounds_inner_and_drops_mounts():
    result = nest(_outer(), _prefolded_inner(), "stage1", placement=(0.0, 0.0, 0.0))
    mount_ids = sorted(a.id for a in result.anchors if a.role == "mount")
    assert mount_ids == ["mA", "mB"]  # only outer mounts; inner mounts converted
    host = next(m for m in result.modules if m.instance_id == "stage1")
    snaps = sorted((round(sp["local_x_mm"], 6), round(sp["local_y_mm"], 6))
                   for sp in host.extra_snap_points)
    assert snaps == [(-6.0, -2.0), (6.0, -2.0)]
    lower_composition_to_model(result)  # raises if disconnected


def test_nest_reproduces_compound_float_to_half():
    result = nest(_outer(), _prefolded_inner(), "stage1", placement=(0.0, 0.0, 0.0))
    res, _ = _solve(result)
    stage1_x = res.displacements_mm[res.dof_map["stage1::hub"][0]]
    stage2_x = res.displacements_mm[res.dof_map["in_stage2::hub"][0]]
    assert abs(stage2_x) > 1e-9
    assert abs(stage1_x / stage2_x - 0.5) < 0.05  # intermediate floats to half — compound signature


def test_nest_namespacing_prevents_collision():
    result = nest(get_example("parallel_guide"), get_example("parallel_guide"), "moving_stage")
    iids = [m.instance_id for m in result.modules]
    assert len(iids) == len(set(iids))
    aids = [a.id for a in result.anchors]
    assert len(aids) == len(set(aids))
    host = next(m for m in result.modules if m.instance_id == "moving_stage")
    assert len(host.extra_snap_points) == 2


def test_nest_auto_place_folds_and_centers():
    result = nest(_outer(), _natural_inner(), "stage1", placement=None)
    stage2 = next(m for m in result.modules if m.instance_id == "in_stage2")
    assert stage2.y_mm < 25.0  # folded below the host center
    host = next(m for m in result.modules if m.instance_id == "stage1")
    snaps = sorted((round(sp["local_x_mm"], 6), round(sp["local_y_mm"], 6))
                   for sp in host.extra_snap_points)
    assert snaps == [(-6.0, 0.0), (6.0, 0.0)]  # inboard of outer blade tips at x=10/30
    res, _ = _solve(result)
    stage1_x = res.displacements_mm[res.dof_map["stage1::hub"][0]]
    stage2_x = res.displacements_mm[res.dof_map["in_stage2::hub"][0]]
    assert abs(stage2_x) > 1e-9
    # Re-baselined for the 2026-06-17 beam-model BURIAL FIX (lowering.py). In the
    # AUTO-FOLDED ("natural", placement=None) nest the inner stage tucks tight
    # enough that BOTH ends of each inner blade weld into a rigid body, so the
    # burial fix stiffens them to ~6 free elements (vs 7 in the prefolded variant,
    # whose float-to-half ratio is unchanged at ~0.499 — see
    # test_nest_reproduces_compound_float_to_half). Shorter free inner blades raise
    # the intermediate-stage float ratio from ~0.499 to ~0.612. This is the real
    # kinematic consequence of the tighter auto-folded geometry, symmetric across
    # both inner blades (no discriminator asymmetry). The signature is still a
    # partial float (stage2 moves more than stage1); band widened accordingly.
    assert 0.45 < abs(stage1_x / stage2_x) < 0.70


def test_nest_validation_errors():
    with pytest.raises(ValueError):
        nest(_outer(), _prefolded_inner(), "nonexistent")
    with pytest.raises(ValueError):  # host is a blade — no snap-point support
        nest(_outer(), _prefolded_inner(), "bA")
    no_mounts = replace(_prefolded_inner(),
                        anchors=tuple(a for a in _prefolded_inner().anchors if a.role != "mount"))
    with pytest.raises(ValueError):
        nest(_outer(), no_mounts, "stage1", placement=(0.0, 0.0, 0.0))
