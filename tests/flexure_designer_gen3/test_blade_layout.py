"""Focused tests for ``flexure_designer_gen3.blade_layout``.

The contract pins are also exercised by:
  - ``test_geometric_crossings_audit.py`` (via the audit-script import path)
  - ``test_physical_blade_spacing_m1.py`` (via ``_compute_blade_offsets`` alias
    in ``nonlinear_compiler``)
Both routes ultimately call this module's ``compute_blade_offsets``.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.blade_layout import compute_blade_offsets


def test_single_blade_returns_midline() -> None:
    """1 blade → single offset at 0.0 regardless of spacing."""
    assert compute_blade_offsets(1, 4.0) == [0.0]
    assert compute_blade_offsets(1, 0.0) == [0.0]
    assert compute_blade_offsets(1, 100.0) == [0.0]


def test_two_blades_full_span() -> None:
    """2 blades at spacing=4 → offsets at ±spacing/2 = [-2.0, 2.0]."""
    assert compute_blade_offsets(2, 4.0) == [-2.0, 2.0]


def test_six_blades_full_span_pitch() -> None:
    """6 blades at spacing=4 → endpoints at ±2.0, interior evenly spaced (Day 98 P2-2 pin).

    Pre-Day-98 the renderer used pitch-based layout with total span
    5×spacing=20mm for 6 blades; this test pins full-span convention.
    """
    result = compute_blade_offsets(6, 4.0)
    expected = [-2.0, -1.2, -0.4, 0.4, 1.2, 2.0]
    assert len(result) == 6
    for got, exp in zip(result, expected):
        assert abs(got - exp) < 1e-10, f"offset mismatch: got {got}, expected {exp}"


@pytest.mark.parametrize("n", [2, 3, 4, 5, 6, 8, 10])
def test_full_span_symmetric_about_midline(n: int) -> None:
    """For any n >= 2, offsets are symmetric about 0 and span exactly ±spacing/2."""
    spacing = 6.0
    offsets = compute_blade_offsets(n, spacing)
    assert len(offsets) == n
    assert abs(offsets[0] + offsets[-1]) < 1e-10, f"n={n}: not symmetric"
    assert abs(offsets[-1] - spacing / 2.0) < 1e-10, (
        f"n={n}: max offset != spacing/2={spacing / 2.0}"
    )
    assert abs(offsets[0] - (-spacing / 2.0)) < 1e-10, (
        f"n={n}: min offset != -spacing/2={-spacing / 2.0}"
    )


def test_zero_or_negative_n_clamps_to_single_blade() -> None:
    """``n_blades <= 1`` clamps to 1 and returns the midline."""
    assert compute_blade_offsets(0, 4.0) == [0.0]
    assert compute_blade_offsets(-3, 4.0) == [0.0]


def test_zero_spacing_collapses_all_blades_to_midline() -> None:
    """``spacing_mm = 0`` → all blades coincident at 0.0 (degenerate but valid)."""
    assert compute_blade_offsets(4, 0.0) == [0.0, 0.0, 0.0, 0.0]


def test_nonlinear_compiler_reexport_matches_canonical() -> None:
    """``nonlinear_compiler._compute_blade_offsets`` is the same callable as the canonical one."""
    from flexure_designer_gen3.nonlinear_compiler import _compute_blade_offsets
    assert _compute_blade_offsets is compute_blade_offsets


def test_audit_script_compute_blade_offsets_matches_canonical() -> None:
    """``audit_geometric_crossings.compute_blade_offsets`` is the same callable.

    Guards against a future audit-script edit that accidentally re-introduces
    a local copy.
    """
    import sys
    from pathlib import Path

    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import audit_geometric_crossings  # noqa: E402

    assert audit_geometric_crossings.compute_blade_offsets is compute_blade_offsets
