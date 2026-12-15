"""Q41(c) — Seeded local refinement skeleton tests.

These tests cover the _MultiSeededFloatSampling class (unit-testable standalone)
and a skip-marked smoke test for the full seeded search path.

The smoke test is skip-marked until the skeleton is validated for production.
The sampler unit tests are NOT skipped — they verify the shape contract and
noise arithmetic which are load-bearing invariants.
"""
from __future__ import annotations

import numpy as np
import pytest


# ---------------------------------------------------------------------------
# Minimal mock problem for sampler tests (avoids pymoo Problem overhead)
# ---------------------------------------------------------------------------


class _MockProblem:
    """Minimal stand-in for a pymoo Problem so sampler._do can call bounds()."""

    def __init__(self, xl: np.ndarray, xu: np.ndarray):
        self._xl = xl
        self._xu = xu

    def bounds(self):
        return self._xl, self._xu


# ---------------------------------------------------------------------------
# Test 1 — _MultiSeededFloatSampling shape contract
# ---------------------------------------------------------------------------


def test_multi_seeded_sampling_shape():
    """Output shape must be (n_samples, n_var); all values in [xl, xu]."""
    from flexure_designer_gen3.search import _MultiSeededFloatSampling

    rng = np.random.default_rng(0)
    xl = np.array([0.0, 10.0, 5.0, 1.0])
    xu = np.array([1.0, 50.0, 20.0, 10.0])
    k = 2
    n_var = 4
    seed_matrix = np.array([
        [0.5, 20.0, 10.0, 5.0],
        [0.8, 35.0, 15.0, 7.0],
    ])

    sampler = _MultiSeededFloatSampling(seed_matrix, noise_pct=10.0, rng=rng)
    problem = _MockProblem(xl, xu)
    X = sampler._do(problem, n_samples=6)

    assert X.shape == (6, n_var), f"Expected (6, {n_var}), got {X.shape}"
    assert np.all(X >= xl), "Some values below xl"
    assert np.all(X <= xu), "Some values above xu"


# ---------------------------------------------------------------------------
# Test 2 — zero noise produces exact copies of seeds (after clip+shuffle)
# ---------------------------------------------------------------------------


def test_multi_seeded_sampling_zero_noise():
    """With noise_pct=0, every row must equal one of the K seed rows."""
    from flexure_designer_gen3.search import _MultiSeededFloatSampling

    rng = np.random.default_rng(1)
    xl = np.zeros(3)
    xu = np.ones(3) * 100.0
    seed_matrix = np.array([
        [10.0, 20.0, 30.0],
        [40.0, 50.0, 60.0],
    ])

    sampler = _MultiSeededFloatSampling(seed_matrix, noise_pct=0.0, rng=rng)
    problem = _MockProblem(xl, xu)
    X = sampler._do(problem, n_samples=6)

    seed_set = {tuple(row) for row in seed_matrix}
    for row in X:
        assert tuple(row) in seed_set, (
            f"Row {row} is not an exact copy of any seed; "
            "noise_pct=0.0 should produce exact copies only."
        )


# ---------------------------------------------------------------------------
# Test 3 — shape mismatch raises ValueError (loud-failure contract)
# ---------------------------------------------------------------------------


def test_multi_seeded_sampling_shape_mismatch_raises():
    """Seed matrix n_var mismatch must raise ValueError, not silently ignore."""
    from flexure_designer_gen3.search import _MultiSeededFloatSampling

    rng = np.random.default_rng(2)
    xl = np.zeros(5)
    xu = np.ones(5) * 10.0
    seed_matrix = np.ones((2, 3))  # wrong n_var

    sampler = _MultiSeededFloatSampling(seed_matrix, noise_pct=10.0, rng=rng)
    problem = _MockProblem(xl, xu)

    with pytest.raises(ValueError, match="seed_matrix has 3 variables but problem has 5"):
        sampler._do(problem, n_samples=4)


# ---------------------------------------------------------------------------
# Test 4 — smoke: seeded search end-to-end (SKIP-MARKED)
# ---------------------------------------------------------------------------


@pytest.mark.skip(reason="Q41(c) skeleton — not yet validated for production")
def test_q41c_seeded_search_smoke(tmp_path):
    """With a synthetic 2-row seed matrix and pop=4/n_gen=2, search must
    run without crashing and produce a non-empty archive.

    Skip-marked until the skeleton is production-validated.
    """
    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import encode_genome, flatten_genome_for_pymoo

    spec = wli_v0_spec()
    family_id = "compound_only"
    seed_cand = build_composite_candidate(family_id, spec=spec)
    base_vec = flatten_genome_for_pymoo(encode_genome(seed_cand))

    # 2-row synthetic seed matrix: exact canonical + slight perturbation
    rng = np.random.default_rng(99)
    row2 = np.clip(base_vec + rng.normal(0, 0.05 * base_vec, size=base_vec.shape), 0, None)
    seed_matrix = np.stack([base_vec, row2], axis=0)

    archive = run_search_for_family(
        spec=spec,
        family_id=family_id,
        pop_size=4,
        n_gen=2,
        seed=42,
        run_dir=tmp_path,
        seeded_initial_population=seed_matrix,
    )
    assert len(archive.entries) >= 1


# ---------------------------------------------------------------------------
# Test 5 — Q41(c) manifest persistence (Day 43 reviewer F4)
# ---------------------------------------------------------------------------


def test_q41c_manifest_persistence_synthetic_archive(tmp_path):
    """Test _load_seeded_populations_from_archive manifest output.

    Synthetic archive with 5 candidates: 3 selected (sign_ok + within top-K)
    and 2 skipped (sign_ok=False or architecture missing).
    Verifies manifest contains:
      - selected_candidate_ids: 3 entries
      - skipped_candidate_ids_with_reasons: 2 entries with reason strings
      - summary totals match
    """
    import json
    from pathlib import Path
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    from flexure_designer_gen3.archive import write_candidate_artifacts
    # Import from driver (this function is defined in run_gen3_wli_v0.py)
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))
    from run_gen3_wli_v0 import _load_seeded_populations_from_archive

    spec = wli_v0_spec()

    # Create a synthetic source archive with candidates
    source_dir = tmp_path / "source_archive"
    source_dir.mkdir()

    # Build 5 synthetic candidates for lever_then_lever
    cand_ids = [
        "lever_then_lever_cand_0000",
        "lever_then_lever_cand_0001",
        "lever_then_lever_cand_0002",
        "lever_then_lever_cand_9999",  # will be skipped (sign_ok=False)
        "lever_then_lever_cand_9998",  # will be skipped (canonical seed stub)
    ]

    # Write architecture.json for the first 3; skip the last 2
    for i, cid in enumerate(cand_ids[:3]):
        candidate = build_composite_candidate("lever_then_lever", spec=spec)
        compiled = compile_candidate(spec, candidate)
        # Proper architecture payload with required fields
        arch_payload = {
            "family_id": compiled.candidate.family_id,
            "bodies": [
                {"name": "mount", "role": "mount", "region_hint": None},
                {"name": "input", "role": "input", "region_hint": None},
                {"name": "output", "role": "output", "region_hint": None},
            ],
            "flexures": [],
            "symmetry": None,
            "global_params": {},
            "compiler_metadata": {},
        }
        write_candidate_artifacts(source_dir, cid, architecture_payload=arch_payload)

    # Build finite_stroke_rerank.json with 5 entries:
    # - First 3: sign_ok=True (will be selected)
    # - cand_9999: sign_ok=False (will be skipped)
    # - cand_9998: canonical_seed (will be skipped)
    rerank_data = {
        "ranked": [
            {
                "candidate_id": cand_ids[0],
                "family": "lever_then_lever",
                "finite_transform_ratio": 85.0,
                "sign_ok": True,
            },
            {
                "candidate_id": cand_ids[1],
                "family": "lever_then_lever",
                "finite_transform_ratio": 75.0,
                "sign_ok": True,
            },
            {
                "candidate_id": cand_ids[2],
                "family": "lever_then_lever",
                "finite_transform_ratio": 65.0,
                "sign_ok": True,
            },
            {
                "candidate_id": cand_ids[3],
                "family": "lever_then_lever",
                "finite_transform_ratio": 55.0,
                "sign_ok": False,  # skip reason: sign check
            },
            {
                "candidate_id": "__canonical_seed__lever_then_lever",
                "family": "lever_then_lever",
                "finite_transform_ratio": 15.42,
                "sign_ok": True,
            },
        ],
        "target_ratio": 100.0,
    }
    (source_dir / "finite_stroke_rerank.json").write_text(json.dumps(rerank_data))

    # Now load seeded populations with manifest persistence
    run_dir = tmp_path / "target_run"
    run_dir.mkdir()

    result_dict, manifest = _load_seeded_populations_from_archive(
        archive_path=source_dir,
        spec=spec,
        pop_size=12,
        pop_multiplier=0.5,  # k_target = floor(12 * 0.5) = 6
        noise_pct=10.0,
        run_dir=run_dir,
        rng_seed=42,
    )

    # Verify result_dict has lever_then_lever with 3 seeds (first 3 selected)
    assert "lever_then_lever" in result_dict
    selected_matrix = result_dict["lever_then_lever"]
    assert selected_matrix.shape[0] == 3, f"Expected 3 selected seeds, got {selected_matrix.shape[0]}"

    # Verify manifest structure
    assert "source_archive_path" in manifest
    assert "loaded_at_utc" in manifest
    assert "noise_pct" in manifest
    assert "pop_multiplier" in manifest
    assert "rng_seed" in manifest
    assert "per_family" in manifest
    assert "summary" in manifest

    # Verify per-family manifest for lever_then_lever
    fam_manifest = manifest["per_family"]["lever_then_lever"]
    assert "encoded_genome_length" in fam_manifest
    assert "selected_candidate_ids" in fam_manifest
    assert "skipped_candidate_ids_with_reasons" in fam_manifest

    # Verify selected candidates
    selected = fam_manifest["selected_candidate_ids"]
    assert len(selected) == 3
    assert cand_ids[0] in selected
    assert cand_ids[1] in selected
    assert cand_ids[2] in selected

    # Verify skipped candidates with reasons
    skipped = fam_manifest["skipped_candidate_ids_with_reasons"]
    assert len(skipped) == 2
    skip_ids = [s["id"] for s in skipped]
    assert cand_ids[3] in skip_ids  # sign_ok=False
    assert "__canonical_seed__lever_then_lever" in skip_ids  # canonical seed

    # Verify each skipped entry has a reason
    for skip_entry in skipped:
        assert "reason" in skip_entry
        assert len(skip_entry["reason"]) > 0

    # Verify summary counts
    assert manifest["summary"]["total_selected"] == 3
    assert manifest["summary"]["total_skipped"] == 2

    # Verify manifest was written to run_dir
    manifest_file = run_dir / "seeded_local_refinement_manifest.json"
    assert manifest_file.exists(), f"Manifest not written to {manifest_file}"
    persisted_manifest = json.loads(manifest_file.read_text())
    assert persisted_manifest == manifest


# ---------------------------------------------------------------------------
# Test 6 — canonical pool loader: shape, manifest source, and ref count
# ---------------------------------------------------------------------------


def test_load_seeded_populations_from_canonical_pool_lever_then_lever(tmp_path):
    """_load_seeded_populations_from_canonical_pool loads all production
    canonical pool members for lever_then_lever (Day 93: 4 members — 3
    WLI 100:1 + 1 WLI 50:1), returns a correctly-shaped seed matrix, and
    produces a manifest with source='canonical_seed_pool'.

    Does NOT run NSGA-II — only exercises the loader.
    """
    import json
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))
    from run_gen3_wli_v0 import _load_seeded_populations_from_canonical_pool
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool

    spec = wli_v0_spec()
    pop_size = 12
    pop_multiplier = 0.75  # k_target = floor(12 * 0.75) = 9

    result_dict, manifest = _load_seeded_populations_from_canonical_pool(
        spec=spec,
        pop_size=pop_size,
        pop_multiplier=pop_multiplier,
        noise_pct=3.0,
        run_dir=tmp_path,
        rng_seed=42,
        family_filter="lever_then_lever",
    )

    # The returned dict must have the lever_then_lever key
    assert "lever_then_lever" in result_dict, (
        f"Expected 'lever_then_lever' key in result_dict, got: {list(result_dict.keys())}"
    )

    # Q41(c) Day 49 noise-plumbing fix: loader returns EXACT seeds only.
    # Day 93: pool now has N production lever_then_lever members (N >= 3);
    # the exact count may grow as promotions land, so assert >= N_production.
    n_production = len(load_canonical_seed_pool("lever_then_lever"))
    seed_matrix = result_dict["lever_then_lever"]
    assert seed_matrix.ndim == 2, f"Expected 2-D seed matrix, got ndim={seed_matrix.ndim}"
    assert seed_matrix.shape[0] == n_production, (
        f"Expected exactly {n_production} rows (K_actual = number of production "
        f"canonical pool members), got {seed_matrix.shape[0]}"
    )
    assert seed_matrix.shape[1] > 0, "Seed matrix has zero columns (genome length)"

    # Manifest source field
    assert manifest.get("source") == "canonical_seed_pool", (
        f"Expected manifest['source']='canonical_seed_pool', got {manifest.get('source')!r}"
    )

    # Per-family manifest has n_production selected_canonical_pool_refs
    fam_manifest = manifest["per_family"]["lever_then_lever"]
    refs = fam_manifest["selected_canonical_pool_refs"]
    assert len(refs) == n_production, (
        f"Expected {n_production} canonical pool refs, got {len(refs)}"
    )

    # Each ref has non-empty candidate_id and source_archive_path
    for ref in refs:
        assert ref.get("candidate_id"), f"ref missing candidate_id: {ref}"
        assert ref.get("source_archive_path"), f"ref missing source_archive_path: {ref}"

    # Day 58 reviewer F1: every ref MUST carry tier + refined-fidelity
    # policy fields, with the legacy in-loop fields renamed to in_loop_*
    # so downstream consumers can't mistake surrogate values for truth.
    legacy_in_loop_keys = (
        "in_loop_finite_signed_ratio",
        "in_loop_in_plane_stress_mpa",
        "in_loop_closeness",
    )
    refined_keys = (
        "refined_n_seg",
        "refined_signed_ratio",
        "refined_max_bending_stress_proxy_in_plane_mpa",
        "refined_vol_frac_above_1200",
    )
    for ref in refs:
        # Tier must be present and one of the typed values
        assert ref.get("tier") in ("production", "reserve", "reference"), (
            f"ref missing/invalid tier: {ref}"
        )
        # Legacy in-loop fields must be present and named with the
        # in_loop_* prefix (no naked finite_signed_ratio etc.)
        for k in legacy_in_loop_keys:
            assert k in ref, f"ref missing legacy in-loop field {k!r}: {ref}"
        # Refined-fidelity policy fields must be present (may be None
        # for legacy refs that haven't been audited)
        for k in refined_keys:
            assert k in ref, f"ref missing refined-fidelity field {k!r}: {ref}"
        # Old naked names must NOT appear — they were renamed in Day 58
        for old_name in ("finite_signed_ratio", "in_plane_stress_mpa", "closeness"):
            assert old_name not in ref, (
                f"old naked field {old_name!r} must be renamed to in_loop_{old_name}: {ref}"
            )

    # Manifest written to run_dir
    manifest_file = tmp_path / "seeded_local_refinement_manifest.json"
    assert manifest_file.exists(), f"Manifest not written to {manifest_file}"
    persisted = json.loads(manifest_file.read_text())
    assert persisted["source"] == "canonical_seed_pool"
    assert len(persisted["per_family"]["lever_then_lever"]["selected_canonical_pool_refs"]) == n_production


# ---------------------------------------------------------------------------
# Test 7 (Day 49 F1/P1) — sampler uses user-specified noise_pct
# ---------------------------------------------------------------------------


def test_seeded_sampler_uses_user_noise_pct():
    """With noise_pct=3.0, filled rows must have ~3% noise, not the 10% default.

    Statistical check: compute std of (filled_row - nearest_seed) / range_extent
    per variable and assert it is within [0.005, 0.07].  This is intentionally
    loose to avoid flakiness while still ruling out the default 10% noise.
    """
    from flexure_designer_gen3.search import _MultiSeededFloatSampling

    n_var = 6
    xl = np.zeros(n_var)
    xu = np.ones(n_var) * 100.0
    rng = np.random.default_rng(12345)
    seed_matrix = np.array([
        [20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
        [10.0, 15.0, 20.0, 25.0, 30.0, 35.0],
    ])

    sampler = _MultiSeededFloatSampling(seed_matrix, noise_pct=3.0, rng=rng)
    problem = _MockProblem(xl, xu)
    n_samples = 50
    X = sampler._do(problem, n_samples=n_samples)
    assert X.shape == (n_samples, n_var)

    # Identify filled (non-exact) rows by distance from nearest seed.
    range_extent = xu - xl  # = 100.0 for all variables

    filled_rows = []
    for row in X:
        min_dist = min(np.max(np.abs(row - seed_matrix[i])) for i in range(seed_matrix.shape[0]))
        if min_dist > 1e-9:  # not an exact seed (allow tiny float rounding)
            filled_rows.append(row)

    assert len(filled_rows) > 0, "No filled (perturbed) rows found — something is wrong"

    # For each filled row, find nearest seed and compute normalised noise
    residuals = []
    for row in filled_rows:
        dists = [np.abs(row - seed_matrix[i]) / range_extent for i in range(seed_matrix.shape[0])]
        nearest = min(range(seed_matrix.shape[0]),
                      key=lambda i: np.linalg.norm(row - seed_matrix[i]))
        residuals.append(np.abs(row - seed_matrix[nearest]) / range_extent)

    all_residuals = np.concatenate(residuals)
    std_val = float(np.std(all_residuals))

    # noise_pct=3.0 → sigma ≈ 0.03 per variable.
    # We assert std is in [0.005, 0.07] — rules out both ~0 (no noise) and
    # 10% default (which would give std ≈ 0.10).
    assert 0.005 <= std_val <= 0.07, (
        f"noise std={std_val:.4f} is outside expected band [0.005, 0.07] for "
        f"noise_pct=3.0.  This likely means the user noise_pct is not being "
        f"forwarded to the sampler (default 10% noise would give std~0.10)."
    )


# ---------------------------------------------------------------------------
# Test 8 (Day 49 F1/P1) — canonical pool loader returns exact seeds only
# ---------------------------------------------------------------------------


def test_loaders_return_exact_seeds_only(tmp_path):
    """_load_seeded_populations_from_canonical_pool must return K_actual rows,
    NOT k_target rows.

    With pop_size=12 and pop_multiplier=0.75, the old k_target would have been
    floor(12 * 0.75) = 9.  After the Day 49 fix, the loader returns exactly the
    number of canonical pool members (4 for lever_then_lever as of Day 93), not 9.
    """
    import json
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))
    from run_gen3_wli_v0 import _load_seeded_populations_from_canonical_pool
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool

    spec = wli_v0_spec()
    pop_size = 12
    pop_multiplier = 0.75  # old k_target would have been floor(12 * 0.75) = 9

    result_dict, manifest = _load_seeded_populations_from_canonical_pool(
        spec=spec,
        pop_size=pop_size,
        pop_multiplier=pop_multiplier,
        noise_pct=3.0,
        run_dir=tmp_path,
        rng_seed=42,
        family_filter="lever_then_lever",
    )

    assert "lever_then_lever" in result_dict, (
        "Expected 'lever_then_lever' in result_dict"
    )
    seed_matrix = result_dict["lever_then_lever"]

    # Must be exactly K_actual rows (= current production pool count),
    # NOT k_target. Loader returns exact seeds only. Day 93: 4 production
    # lever_then_lever seeds (3 WLI 100:1 + 1 WLI 50:1).
    n_production = len(load_canonical_seed_pool("lever_then_lever"))
    assert seed_matrix.shape[0] == n_production, (
        f"Expected exactly {n_production} rows (exact canonical pool members, "
        f"post-Day-93), got {seed_matrix.shape[0]}.  The loader should no "
        f"longer fill to k_target={int(pop_size * pop_multiplier)}; that is "
        f"now the sampler's job."
    )

    # Manifest total_selected must equal n_production (exact seeds only)
    assert manifest["summary"]["total_selected"] == n_production, (
        f"Manifest total_selected should be {n_production} (exact seeds, Day 93), "
        f"got {manifest['summary']['total_selected']}"
    )


# ---------------------------------------------------------------------------
# Test 9 (Day 49 F1/P1) — run_search_for_family passes noise_pct to sampler
# ---------------------------------------------------------------------------


def test_run_search_passes_noise_through(monkeypatch):
    """run_search_for_family with seeded_refinement_noise_pct=0.05 must
    construct _MultiSeededFloatSampling with noise_pct=0.05.

    Uses monkeypatch to intercept the _MultiSeededFloatSampling constructor and
    capture the noise_pct argument without running NSGA-II.
    """
    import flexure_designer_gen3.search as search_module

    captured: list[float] = []
    _OrigClass = search_module._MultiSeededFloatSampling

    class _CapturingMultiSeeded(_OrigClass):
        def __init__(self, seed_matrix, noise_pct=10.0, rng=None):
            captured.append(float(noise_pct))
            super().__init__(seed_matrix, noise_pct=noise_pct, rng=rng)

    monkeypatch.setattr(search_module, "_MultiSeededFloatSampling", _CapturingMultiSeeded)

    from flexure_designer_gen3.search import run_search_for_family
    from flexure_designer_gen3.wli_v0 import wli_v0_spec
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.search import encode_genome, flatten_genome_for_pymoo

    spec = wli_v0_spec()
    family_id = "compound_only"
    seed_cand = build_composite_candidate(family_id, spec=spec)
    base_vec = flatten_genome_for_pymoo(encode_genome(seed_cand))

    rng = np.random.default_rng(7)
    row2 = np.clip(base_vec + rng.normal(0, 0.01 * np.abs(base_vec) + 1e-6, size=base_vec.shape), 0, None)
    seed_matrix = np.stack([base_vec, row2], axis=0)

    # Run with very small pop/gen to keep the test fast
    run_search_for_family(
        spec=spec,
        family_id=family_id,
        pop_size=4,
        n_gen=1,
        seed=0,
        seeded_initial_population=seed_matrix,
        seeded_refinement_noise_pct=0.05,
    )

    assert len(captured) == 1, f"Expected sampler to be constructed once, got {len(captured)}"
    assert captured[0] == 0.05, (
        f"Expected noise_pct=0.05 forwarded to _MultiSeededFloatSampling, "
        f"got {captured[0]}.  This is the Day 49 F1/P1 noise-plumbing fix."
    )


# ---------------------------------------------------------------------------
# Test 10 (Day 51 F2) — pop_multiplier DeprecationWarning fires on both loaders
# ---------------------------------------------------------------------------


def test_pop_multiplier_deprecation_warning_canonical_pool(tmp_path):
    """Day 51 F2: passing pop_multiplier to _load_seeded_populations_from_canonical_pool
    must emit a DeprecationWarning (regardless of the value supplied).
    """
    import sys
    import warnings
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scripts"))
    from run_gen3_wli_v0 import _load_seeded_populations_from_canonical_pool
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _load_seeded_populations_from_canonical_pool(
            spec=spec,
            pop_size=12,
            pop_multiplier=0.75,
            noise_pct=3.0,
            run_dir=tmp_path,
            rng_seed=42,
            family_filter="lever_then_lever",
        )

    deprecation_warnings = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert deprecation_warnings, (
        "Expected at least one DeprecationWarning for pop_multiplier but got none. "
        "Day 51 F2 requires loaders to warn when pop_multiplier is passed."
    )
    msg = str(deprecation_warnings[0].message)
    assert "pop_multiplier" in msg.lower() or "deprecated" in msg.lower(), (
        f"DeprecationWarning message does not mention pop_multiplier or deprecated: {msg!r}"
    )
