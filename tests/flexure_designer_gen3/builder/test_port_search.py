"""The automatic motion-port schedule only places points within usable stock."""

import pytest

from flexure_designer_gen3.builder.port_search import motion_options
from flexure_designer_gen3.builder.studio import Targets


def _targets(ratio, axis="y", width=130, height=52):
    return Targets(
        axis=axis,
        width=width,
        height=height,
        stroke=1,
        ratio=ratio,
        tolerance=10,
        max_force=5,
        min_cross=5,
        min_z=0.5,
        max_drift=5,
        max_stress=750,
        holes=[{"x": 4, "y": 4, "diameter": 3.2}],
    )


@pytest.mark.parametrize("ratio", [1, 10, 15])
def test_schedule_rotates_inside_the_frame_and_preserves_every_constraint(ratio):
    targets = _targets(ratio)
    options = motion_options(targets)
    rotated = motion_options(_targets(ratio, axis="x", width=52, height=130))
    assert 2 <= len(options) == len(set(options)) <= 6
    for option, other in zip(options, rotated, strict=True):
        assert option.model_dump(exclude={"input", "output"}) == targets.model_dump()
        assert (option.input.y == option.output.y) == (ratio == 1)
        for port, clockwise in [(option.input, other.input), (option.output, other.output)]:
            assert 11 <= port.x <= targets.width - 11
            assert 11 <= port.y <= targets.height - 11
            assert clockwise.x == pytest.approx(port.y)
            assert clockwise.y == pytest.approx(targets.width - port.x)


def test_too_little_space_for_both_pivots():
    with pytest.raises(ValueError, match="space"):
        motion_options(_targets(15, height=30))
