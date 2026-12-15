"""Geometry and transfer checks for the folded stage cascade."""

from dataclasses import replace
from random import Random

import pytest
from shapely import LineString, box

from flexure_designer_gen3.builder.stage_beam import evaluate
from flexure_designer_gen3.builder.stage_cascade import change_banks, seeds
from flexure_designer_gen3.builder.stage_layout import Pattern, StageSpec, build

AMPLIFIER = Pattern("cascade", 43.8081, 0.543, 1, 36.8579, 30.0630, 0.2711, 0.4513, 0.336)
REDUCER = Pattern("cascade", 24.6539, 0.5118, 2, 3.0187, 41.1372, 0.2851, 0.2546, 0.385, banks=2)


@pytest.mark.parametrize(
    ("spec", "pattern"),
    [
        (
            StageSpec(family="cascade", ratio=1 / 3, height=76, drive="piezo", stroke=0.02),
            AMPLIFIER,
        ),
        (StageSpec(family="cascade", ratio=30, height=82, depth=6, stroke=0.25), REDUCER),
    ],
)
def test_exact_plate_connectivity_and_beam_transfer(spec, pattern):
    layout = build(spec, pattern)
    w, h = spec.size
    assert layout.polygon.geom_type == "Polygon" and layout.polygon.is_valid
    assert layout.polygon.bounds == (0, 0, w, h)
    assert layout.bodies["base"].covers(LineString([(0, 0), (w, 0)]))
    assert layout.bodies["rail"].covers(LineString([(0, h), (w, h)]))
    assert len(layout.bodies) == 3 + 4 * pattern.banks + (pattern.banks - 1)
    assert all(n.fixed == (n.y_mm == 0) for n in layout.model.nodes)
    material = layout.polygon.buffer(1e-6)
    positions = {n.name: (n.x_mm, n.y_mm) for n in layout.model.nodes}
    for element in layout.model.elements:
        x1, y1 = positions[element.node_a]
        x2, y2 = positions[element.node_b]
        half = element.area_mm2 / (2 * spec.depth)
        if x1 == x2:
            section = box(x1 - half, min(y1, y2), x2 + half, max(y1, y2))
        else:
            assert y1 == y2
            section = box(min(x1, x2), y1 - half, max(x1, x2), y2 + half)
        assert material.covers(section)

    if layout.stack:
        pocket = box(*layout.stack)
        assert pocket.touches(layout.bodies["base"])
        assert pocket.touches(layout.bodies["drive"])
        assert pocket.intersection(layout.polygon).area == 0

    beam = evaluate(
        layout.model,
        rail=layout.rail,
        drive=layout.drive,
        reaction=layout.reaction,
        stroke=spec.stroke,
        stack_k=spec.stack_k if layout.stack else None,
    )
    assert beam["ratio"] == pytest.approx(spec.ratio, rel=0.015)
    assert beam["travel_mm"] > 0
    assert abs(beam["tilt"]) < 1e-4


def test_bank_mutation_changes_topology_under_height_constraint():
    spec = StageSpec(family="cascade", height=76, ratio=3)
    initial = next(p for p in seeds(spec, Random(0)) if p.banks == 1)
    mutated = change_banks(spec, initial, banks=2)
    assert "shuttle" not in build(spec, initial).bodies
    assert "shuttle" in build(spec, mutated).bodies
    assert change_banks(spec, mutated, banks=1).split == pytest.approx(initial.split, abs=1e-3)

    compact = spec.model_copy(update={"height": 52})
    assert {p.banks for p in seeds(compact, Random(0))} == {1}
    with pytest.raises(ValueError, match="Increase plate height"):
        build(compact, mutated)
    with pytest.raises(ValueError, match="thinner"):
        build(spec, replace(mutated, hinge=spec.min_web / 2))
