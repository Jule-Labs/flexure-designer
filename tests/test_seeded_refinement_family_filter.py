"""Q41(c) — seeded-refinement family-filter functionality tests.

Tests for the --seeded-refinement-family-filter flag in run_gen3_wli_v0.py.
When set, only candidates from the specified family_id are loaded as seeds;
all other families are ignored.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


# Import the function under test
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
from run_gen3_wli_v0 import _load_seeded_populations_from_archive


def test_seeded_refinement_family_filter_lever_only():
    """Test: when family_filter='lever_then_lever', only lever candidates load."""
    with TemporaryDirectory() as tmpdir:
        archive_path = Path(tmpdir)
        archive_path.mkdir(exist_ok=True)

        # Create a synthetic finite_stroke_rerank.json with mixed families
        rerank_data = {
            "ranked": [
                {
                    "candidate_id": "cand_lever_0001",
                    "family": "lever_then_lever",
                    "closeness": 0.15,
                    "signed_ratio": 84.73,
                },
                {
                    "candidate_id": "cand_compound_0001",
                    "family": "lever_then_compound",
                    "closeness": 0.45,
                    "signed_ratio": 55.55,
                },
                {
                    "candidate_id": "cand_lever_0002",
                    "family": "lever_then_lever",
                    "closeness": 0.18,
                    "signed_ratio": 80.0,
                },
            ]
        }

        rerank_json = archive_path / "finite_stroke_rerank.json"
        rerank_json.write_text(json.dumps(rerank_data))

        # Mock the spec and compile/encode functions to avoid loading
        # the real flexure designer machinery
        # For this test, we just verify manifest structure.
        # (The actual encoding would require valid architecture.json files,
        #  which we skip to avoid heavy fixture setup.)

        # Since the function tries to load architecture.json for each candidate,
        # and we haven't created those files, all candidates will be skipped.
        # The key test is that the manifest records ONLY lever_then_lever entries.

        result_dict, manifest = _load_seeded_populations_from_archive(
            archive_path=archive_path,
            spec=None,  # Not used in the filtering logic
            pop_size=12,
            pop_multiplier=0.5,
            noise_pct=3.0,
            family_filter="lever_then_lever",
        )

        # Verify manifest structure
        assert manifest["family_filter"] == "lever_then_lever"

        # Verify per_family only contains lever_then_lever
        # (entries may be all skipped due to missing architecture.json,
        #  but the family key should be present if there were any matching entries)
        families_in_manifest = list(manifest["per_family"].keys())

        # The manifest should either:
        # 1. Have 'lever_then_lever' key with some skipped entries, OR
        # 2. Be empty if all lever entries were skipped
        # But it should NEVER have 'lever_then_compound' since we filtered it out.
        for fam in families_in_manifest:
            assert fam == "lever_then_lever", (
                f"family_filter=lever_then_lever should not load family '{fam}'"
            )

        # Verify compound entries are not in the manifest at all
        assert "lever_then_compound" not in manifest["per_family"]


def test_seeded_refinement_no_filter_records_none():
    """Test: when family_filter=None, manifest records family_filter: null."""
    with TemporaryDirectory() as tmpdir:
        archive_path = Path(tmpdir)

        rerank_data = {
            "ranked": [
                {
                    "candidate_id": "cand_0001",
                    "family": "lever_then_lever",
                    "closeness": 0.15,
                }
            ]
        }

        rerank_json = archive_path / "finite_stroke_rerank.json"
        rerank_json.write_text(json.dumps(rerank_data))

        result_dict, manifest = _load_seeded_populations_from_archive(
            archive_path=archive_path,
            spec=None,
            pop_size=12,
            pop_multiplier=0.5,
            noise_pct=3.0,
            family_filter=None,
        )

        assert manifest["family_filter"] is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
