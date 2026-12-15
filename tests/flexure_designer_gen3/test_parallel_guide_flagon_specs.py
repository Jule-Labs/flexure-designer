"""M2 Task 1: parallel-guide flagon spec-variant tests.

Smoke tests for the M2 y-stroke and x-stroke thin alias modules:
parallel_guide_v0_flagon and parallel_guide_v0_x_flagon. Each wraps
the base spec and flips physical_blade_spacing=True for fresh NSGA-II
generation at 4.0 mm manufactureable spacing.
"""
from __future__ import annotations

from flexure_designer_gen3.parallel_guide_v0 import (
    parallel_guide_v0_spec,
    PARALLEL_GUIDE_V0_ENABLED_COMPOSITES,
)
from flexure_designer_gen3.parallel_guide_v0 import (
    parallel_guide_v0_x_spec,
    PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES,
)
from flexure_designer_gen3.parallel_guide_v0_flagon import (
    parallel_guide_v0_flagon_spec,
    PARALLEL_GUIDE_V0_FLAGON_ENABLED_COMPOSITES,
)
from flexure_designer_gen3.parallel_guide_v0_x_flagon import (
    parallel_guide_v0_x_flagon_spec,
    PARALLEL_GUIDE_V0_X_FLAGON_ENABLED_COMPOSITES,
)


def test_parallel_guide_v0_flagon_flips_physical_blade_spacing():
    """Y-stroke flagon sets physical_blade_spacing=True and renames to flagon."""
    base = parallel_guide_v0_spec()
    flagon = parallel_guide_v0_flagon_spec()

    assert flagon.physical_blade_spacing is True
    assert base.physical_blade_spacing is False
    assert flagon.name == "parallel_guide_v0_flagon"
    assert flagon.domain_width_mm == base.domain_width_mm
    assert flagon.motion_targets == base.motion_targets


def test_parallel_guide_v0_x_flagon_flips_physical_blade_spacing():
    """X-stroke flagon sets physical_blade_spacing=True and renames to flagon."""
    base = parallel_guide_v0_x_spec()
    flagon = parallel_guide_v0_x_flagon_spec()

    assert flagon.physical_blade_spacing is True
    assert base.physical_blade_spacing is False
    assert flagon.name == "parallel_guide_v0_x_flagon"
    assert flagon.domain_width_mm == base.domain_width_mm
    assert flagon.motion_targets == base.motion_targets


def test_parallel_guide_flagon_enabled_composites_match_base():
    """Both flagon enabled-composites tuples match their base-module counterparts."""
    assert PARALLEL_GUIDE_V0_FLAGON_ENABLED_COMPOSITES == PARALLEL_GUIDE_V0_ENABLED_COMPOSITES
    assert PARALLEL_GUIDE_V0_X_FLAGON_ENABLED_COMPOSITES == PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES
    assert PARALLEL_GUIDE_V0_FLAGON_ENABLED_COMPOSITES == ("parallel_guide",)
    assert PARALLEL_GUIDE_V0_X_FLAGON_ENABLED_COMPOSITES == ("parallel_guide",)
