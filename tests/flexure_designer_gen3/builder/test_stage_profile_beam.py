from dataclasses import replace
from itertools import batched
from math import dist

import pytest

from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_profile_beam import profiled_beam
from flexure_designer_gen3.builder.stage_search import _evaluate
from flexure_designer_gen3.builder.stage_stock import StockProfile, slotted

from .test_stage_input_support import DIRECT, SPEC
from .test_stage_profiles import CRANKS, _crank


def test_profiled_webs_preserve_landings_and_follow_stock_widths():
    seed = build(SPEC, replace(DIRECT, hinge=0.85))
    stock = slotted(SPEC, seed, StockProfile(waist_floor=0.4))
    screen = profiled_beam(stock, SPEC.depth)
    assert replace(screen, model=stock.model) == stock
    assert [e for e in screen.model.elements if e.family != "web"] == [
        e for e in seed.model.elements if e.family != "web"
    ]
    assert set(seed.model.nodes) <= set(screen.model.nodes)
    positions = {node.name: (node.x_mm, node.y_mm) for node in screen.model.nodes}
    assert set(positions) == {
        name for element in screen.model.elements for name in (element.node_a, element.node_b)
    }

    webs = batched((e for e in seed.model.elements if e.family == "web"), 4)
    sections = {e.name: e for e in screen.model.elements if e.family == "web"}
    assert any(neck == 0 for *_, neck in stock.web_profiles)
    for chain, (a, b, waist, middle, neck) in zip(webs, stock.web_profiles, strict=True):
        if not neck:
            assert tuple(sections[e.name] for e in chain) == chain
            continue
        prefix = f"{chain[0].name}.profile."
        profiled = [e for name, e in sections.items() if name.startswith(prefix)]
        assert profiled[0].node_a == chain[0].node_a
        assert profiled[-1].node_b == chain[-1].node_b
        widths = []
        waist_length = 0.0
        for element in profiled:
            width = element.area_mm2 / SPEC.depth
            widths.append(width)
            assert element.inertia_mm4 == pytest.approx(SPEC.depth * width**3 / 12)
            assert element.length_mm == pytest.approx(
                dist(positions[element.node_a], positions[element.node_b])
            )
            if width == pytest.approx(waist):
                waist_length += element.length_mm
        assert sum(e.length_mm for e in profiled) == pytest.approx(dist(a, b))
        assert waist_length == pytest.approx(2 * neck)
        assert max(widths) == pytest.approx(middle)
        assert any(waist < width < middle for width in widths)


def test_profiled_beam_screens_external_stage():
    stock = slotted(SPEC, build(SPEC, DIRECT))
    uniform = _evaluate(SPEC, stock, nonlinear=False)
    result = _evaluate(SPEC, profiled_beam(stock, SPEC.depth), nonlinear=False)
    assert result["input_mm"] == pytest.approx(SPEC.stroke)
    assert 20 < result["ratio"] < 22
    assert result["force"] > uniform["force"]
    assert result["input_side_um"] > 0


def test_profiled_beam_screens_oblique_webs_with_paired_stacks():
    spec, seed = _crank(*CRANKS[0])
    spec = spec.model_copy(update={"mismatch_pct": 5})
    stock = slotted(spec, seed, StockProfile(waist_floor=0.32))
    screen = profiled_beam(stock, spec.depth)
    assert screen.actuators == stock.actuators
    uniform = _evaluate(spec, stock, nonlinear=False)
    result = _evaluate(spec, screen, nonlinear=False)
    assert 0.45 < result["ratio"] < 0.55
    for index, (reading, original) in enumerate(
        zip(result["stacks"], uniform["stacks"], strict=True)
    ):
        assert abs(reading["force"]) > abs(original["force"])
        assert reading["input_mm"] + reading["force"] / spec.stack_k == pytest.approx(
            spec.stroke * (1 - index * spec.mismatch_pct / 100)
        )
