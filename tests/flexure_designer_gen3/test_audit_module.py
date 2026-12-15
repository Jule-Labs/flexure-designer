"""Tests for the extracted audit module (Day 95 Step 1).

Verifies that _audit_candidate is importable from flexure_designer_gen3.audit
and produces the expected output shape on a canonical production seed.
"""
from __future__ import annotations

import pytest


def test_audit_module_is_importable():
    """_audit_candidate must be importable from the new module and callable."""
    from flexure_designer_gen3.audit import _audit_candidate
    assert callable(_audit_candidate)


@pytest.mark.slow
def test_audit_extracts_match_script():
    """_audit_candidate called on the x-stroke production seed returns a dict
    with all expected keys and correct types.

    Uses parallel_guide x-stroke production seed (parallel_guide_cand_0030)
    from the Day 93 archive. Cheapest available production seed to audit
    (n_seg=8 vs n_seg=16 for lever_then_lever seeds).
    """
    from flexure_designer_gen3.audit import _audit_candidate
    from flexure_designer_gen3.canonical_seed_pool import production_seeds

    seeds = production_seeds("parallel_guide")
    assert len(seeds) >= 1, "Expected at least one parallel_guide production seed"

    # Use the x-stroke seed (parallel_guide_cand_0030) — Day 93 promotion.
    # It's last in the tuple; pick the one with x-stroke provenance.
    x_seed = None
    for s in seeds:
        if "x" in s.candidate_id or "x" in str(s.archive_path):
            x_seed = s
            break
    if x_seed is None:
        # Fallback: use the first production seed (y-stroke)
        x_seed = seeds[0]

    archive_dir = x_seed.archive_path
    candidate_id = x_seed.candidate_id

    if not archive_dir.exists():
        pytest.skip(f"Archive dir not found: {archive_dir}")

    from flexure_designer_gen3.spec import spec_from_json
    spec_path = archive_dir / "problem_spec.json"
    if not spec_path.exists():
        pytest.skip(f"problem_spec.json not found in {archive_dir}")

    spec = spec_from_json(spec_path.read_text())
    result = _audit_candidate(spec, archive_dir, candidate_id)

    # Must be a dict with no error key
    assert isinstance(result, dict), f"Expected dict, got {type(result)}"
    assert "error" not in result, f"Audit returned error: {result.get('error')}"

    # Required keys per spec §Day 95 Deliverable 1
    required_keys = [
        "candidate_id",
        "refined_signed_ratio",
        "refined_max_bending_stress_proxy_mpa",
        "refined_max_axial_stress_proxy_mpa",
        "refined_max_combined_stress_proxy_mpa",
        "all_3_gates_clear",
        "audit_n_seg_used",
        "convergence_verdict",
        "refined_sign_ok",
        "refined_in_band_0p5_2p0",
        "stress_gate_clear",
    ]
    for key in required_keys:
        assert key in result, f"Missing key: {key}"

    # Type checks
    assert isinstance(result["all_3_gates_clear"], bool)
    assert isinstance(result["audit_n_seg_used"], int)
    assert isinstance(result["refined_max_bending_stress_proxy_mpa"], float)
    assert isinstance(result["refined_max_axial_stress_proxy_mpa"], float)
    assert isinstance(result["refined_max_combined_stress_proxy_mpa"], float)
    assert result["candidate_id"] == candidate_id

    # Sanity: production seed should clear all gates
    assert result["all_3_gates_clear"] is True, (
        f"Production seed {candidate_id} failed gates: "
        f"sign_ok={result.get('refined_sign_ok')} "
        f"in_band={result.get('refined_in_band_0p5_2p0')} "
        f"stress_ok={result.get('stress_gate_clear')} "
        f"combined={result.get('refined_max_combined_stress_proxy_mpa')}"
    )
