"""Blade-layout primitives shared across compilers, audit scripts, and (mirrored) renderers.

This module holds tiny, boring geometric helpers used wherever a multi-blade
flexure edge is laid out perpendicularly to its chord. The motivating use is
the ``physical_blade_spacing=True`` regime introduced in M1 (Tier 3) — each
``parallel_blade`` edge produces ``n_blades`` blade endpoint pairs offset
perpendicular to the chord by the values returned here.

**No compiler imports, no family-specific policy** — the helpers are pure
geometry so M4's first-class ``compound_parallelogram`` family (and any future
multi-blade family) can reuse them without depending on
``nonlinear_compiler`` internals.

Reviewer note (M1 P2 → M4 prerequisite, 2026-05-12 reviewer packet):
``_compute_blade_offsets`` was previously defined inside
``nonlinear_compiler._compute_blade_offsets`` and duplicated in
``scripts/audit_geometric_crossings.compute_blade_offsets``. The reviewer
asked for the helper to be extracted before M4 lands, so a fourth duplicate
(the new compound_parallelogram family) does not appear. This module is that
extraction. The JS renderer in ``src/flexure_designer_gen3/static/index.html``
is intentionally a cross-language mirror — see its
``MIRROR OF Python compute_blade_offsets()`` comment block.
"""
from __future__ import annotations


def compute_blade_offsets(n_blades: int, spacing_mm: float) -> list[float]:
    """Return perpendicular offsets (mm) for ``n_blades`` evenly spaced across ``spacing_mm``.

    Full-span convention: ``spacing_mm`` is the *total* stack span (outermost
    blade to outermost blade), not the adjacent-blade pitch. Offsets range
    from ``-spacing_mm/2`` to ``+spacing_mm/2``.

    Formula::

        offset_i = ((2*i - (N-1)) / max(N-1, 1)) * (spacing_mm / 2)

    The single-blade case (``n_blades <= 1``) returns ``[0.0]`` — a single
    blade on the midline regardless of spacing.

    Examples
    --------
    >>> compute_blade_offsets(1, 4.0)
    [0.0]
    >>> compute_blade_offsets(2, 4.0)
    [-2.0, 2.0]
    >>> compute_blade_offsets(6, 4.0)
    [-2.0, -1.2, -0.4, 0.4, 1.2, 2.0]
    """
    n = max(1, n_blades)
    half_span = spacing_mm / 2.0
    if n == 1:
        return [0.0]
    return [((2 * i - (n - 1)) / (n - 1)) * half_span for i in range(n)]
