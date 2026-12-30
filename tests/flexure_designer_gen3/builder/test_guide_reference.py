from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.guide_reference import reference_force


def test_stock_parallel_guide_linear_force_and_sign():
    comp = get_example("parallel_guide")
    assert reference_force(comp, 0.1) == pytest.approx(40 / 9)
    assert reference_force(comp, -0.1) == pytest.approx(-40 / 9)


def test_rejects_missing_blades():
    comp = get_example("parallel_guide")
    comp = replace(comp, modules=comp.modules[:1])
    with pytest.raises(ValueError, match="exactly two"):
        reference_force(comp, 0.1)
