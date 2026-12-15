"""Driver-facing spec module for the x-stroke parallel-guide v0 template.

Day 89 thin alias module: the driver in ``scripts/run_gen3_wli_v0.py``
resolves spec callables by ``<basename>_spec()`` convention from the
``--spec-module`` dotted path. Pointing the driver at
``flexure_designer_gen3.parallel_guide_v0_x`` therefore picks up the
re-exports below — the actual spec + composite-allow-list live in
``parallel_guide_v0.py``.
"""
from __future__ import annotations

from flexure_designer_gen3.parallel_guide_v0 import (
    PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES as PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES,
    parallel_guide_v0_x_spec as parallel_guide_v0_x_spec,
)


__all__ = (
    "PARALLEL_GUIDE_V0_X_ENABLED_COMPOSITES",
    "parallel_guide_v0_x_spec",
)
