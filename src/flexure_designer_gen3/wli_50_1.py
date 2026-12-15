"""Driver-facing spec module for the WLI 50:1 ratio variant (Day 90).

Thin alias module mirroring the Day 89 :mod:`parallel_guide_v0_x` pattern:
the driver in ``scripts/run_gen3_wli_v0.py`` resolves spec callables by
``<basename>_spec()`` convention from the ``--spec-module`` dotted path.
Pointing the driver at ``flexure_designer_gen3.wli_50_1`` therefore
picks up the re-exports below — the actual spec + composite-allow-list
live in :mod:`flexure_designer_gen3.wli_ratio_variants`.
"""
from __future__ import annotations

from flexure_designer_gen3.wli_ratio_variants import (
    WLI_50_1_ENABLED_COMPOSITES as WLI_50_1_ENABLED_COMPOSITES,
    wli_50_1_spec as wli_50_1_spec,
)


__all__ = (
    "WLI_50_1_ENABLED_COMPOSITES",
    "wli_50_1_spec",
)
