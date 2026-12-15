"""Tests for the manufacturability gate (Part 1: rest-state checks)."""
from __future__ import annotations

import json
from pathlib import Path

import flexure_designer_gen3.builder  # noqa: F401
from flexure_designer_gen3.builder.manufacturability_gate import (
    GateFailure,
    GateResult,
    gate_manufacturability,
)
from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict

_REPO = Path(__file__).resolve().parents[3]

_P11 = _REPO / "docs/experiments/artifacts/proposer-gym-fixtures/p11_2dof_mirrored_winner.json"


def _p11_comp():
    return expand_tree(tree_from_dict(json.loads(_P11.read_text())))


def test_gateresult_to_dict_is_strict_json():
    f = GateFailure(check_id="crossing", severity="fail", message="x~y cross",
                    offending_ids=("x", "y"), bbox_mm=(1.0, 2.0, 3.0, 4.0))
    r = GateResult(passed=False, process="wire_edm", failures=(f,),
                   checks_run=("crossing",), overlay_svg=None)
    d = r.to_dict()
    # allow_nan=False must not raise (no NaN/Inf leaks)
    json.dumps(d, allow_nan=False)
    assert d["passed"] is False
    assert d["failures"][0]["check_id"] == "crossing"
    assert d["failures"][0]["offending_ids"] == ["x", "y"]


def test_gateresult_passed_iff_no_failures():
    assert GateResult(True, "wire_edm", (), ("crossing",), None).passed is True


def test_gate_rejects_p11_with_named_crossing_pair():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert res.passed is False
    crossing = [f for f in res.failures if f.check_id == "crossing"]
    assert crossing, [f.check_id for f in res.failures]
    # the named offending pair is the coupler crossing the opposite-side blade
    pairs = {frozenset(f.offending_ids) for f in crossing}
    assert frozenset({"in_coupler", "mir_in_in_bB"}) in pairs \
        or frozenset({"in_in_bB", "mir_in_coupler"}) in pairs


from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect, ModuleInstance
from flexure_designer_gen3.builder.manufacturability_gate import (
    _GateContext, _check_overlap, _attached_pairs, _contact_regions,
)
from flexure_designer_gen3.builder.render_members import render_members


def _ctx(comp, process="wire_edm"):
    return _GateContext(comp=comp, process=process, assembly=render_members(comp),
                        attached=_attached_pairs(comp),
                        contact_regions=_contact_regions(comp))


def test_overlap_flags_non_attached_solid_overlap():
    # two blades laid directly on top of each other (large overlap), non-attached
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 10.0, 20.2, 0.0, {**bp, "length_mm": 40.0}, label="b"),
        ), label="stack")
    fails = _check_overlap(_ctx(comp))
    assert any(f.check_id == "overlap" for f in fails)


def test_overlap_passes_separated_blades():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 10.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 10.0, 30.0, 0.0, {**bp, "length_mm": 40.0}, label="b"),
        ), label="sep")
    assert _check_overlap(_ctx(comp)) == []


def test_plate_checks_run_for_p11():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert "min_gap" in res.checks_run
    # dropped_piece is now a REAL check (the slug classifier), not deferred.
    assert "dropped_piece" in res.checks_run
    assert "dropped_piece" not in res.deferred_checks
    # the provisional island check is gone now that pieces are classified.
    assert "island" not in res.checks_run


def test_deferred_checks_in_to_dict():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    d = res.to_dict()
    # dropped_piece is a real check now — in checks_run, NOT deferred.
    assert "dropped_piece" in d["checks_run"]
    assert "dropped_piece" not in d["deferred_checks"]


def test_p11_interior_slugs_classified_benign():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    # the 4 dropped pieces are interior compound-pocket slugs (Q-MIR-5) -> benign
    assert not [f for f in res.failures if f.check_id == "dropped_piece"], \
        [f.message for f in res.failures if f.check_id == "dropped_piece"]
    # the provisional island flag is gone now that pieces are classified
    assert not [f for f in res.failures if f.check_id == "island_unclassified"]
    # p11 is still INVALID (crossing + motion), just not via a spurious island flag
    assert res.passed is False


def test_dropped_piece_is_a_real_check_not_deferred():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert "dropped_piece" in res.checks_run
    assert "dropped_piece" not in res.deferred_checks


def test_lost_structure_drop_fails_dropped_piece():
    # A dropped piece that overlaps a rendered member's rest footprint = lost
    # functional structure -> dropped_piece failure naming that member. We feed
    # the classifier a synthetic dropped polygon that sits squarely on a member's
    # rest polygon and assert the failure names that member.
    from flexure_designer_gen3.builder.manufacturability_gate import (
        _GateContext, _check_dropped_piece,
    )
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0,
                                {**bp, "length_mm": 40.0}, label="a"),),
        label="lost")
    asm = render_members(comp)
    member = asm.members[0]
    # a dropped piece coincident with the member's rest polygon = lost structure
    fake_report = {"components_dropped": 1, "dropped_polys": [member.polygon]}
    ctx = _GateContext(comp=comp, process="wire_edm", assembly=asm,
                       attached=_attached_pairs(comp),
                       contact_regions=_contact_regions(comp),
                       plate_report=fake_report)
    fails = _check_dropped_piece(ctx)
    assert any(f.check_id == "dropped_piece" and f.severity == "fail"
               and member.instance_id in f.offending_ids for f in fails), \
        [f.to_dict() for f in fails]


def test_dropped_piece_fails_closed_when_geometry_unavailable():
    # If the report reports a drop COUNT but no geometry to classify, fail closed
    # (error) — never silently pass.
    from flexure_designer_gen3.builder.manufacturability_gate import (
        _GateContext, _check_dropped_piece,
    )
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0,
                                {**bp, "length_mm": 40.0}, label="a"),),
        label="nogeom")
    asm = render_members(comp)
    ctx = _GateContext(comp=comp, process="wire_edm", assembly=asm,
                       attached=_attached_pairs(comp),
                       contact_regions=_contact_regions(comp),
                       plate_report={"components_dropped": 2})  # count, no dropped_polys
    fails = _check_dropped_piece(ctx)
    assert any(f.check_id == "dropped_piece" and f.severity == "error" for f in fails), \
        [f.to_dict() for f in fails]


def test_gate_fails_closed_when_slot_plate_cannot_be_built(monkeypatch):
    # If refine_slot_plate raises, the plate-derived checks can only return [];
    # the gate must NOT silently pass those dimensions — it must fail closed.
    import flexure_designer_gen3.builder.fabrication as fab

    def _boom(*a, **k):
        raise RuntimeError("plate build exploded")

    monkeypatch.setattr(fab, "refine_slot_plate", _boom)
    # a clean composition that would otherwise PASS all rest-state checks
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0,
                                {**bp, "length_mm": 40.0}, label="a"),),
        label="clean")
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    assert res.passed is False
    assert any(f.check_id == "plate" and f.severity == "error" for f in res.failures)


from flexure_designer_gen3.builder.manufacturability_gate import _check_envelope_gate


def test_envelope_flags_member_outside_budget():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(50.0, 50.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 5.0, 5.0, 0.0, {**bp, "length_mm": 200.0}, label="a"),),
        label="big")
    ctx = _ctx(comp)
    fails = _check_envelope_gate(ctx, budget_wh=(100.0, 100.0))
    assert any(f.check_id == "envelope" for f in fails)


def test_envelope_passes_within_budget():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(100.0, 100.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 5.0, 5.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),),
        label="ok")
    assert _check_envelope_gate(_ctx(comp), budget_wh=(100.0, 100.0)) == []


def test_envelope_no_budget_is_noop():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(50.0, 50.0), anchors=(),
        modules=(ModuleInstance("a", "fixed_guided_blade", 5.0, 5.0, 0.0, {**bp, "length_mm": 200.0}, label="a"),),
        label="nobudget")
    assert _check_envelope_gate(_ctx(comp), budget_wh=None) == []


def test_overlay_present_and_marks_failure_for_p11():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=True)
    assert res.passed is False
    assert res.overlay_svg is not None and len(res.overlay_svg) > 0
    assert b"<svg" in res.overlay_svg


from flexure_designer_gen3.builder.composition import Group


def test_overlap_not_suppressed_by_ux_group():
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    grp = Group(id="g1", instance_ids=("x", "y"), label="g")
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("x", "fixed_guided_blade", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="x"),
            ModuleInstance("y", "fixed_guided_blade", 10.0, 20.2, 0.0, {**bp, "length_mm": 40.0}, label="y"),
        ), groups=(grp,), label="grp")
    fails = _check_overlap(_ctx(comp))
    assert any(f.check_id == "overlap" for f in fails), \
        "a UX Group must not suppress the overlap check"


def test_gate_fails_closed_on_unrendered_module():
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("ghost", "not_a_real_module", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="ghost"),
            ModuleInstance("a", "fixed_guided_blade", 10.0, 10.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
        ), label="unk")
    res = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert res.passed is False
    miss = [f for f in res.failures if f.check_id == "missing_member"]
    assert miss and "ghost" in set().union(*[set(f.offending_ids) for f in miss])
    assert "missing_member" in res.checks_run


def test_motion_clearance_is_listed_and_runs():
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert "motion_clearance" in res.checks_run


def test_motion_stroke_fractions_are_fixed():
    from flexure_designer_gen3.builder.manufacturability_gate import _MOTION_STROKE_FRACTIONS
    assert _MOTION_STROKE_FRACTIONS == (-1.0, -0.5, 0.0, 0.5, 1.0)


def test_p11_fails_motion_clearance():
    # p11 solves real; its crossing arms collide through stroke -> motion_clearance fails
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert res.passed is False
    assert [f for f in res.failures if f.check_id == "motion_clearance"], \
        [f.check_id for f in res.failures]


def test_motion_clearance_fails_closed_if_solve_omits_a_rendered_member(monkeypatch):
    # reviewer Part-2 F1: a linear_fe solve that drops a rendered module must NOT
    # let the motion gate certify the smaller moving assembly.
    import flexure_designer_gen3.builder.fe_preview as fep
    _orig = fep.fe_preview

    def _drop_one(comp, stroke):
        res = _orig(comp, stroke)
        if res.get("preview_model") == "linear_fe" and res.get("per_module"):
            res = dict(res)
            res["per_module"] = list(res["per_module"])[1:]  # drop the first module
        return res

    monkeypatch.setattr(fep, "fe_preview", _drop_one)
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert res.passed is False
    mc = [f for f in res.failures if f.check_id == "motion_clearance" and f.severity == "error"]
    assert any("omitted rendered member" in f.message for f in mc), \
        [f.message for f in res.failures if f.check_id == "motion_clearance"]


def test_gate_fails_closed_on_geometry_model_exception(monkeypatch):
    # reviewer Part-2 F4: a geometry model that RAISES must not crash the gate;
    # render_members records errored_ids and the gate fails closed (missing_member).
    import flexure_designer_gen3.builder.render_members as rm
    _orig = rm.module_outline_and_hole_polys
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    comp = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(ModuleInstance("boom", "fixed_guided_blade", 10.0, 10.0, 0.0, {**bp, "length_mm": 40.0}, label="boom"),),
        label="raises")

    def _maybe_raise(mi):
        if mi.instance_id == "boom":
            raise ValueError("synthetic geometry-model explosion")
        return _orig(mi)

    monkeypatch.setattr(rm, "module_outline_and_hole_polys", _maybe_raise)
    asm = rm.render_members(comp)
    assert "boom" in set(asm.errored_ids)
    # gate must not raise; it fails closed via missing_member
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    assert res.passed is False
    assert any(f.check_id == "missing_member" and "boom" in f.offending_ids for f in res.failures)


# ---------------------------------------------------------------------------
# Reviewer Part-2 F2 (P1): connected-pair touch is LOCAL (ContactRegion), not a
# global connectivity license. Two members joined at one port may touch only
# within a small region around that joint; overlap/crossing AWAY from the joint
# still fails.
# ---------------------------------------------------------------------------

def _folded_overlap_comp():
    """Two blades joined at ONE port (a connectivity edge) whose bodies ALSO
    overlap far from that joint.

    Blade ``a`` runs fixed_end (10,20) -> guided_end (50,20). Blade ``b`` is
    placed at (50,20) and rotated 175 deg so that ITS fixed_end coincides with
    a's guided_end at (50,20) (the single declared joint -> a connectivity edge,
    so the pair IS in _attached_pairs), but its body folds back over ``a`` so the
    two solids overlap from x~38.5 out to the joint at x=50 — i.e. the overlap
    reaches ~11 mm away from the joint, well outside any local weld region.
    """
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8,
          "length_mm": 40.0}
    return Composition(
        envelope=EnvelopeRect(120.0, 120.0), anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0, bp, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 50.0, 20.0, 175.0, bp, label="b"),
        ), label="fold")


def test_connected_pair_overlap_far_from_joint_fails():
    # two blades JOINED at one end (a connectivity edge / coincident port) but
    # whose bodies also overlap AWAY from that joint must still fail overlap —
    # the joint license is local, not global.
    comp = _folded_overlap_comp()
    # sanity: the pair really IS connected (so old code would globally skip it)
    assert frozenset(("a", "b")) in _attached_pairs(comp)
    fails = _check_overlap(_ctx(comp))
    assert any(f.check_id == "overlap" and frozenset(f.offending_ids) == frozenset(("a", "b"))
               for f in fails), [f.message for f in fails]


def test_connected_pair_overlap_only_at_joint_passes():
    # control: the same blade joined at the joint with NO far overlap must pass —
    # the local weld at the joint is licensed by its contact region.
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8,
          "length_mm": 40.0}
    # b's fixed_end at (50,20), rotated 90 deg -> b runs straight up, touching a
    # only at the (50,20) joint, no body overlap away from it.
    comp = Composition(
        envelope=EnvelopeRect(120.0, 120.0), anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0, bp, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 50.0, 20.0, 90.0, bp, label="b"),
        ), label="ell")
    assert frozenset(("a", "b")) in _attached_pairs(comp)
    assert _check_overlap(_ctx(comp)) == []


def test_valid_guide_connected_members_still_pass_overlap():
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    # the guide's connected members touch ONLY at their joints -> no overlap failure
    assert _check_overlap(_ctx(comp)) == []


# ---------------------------------------------------------------------------
# C2: deformed moving members must not sweep INTO the static frame solid
# (frame_region ring + mount tabs) beyond where they are seated at rest.

def _frame_intrusion_comp():
    """The VALID corpus simple_guide with its rated INPUT stroke inflated to
    8 mm so the guided members sweep far into the frame ring through stroke.

    Non-vacuous (verified in Step 0): at rest (frac 0.0) every member's
    frame overlap is ~0.0 mm^2; at full stroke (frac +-1.0) members 'bB'/'bA'
    reach ~6.2 mm^2 and 'stage' ~19.0 mm^2 of overlap WITH the frame ring,
    i.e. they intrude well beyond their seated footprint. Same frame solid at
    every fraction; same world coords as the deformed member polys.
    """
    import dataclasses
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    guide = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/'
             'simple_guide.json').read_text())))
    new_anchors = tuple(
        dataclasses.replace(a, max_stroke_mm=8.0) if a.role == "input" else a
        for a in guide.anchors)
    return dataclasses.replace(guide, anchors=new_anchors)


def test_motion_clearance_flags_member_sweeping_into_frame():
    comp = _frame_intrusion_comp()
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    frame_fails = [f for f in res.failures
                   if f.check_id == "motion_clearance"
                   and "__frame__" in f.offending_ids and f.severity == "fail"]
    assert frame_fails, [f.message for f in res.failures]
    # the real member id (not the pseudo-id) is named in offending_ids
    for f in frame_fails:
        assert "__frame__" in f.offending_ids
        member = [i for i in f.offending_ids if i != "__frame__"]
        assert member and member[0] in {m.instance_id for m in comp.modules}


def test_valid_guide_does_not_intrude_into_frame():
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    # the VALID guide's members stay clear of the frame through stroke
    frame_fails = [f for f in res.failures
                   if f.check_id == "motion_clearance" and "__frame__" in f.offending_ids]
    assert frame_fails == [], [f.message for f in frame_fails]


from flexure_designer_gen3.builder.manufacturability_gate import _check_grounding_topo
import dataclasses as _dc


def test_grounding_topo_passes_valid_guide_and_runs():
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    assert "grounding_topo" in res.checks_run
    # the guide's moving stage IS grounded through the chain (augmented graph) -> no flag
    assert [f for f in res.failures if f.check_id == "grounding_topo"] == []


def test_grounding_topo_does_not_flag_p11_through_chain_members():
    # p11's stages reach a mount through the lever (augmented graph) -> grounding
    # passes; p11 stays INVALID via crossing/motion, NOT grounding (it is not the
    # p11 pin — that is motion_clearance).
    res = gate_manufacturability(_p11_comp(), process="wire_edm", make_overlay=False)
    assert [f for f in res.failures if f.check_id == "grounding_topo"] == []
    assert res.passed is False


# ---------------------------------------------------------------------------
# Reviewer Part-2 F2 (P1): a mount anchor whose every tab route crosses the
# mechanism has NO legal path to ground its blade root. frame_region used to
# carve the mechanism out of the least-bad tab and only warn; that silently
# hides the user's 'no room to ground' defect. It must be a HARD failure.

from flexure_designer_gen3.builder.composition import Anchor as _Anchor


def _surrounded_mount_comp():
    """A mount anchor at the centre of a large solid body so every tab strip from
    the mount to ANY of the four outer edges crosses the body.

    An 80x80 rigid_island centred at (60,60) (outline (20,20)-(100,100)) with a
    mount anchor at its centre (60,60). Every candidate tab — to the left, right,
    top or bottom outer edge — runs through the island, so frame_region's
    per-mount router falls into its `chosen is None` (blocked) branch for this
    anchor. Verified in Step 0: blocked_mount_tabs(comp) == ['m_interior'].
    """
    return Composition(
        envelope=EnvelopeRect(120.0, 120.0),
        anchors=(_Anchor("m_interior", "mount", 60.0, 60.0),),
        modules=(ModuleInstance(
            "island", "rigid_island", 60.0, 60.0, 0.0,
            {"width_mm": 80.0, "height_mm": 80.0, "out_of_plane_thickness_mm": 3.0},
            label="island"),),
        label="surrounded")


def test_blocked_mount_tab_report_trips_on_surrounded_mount():
    # the report function itself must flag the surrounded mount
    from flexure_designer_gen3.builder.fabrication import blocked_mount_tabs
    assert blocked_mount_tabs(_surrounded_mount_comp()) == ["m_interior"]


def test_blocked_mount_tab_is_advisory_warning():
    # A mount the auto-synthesized frame cannot tab to is an ADVISORY WARNING, not
    # a hard fail: a mount is grounded by being bolted to the base, not by a frame
    # tab (demoted 2026-06-15 — a real hand-built compact flexure was exported,
    # 3D-printed, and works in sim, yet was failed ONLY by this check). p11 stays
    # INVALID via crossing + motion_clearance regardless; grounding_topo is the
    # real grounding gate. (That this warning does NOT by itself fail the gate is
    # pinned by the flexure_composition-3 VALID corpus entry.)
    res = gate_manufacturability(_surrounded_mount_comp(), process="wire_edm",
                                 make_overlay=False)
    blocked = [f for f in res.failures if f.check_id == "mount_tab_blocked"]
    assert blocked, [f.check_id for f in res.failures]
    assert all(f.severity == "warn" for f in blocked), [f.to_dict() for f in blocked]
    assert "mount_tab_blocked" in res.checks_run
    # the mount-tab warning is never in the blocking set:
    assert not [f for f in res.failures
                if f.check_id == "mount_tab_blocked" and f.severity in ("fail", "error")]


def test_valid_guide_mount_tabs_not_blocked():
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    assert [f for f in res.failures if f.check_id == "mount_tab_blocked"] == []


def test_grounding_topo_flags_a_floating_subassembly():
    # take the VALID guide and ADD a blade with NO connection to anything and no
    # mount -> it is a floating subassembly and must be flagged by grounding_topo.
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    bp = {"thickness_mm": 0.5, "out_of_plane_thickness_mm": 3.0, "n_seg": 8, "length_mm": 10.0}
    ghost = ModuleInstance("floater", "fixed_guided_blade", -50.0, -50.0, 0.0, bp, label="floater")
    comp2 = _dc.replace(comp, modules=tuple(comp.modules) + (ghost,))
    fails = _check_grounding_topo(_ctx(comp2))
    grounded_offenders = {oid for f in fails for oid in f.offending_ids}
    assert "floater" in grounded_offenders, [f.message for f in fails]
    # the legitimately-grounded guide members are NOT flagged
    assert "stage" not in grounded_offenders


def test_c2_static_solid_includes_interior_plate_not_just_frame():
    # The C2 static solid must be the full process-static plate (slot-plate
    # keepouts), not only the outer frame ring. Assert the static solid the gate
    # uses for a mounted mechanism is a SUPERSET of frame_region (i.e. it adds
    # interior plate material). Use the gate's own static-solid helper.
    import json
    from pathlib import Path
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    from flexure_designer_gen3.builder.fabrication import frame_region
    from flexure_designer_gen3.builder.manufacturability_gate import (
        _c2_static_solid, _ctx_full,
    )
    comp = expand_tree(tree_from_dict(json.loads(
        Path('docs/experiments/artifacts/manufacturability-corpus/simple_guide.json').read_text())))
    ctx = _ctx_full(comp)            # a context WITH plate_geom populated
    static = _c2_static_solid(ctx)
    fr = frame_region(comp)
    # the static solid contains the frame AND interior plate material beyond it
    assert static.area >= fr.area - 1.0
    assert static.difference(fr).area > 1.0   # genuinely more than just the ring


# ---------------------------------------------------------------------------
# Regression armor (2026-06-14): all 6 builder catalog examples are legitimately
# manufacturable mechanisms and must PASS the manufacturability gate. The
# shape-adaptive ContactRegion weld-licensing fix landed because the prior
# fixed-disc model false-FAILED ``parallel_guide`` (a blade END embedding ~5 mm
# into a stage welds beyond a 3 mm disc). This parametrized test pins all six so
# the licensing change cannot silently break them again.
# ---------------------------------------------------------------------------
import flexure_designer_gen3.builder.examples as _ex
import pytest as _pytest


@_pytest.mark.parametrize("example_id", [e["id"] for e in _ex.list_examples()])
def test_builder_examples_pass_manufacturability_gate(example_id):
    comp = _ex.get_example(example_id)
    res = gate_manufacturability(comp, process="wire_edm", make_overlay=False)
    # NOTE: examples with sub-floor flexures (e.g. precision_reducer's 0.2mm coupler)
    # now carry a min_feature_thickness WARNING but still pass (warn is advisory until
    # Q-COUPLER-PRINTABLE makes the chained path printable). passed reflects only
    # fail/error severities.
    assert res.passed, f"{example_id} failed: {[(f.check_id, sorted(f.offending_ids)) for f in res.failures if f.severity in ('fail','error')]}"


def test_c2_catches_swept_intrusion_at_constant_overlap_area():
    # reviewer Part-3a F1: a member that vacates part of its rest-seated static
    # overlap while entering an EQUAL amount of DIFFERENT static material must be
    # caught — the predicate is "new overlap outside the seated footprint", not
    # "total overlap area grew". Unit-test the geometry-difference directly.
    from shapely.geometry import box
    eps = 0.05
    static = box(0, 0, 10, 10)
    # rest overlap: the member sits over the left strip x∈[0,2]
    rest = box(0, 0, 2, 10).intersection(static)          # area 20
    # at stroke: SAME area (20) but shifted to the right strip x∈[8,10] — entirely
    # NEW static material; the old scalar-area rule (20 vs 20) would PASS.
    cur = box(8, 0, 10, 10).intersection(static)          # area 20
    new = cur.difference(rest)
    assert abs(cur.area - rest.area) < 1e-9               # total area UNCHANGED
    assert new.area > eps                                  # but the geometric diff IS caught


def test_gate_cheap_geometry_catches_overlap_clean_on_examples():
    # The FE-free screen subset: flags a non-connected solid overlap, is clean on
    # the legitimate builder examples (so the proposer screen does not false-kill).
    from flexure_designer_gen3.builder.manufacturability_gate import gate_cheap_geometry
    import flexure_designer_gen3.builder.examples as _ex
    bp = {"thickness_mm": 1.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    overlapping = Composition(
        envelope=EnvelopeRect(80.0, 80.0), anchors=(),
        modules=(
            ModuleInstance("a", "fixed_guided_blade", 10.0, 20.0, 0.0, {**bp, "length_mm": 40.0}, label="a"),
            ModuleInstance("b", "fixed_guided_blade", 10.0, 20.2, 0.0, {**bp, "length_mm": 40.0}, label="b"),
        ), label="stack")
    fails = gate_cheap_geometry(overlapping)
    assert any(f.check_id == "overlap" and f.severity == "fail" for f in fails)
    # and it never runs the FE/plate checks (those are NOT in the cheap subset)
    assert not any(f.check_id in ("motion_clearance", "min_gap", "dropped_piece") for f in fails)
    # clean on every legitimate builder example
    for e in _ex.list_examples():
        hard = [f for f in gate_cheap_geometry(_ex.get_example(e["id"])) if f.severity == "fail"]
        assert hard == [], f"{e['id']} cheap-geometry false-fail: {[f.check_id for f in hard]}"


def test_min_feature_thickness_warns_on_subfloor_flexure():
    """A flexure thinner than the process floor must be FLAGGED (it fuses -> rigid).
    Regression for the user FDM print of a sub-floor-flexure compact reducer the
    gate previously called manufacturable with no signal at all. Currently severity
    'warn' (advisory) pending Q-COUPLER-PRINTABLE; it must at least be SURFACED."""
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.compact_reducer import build_guided_reducer, GUIDED_DEFAULT_PARAMS
    # EXPLICITLY sub-floor (0.2mm coupler) -> a min_feature_thickness warning
    thin = build_guided_reducer(dict(GUIDED_DEFAULT_PARAMS, min_feature_mm=0.2))
    res = gate_manufacturability(thin, process="fdm", make_overlay=False)
    flags = [f for f in res.failures if f.check_id == "min_feature_thickness"]
    assert flags, "sub-floor flexure must be surfaced (it would print rigid)"
    assert all(f.severity == "warn" for f in flags)
    # The printable build (>= floor) must NOT be flagged for that process.
    fdm_ok = build_guided_reducer(dict(GUIDED_DEFAULT_PARAMS, min_feature_mm=0.8))
    res_fdm = gate_manufacturability(fdm_ok, process="fdm", make_overlay=False)
    assert not any(f.check_id == "min_feature_thickness" for f in res_fdm.failures)


# ---------------------------------------------------------------------------
# ground_contact (Q-COUPON-3, 2026-11-10)
# ---------------------------------------------------------------------------

def _reducer_comp(blade_t=1.9, depth=12.0):
    from flexure_designer_gen3.builder import coupon, materials
    return coupon.set_flexure_thickness(
        materials.with_material(coupon.load_recipe_composition("compound_reducer_v1"), "pla"),
        blade_t, depth)


def _ground_contact_failures(res):
    return [f for f in res.failures if f.check_id == "ground_contact"]


def test_ground_contact_passes_the_fixed_reducer_plate():
    res = gate_manufacturability(_reducer_comp(), "fdm", make_overlay=False)
    assert "ground_contact" in res.checks_run
    assert _ground_contact_failures(res) == []
    assert res.passed


def test_ground_contact_fails_the_old_fused_reducer_plate(monkeypatch):
    """Reconstruct the PRE-FIX geometry by disabling the pad clip: the keep pads then weld the
    intermediate stage (rigid_island_1, 30 x 37 mm) to ground and the gate must say so, naming the
    body and the contact length."""
    from flexure_designer_gen3.builder import fabrication as fab
    monkeypatch.setattr(fab, "_root_clip_region", lambda *a, **k: None)
    res = gate_manufacturability(_reducer_comp(), "fdm", make_overlay=False)
    fails = _ground_contact_failures(res)
    assert not res.passed
    stage = [f for f in fails if f.offending_ids == ("rigid_island_1",)]
    assert len(stage) == 1 and stage[0].severity == "fail"
    assert "rigid_island_1" in stage[0].message and "mm of its outline" in stage[0].message
    import re
    assert float(re.search(r"over ([\d.]+) mm", stage[0].message).group(1)) > 4.0


def test_ground_contact_allows_a_mount_deliberately_inside_a_rigid_island():
    """A mount INSIDE a rigid island welds that island to ground on purpose (commit 63793d68): legal,
    even though the island then touches ground material along its whole outline."""
    from shapely.ops import unary_union
    from flexure_designer_gen3.builder.composition import (
        Anchor, Composition, EnvelopeRect, ModuleInstance,
    )
    from flexure_designer_gen3.builder.manufacturability_gate import _ctx_full
    comp = Composition(
        envelope=EnvelopeRect(width_mm=80.0, height_mm=60.0),
        anchors=(Anchor(id="m", role="mount", x_mm=20.0, y_mm=30.0),),
        modules=(ModuleInstance(instance_id="isl", module_id="rigid_island",
                                x_mm=20.0, y_mm=30.0, rotation_deg=0.0, parameters={}),),
    )
    ctx = _ctx_full(comp, "fdm")
    ground = ctx.plate_geom.difference(unary_union([m.polygon for m in ctx.assembly.members]))
    island = ctx.assembly.members[0].polygon
    assert island.boundary.intersection(ground.buffer(0.05)).length > 5.0   # really welded
    res = gate_manufacturability(comp, "fdm", make_overlay=False)
    assert _ground_contact_failures(res) == []


def test_ground_contact_fails_a_blade_welded_to_ground_outside_its_root(monkeypatch):
    """b2 is an unmounted blade lying behind b1's root plane, inside b1's keep-pad radius. With the pad
    clip (fixed) b2 is not bridged to ground (it is merely floating, which grounding_topo reports);
    with the clip disabled (pre-fix) the pad welds b2 to ground and ground_contact names it."""
    from flexure_designer_gen3.builder import fabrication as fab
    from flexure_designer_gen3.builder.composition import (
        Anchor, Composition, EnvelopeRect, ModuleInstance,
    )
    p = {"length_mm": 20.0, "thickness_mm": 0.8}
    comp = Composition(
        envelope=EnvelopeRect(width_mm=80.0, height_mm=60.0),
        anchors=(Anchor(id="m", role="mount", x_mm=20.0, y_mm=30.0),
                 Anchor(id="m3", role="mount", x_mm=12.0, y_mm=40.0)),
        modules=(
            ModuleInstance(instance_id="b1", module_id="fixed_guided_blade", x_mm=20.0, y_mm=30.0,
                           rotation_deg=0.0, parameters=p),
            ModuleInstance(instance_id="b3", module_id="fixed_guided_blade", x_mm=12.0, y_mm=40.0,
                           rotation_deg=0.0, parameters=p),
            ModuleInstance(instance_id="b2", module_id="fixed_guided_blade", x_mm=10.0, y_mm=32.3,
                           rotation_deg=0.0, parameters=p),
        ),
    )
    assert _ground_contact_failures(gate_manufacturability(comp, "fdm", make_overlay=False)) == []
    monkeypatch.setattr(fab, "_root_clip_region", lambda *a, **k: None)
    fails = _ground_contact_failures(gate_manufacturability(comp, "fdm", make_overlay=False))
    assert [f.offending_ids for f in fails] == [("b2",)]


def test_ground_contact_ignores_micron_slivers_along_oblique_blades():
    """FACT RCC: two blades at -114 / -66 deg. ``plate - members`` leaves ~3 um slivers along their
    rotated edges (polygon-arithmetic noise); read naively that is a 16 mm "weld" per blade (it failed
    test_fact_synthesis::test_rotation_rcc_realized_gate_and_ratio on the first cut of the gate). The
    gate opens the ground region first, so it must stay quiet here."""
    from flexure_designer_gen3.builder.fact_synthesis import DOFSpec, synthesize_from_dof
    comp = synthesize_from_dof(DOFSpec(kind="rotation", point=(60.0, 20.0)))
    res = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert _ground_contact_failures(res) == []


# --- Q-GROUND-STEM-PAD-BURIAL option A (2026-11-10): a link mount's pad stops at the link outline ---

def _run3_s1_comp():
    """Pilot run 3's S1 design (mirror-symmetric double compound parallelogram, grounded through
    rigid stems g_top/g_bot), inlined so the test does not depend on the docs artifact."""
    from flexure_designer_gen3.builder.composition import (
        Anchor, Composition, EnvelopeRect, ModuleInstance)
    L, T, W, CY, YO, YI, H = 17.0, 0.4, 6.0, 30.0, 16.0, 6.0, 8.0
    XC = L + 22.0

    def blade(i, x, y, rot, ln=L):
        return ModuleInstance(instance_id=i, module_id="fixed_guided_blade", x_mm=x, y_mm=y,
                              rotation_deg=rot,
                              parameters={"length_mm": ln, "thickness_mm": T,
                                          "out_of_plane_thickness_mm": W, "n_seg": 8})

    def link(i, x, y, length, rot):
        return ModuleInstance(instance_id=i, module_id="rigid_link_straight", x_mm=x, y_mm=y,
                              rotation_deg=rot, parameters={"length_mm": length, "link_width_mm": 6.0})

    mods = [link("s_top", XC, CY + YI, YI, -90), link("s_bot", XC, CY, YI, -90),
            link("g_top", XC, CY + YO + H, H, -90), link("g_bot", XC, CY - YO - H, H, 90)]
    for tag, s in (("r", 1), ("l", -1)):
        rot = 0 if s > 0 else 180
        xi = XC + s * L
        mods += [blade("ob_top_" + tag, XC, CY + YO, rot), blade("ob_bot_" + tag, XC, CY - YO, rot),
                 link("cap_top_" + tag, xi, CY + YO + 5.0, 5.0, -90),
                 link("cap_bot_" + tag, xi, CY - YO, 5.0, -90),
                 link("i_top_" + tag, xi, CY + YO, YO - YI, -90),
                 link("i_mid_" + tag, xi, CY + YI, 2 * YI, -90),
                 link("i_bot_" + tag, xi, CY - YI, YO - YI, -90),
                 blade("ib_top_" + tag, XC, CY + YI, rot), blade("ib_bot_" + tag, XC, CY - YI, rot)]
    return Composition(
        envelope=EnvelopeRect(width_mm=2 * L + 50, height_mm=2 * CY),
        anchors=(Anchor(id="m_top", role="mount", x_mm=XC, y_mm=CY + YO + H),
                 Anchor(id="m_bot", role="mount", x_mm=XC, y_mm=CY - YO - H),
                 Anchor(id="drive", role="input", x_mm=XC, y_mm=CY, force_n=1.0, force_axis="y",
                        max_stroke_mm=1.0),
                 Anchor(id="out", role="output", x_mm=XC, y_mm=CY, motion_axis="y")),
        modules=tuple(mods))


_RUN3_OUTER = ("ob_top_r", "ob_bot_r", "ob_top_l", "ob_bot_l")


def test_link_mount_pad_stops_at_the_link_outline_run3_passes_ground_contact():
    from flexure_designer_gen3.builder import fabrication as fab
    comp = _run3_s1_comp()
    res = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    assert _ground_contact_failures(res) == []
    assert res.passed
    part, info = fab.refine_slot_plate(comp, process="wire_edm")
    assert info["dropped_mechanism_ids"] == [] and info["dropped_mechanism_area_mm2"] == 0.0

    # Burial 0: the pad adds NO solid beside an outer blade beyond what an inner blade (never
    # touched by any pad) has from the rigid links at its two ends -- free length is identical.
    from shapely.geometry import Point
    import math

    def solid_len(iid):
        rf = next(r for r in fab._root_features(comp) if r["instance_id"] == iid)
        near, _far, u, _p, _d = rf["ends"][0]
        L, t = rf["length_mm"], rf["thickness_mm"]
        px, py = -u[1], u[0]
        h = t / 2 + fab._BURIAL_LATERAL_MARGIN_MM
        n = int(math.ceil(L / 0.05))
        cnt = 0
        for i in range(n + 1):
            s = min(i * 0.05, L)
            cx, cy = near[0] + u[0] * s, near[1] + u[1] * s
            if part.contains(Point(cx + px * h, cy + py * h)) or part.contains(Point(cx - px * h, cy - py * h)):
                cnt += 1
        return cnt * 0.05

    inner = solid_len("ib_top_r")
    for iid in _RUN3_OUTER:
        assert abs(solid_len(iid) - inner) < 0.11, (iid, solid_len(iid), inner)


def test_link_mount_pad_old_behaviour_fuses_the_outer_blades(monkeypatch):
    """Control: with the new clip off, each outer blade is welded to ground (pre-fix plate)."""
    from flexure_designer_gen3.builder import fabrication as fab
    monkeypatch.setattr(fab, "_island_attached_flexure_clip", lambda *a, **k: None)
    res = gate_manufacturability(_run3_s1_comp(), "wire_edm", make_overlay=False)
    fails = _ground_contact_failures(res)
    assert not res.passed
    assert {f.offending_ids[0] for f in fails} == set(_RUN3_OUTER)
    # the improved message names the fusing mount pad and the fused length, and says what to do
    assert all("keep pad of mount" in f.message and "mm of its outline" in f.message
               and "Fix:" in f.message for f in fails)


def test_ground_contact_hint_reaches_the_design_bench_scorecard(monkeypatch):
    """The agent sees scorecard text: it must name the member, the fusing mount pad and the fix."""
    from flexure_designer_gen3.builder import fabrication as fab
    from flexure_designer_gen3.builder.design_bench import evaluate as ev
    from flexure_designer_gen3.builder.design_bench.requirements import Requirements
    monkeypatch.setattr(fab, "_island_attached_flexure_clip", lambda *a, **k: None)
    comp = _run3_s1_comp()
    spec = _REPO / "src/flexure_designer_gen3/builder/design_bench/specs/pilot/S1_guide_y_1to1.json"
    req = Requirements.from_json(spec.read_text())
    g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
    acc = ev._Acc()
    ev._gate_failures_to_diags(acc, comp, req, g.failures, budget=(84.0, 60.0))
    diags = [d for d in acc.diags if d.metric == "check:ground_contact"]
    assert diags
    for iid in _RUN3_OUTER:
        assert iid in diags[0].hint
    assert "keep pad of mount" in diags[0].hint and "move that mount" in diags[0].hint
