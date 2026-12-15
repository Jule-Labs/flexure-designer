"""Tests for the member-preserving render (manufacturability-gate contract C1)."""
from __future__ import annotations

import json
from pathlib import Path

import flexure_designer_gen3.builder  # noqa: F401 — registers modules
from flexure_designer_gen3.builder.export import composition_outline
from flexure_designer_gen3.builder.render_members import RenderedAssembly, render_members
from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict

_REPO = Path(__file__).resolve().parents[3]
_P11 = _REPO / "docs/experiments/artifacts/proposer-gym-fixtures/p11_2dof_mirrored_winner.json"


def _p11_comp():
    return expand_tree(tree_from_dict(json.loads(_P11.read_text())))


def test_render_members_preserves_member_identity():
    asm = render_members(_p11_comp())
    assert isinstance(asm, RenderedAssembly)
    ids = {m.instance_id for m in asm.members}
    # the offending p11 pair must be individually present, by id
    assert {"in_coupler", "mir_in_in_bB", "in_in_bB", "mir_in_coupler"} <= ids


def test_each_member_has_polygon_and_centerline():
    asm = render_members(_p11_comp())
    blades = [m for m in asm.members if m.module_id in ("fixed_guided_blade", "fixed_fixed_blade")]
    assert blades
    for m in blades:
        assert m.polygon is not None and not m.polygon.is_empty
        assert m.centerline is not None and m.centerline.length > 0


def test_union_matches_composition_outline():
    comp = _p11_comp()
    asm = render_members(comp)
    union = asm.union
    ref = composition_outline(comp)
    # derived union must equal the export outline (symmetric difference ~ 0)
    assert union.symmetric_difference(ref).area < 1e-6


from flexure_designer_gen3.builder.composition import (  # noqa: E402
    Composition,
    EnvelopeRect,
    ModuleInstance,
)


def test_render_reports_skipped_unknown_module():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("ghost", "not_a_real_module", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="ghost"),
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
        ), label="unk")
    asm = render_members(comp)
    represented = {m.instance_id for m in asm.members}
    assert "a" in represented
    assert "ghost" not in represented
    assert "ghost" in set(asm.skipped_ids)


def test_render_is_module_granular_one_member_per_instance():
    # C1 Part 1 is MODULE-granular: one RenderedMember per ModuleInstance, with
    # one unioned polygon. (Named-submember identity is future work — reviewer F3.)
    asm = render_members(_p11_comp())
    comp_ids = [m.instance_id for m in _p11_comp().modules]
    rendered_ids = [m.instance_id for m in asm.members]
    assert len(rendered_ids) == len(set(rendered_ids))   # no submember split today
    assert set(rendered_ids) <= set(comp_ids)            # every member is a comp module
