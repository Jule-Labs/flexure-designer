"""Tests for Gen 3 genome encode/decode roundtrip (Task 15).

Note on unflatten_genome_for_pymoo: it intentionally returns an INCOMPLETE
bundle (empty bodies + flexure_skeleton). Task 16 keeps the original bundle
alongside so full reconstruction is possible. The roundtrip test here only
verifies that family_id and parameter_values survive the flat numpy trip —
it does NOT call decode_genome on the incomplete bundle.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.families import build_composite_candidate
from flexure_designer_gen3.search import (
    GenomeBundle,
    decode_genome,
    encode_genome,
    flatten_genome_for_pymoo,
    unflatten_genome_for_pymoo,
)


def test_genome_roundtrip():
    candidate = build_composite_candidate("lever_then_compound")
    bundle = encode_genome(candidate)

    # --- encode -> flatten -> unflatten (incomplete bundle) ---
    flat = flatten_genome_for_pymoo(bundle)
    restored = unflatten_genome_for_pymoo(flat, bundle.family_id, bundle.parameter_keys)

    # The restored bundle is incomplete (no bodies/skeleton), but family_id
    # and parameter_values must survive intact.
    assert restored.family_id == candidate.family_id
    assert len(restored.parameter_values) == len(bundle.parameter_values)

    # --- full roundtrip via the original bundle's skeleton ---
    # Reconstruct a complete bundle by patching restored values into original.
    full_bundle = GenomeBundle(
        family_id=restored.family_id,
        parameter_keys=restored.parameter_keys,
        parameter_values=restored.parameter_values,
        bodies=bundle.bodies,
        flexure_skeleton=bundle.flexure_skeleton,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
    )
    decoded = decode_genome(full_bundle)
    assert decoded.family_id == candidate.family_id
    assert len(decoded.flexures) == len(candidate.flexures)


def test_run_search_for_family_produces_population():
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    archive = run_search_for_family(
        spec=spec,
        family_id="compound_only",
        pop_size=4,
        n_gen=2,
        seed=42,
    )
    assert len(archive.entries) >= 1
    families = {e.family_id for e in archive.entries}
    assert "compound_only" in families


def test_archive_persists_reconstructable_candidate(tmp_path):
    """The best archive entry must be re-loadable into an ArchitectureCandidate."""
    import json
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    arch = run_search_for_family(
        spec=wli_v0_spec(),
        family_id="lever_then_compound",
        pop_size=4, n_gen=2, seed=42,
        run_dir=tmp_path,
    )
    linear_evals = [e for e in arch.entries if e.verdict.value == "LINEAR_EVALUATED"]
    assert len(linear_evals) >= 1, "expected at least one LINEAR_EVALUATED entry"
    best = linear_evals[0]
    assert best.candidate_dir, f"candidate_dir empty for {best.candidate_id}"
    arch_path = tmp_path / best.candidate_dir / "architecture.json"
    assert arch_path.exists(), f"architecture.json missing at {arch_path}"
    payload = json.loads(arch_path.read_text())
    assert payload["family_id"] == best.family_id
    assert "bodies" in payload
    assert "flexures" in payload
    assert len(payload["flexures"]) >= 1
    # Each flexure has a params dict — the genome is preserved
    for edge in payload["flexures"]:
        assert "params" in edge
        assert isinstance(edge["params"], dict)


def test_polish_top_n_updates_archive_in_place(tmp_path):
    """polish_top_n should:
    1. Re-evaluate the top N Pareto-front candidates with polish.
    2. Update their archive entries' composite_objectives + raw_metrics + verdict.
    3. Leave non-Pareto-front entries unchanged.
    """
    from flexure_designer_gen3.search import polish_top_n, run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    spec = wli_v0_spec()
    arch = run_search_for_family(
        spec=spec, family_id="lever_then_compound",
        pop_size=4, n_gen=2, seed=42, run_dir=tmp_path,
    )
    pre_pareto_kqs = sorted(set(round(e.composite_objectives.get("kinematic_quality", 1e9), 3) for e in arch.entries if e.verdict.value == "LINEAR_EVALUATED"))
    arch = polish_top_n(arch, spec=spec, n=2, n_iters_per_stage=2, max_stage=1, seed=42)
    # At least one entry must have been polished (accepted or rejected)
    polish_verdicts = {"POLISH_FAIL", "ARCHITECTURAL_PASS", "POLISH_REJECTED"}
    polished_verdicts = {e.verdict.value for e in arch.entries if e.verdict.value in polish_verdicts}
    assert polished_verdicts, f"no polish verdicts found in {[e.verdict.value for e in arch.entries]}"
    # Polished or rejected candidates have polished_* or polish_rejected_* keys
    polished_entries = [
        e for e in arch.entries
        if any(k.startswith("polished_") or k.startswith("polish_rejected_") for k in e.raw_metrics.keys())
    ]
    assert len(polished_entries) >= 1, "no polished entries found"
    for e in polished_entries:
        has_accepted = "polished_kinematic_quality" in e.raw_metrics
        has_rejected = "polish_rejected_kinematic_quality" in e.raw_metrics
        assert has_accepted or has_rejected, f"entry {e.candidate_id} missing polish keys"


def test_polish_top_n_handles_empty_archive():
    """polish_top_n on empty archive returns unchanged; doesn't crash."""
    from pathlib import Path

    from flexure_designer_gen3.archive import PareteArchive
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    empty_arch = PareteArchive(run_dir=Path("/tmp"), entries=[])
    result = polish_top_n(empty_arch, spec=wli_v0_spec(), n=5)
    assert len(result.entries) == 0


# ---------------------------------------------------------------------------
# Helpers shared by polish acceptance/rejection tests
# ---------------------------------------------------------------------------

def _make_archive_with_entry(tmp_path, spec, candidate, raw_metrics, composite_objectives):
    """Write architecture.json and return (archive, entry) with one LINEAR_EVALUATED entry."""
    import json
    from dataclasses import asdict
    from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict

    cid = "test_cand_0000"
    cand_dir_rel = f"candidates/{cid}"
    cand_dir = tmp_path / cand_dir_rel
    cand_dir.mkdir(parents=True, exist_ok=True)

    from flexure_designer_gen3.compiler import compile_candidate
    compiled = compile_candidate(spec, candidate)

    arch_payload = {
        "family_id": candidate.family_id,
        "bodies": [asdict(b) for b in candidate.bodies],
        "flexures": [asdict(f) for f in candidate.flexures],
        "symmetry": candidate.symmetry,
        "global_params": dict(candidate.global_params),
        "compiler_metadata": dict(compiled.metadata),
    }
    (cand_dir / "architecture.json").write_text(json.dumps(arch_payload, indent=2))

    entry = ArchiveEntry(
        candidate_id=cid,
        family_id=candidate.family_id,
        verdict=Verdict.LINEAR_EVALUATED,
        composite_objectives=composite_objectives,
        raw_metrics=raw_metrics,
        reason="linear FEA evaluated; not yet architecture-thresholded",
        candidate_dir=cand_dir_rel,
    )
    archive = PareteArchive(run_dir=tmp_path, entries=[entry])
    return archive, entry


def test_polish_top_n_rejects_polish_that_worsens_transform(tmp_path):
    """polish_top_n must NOT accept a polished result if kq worsened AND transform_violation worsened.

    This is the load-bearing regression test for the reviewer's P1 fix.
    """
    import math
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    # Pre-polish: good ratio close to 100:1 → low violation
    # tolerance_pct=20 → tol=0.2; achieved=105 → |105-100|/100 - 0.2 = 0.05 - 0.2 = 0 (clipped)
    # Use achieved=200 → |200-100|/100 - 0.2 = 1.0 - 0.2 = 0.8 (bad but it's the "pre" baseline)
    # Actually, we want PRE to be good (low violation) so use achieved=100 → 0 violation
    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,  # perfect ratio → 0 violation
    }
    pre_composite = {
        "kinematic_quality": 0.5,
        "structural_risk": 0.1,
        "cost_compactness": 0.4,
    }

    archive, entry = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    # Mock polish result: output stroke 10x larger but ratio inverted to ~0.55
    # → post_transform_violation >> pre_transform_violation
    # → kq also worse (higher)
    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.070,      # stroke jumped 7x (good for stroke, bad for ratio)
        "input_y_mean": 0.038,       # input moved much less → ratio ~0.55:1 (inverted)
        "output_x_mean": 0.001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        # _add_transform_ratios will compute: abs(input/output) = abs(0.038/0.070) = 0.54
        # → violation = |0.54 - 100| / 100 - 0.2 = 0.9946 >> 0
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 5.0,
        "stage_history": [],
    }

    with patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    # Verdict must be POLISH_REJECTED (not upgraded to POLISH_FAIL / ARCHITECTURAL_PASS)
    assert updated.verdict == Verdict.POLISH_REJECTED, (
        f"expected POLISH_REJECTED, got {updated.verdict}"
    )
    # Composite objectives must be unchanged
    assert updated.composite_objectives["kinematic_quality"] == pytest.approx(0.5)
    # polish_rejected_* keys must be present
    assert "polish_rejected_kinematic_quality" in updated.raw_metrics
    assert "polish_rejected_output_y_mean" in updated.raw_metrics
    assert "polish_rejected_reason" in updated.raw_metrics
    # polished_density.npy must still be written
    assert (tmp_path / entry.candidate_dir / "polished_density.npy").exists()


def test_polish_top_n_accepts_polish_that_improves_kq_and_keeps_transform(tmp_path):
    """If polish improves kq and other composites stay within eps, entry must be accepted.

    Uses patched score_composite_objectives to guarantee deterministic composite scores
    under Option 3 (Pareto-progress rule): kq improves, others identical to pre-polish.
    """
    from unittest.mock import patch

    import numpy as np
    import pytest

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,  # bad pre-polish score
        "structural_risk": 0.1,
        "cost_compactness": 0.4,
    }

    archive, entry = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.00005,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.38,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.1,
        "stage_history": [],
    }
    # Patch scores: kq improves (2.0 → 1.5), others identical to pre-polish.
    # Under Option 3: improved=[kinematic_quality], worsened=[] → accepted.
    improved_scores = {"kinematic_quality": 1.5, "structural_risk": 0.1, "cost_compactness": 0.4}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=improved_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    # Must be accepted: verdict upgraded to POLISH_FAIL or ARCHITECTURAL_PASS
    assert updated.verdict in (Verdict.POLISH_FAIL, Verdict.ARCHITECTURAL_PASS), (
        f"expected POLISH_FAIL or ARCHITECTURAL_PASS, got {updated.verdict}"
    )
    # Composite objectives must be replaced with polished scores
    assert "polished_kinematic_quality" in updated.raw_metrics
    assert "polish_rejected_kinematic_quality" not in updated.raw_metrics


def test_polish_top_n_rejects_when_kq_worse_even_if_transform_unchanged(tmp_path):
    """Under Option 3: if all composites worsen, reject even if transform_violation is unchanged."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 1.5,
        "structural_risk": 0.1,
        "cost_compactness": 0.4,
    }

    archive, entry = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    # Polish result: same ratio (transform unchanged) but scoring yields worse composites.
    # Mock score_composite_objectives to return worse values for all 3 composites.
    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.009,
        "input_y_mean": 0.9,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.41,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.5,
        "stage_history": [],
    }
    worse_scores = {"kinematic_quality": 2.0, "structural_risk": 0.15, "cost_compactness": 0.45}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=worse_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    # Option 3: all composites worsened beyond eps → POLISH_REJECTED
    assert updated.verdict == Verdict.POLISH_REJECTED, (
        f"expected POLISH_REJECTED, got {updated.verdict}"
    )
    # Composite objectives must be unchanged (pre-polish values preserved)
    assert updated.composite_objectives["kinematic_quality"] == pytest.approx(1.5)
    # polish_rejected_* keys must be present
    assert "polish_rejected_kinematic_quality" in updated.raw_metrics
    assert "polished_kinematic_quality" not in updated.raw_metrics
    # Rejection reason must report composite worsening (not old "kq did not improve")
    reason = updated.raw_metrics.get("polish_rejected_reason", "")
    assert "composite(s) worsened beyond tolerance" in reason, (
        f"expected 'composite(s) worsened beyond tolerance' in rejection reason, got: {reason!r}"
    )


def test_polish_top_n_rejects_when_kq_improves_but_transform_worsens(tmp_path):
    """Regression: transform guard must reject when kq improves but transform_violation worsens."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    # Pre-polish: good 100:1 ratio → zero transform violation
    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 1.5,
        "structural_risk": 0.1,
        "cost_compactness": 0.4,
    }

    archive, entry = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    # Polish result: kq improves (1.5 → 1.0) but ratio inverted → transform violation worsens
    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.038,
        "input_y_mean": 0.038,
        "output_x_mean": 0.00001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.38,
        # ratio ~1:1, transform violation = |1-100|/100 - 0.2 = 0.79 >> 0
        "transform_input_to_output_ratio": 1.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.1,
        "stage_history": [],
    }
    # Mock score to return improved kq (1.0 < 1.5) so kq_improved=True
    improved_scores = {"kinematic_quality": 1.0, "structural_risk": 0.08, "cost_compactness": 0.35}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=improved_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    # Option 3 transform guard: transform worsened → POLISH_REJECTED even though kq improved
    assert updated.verdict == Verdict.POLISH_REJECTED, (
        f"expected POLISH_REJECTED, got {updated.verdict}"
    )
    # Archive composite_objectives must remain pre-polish values
    assert updated.composite_objectives["kinematic_quality"] == pytest.approx(1.5)
    assert "polish_rejected_kinematic_quality" in updated.raw_metrics
    assert "polished_kinematic_quality" not in updated.raw_metrics
    # Rejection reason must report transform worsening
    reason = updated.raw_metrics.get("polish_rejected_reason", "")
    assert "transform_violation worsened" in reason, (
        f"expected 'transform_violation worsened' in rejection reason, got: {reason!r}"
    )


def test_polish_rejected_counts_in_reached_polish(tmp_path):
    """Gate 1 check 4 must count POLISH_REJECTED entries in reached_polish."""
    import importlib.util
    import json
    from pathlib import Path

    # Build a minimal fake run dir with 3 POLISH_REJECTED + 50 REJECTED_TRIAGE entries
    entries = [
        {
            "candidate_id": f"fam_cand_{i:04d}",
            "family_id": "lever_then_compound",
            "verdict": "POLISH_REJECTED",
            "composite_objectives": {"kinematic_quality": 2.0, "structural_risk": 0.5, "cost_compactness": 0.4},
            "raw_metrics": {"polish_rejected_kinematic_quality": 1.8},
            "reason": "linear FEA; polish rejected: kq did not improve and/or transform worsened",
            "candidate_dir": f"candidates/fam_cand_{i:04d}",
        }
        for i in range(3)
    ] + [
        {
            "candidate_id": f"fam2_cand_{i:04d}",
            "family_id": "compound_only",
            "verdict": "REJECTED_TRIAGE",
            "composite_objectives": {"kinematic_quality": 1e9, "structural_risk": 1e9, "cost_compactness": 1e9},
            "raw_metrics": {"compat_path_product": 1.5, "compat_threshold": 10.0, "compat_target_ratio": 100.0},
            "reason": "architecture/spec incompatible",
            "candidate_dir": "",
        }
        for i in range(50)
    ]

    (tmp_path / "archive.json").write_text(json.dumps({"run_dir": str(tmp_path), "entries": entries}))
    (tmp_path / "config.json").write_text(json.dumps({"families": ["lever_then_compound", "compound_only", "stacked_compound"]}))
    (tmp_path / "topology_observation.json").write_text(json.dumps({"candidates": []}))

    # Load the gate1 evaluator module directly from scripts/
    # __file__ = tests/flexure_designer_gen3/test_search.py → parents[2] = project root
    scripts_dir = Path(__file__).parents[2] / "scripts"
    gate1_spec = importlib.util.spec_from_file_location(
        "gate1_evaluate_gen3_wli_v0", scripts_dir / "gate1_evaluate_gen3_wli_v0.py"
    )
    gate1 = importlib.util.module_from_spec(gate1_spec)
    gate1_spec.loader.exec_module(gate1)

    result = gate1.evaluate(tmp_path)
    assert result["summary"]["reached_polish"] >= 1, (
        f"reached_polish={result['summary']['reached_polish']} but expected >= 1"
    )
    assert result["checks"]["4_reached_polish_3"] is True, (
        f"Gate 1 check 4 failed: {result['checks']}"
    )


# ---------------------------------------------------------------------------
# Option 3 (v1 #22, Q33) specifics
# ---------------------------------------------------------------------------

def test_polish_top_n_accepts_when_one_composite_improves_others_within_tolerance(tmp_path):
    """Option 3: accept when kq improves and others stay within their eps."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,
        "structural_risk": 0.5,
        "cost_compactness": 0.4,
    }

    archive, _ = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.1,
        "stage_history": [],
    }
    # kq: 2.0 → 1.5 (improves beyond eps=max(1e-4, 0.01*max(2.0,1.0))=0.02; delta=0.5 >> 0.02)
    # structural_risk: 0.5 → 0.5 (identical; within eps=max(1e-4, 0.01*max(0.5,0.1))=0.005)
    # cost_compactness: 0.4 → 0.4005 (within eps=max(1e-4, 0.01*max(0.4,0.1))=0.004)
    post_scores = {"kinematic_quality": 1.5, "structural_risk": 0.5, "cost_compactness": 0.4005}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=post_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    assert updated.verdict in (Verdict.POLISH_FAIL, Verdict.ARCHITECTURAL_PASS), (
        f"expected accept (POLISH_FAIL or ARCHITECTURAL_PASS), got {updated.verdict}"
    )
    reason = updated.raw_metrics.get("polish_accept_decision_reason", "")
    assert "Pareto-progress accepted" in reason, (
        f"expected 'Pareto-progress accepted' in reason, got: {reason!r}"
    )
    assert "kinematic_quality" in reason, (
        f"expected 'kinematic_quality' in improved list within reason, got: {reason!r}"
    )


def test_polish_top_n_rejects_pareto_equal_polish(tmp_path):
    """Option 3: reject when all composites stay within eps (no improvement, no worsening)."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,
        "structural_risk": 0.5,
        "cost_compactness": 0.4,
    }

    archive, _ = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.5,
        "stage_history": [],
    }
    # All composites identical to pre-polish → no improvement, no worsening → Pareto-equal
    equal_scores = {"kinematic_quality": 2.0, "structural_risk": 0.5, "cost_compactness": 0.4}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=equal_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    assert updated.verdict == Verdict.POLISH_REJECTED, (
        f"expected POLISH_REJECTED, got {updated.verdict}"
    )
    reason = updated.raw_metrics.get("polish_rejected_reason", "")
    assert "Pareto-equal polish" in reason, (
        f"expected 'Pareto-equal polish' in rejection reason, got: {reason!r}"
    )


def test_polish_top_n_rejects_when_one_composite_worsens_beyond_tolerance(tmp_path):
    """Option 3: reject when kq improves but cost_compactness worsens beyond its eps."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,
        "structural_risk": 0.5,
        "cost_compactness": 0.4,
    }

    archive, _ = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.1,
        "stage_history": [],
    }
    # kq improves significantly (2.0 → 1.5), but cost_compactness worsens far beyond eps:
    # eps = max(1e-4, 0.01 * max(0.4, 0.1)) = 0.004; 0.5 > 0.4 + 0.004 = 0.404 → worsened
    worsened_scores = {"kinematic_quality": 1.5, "structural_risk": 0.5, "cost_compactness": 0.5}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=worsened_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    updated = result.entries[0]
    assert updated.verdict == Verdict.POLISH_REJECTED, (
        f"expected POLISH_REJECTED, got {updated.verdict}"
    )
    reason = updated.raw_metrics.get("polish_rejected_reason", "")
    assert "composite(s) worsened beyond tolerance" in reason, (
        f"expected 'composite(s) worsened beyond tolerance' in rejection reason, got: {reason!r}"
    )
    assert "cost_compactness" in reason, (
        f"expected 'cost_compactness' in worsened list within rejection reason, got: {reason!r}"
    )


def test_polish_top_n_records_decision_diagnostics(tmp_path):
    """Option 3: all diagnostic keys must appear in raw_metrics after any polish attempt."""
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,
        "structural_risk": 0.5,
        "cost_compactness": 0.4,
    }

    archive, _ = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.5,
        "stage_history": [],
    }
    # Use a rejection case (Pareto-equal) so verdict is POLISH_REJECTED — diagnostics still written
    equal_scores = {"kinematic_quality": 2.0, "structural_risk": 0.5, "cost_compactness": 0.4}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=equal_scores),
    ):
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)

    raw = result.entries[0].raw_metrics
    # Per-composite diagnostic keys
    for obj in ("kinematic_quality", "structural_risk", "cost_compactness"):
        assert f"polish_accept_pre_{obj}" in raw, f"missing polish_accept_pre_{obj}"
        assert f"polish_accept_post_{obj}" in raw, f"missing polish_accept_post_{obj}"
        assert f"polish_accept_eps_{obj}" in raw, f"missing polish_accept_eps_{obj}"
    # Transform violation diagnostic keys
    assert "polish_accept_pre_transform_violation" in raw
    assert "polish_accept_post_transform_violation" in raw
    assert "polish_accept_transform_eps" in raw
    # List diagnostics
    assert "polish_accept_improved_objectives" in raw
    assert "polish_accept_worsened_objectives" in raw


def test_polish_top_n_respects_kinematic_quality_pass_threshold(tmp_path):
    """kinematic_quality_pass_threshold parameter controls verdict upgrade threshold.

    When polish is accepted:
    - kq < threshold -> ARCHITECTURAL_PASS
    - kq >= threshold -> POLISH_FAIL
    """
    from unittest.mock import patch

    import numpy as np

    from flexure_designer_gen3.archive import Verdict
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import polish_top_n
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("compound_only")

    pre_raw_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.0001,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.4,
        "transform_input_to_output_ratio": 100.0,
    }
    pre_composite = {
        "kinematic_quality": 2.0,
        "structural_risk": 0.1,
        "cost_compactness": 0.4,
    }

    archive, _entry = _make_archive_with_entry(
        tmp_path, spec, candidate, pre_raw_metrics, pre_composite
    )

    polish_rho = np.zeros((80, 80))
    post_metrics = {
        "output_y_mean": 0.010,
        "input_y_mean": 1.0,
        "output_x_mean": 0.00005,
        "output_tilt_to_stroke_ratio_rms": 0.0,
        "active_physical_volume_fraction": 0.38,
        "transform_input_to_output_ratio": 100.0,
    }
    mock_polish_result = {
        "rho": polish_rho,
        "metrics": post_metrics,
        "loss": 0.1,
        "stage_history": [],
    }
    # Polish improves kq to 0.8 (below default threshold 1.0)
    improved_scores = {"kinematic_quality": 0.8, "structural_risk": 0.1, "cost_compactness": 0.4}

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=improved_scores),
    ):
        # Test with default threshold=1.0: kq=0.8 < 1.0 -> ARCHITECTURAL_PASS
        result = polish_top_n(archive, spec=spec, n=1, n_iters_per_stage=1, max_stage=1, seed=42)
        assert result.entries[0].verdict == Verdict.ARCHITECTURAL_PASS

    # Re-run with custom threshold=0.5: kq=0.8 >= 0.5 -> POLISH_FAIL
    # Reset archive to original state
    archive.entries[0] = archive.entries[0].__class__(
        candidate_id=archive.entries[0].candidate_id,
        family_id=archive.entries[0].family_id,
        verdict=Verdict.LINEAR_EVALUATED,
        composite_objectives=pre_composite,
        raw_metrics=dict(pre_raw_metrics),
        reason="reset for second test",
        candidate_dir=archive.entries[0].candidate_dir,
    )

    with (
        patch("flexure_designer_gen3.polish.polish_candidate", return_value=mock_polish_result),
        patch("flexure_designer_gen3.evaluate.score_composite_objectives", return_value=improved_scores),
    ):
        result = polish_top_n(
            archive,
            spec=spec,
            n=1,
            n_iters_per_stage=1,
            max_stage=1,
            seed=42,
            kinematic_quality_pass_threshold=0.5,
        )
        assert result.entries[0].verdict == Verdict.POLISH_FAIL
