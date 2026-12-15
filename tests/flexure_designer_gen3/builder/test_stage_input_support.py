"""Regression cases for a single-web input that passed both output checks."""

from dataclasses import replace

import pytest
from shapely import Point

from flexure_designer_gen3.builder.connectivity import build_connectivity_graph
from flexure_designer_gen3.builder.stage_check import isolated_check
from flexure_designer_gen3.builder.stage_competition import rivals
from flexure_designer_gen3.builder.stage_evolution import edits
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, _Assembly, build
from flexure_designer_gen3.builder.stage_optimize import StockVariant, _geometry
from flexure_designer_gen3.builder.stage_primitives import to_composition
from flexure_designer_gen3.builder.stage_search import _evaluate, failures, families, search
from flexure_designer_gen3.builder.stage_stock import slotted

SPEC = StageSpec(height=80, depth=12, ratio=20)
DANGLING = Pattern("single", 31.27, 0.367, 2, 3.619, 24.52, 0.22, 0.2, 0.26)
DIRECT = replace(DANGLING, guide_web=0.411, split=3.395, link=0.0)


def test_old_candidate_is_rejected_before_solving_or_profiling():
    for spec in (SPEC, SPEC.model_copy(update={"max_input_drift": 0.0})):
        with pytest.raises(ValueError, match="single flexure"):
            build(spec, DANGLING)
        with pytest.raises(ValueError, match="single flexure"):
            _geometry(spec, DANGLING, StockVariant(), 0.25)


def test_two_webs_at_seat_are_insufficient_if_they_share_a_single_hinge():
    a = _Assembly(4)
    for name, y in (("base", 0), ("shuttle", 8), ("arbitrary seat", 16)):
        a.block(name, 0, y, 10, y + 3)
    drive = a.node((5, 17))
    for x in (2, 8):
        a.bar((x, 11), (x, 16), 0.3, web=("shuttle", "arbitrary seat"))
    a.bar((2, 3), (2, 8), 0.3, web=("base", "shuttle"))
    with pytest.raises(ValueError, match="single flexure"):
        a.shape(drives=(drive,))
    a.bar((8, 3), (8, 8), 0.3, web=("base", "shuttle"))
    assert a.shape(drives=(drive,))[0].is_valid


def test_removing_a_branch_does_not_leave_the_old_drive_pad():
    parent = replace(DANGLING, family="mirror")
    single = next(p for p, _ in edits(SPEC, parent, families(SPEC)) if p.family == "single")
    assert single.link == 0 and single in rivals(SPEC, parent, []).values()
    mirrored = next(p for p, _ in edits(SPEC, single, families(SPEC)) if p.family == "mirror")
    assert mirrored.link >= SPEC.min_web
    assert "drive" in build(SPEC, mirrored).bodies


@pytest.mark.parametrize("angle", [0.0, 2.0, -2.0])
def test_direct_input_load_patch_and_freeform_anchor_follow_lever(angle):
    pattern = replace(DIRECT, input_angle=angle)
    layout = build(SPEC, pattern)
    xy = layout.position(layout.drive)
    assert "drive" not in layout.bodies
    assert layout.bodies["right input arm"].covers(Point(xy).buffer(0.8))
    for plate in (layout, slotted(SPEC, layout)):
        composition = to_composition(SPEC, pattern, plate)
        anchor = next(a for a in composition.anchors if a.role == "input")
        assert (anchor.x_mm, anchor.y_mm) == pytest.approx(xy)
        graph = build_connectivity_graph(composition)
        assert graph.groundable_set == set(graph.nodes)


def test_input_limit_scales_with_input_stroke_independently_of_output_drift():
    layout = build(SPEC, DIRECT)
    result = _evaluate(SPEC, layout, nonlinear=True)
    assert result["input_side_um"] == pytest.approx(15.82, abs=0.1)
    assert not failures(SPEC, result)
    assert failures(SPEC.model_copy(update={"max_input_drift": 1.0}), result) == ["input_side_um"]
    assert not failures(SPEC.model_copy(update={"max_input_drift": 0.0}), result)


@pytest.mark.slow
def test_twenty_to_one_search_and_slotted_input_verification():
    result, patterns = search(SPEC)
    assert DANGLING not in patterns.values()
    best = result["candidates"][0]
    assert not best["failed"]
    assert best["beam"]["input_side_um"] <= SPEC.stroke * 10 * SPEC.max_input_drift
    pattern = patterns[best["id"]]
    report = isolated_check(SPEC, pattern, stock=True, timeout=240)
    assert report["converged"] and not report["failed"]
    assert report["plate"]["input_side_um"] <= SPEC.stroke * 10 * SPEC.max_input_drift
    assert "input_side_um" in failures(
        SPEC.model_copy(update={"max_input_drift": 0.01}), report["plate"]
    )
