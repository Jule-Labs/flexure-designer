"""Linear taper mechanics and geometry (#51)."""

import math

import pytest

from flexure_designer_gen3.builder.variable_section import (
    LinearTaperProfile,
    SectionProfile,
    UniformProfile,
    stepped_chain,
    stepped_segments,
)
from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


@pytest.mark.parametrize("start,end", [(0.8, 0.4), (0.4, 0.8), (0.4, 0.4)])
def test_taper_geometry(start, end):
    p = LinearTaperProfile(20, start, end)
    assert isinstance(p, SectionProfile)
    assert p.min_thickness_mm == 0.4
    assert p.thickness_at(0) == start and p.thickness_at(20) == end
    assert p.thickness_at(5) == pytest.approx(0.75 * start + 0.25 * end)
    assert p.outline_mm == ((0, -start / 2), (20, -end / 2), (20, end / 2), (0, start / 2))
    segments = stepped_segments(p, 8)
    if start == end:
        assert segments == stepped_segments(UniformProfile(20, start), 8)
    else:
        assert min(g.thickness for g in segments) > p.min_thickness_mm


@pytest.mark.parametrize("bad", [0, -1, math.inf, math.nan])
@pytest.mark.parametrize("index", range(3))
def test_taper_rejects_bad_dimensions(index, bad):
    dims = [20, 0.8, 0.4]
    dims[index] = bad
    with pytest.raises(ValueError):
        LinearTaperProfile(*dims)


@pytest.mark.parametrize(
    "start,end,free,guided",
    [
        (0.4, 0.4, 0.8333333, 0.2083333),
        (0.8, 0.4, 0.1703680, 0.0662013),
        (0.4, 0.8, 0.4828680, 0.0662013),
        (1.6, 0.4, 0.0328745, 0.0172495),
        (0.4, 1.6, 0.2672495, 0.0172495),
    ],
)
def test_taper_frame_against_continuous_reference(start, end, free, guided):
    """Apply 1 N with both tip conditions. References come from scripts/taper_study.py."""
    segments = stepped_segments(LinearTaperProfile(20, start, end), 64)
    chain = stepped_chain(segments, (0, 0), (20, 0), E_mpa=200_000, depth_mm=3, instance_id="blade")
    root, tip = chain.nodes[0].name, chain.nodes[-1].name
    model = NonlinearModel(
        nodes=chain.nodes,
        elements=chain.elements,
        input_port=tip,
        output_port=tip,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    clamp = [(root, i) for i in range(3)]
    for constraints, expected in [(clamp, free), (clamp + [(tip, 2)], guided)]:
        result = solve_linear_frame(model, loads={tip: (0, 1, 0)}, fixed_dofs=constraints)
        assert result.displacements_mm[result.dof_map[tip][1]] == pytest.approx(expected, rel=0.002)
