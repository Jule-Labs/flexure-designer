"""Unit tests for the Gen 3 canonical seed pool module.

Covers:
  - load_canonical_seed_pool default (Day 57): production-tier only.
  - include_reserve / include_reference flags for opt-in research access.
  - All entries have family_id == "lever_then_lever".
  - All candidate directories exist on disk.
  - assert_pool_artifacts_exist() does not raise.
  - Demoted member (cand_0083) is no longer present.
  - Day 57 cand_0052 lineage swap: cand_0052__t1_n3 in production tier;
    baseline cand_0052 in reference tier (NOT default-loaded).
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.canonical_seed_pool import (
    CANONICAL_SEED_POOL_LEVER_THEN_LEVER,
    assert_pool_artifacts_exist,
    load_canonical_seed_pool,
    production_seeds,
    reference_seeds,
    reserve_seeds,
)


def test_load_canonical_seed_pool_default_returns_production_only():
    """Day 57 (reviewer Day 55 F1): default loader returns only production-tier
    seeds — those that clear all 3 gates at the declared verification fidelity
    (n_seg=16 refined for WLI v0). Day 93: 4 production seeds (3 WLI 100:1 +
    1 WLI 50:1): cand_0007, cand_0024, cand_0052__t1_n3, lever_then_lever_cand_0067.
    """
    pool = load_canonical_seed_pool("lever_then_lever")
    assert len(pool) >= 4, f"Expected at least 4 production seeds (Day 93), got {len(pool)}"
    for ref in pool:
        assert ref.family_id == "lever_then_lever"
        assert ref.tier == "production", (
            f"Default loader returned non-production seed {ref.candidate_id} "
            f"with tier={ref.tier!r}; default must be production-only."
        )
        assert ref.candidate_dir.is_dir(), (
            f"Candidate directory missing on disk: {ref.candidate_dir}"
        )


def test_production_seeds_clear_all_3_gates_at_refined_fidelity():
    """Day 57 contract: every production-tier seed must have refined-fidelity
    metric fields populated, sign_ok by virtue of its being in the pool, and
    refined gate clearance: signed_ratio in the per-spec ratio band AND
    max_bending_stress_proxy_in_plane_mpa <= 1200.
    Day 93: ratio band is now per-spec (WLI 100:1 → [70, 130]; WLI 50:1 → [35, 65])
    derived via derive_family_ratio_band. The hardcoded [70, 130] check is
    intentionally removed to support sibling specs."""
    from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
    from flexure_designer_gen3.spec import spec_from_json

    pool = load_canonical_seed_pool("lever_then_lever")
    for ref in pool:
        assert ref.refined_n_seg is not None, (
            f"{ref.candidate_id}: refined_n_seg missing"
        )
        assert ref.refined_signed_ratio is not None, (
            f"{ref.candidate_id}: refined_signed_ratio missing"
        )
        assert ref.refined_max_bending_stress_proxy_in_plane_mpa is not None, (
            f"{ref.candidate_id}: refined_max_bending_stress_proxy_in_plane_mpa missing"
        )
        # Day 93: per-spec ratio band via derive_family_ratio_band.
        spec_json_path = ref.archive_path / "problem_spec.json"
        if spec_json_path.is_file():
            spec = spec_from_json(spec_json_path.read_text())
            ratio_lo, ratio_hi = derive_family_ratio_band("lever_then_lever", spec)
        else:
            ratio_lo, ratio_hi = 70.0, 130.0  # legacy fallback
        assert ratio_lo <= abs(ref.refined_signed_ratio) <= ratio_hi, (
            f"{ref.candidate_id}: refined ratio {ref.refined_signed_ratio} "
            f"outside per-spec band [{ratio_lo}, {ratio_hi}]"
        )
        assert ref.refined_max_bending_stress_proxy_in_plane_mpa <= 1200.0, (
            f"{ref.candidate_id}: refined max stress "
            f"{ref.refined_max_bending_stress_proxy_in_plane_mpa} > 1200 MPa"
        )


def test_demoted_cand_0083_not_in_pool():
    """Day 51 demoted cand_0083 (n_seg=16 max 1778 MPa, well above 1200 MPa
    material yield). The pool tuple must no longer reference it (any tier)."""
    candidate_ids = [ref.candidate_id for ref in CANONICAL_SEED_POOL_LEVER_THEN_LEVER]
    assert "lever_then_lever_cand_0083" not in candidate_ids, (
        f"cand_0083 should be demoted but is present in pool: {candidate_ids}"
    )


def test_baseline_cand_0052_not_in_default_loader():
    """Day 57 (reviewer Day 55 conditional authorization): baseline cand_0052
    fails the stress gate (1243 MPa, vol_frac 0.97%) and is now in the
    reference tier, NOT default-loaded. The default loader must omit it."""
    pool = load_canonical_seed_pool("lever_then_lever")
    candidate_ids = [ref.candidate_id for ref in pool]
    assert "lever_then_lever_cand_0052" not in candidate_ids, (
        f"baseline cand_0052 fails stress gate and must not be in production "
        f"loader; got: {candidate_ids}"
    )


def test_cand_0052_t1_n3_is_production_replacement():
    """Day 57: cand_0052__t1_n3 (single-pair-addition rescue) is the
    production-tier cand_0052-lineage seed."""
    pool = load_canonical_seed_pool("lever_then_lever")
    candidate_ids = [ref.candidate_id for ref in pool]
    assert "cand_0052__t1_n3" in candidate_ids, (
        f"cand_0052__t1_n3 should be in production tier; got: {candidate_ids}"
    )


def test_include_reference_returns_baseline_cand_0052():
    """Reference-tier seeds (e.g. baseline cand_0052) are opt-in via
    include_reference=True. Used by research workflows that need
    architectural provenance."""
    pool_default = load_canonical_seed_pool("lever_then_lever")
    pool_with_ref = load_canonical_seed_pool(
        "lever_then_lever", include_reference=True
    )
    assert len(pool_with_ref) > len(pool_default), (
        "include_reference=True must return more seeds than default"
    )
    ref_ids = [r.candidate_id for r in pool_with_ref]
    assert "lever_then_lever_cand_0052" in ref_ids, (
        f"include_reference=True must surface baseline cand_0052; got: {ref_ids}"
    )


def test_load_canonical_seed_pool_unknown_family():
    """Unknown family_id returns an empty tuple regardless of flags."""
    assert load_canonical_seed_pool("nonexistent_family") == ()
    assert load_canonical_seed_pool(
        "nonexistent_family", include_reserve=True, include_reference=True
    ) == ()


def test_load_canonical_seed_pool_parallel_guide():
    """Day 85: parallel_guide is the second supported family.
    Must contain at least one production-tier seed with non-null
    refined-fidelity fields."""
    pool = load_canonical_seed_pool("parallel_guide")
    assert len(pool) >= 1, "parallel_guide pool must have at least 1 production seed"
    for ref in pool:
        assert ref.family_id == "parallel_guide"
        assert ref.tier == "production"
        # Refined-fidelity policy contract (Day 54 + Day 85): all production
        # seeds must clear gates at the declared refined fidelity.
        assert ref.refined_signed_ratio is not None
        assert ref.refined_max_bending_stress_proxy_in_plane_mpa is not None
        assert ref.refined_max_bending_stress_proxy_in_plane_mpa <= 1200.0, (
            f"parallel_guide production seed {ref.candidate_id} fails "
            f"refined stress gate: max="
            f"{ref.refined_max_bending_stress_proxy_in_plane_mpa} MPa"
        )


def test_production_seeds_satisfy_per_family_gate_policy():
    """Day 86 reviewer F2 + Day 87 reviewer F1+F2: every production-tier
    seed must satisfy its family's declared gate policy (FAMILY_GATE_POLICY).
    Day 87 extends to per-family expected_sign and authoritative_stress_field
    so a wrong-direction seed or a high-axial-low-bending parallel_guide
    seed cannot silently enter the pool.
    Day 93: ratio band uses derive_family_ratio_band(family_id, spec) so
    sibling specs (WLI 50:1, 200:1) get the correct per-target band rather
    than the WLI v0 100:1 legacy hardcoded [70, 130]. The spec is loaded
    from <archive_path>/problem_spec.json which every archive carries.
    2026-05-15 (surrogate-audit contract D5): branches on
    policy["acceptance_tier"]. Surrogate-tier seeds (currently
    compound_parallelogram) assert abs(finite_signed_ratio) in the
    per-spec band, sign against expected_sign, and in_plane_stress_mpa
    <= max_stress_mpa (bending-only per D1). vol_frac and refined_*
    fields are NOT asserted at surrogate tier (D3). Refined-tier
    behaviour is byte-equivalent to the pre-2026-05-15 contract.
    """
    from flexure_designer_gen3.canonical_seed_pool import (
        FAMILY_GATE_POLICY,
        derive_family_ratio_band,
    )
    from flexure_designer_gen3.spec import spec_from_json

    for family_id, policy in FAMILY_GATE_POLICY.items():
        pool = load_canonical_seed_pool(family_id)
        max_stress = policy["max_stress_mpa"]
        max_vol_frac = policy["max_vol_frac_above_target"]
        n_seg_required = policy["n_seg_required"]
        expected_sign = policy["expected_sign"]
        stress_field = policy["authoritative_stress_field"]

        for ref in pool:
            assert ref.family_id == family_id, (
                f"pool[{family_id}] returned seed with family_id="
                f"{ref.family_id!r}"
            )
            # Per-spec ratio band (Day 93 + 2026-05-15 surrogate contract):
            # both tiers consume the same magnitude band from
            # derive_family_ratio_band(family_id, spec). Sign is checked
            # separately against policy["expected_sign"].
            spec_json_path = ref.archive_path / "problem_spec.json"
            if spec_json_path.is_file():
                spec = spec_from_json(spec_json_path.read_text())
                ratio_lo, ratio_hi = derive_family_ratio_band(family_id, spec)
            else:
                ratio_lo, ratio_hi = policy["ratio_band"]

            tier = policy.get("acceptance_tier", "refined")
            if tier == "refined":
                # Refined-fidelity admission contract (existing logic; F2
                # magnitude form + explicit sign check already in place).
                assert ref.refined_signed_ratio is not None, (
                    f"{family_id} production seed {ref.candidate_id} has "
                    f"refined_signed_ratio=None"
                )
                assert ratio_lo <= abs(ref.refined_signed_ratio) <= ratio_hi, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"ratio gate: refined_signed_ratio="
                    f"{ref.refined_signed_ratio}, band=[{ratio_lo}, {ratio_hi}]"
                )
                actual_sign = 1 if ref.refined_signed_ratio > 0 else -1
                assert actual_sign == expected_sign, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"sign gate: refined_signed_ratio="
                    f"{ref.refined_signed_ratio} (sign={actual_sign}), "
                    f"expected_sign={expected_sign}"
                )
                if ref.refined_sign_ok is not None:
                    assert ref.refined_sign_ok is True, (
                        f"{family_id} production seed {ref.candidate_id} fails "
                        f"sign gate: refined_sign_ok={ref.refined_sign_ok} "
                        f"(but signed_ratio sign matches; the explicit "
                        f"sign_ok field disagrees with the signed ratio's "
                        f"direction — provenance bug)"
                    )

                # Authoritative stress field per family (Day 87 F1).
                if stress_field == "bending":
                    stress_value = ref.refined_max_bending_stress_proxy_in_plane_mpa
                    stress_field_name = "refined_max_bending_stress_proxy_in_plane_mpa"
                elif stress_field == "axial":
                    stress_value = ref.refined_max_axial_stress_proxy_mpa
                    stress_field_name = "refined_max_axial_stress_proxy_mpa"
                elif stress_field == "combined":
                    stress_value = ref.refined_max_combined_stress_proxy_mpa
                    stress_field_name = "refined_max_combined_stress_proxy_mpa"
                else:
                    raise ValueError(
                        f"{family_id}: unknown authoritative_stress_field "
                        f"{stress_field!r}; expected one of bending/axial/combined"
                    )
                assert stress_value is not None, (
                    f"{family_id} production seed {ref.candidate_id} has "
                    f"{stress_field_name}=None; family policy requires this "
                    f"field as the authoritative stress gate"
                )
                assert stress_value <= max_stress, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"stress gate ({stress_field}): {stress_field_name}="
                    f"{stress_value} MPa, max_allowed={max_stress}"
                )
                # vol_frac_above_target must equal max_vol_frac (typically 0.0).
                assert ref.refined_vol_frac_above_1200 is not None
                assert ref.refined_vol_frac_above_1200 <= max_vol_frac, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"vol_frac gate: vol_frac_above_1200="
                    f"{ref.refined_vol_frac_above_1200}, max_allowed="
                    f"{max_vol_frac}"
                )
                # n_seg fidelity contract.
                assert ref.refined_n_seg is not None
                assert ref.refined_n_seg >= n_seg_required, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"n_seg fidelity gate: refined_n_seg={ref.refined_n_seg}, "
                    f"required>={n_seg_required}"
                )
            elif tier == "surrogate":
                # Surrogate-fidelity admission contract per
                # docs/superpowers/specs/2026-05-15-gen3-surrogate-audit-contract-design.md
                # D1 (bending-only stress, axial/combined UNMEASURED),
                # D2 (magnitude ratio + separate sign check),
                # D3 (vol_frac NOT checked at surrogate fidelity).
                # The refined_* fields are NOT asserted for surrogate-tier seeds.
                # NOTE: compound_parallelogram pool is empty today (2026-05-15).
                # This branch does not execute against a real seed until the first
                # v0b promotion. Synthetic-fixture coverage lives in
                # test_compound_parallelogram_surrogate_admission_contract_with_synthetic_seed
                # and test_compound_parallelogram_surrogate_admission_rejects_out_of_band_ratio
                # (added in Task 2).
                assert ref.finite_signed_ratio is not None, (
                    f"{family_id} production seed {ref.candidate_id} has "
                    f"finite_signed_ratio=None (surrogate-tier requires the "
                    f"in-loop scorer's signed ratio)"
                )
                assert ratio_lo <= abs(ref.finite_signed_ratio) <= ratio_hi, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"surrogate ratio gate: finite_signed_ratio="
                    f"{ref.finite_signed_ratio}, band=[{ratio_lo}, {ratio_hi}]"
                )
                if expected_sign == +1:
                    sign_ok = ref.finite_signed_ratio > 0
                elif expected_sign == -1:
                    sign_ok = ref.finite_signed_ratio < 0
                else:
                    sign_ok = None
                assert sign_ok is True, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"surrogate sign gate: finite_signed_ratio="
                    f"{ref.finite_signed_ratio}, expected_sign={expected_sign}"
                )
                assert ref.in_plane_stress_mpa is not None, (
                    f"{family_id} production seed {ref.candidate_id} has "
                    f"in_plane_stress_mpa=None"
                )
                assert ref.in_plane_stress_mpa <= max_stress, (
                    f"{family_id} production seed {ref.candidate_id} fails "
                    f"surrogate stress gate (bending-only): "
                    f"in_plane_stress_mpa={ref.in_plane_stress_mpa} MPa, "
                    f"max_allowed={max_stress}"
                )
                # vol_frac NOT checked at surrogate (D3). Refined fields NOT
                # asserted. The tier-level gap (axial/combined unmeasured at
                # surrogate fidelity) is a documented policy property recorded
                # in the audit artifact, not a pool-admission assertion.
            elif tier == "unsupported":
                # Mechanism-family workbench: families in the "unsupported"
                # tier have their canonical pool refused by policy. The
                # admission test enforces this — the pool MUST be empty.
                # Any future commit that adds a seed to an unsupported
                # family's pool fails this test loudly.
                assert len(pool) == 0, (
                    f"{family_id} is acceptance_tier='unsupported' but its "
                    f"canonical pool contains {len(pool)} entries "
                    f"({[r.candidate_id for r in pool]}). Unsupported "
                    f"families must not be promoted. Resolution requires "
                    f"either (a) extending the primitive library so the "
                    f"family becomes VIABLE (see Q-M5-bridge-primitives), "
                    f"or (b) removing the family from COMPOSITE_FAMILIES."
                )
                # No further per-seed checks — empty pool by definition.
            else:
                raise ValueError(
                    f"{family_id}: unknown acceptance_tier {tier!r}; expected "
                    f"one of 'refined' / 'surrogate' / 'unsupported'"
                )


def test_assert_pool_artifacts_exist_passes():
    """assert_pool_artifacts_exist() walks ALL tiers; every member's
    architecture.json must exist on disk."""
    assert_pool_artifacts_exist()


# ---------------------------------------------------------------------------
# Day 62 — tier-filtered helper APIs
# ---------------------------------------------------------------------------


def test_production_seeds_matches_default_loader():
    """production_seeds() returns the same set as load_canonical_seed_pool()
    with default flags; provided as a named alias for explicit-tier calls."""
    assert production_seeds("lever_then_lever") == load_canonical_seed_pool("lever_then_lever")
    # All members are production-tier
    for ref in production_seeds("lever_then_lever"):
        assert ref.tier == "production"


def test_reference_seeds_returns_only_reference_tier():
    """reference_seeds() returns reference-tier members only."""
    refs = reference_seeds("lever_then_lever")
    # Day 57: cand_0052 baseline is the single reference-tier member.
    candidate_ids = [r.candidate_id for r in refs]
    assert "lever_then_lever_cand_0052" in candidate_ids
    for r in refs:
        assert r.tier == "reference"


def test_reserve_seeds_currently_empty():
    """reserve_seeds() returns an empty tuple — the current pool has no
    reserve-tier members. Day 57 demoted cand_0052 directly to reference
    in the same loop as the cand_0052__t1_n3 promotion."""
    refs = reserve_seeds("lever_then_lever")
    assert refs == ()


def test_helpers_unknown_family_returns_empty():
    """All three helpers return an empty tuple for unknown families."""
    assert production_seeds("nonexistent") == ()
    assert reserve_seeds("nonexistent") == ()
    assert reference_seeds("nonexistent") == ()


# ---------------------------------------------------------------------------
# Day 90 — multiplicative ratio-band derivation
# ---------------------------------------------------------------------------


def test_derive_family_ratio_band_lever_then_lever_wli_v0():
    """WLI v0 100:1 reproduces the legacy hardcoded [70, 130] band exactly
    via the multiplicative path (target=100 * (0.7, 1.3))."""
    from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    band = derive_family_ratio_band("lever_then_lever", wli_v0_spec())
    assert band == (70.0, 130.0)


def test_derive_family_ratio_band_lever_then_lever_wli_50_1():
    """WLI 50:1 produces [35, 65] (target=50 * (0.7, 1.3))."""
    from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
    from flexure_designer_gen3.wli_ratio_variants import wli_50_1_spec

    band = derive_family_ratio_band("lever_then_lever", wli_50_1_spec())
    assert band == (35.0, 65.0)


def test_derive_family_ratio_band_lever_then_lever_wli_200_1():
    """WLI 200:1 produces [140, 260] (target=200 * (0.7, 1.3))."""
    from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
    from flexure_designer_gen3.wli_ratio_variants import wli_200_1_spec

    band = derive_family_ratio_band("lever_then_lever", wli_200_1_spec())
    assert band == (140.0, 260.0)


def test_derive_family_ratio_band_parallel_guide():
    """parallel_guide_v0 target=1.0 produces [0.5, 2.0] (identical to the
    legacy hardcoded band)."""
    from flexure_designer_gen3.canonical_seed_pool import derive_family_ratio_band
    from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec

    band = derive_family_ratio_band("parallel_guide", parallel_guide_v0_spec())
    assert band == (0.5, 2.0)


# ---------------------------------------------------------------------------
# 2026-05-15 Q-CP-1 scaffold-tier acceptance — policy field contract
# ---------------------------------------------------------------------------

def test_family_gate_policy_acceptance_tier_field_present_for_all_families():
    """Every family in FAMILY_GATE_POLICY must declare an `acceptance_tier`
    field with value in {"refined", "surrogate", "unsupported"}.

    Per the 2026-05-15 Q-CP-1 scaffold-tier policy decision
    (docs/workflows/scaffold-tier-acceptance.md):

    - "refined" — family clears full refined-fidelity gates at n_seg_required.
      lever_then_lever and parallel_guide families.
    - "surrogate" — family is research-tier; canonical seed admission uses
      surrogate-fidelity gates (kinematics + linear FEA + finite-stroke
      surrogate ratio). compound_parallelogram family per the 2026-05-15
      anchored-spine evidence-hardening arc closeout
      (docs/experiments/2026-05-15-gen3-q-cp-1-anchored-spine-decision.md).
    - "unsupported" — family's current primitive library cannot faithfully
      encode the intended kinematic (established by pre-search viability gate
      returning UNSUPPORTED). Canonical-pool admission refused unconditionally;
      NSGA-II search skipped. 2026-05-15 reframe Commit 3: bridge_compound and
      bridge_compound_v1 tagged.

    This pin catches accidental tier drift: a new family added to
    FAMILY_GATE_POLICY without declaring its tier should fail this test.
    """
    from flexure_designer_gen3.canonical_seed_pool import FAMILY_GATE_POLICY

    valid_tiers = {"refined", "surrogate", "unsupported"}
    expected_tiers = {
        "lever_then_lever": "refined",
        "parallel_guide": "refined",
        "compound_parallelogram": "surrogate",
        "bridge_compound": "unsupported",        # 2026-05-15 reframe Commit 3
        "bridge_compound_v1": "unsupported",     # 2026-05-15 reframe Commit 3
    }

    for family_id, policy in FAMILY_GATE_POLICY.items():
        assert "acceptance_tier" in policy, (
            f"FAMILY_GATE_POLICY[{family_id!r}] is missing the "
            f"`acceptance_tier` field. Per the 2026-05-15 scaffold-tier "
            f"contract, every family must declare its tier. Add "
            f"`'acceptance_tier': 'refined'`, `'surrogate'`, or "
            f"`'unsupported'` to the policy."
        )
        tier = policy["acceptance_tier"]
        assert tier in valid_tiers, (
            f"FAMILY_GATE_POLICY[{family_id!r}]['acceptance_tier'] = {tier!r} "
            f"is not in valid set {valid_tiers!r}"
        )

    # Pin the specific tier assignments so accidental flips trip this test.
    for family_id, expected in expected_tiers.items():
        assert FAMILY_GATE_POLICY[family_id]["acceptance_tier"] == expected, (
            f"FAMILY_GATE_POLICY[{family_id!r}]['acceptance_tier'] = "
            f"{FAMILY_GATE_POLICY[family_id]['acceptance_tier']!r}; expected "
            f"{expected!r}. Tier changes require explicit user-authorized "
            f"policy refresh — do not flip silently."
        )


def test_compound_parallelogram_surrogate_tier_carries_required_fields():
    """The surrogate tier requires `surrogate_n_seg_required` as the active
    admission-gate fidelity (the legacy `n_seg_required=16` field is the
    refined-fidelity tripwire that Pin B5 still asserts against)."""
    from flexure_designer_gen3.canonical_seed_pool import FAMILY_GATE_POLICY

    policy = FAMILY_GATE_POLICY["compound_parallelogram"]
    assert policy["acceptance_tier"] == "surrogate"
    assert "surrogate_n_seg_required" in policy, (
        "compound_parallelogram is surrogate-tier; it must declare "
        "`surrogate_n_seg_required` as the active admission fidelity. "
        "The legacy `n_seg_required` field is preserved as the refined-tier "
        "tripwire and Pin B5 still asserts against it (xfail-strict)."
    )
    assert policy["surrogate_n_seg_required"] == 1, (
        "surrogate-tier n_seg=1 is the Q-Day-OptB-CR-confirmed convergence "
        "fidelity for compound_parallelogram_v0b "
        "(docs/experiments/2026-05-14-gen3-q-day-optb-cr.md: n_seg ≤ 2 "
        "converges, n_seg ≥ 3 fails). n_seg=1 is the conservative pick."
    )


# ---------------------------------------------------------------------------
# 2026-05-15 Task 2 — surrogate branch synthetic-fixture coverage
# ---------------------------------------------------------------------------


def test_compound_parallelogram_surrogate_admission_contract_with_synthetic_seed(tmp_path):
    """Synthetic-seed coverage for the surrogate branch's positive path.

    Per docs/superpowers/specs/2026-05-15-gen3-surrogate-audit-contract-design.md
    D5: the surrogate branch of test_production_seeds_satisfy_per_family_gate_policy
    is dead today (compound_parallelogram pool is empty). This test constructs
    a synthetic CanonicalSeedRef with passing surrogate fields and exercises
    the same assertion logic directly so the contract has executable coverage
    before the first v0b seed promotion.

    Synthetic fields chosen to clear the compound_parallelogram surrogate gates:
    - ratio band [0.95, 1.05] @ multiplier (0.95, 1.05) × target 1.0
    - finite_signed_ratio = 1.001 (in band, positive sign matches expected_sign=+1)
    - in_plane_stress_mpa = 18.2 MPa (well below max_stress_mpa = 1200)
    """
    from flexure_designer_gen3.canonical_seed_pool import (
        CanonicalSeedRef,
        FAMILY_GATE_POLICY,
        derive_family_ratio_band,
    )
    from flexure_designer_gen3.compound_parallelogram_v0b import (
        compound_parallelogram_v0b_spec,
    )

    family_id = "compound_parallelogram"
    policy = FAMILY_GATE_POLICY[family_id]
    assert policy["acceptance_tier"] == "surrogate"

    synthetic = CanonicalSeedRef(
        candidate_id="synthetic_v0b_cand_0000",
        archive_path=tmp_path / "synthetic_archive",
        family_id=family_id,
        finite_signed_ratio=1.001,
        in_plane_stress_mpa=18.2,
        closeness=0.001,
        note="synthetic surrogate-tier admission contract fixture",
        tier="production",
        # Refined fields intentionally None — surrogate-tier seeds do
        # not carry refined-fidelity evidence.
    )

    spec = compound_parallelogram_v0b_spec()
    ratio_lo, ratio_hi = derive_family_ratio_band(family_id, spec)
    expected_sign = policy["expected_sign"]
    max_stress = policy["max_stress_mpa"]

    # Exercise the surrogate branch's assertions directly.
    assert synthetic.finite_signed_ratio is not None
    assert ratio_lo <= abs(synthetic.finite_signed_ratio) <= ratio_hi
    if expected_sign == +1:
        sign_ok = synthetic.finite_signed_ratio > 0
    elif expected_sign == -1:
        sign_ok = synthetic.finite_signed_ratio < 0
    else:
        sign_ok = None
    assert sign_ok is True
    assert synthetic.in_plane_stress_mpa <= max_stress
    # Refined fields must NOT be required at surrogate tier.
    assert synthetic.refined_signed_ratio is None
    assert synthetic.refined_max_bending_stress_proxy_in_plane_mpa is None


def test_compound_parallelogram_surrogate_admission_rejects_out_of_band_ratio(tmp_path):
    """Synthetic-seed coverage for the surrogate branch's rejection path.

    Mirrors the positive-path fixture but with finite_signed_ratio = 2.5
    (well outside the [0.95, 1.05] compound_parallelogram band).
    The magnitude-band assertion must raise AssertionError, which is the
    pool-admission gate's rejection signal.
    """
    from flexure_designer_gen3.canonical_seed_pool import (
        CanonicalSeedRef,
        FAMILY_GATE_POLICY,
        derive_family_ratio_band,
    )
    from flexure_designer_gen3.compound_parallelogram_v0b import (
        compound_parallelogram_v0b_spec,
    )

    family_id = "compound_parallelogram"
    policy = FAMILY_GATE_POLICY[family_id]

    synthetic = CanonicalSeedRef(
        candidate_id="synthetic_v0b_cand_out_of_band",
        archive_path=tmp_path / "synthetic_archive_out_of_band",
        family_id=family_id,
        finite_signed_ratio=2.5,  # out of band [0.95, 1.05]
        in_plane_stress_mpa=18.2,
        closeness=1.5,
        note="synthetic surrogate-tier rejection-path fixture",
        tier="production",
    )

    spec = compound_parallelogram_v0b_spec()
    ratio_lo, ratio_hi = derive_family_ratio_band(family_id, spec)

    with pytest.raises(AssertionError):
        assert ratio_lo <= abs(synthetic.finite_signed_ratio) <= ratio_hi
