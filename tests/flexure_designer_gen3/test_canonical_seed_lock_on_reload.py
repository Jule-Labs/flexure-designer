"""Regression test for Day 98 retroactive review P1-C.

Pre-Day-98 canonical seed archives have genome_active_params: null on
parallel_blade flexures (the field was not written when those archives were
created). After the P1-C fix, _load_architecture_candidate must re-apply the
factory's canonical lock policy when it encounters a null value, so that
reloaded seeds carry the same genome_active_params=() lock as freshly-spawned
candidates.

The test loads the WLI v0 lever_then_lever cand_0007 archive from disk (which
has null on both stage_b_coupler and mount_anchor) and asserts that the
resulting ArchitectureCandidate has genome_active_params=() on both edges.
"""
from __future__ import annotations

from pathlib import Path

import pytest

# Locate the canonical seed archive relative to the repo root.
_REPO_ROOT = Path(__file__).parent.parent.parent
_ARCH_JSON = (
    _REPO_ROOT
    / "runs_gen3"
    / "wli_v0"
    / "20260509T203308Z"
    / "candidates"
    / "lever_then_lever_cand_0007"
    / "architecture.json"
)


@pytest.mark.skipif(
    not _ARCH_JSON.exists(),
    reason=(
        "Canonical seed archive not present at expected path "
        f"({_ARCH_JSON}); skipping P1-C reload regression test."
    ),
)
def test_canonical_seed_cand_0007_reload_preserves_genome_active_params_lock():
    """After P1-C fix: loading cand_0007 from its on-disk null archive must
    produce genome_active_params=() on stage_b_coupler and mount_anchor.

    Pre-fix: gap_raw=None → gap=None → lock silently lost.
    Post-fix: gap_raw=None → gap=() via get_canonical_genome_active_params.
    """
    from flexure_designer_gen3.search import _load_architecture_candidate

    candidate = _load_architecture_candidate(_ARCH_JSON)

    flexure_by_name = {f.name: f for f in candidate.flexures}

    # stage_b_coupler: rigid parallel_blade coupler — must be locked
    assert "stage_b_coupler" in flexure_by_name, (
        f"Expected 'stage_b_coupler' flexure; got names: "
        f"{list(flexure_by_name.keys())}"
    )
    assert flexure_by_name["stage_b_coupler"].genome_active_params == (), (
        "P1-C regression: stage_b_coupler.genome_active_params must be () "
        "after reload (was None in the pre-fix archive); "
        f"got: {flexure_by_name['stage_b_coupler'].genome_active_params!r}"
    )

    # mount_anchor: rigid parallel_blade coupler — must be locked
    assert "mount_anchor" in flexure_by_name, (
        f"Expected 'mount_anchor' flexure; got names: "
        f"{list(flexure_by_name.keys())}"
    )
    assert flexure_by_name["mount_anchor"].genome_active_params == (), (
        "P1-C regression: mount_anchor.genome_active_params must be () "
        "after reload (was None in the pre-fix archive); "
        f"got: {flexure_by_name['mount_anchor'].genome_active_params!r}"
    )

    # Confirm the family_id is what we expect
    assert candidate.family_id == "lever_then_lever", (
        f"Expected family_id='lever_then_lever'; got {candidate.family_id!r}"
    )
