"""WLI v0 100:1 spec variant with physical_blade_spacing=True (M3 flag-on).

Thin alias module for the M3 research run (2026-05-13). Wraps
:func:`flexure_designer_gen3.wli_v0.wli_v0_spec` and replaces the
``physical_blade_spacing`` field with ``True`` so the driver scores all
NSGA-II candidates under the corrected offset-endpoint physics from M1
(commit ``52e9fa2``).

Driver convention: the module basename is ``wli_v0_flagon`` so the driver
resolves the callable as ``wli_v0_flagon_spec()`` and the run dir becomes
``runs_gen3/wli_v0_flagon/<timestamp>/``.

Spec name is set to ``"wli_v0_flagon"`` (distinct from ``"wli_v0"``) so
run artifacts are not mixed with the flag-off production runs.

genome bounds note
~~~~~~~~~~~~~~~~~~
For ``lever_then_lever``, the ``parallel_blade`` coupler edges have
``genome_active_params=()`` — ``blade_spacing_mm`` is frozen and NOT part
of the NSGA-II search vector. The physical blade-spacing value for those
couplers comes from the schema default (midpoint of ``[2.0, 6.0]`` = 4.0 mm).
M2.1 sweep confirmed flat sensitivity (sub-1.5 pt swing) across
[4, 40] mm, so the 4.0 mm default is safe for fresh-search runs and no
special genome-bound override is needed for this family. The M1.5 CR-failure
regime (spacing < 4 mm) is not reachable via NSGA-II on lever_then_lever.
"""
from __future__ import annotations

import dataclasses

from flexure_designer_gen3.wli_v0 import (
    WLI_V0_ENABLED_COMPOSITES as WLI_V0_FLAGON_ENABLED_COMPOSITES,
    wli_v0_spec as _base_spec,
)


def wli_v0_flagon_spec():
    """Return the WLI v0 100:1 spec with physical_blade_spacing=True."""
    base = _base_spec()
    return dataclasses.replace(base, name="wli_v0_flagon", physical_blade_spacing=True)


__all__ = (
    "WLI_V0_FLAGON_ENABLED_COMPOSITES",
    "wli_v0_flagon_spec",
)
