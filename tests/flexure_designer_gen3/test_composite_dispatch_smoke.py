"""Day 98 P1-2: smoke tests confirming bridge_amplifier and scott_russell
can be dispatched via run_search_for_family without raising ValueError.

Pre-fix, _COMPOSITE_FAMILY_IDS in search.py was a hardcoded 6-element set
that excluded the two Day 90/93 research scaffolds. The fix derives the set
from architecture.COMPOSITE_FAMILIES, making it auto-consistent.

These tests run minimal searches (pop_size=4, n_gen=2) so they complete
in well under 5s each on any developer machine.
"""
from __future__ import annotations

from pathlib import Path

import pytest


def test_bridge_amplifier_dispatch_does_not_raise(tmp_path: Path) -> None:
    """run_search_for_family('bridge_amplifier', ...) must not raise ValueError."""
    from flexure_designer_gen3.bridge_amplifier_v0 import bridge_amplifier_v0_spec
    from flexure_designer_gen3.search import run_search_for_family

    spec = bridge_amplifier_v0_spec()
    # Must not raise — pre-fix this raised ValueError: unknown family 'bridge_amplifier'
    result = run_search_for_family(
        spec,
        "bridge_amplifier",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=tmp_path,
    )
    # Should return a PareteArchive with some evaluations (even all-rejected is fine)
    assert result is not None
    assert hasattr(result, "entries")


def test_scott_russell_dispatch_does_not_raise(tmp_path: Path) -> None:
    """run_search_for_family('scott_russell', ...) must not raise ValueError."""
    from flexure_designer_gen3.scott_russell_v0 import scott_russell_v0_spec
    from flexure_designer_gen3.search import run_search_for_family

    spec = scott_russell_v0_spec()
    # Must not raise — pre-fix this raised ValueError: unknown family 'scott_russell'
    result = run_search_for_family(
        spec,
        "scott_russell",
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=tmp_path,
    )
    assert result is not None
    assert hasattr(result, "entries")


def test_composite_family_ids_matches_architecture_registry() -> None:
    """_COMPOSITE_FAMILY_IDS in search.py == COMPOSITE_FAMILIES in architecture.py."""
    from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES
    from flexure_designer_gen3.search import _COMPOSITE_FAMILY_IDS

    assert _COMPOSITE_FAMILY_IDS == frozenset(COMPOSITE_FAMILIES), (
        f"_COMPOSITE_FAMILY_IDS={_COMPOSITE_FAMILY_IDS!r} does not match "
        f"COMPOSITE_FAMILIES={frozenset(COMPOSITE_FAMILIES)!r}"
    )
