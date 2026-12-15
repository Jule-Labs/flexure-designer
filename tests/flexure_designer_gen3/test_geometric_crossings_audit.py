"""Pytest smoke test: canonical production seeds must report 0 geometric crossings.

Imports ``audit_geometric_crossings`` from scripts/ and runs the canonical-pool
check. Fails if any production seed has crossing flexure segments.

If this test fails, it is a real finding — the user must decide how to proceed.
Do NOT auto-fix: surface the result and stop.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the scripts/ dir importable.
SCRIPTS_DIR = Path(__file__).parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


# ---------------------------------------------------------------------------
# Day 98 P2-2: compute_blade_offsets canonical formula pin test
# ---------------------------------------------------------------------------

def test_compute_blade_offsets_single_blade() -> None:
    """1 blade → single offset at 0.0 (midline)."""
    import audit_geometric_crossings as _audit
    result = _audit.compute_blade_offsets(1, 4.0)
    assert result == [0.0]


def test_compute_blade_offsets_two_blades() -> None:
    """2 blades at spacing=4 → offsets [-2.0, 2.0]."""
    import audit_geometric_crossings as _audit
    result = _audit.compute_blade_offsets(2, 4.0)
    assert result == [-2.0, 2.0]


def test_compute_blade_offsets_six_blades() -> None:
    """6 blades at spacing=4 → offsets [-2.0, -1.2, -0.4, 0.4, 1.2, 2.0].

    This is the key regression pin: pre-fix the renderer used pitch-based
    layout with total span 5×spacing=20mm for 6 blades; the audit used
    full-span convention with total span=spacing=4mm. This test pins the
    audit's formula so both are guaranteed to agree.
    """
    import audit_geometric_crossings as _audit
    result = _audit.compute_blade_offsets(6, 4.0)
    assert len(result) == 6
    expected = [-2.0, -1.2, -0.4, 0.4, 1.2, 2.0]
    for got, exp in zip(result, expected):
        assert abs(got - exp) < 1e-10, f"offset mismatch: got {got}, expected {exp}"


def test_compute_blade_offsets_full_span_symmetry() -> None:
    """Offsets are symmetric about 0; max == spacing/2."""
    import audit_geometric_crossings as _audit
    for n in [2, 3, 4, 6, 8]:
        offsets = _audit.compute_blade_offsets(n, 6.0)
        assert abs(offsets[0] + offsets[-1]) < 1e-10, f"n={n}: not symmetric"
        assert abs(offsets[-1] - 3.0) < 1e-10, f"n={n}: max offset != spacing/2=3.0"


# ---------------------------------------------------------------------------
# Existing canonical-pool crossing test (xfail — parallel_guide seeds)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason=(
        "Day 98 finding (2026-05-12): parallel_guide canonical seeds have 8 "
        "crossing pairs each (mount_anchor x blade/stage couplers). Root "
        "cause: factory-default `blade_spacing_mm=40` was geometrically too "
        "large for the diagonal mount_anchor chord; 6 blades spread ±20mm "
        "perpendicular sweep through other elements. Q-Day98-PG-spacing was "
        "CLOSED with option (A) on 2026-05-12: schema range tightened to "
        "(2, 6) so new candidates default to spacing ≈ 4 mm, and the renderer "
        "now caps stored values at 12% of view width as a cosmetic safety net. "
        "BUT the two existing parallel_guide canonical seeds still have "
        "blade_spacing_mm=40 baked into their stored architecture.json — they "
        "predate the fix. This audit reads stored values directly, so it "
        "still fails on them. Will XPASS when M1 lands (offset-endpoint "
        "compiler) and the seeds are regenerated under corrected physics. "
        "See docs/superpowers/specs/2026-05-12-physical-blade-spacing-arc.md."
    ),
)
def test_canonical_pool_zero_crossings() -> None:
    """All production-tier canonical seeds must report 0 geometric crossings."""
    import audit_geometric_crossings as _audit

    n_crossings, lines = _audit._audit_canonical_pool()
    detail = "\n".join(lines)
    assert n_crossings == 0, (
        f"Canonical pool has {n_crossings} crossing edge pair(s).\n{detail}"
    )
