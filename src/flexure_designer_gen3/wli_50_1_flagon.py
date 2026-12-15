"""WLI 50:1 spec variant with physical_blade_spacing=True (M3 flag-on).

Thin alias module for the M3 research run (2026-05-13). Wraps
:func:`flexure_designer_gen3.wli_ratio_variants.wli_50_1_spec` and replaces
the ``physical_blade_spacing`` field with ``True`` so the driver scores all
NSGA-II candidates under the corrected offset-endpoint physics from M1
(commit ``52e9fa2``).

Driver convention: the module basename is ``wli_50_1_flagon`` so the driver
resolves the callable as ``wli_50_1_flagon_spec()`` and the run dir becomes
``runs_gen3/wli_50_1_flagon/<timestamp>/``.

Spec name is set to ``"wli_50_1_flagon"`` (distinct from ``"wli_50_1"``) so
run artifacts are not mixed with the flag-off production runs.

genome bounds note
~~~~~~~~~~~~~~~~~~
Same as :mod:`flexure_designer_gen3.wli_v0_flagon`: ``blade_spacing_mm`` is
frozen at 4.0 mm on the ``parallel_blade`` coupler edges for
``lever_then_lever``. M2.1 sweep confirmed flat sensitivity across [4, 40] mm;
the 4.0 mm default is safe. The M1.5 CR-failure regime (spacing < 4 mm) is
not reachable via NSGA-II on this family.

canonical seed injection
~~~~~~~~~~~~~~~~~~~~~~~~
The Day 93 production seed ``wli_50_1_cand_0067`` (from
``runs_gen3/wli_50_1/20260510T182251Z``) stores the flag-off architecture.
When ``--use-canonical-seed-pool`` is passed to the driver, the loader calls
``compile_candidate(spec, candidate)`` with this flag-on spec, so the genome
encoding already sees the corrected physics. No parameter-compatibility
failure is expected because the architecture node/flexure layout is
spec-independent.
"""
from __future__ import annotations

import dataclasses

from flexure_designer_gen3.wli_ratio_variants import (
    WLI_50_1_ENABLED_COMPOSITES as WLI_50_1_FLAGON_ENABLED_COMPOSITES,
    wli_50_1_spec as _base_spec,
)


def wli_50_1_flagon_spec():
    """Return the WLI 50:1 spec with physical_blade_spacing=True."""
    base = _base_spec()
    return dataclasses.replace(base, name="wli_50_1_flagon", physical_blade_spacing=True)


__all__ = (
    "WLI_50_1_FLAGON_ENABLED_COMPOSITES",
    "wli_50_1_flagon_spec",
)
