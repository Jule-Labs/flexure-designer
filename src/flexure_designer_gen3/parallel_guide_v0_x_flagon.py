"""Parallel-guide v0 x-stroke spec variant with physical_blade_spacing=True (M2).

Thin alias module for the M2 research run (2026-05-15). Wraps
:func:`flexure_designer_gen3.parallel_guide_v0.parallel_guide_v0_x_spec` and
replaces the ``physical_blade_spacing`` field with ``True`` so fresh NSGA-II
candidates generate with the M1 corrected offset-endpoint physics at the
post-Day-98 physical default of 4.0 mm (midpoint of [2.0, 6.0] mm).

Replaces the legacy production seed ``parallel_guide_cand_0030`` which has
``blade_spacing_mm=40`` baked in the architecture.json; M2 generates candidates
with the manufacturable spacing and audits for refined-fidelity gate compliance.

Spec name is set to ``"parallel_guide_v0_x_flagon"`` (distinct from
``"parallel_guide_v0_x"``) so run artifacts land in ``runs_gen3/parallel_guide_v0_x_flagon/<ts>/``.
The ``blade_spacing_mm`` field is frozen in the genome (genome_active_params lock
from Day 83), so the physical value comes from the schema default (4.0 mm post-Day-98).
"""
from __future__ import annotations

import dataclasses

from flexure_designer_gen3.parallel_guide_v0 import (
    PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES as PARALLEL_GUIDE_V0_X_FLAGON_ENABLED_COMPOSITES,
    parallel_guide_v0_x_spec as _base_spec,
)


def parallel_guide_v0_x_flagon_spec():
    """Return the parallel-guide v0 x-stroke spec with physical_blade_spacing=True."""
    base = _base_spec()
    return dataclasses.replace(base, name="parallel_guide_v0_x_flagon", physical_blade_spacing=True)


__all__ = (
    "PARALLEL_GUIDE_V0_X_FLAGON_ENABLED_COMPOSITES",
    "parallel_guide_v0_x_flagon_spec",
)
