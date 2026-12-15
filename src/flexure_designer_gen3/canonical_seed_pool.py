"""Canonical seed pool for Gen 3 WLI v0 (Day 48 promotion → Day 51 demotion → Day 54 refined-fidelity policy → Day 57 typed tier API + cand_0052 swap → Day 93 three-promotion arc).

The pool collects production / reserve / reference seeds for the
lever_then_lever family. Day 57 (reviewer Day 55 packet F1) added
typed tier semantics: each :class:`CanonicalSeedRef` carries an
explicit ``tier`` field, and :func:`load_canonical_seed_pool` defaults
to production-tier seeds only. Research workflows opt-in to broader
tiers via ``include_reserve=True`` / ``include_reference=True``.

**Verification-fidelity policy (Day 54, reviewer-authorized; Day 86 generalized to per-family):**
Production canonical seeds must satisfy sign, ratio-band, and stress
gates at the family's declared verification fidelity, captured in
:data:`FAMILY_GATE_POLICY` below.

- **lever_then_lever** (WLI v0 100:1 amplification): ratio in [70, 130],
  max stress ≤ 1200 MPa, n_seg=16 refined finite-stroke. The pre-Day-54
  "near target" framing came from surrogate-fidelity numbers that
  over-predicted refined signed ratios by 15-25%; refined-fidelity
  ratios for the current pool are documented in the Day 53 + Day 55
  audits.
  Day 93: WLI 50:1 sibling spec uses the per-spec band [35, 65] via
  ``ratio_band_multiplier``. WLI 200:1 first production seed was NOT
  promotable on Day 93 — the Day 92 seed-44 FSR results (sr≈192.7,
  bending≈1039 MPa) were at coarse n_seg=1 (PARAMETRIC, no refinement);
  at n_seg=16 the ratio collapsed to ~87 and bending exceeded 3000 MPa.
  Documented in Day 93 experiment log; the 200:1 promotion is deferred.
- **parallel_guide** (parallel_guide_v0 1:1 collinear translation):
  ratio in [0.5, 2.0], max stress ≤ 1200 MPa, vol_frac_above_1200 = 0.0,
  n_seg=8 refined finite-stroke (per Day 85 audit; convergence_verdict=
  converged_at_2 — colinear blades stabilize earlier than levers).
  Day 93: x-stroke first production seed added (cand_0030 from the Day 89
  x-stroke driver archive).

**Current tier assignment (Day 57 / Day 93):**

- **PRODUCTION (clears all 3 gates at n_seg=16 refined) — lever_then_lever:**
  - `cand_0024` — refined ratio **77.09** ✓, n_seg=16 max 1093 MPa ✓,
    vol_frac_above_1200 = 0.0%.
  - `cand_0007` — refined ratio **75.25** ✓, n_seg=16 max 1177 MPa ✓
    (narrow margin), vol_frac_above_1200 = 0.0%.
  - `cand_0052__t1_n3` — Day 57 cand_0052-lineage replacement (single
    blade-pair addition on mount_anchor, n=2→3). Refined ratio
    **73.1** ✓, n_seg=16 max **946 MPa** ✓ (converged_at_16),
    vol_frac_above_1200 = 0.0%. Architecture lives in
    `runs_gen3/wli_v0/day55_cand_0052_sweep_*/tier1_archive/`
    (preserves provenance from the sweep that produced it).
  - `wli_50_1_cand_0067` — Day 93 first WLI 50:1 production seed.
    Refined ratio **56.66** ✓ (per-spec band [35, 65] @ multiplier 0.7-1.3),
    n_seg=16 max **766.5 MPa** ✓ (converged_at_2), vol_frac_above_1200 = 0.0%.
    Lowest-bending-stress candidate from the Day 90 driver smoke's
    sign-ok-in-band cohort (7/21 sign-ok in [35, 65]).

- **PRODUCTION (kinematically and refined-stress credible; geometric
  manufacturability pending M1/M2 — see Q-Day98-PG-spacing) — parallel_guide:**
  - `parallel_guide_cand_0001` — Day 85 y-stroke production seed.
    Kinematically valid + refined-stress gates clear at n_seg=8.
    Geometric crossing audit intentionally xfailed (stored blade_spacing_mm=40
    predates the Day 98 schema tightening; will resolve when M1 offset-endpoint
    compiler lands and seeds are regenerated).
  - `parallel_guide_x_cand_0030` — Day 93 first x-stroke production seed.
    Refined ratio **1.0005** ✓, n_seg=8 max combined **14.14 MPa** ✓
    (converged_at_2), vol_frac_above_1200 = 0.0%. Lowest-combined-stress
    candidate from the Day 89 x-stroke driver audit (4/4 in-band).
    Same geometric-manufacturability caveat as cand_0001 above.

- **REFERENCE (provenance only; not gate-clearing):**
  - `cand_0052` baseline — refined ratio 77.38 ✓ in [70,130] but
    n_seg=16 max **1243 MPa ✗** with vol_frac_above_1200 ≈ 0.97%.
    Day 57 demoted from reserve to reference after `cand_0052__t1_n3`
    was promoted to production. Retained for architectural provenance
    and as a max-amplification reference baseline.

History:
- Day 48 promoted 4 members from the Day 46-47 Q41(c) seeded-refinement cohort.
- Day 51 demoted `cand_0083` after the n_seg=16 credibility audit
  confirmed converged_at_16 max stress 1778 MPa (well above 1200 MPa,
  vol_frac_above_1200 ≈ 0.27%).
- Day 53 refined-ratio audit covered cand_0024 + cand_0007 + 22 Day 52
  variants; established surrogate over-predicts ratio by 15-25%.
- Day 54 codified the refined-fidelity verification policy.
- Day 55 audited cand_0052 refined ratio (77.38, in band) and corrected
  the tier wording per reviewer Day 54 packet F1: cand_0052 is reserve,
  not production.
- Day 57 implemented typed tier API per reviewer Day 55 packet F1:
  added ``tier`` Literal field + refined-fidelity metric fields to
  ``CanonicalSeedRef``; ``load_canonical_seed_pool`` now defaults to
  production-only with ``include_reserve`` / ``include_reference``
  opt-in flags. Reviewer-conditional cand_0052 swap executed:
  ``cand_0052__t1_n3`` (single-pair-addition rescue, all 3 gates clear
  at n_seg=16) replaces baseline cand_0052 in the production tier;
  baseline cand_0052 demoted to reference tier for provenance.
- Day 93 promoted WLI 50:1 first production seed (wli_50_1_cand_0067)
  and parallel_guide x-stroke first production seed (parallel_guide_x_cand_0030).
  WLI 200:1 promotion deferred — Day 92 seed-44 FSR ratios were at coarse
  n_seg=1 fidelity; at n_seg=16 the ratio collapsed to ~87 (outside [140,260])
  and bending exceeded 3000 MPa. Stop condition respected; no 200:1 seed added.

See:
- `docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md` (promotion)
- `docs/experiments/2026-05-10-gen3-v1-day50-noise-plumbing-and-nseg16-bracket.md` (cand_0024 + cand_0083 bracket)
- `docs/experiments/2026-05-10-gen3-v1-day51-cohort-completion-and-pool-demotion.md` (full cohort + cand_0083 demotion)
- `docs/experiments/2026-05-10-gen3-v1-day52-input-flexure-stress-relief.md` (Day 52 sweep)
- `docs/experiments/2026-05-10-gen3-v1-day53-refined-ratio-audit.md` (Day 53 refined-ratio audit)
- `docs/reviewer/2026-05-10-gen3-day50-noise-nseg16-reviewer-packet.md` (demotion authorization)
- `docs/reviewer/2026-05-10-gen3-day53-refined-ratio-reviewer-packet.md` (refined-fidelity policy authorization)

Pool members are referenced by source archive + candidate ID rather than
inlined genomes, so the pool stays in lockstep with the on-disk
artifacts and stays trivially auditable.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Literal, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]


SeedTier = Literal["production", "reserve", "reference"]


# Day 86 reviewer F2: per-family production-tier gate policy. Used by
# tests + audit tooling to assert that a CanonicalSeedRef is consistent
# with its family's declared gate contract. Mirrors the per-family ratio
# band auto-derivation in scripts/day71_parallel_guide_v0_audit.py
# (Day 82) but applies at canonical-pool admission time rather than
# per-archive shortlist time.
#: ``acceptance_tier`` tier values (added 2026-05-15 per Q-CP-1 scaffold-tier decision).
#:
#: ``"refined"`` — the family declares production-credible refined-fidelity gates
#:  (n_seg ≥ 8). All Phase-D-style pins (CR convergence, refined signed_ratio,
#:  refined stress, parasitic-x) must clear at ``n_seg_required`` before a
#:  canonical seed is admitted. Production seeds for ``lever_then_lever`` and
#:  ``parallel_guide`` clear at this tier.
#:
#: ``"surrogate"`` — the family is research-tier; the structural near-mechanism
#:  identified by the 2026-05-15 Q-CP-1 anchored-spine evidence-hardening arc
#:  blocks refined-fidelity CR convergence on the default v0b candidate, and
#:  six rigid-stub topological remediations were all falsified. Per the
#:  user-authorized policy decision on 2026-05-15, the family is accepted at
#:  surrogate fidelity: kinematics + linear FEA stress + finite-stroke surrogate
#:  ratio (no refined CR required). See
#:  ``docs/workflows/scaffold-tier-acceptance.md`` for the operational contract.
#:  Pin B5 (refined CR convergence) remains XFAIL-STRICT as a tripwire — if it
#:  ever XPASSes (e.g., after a future Lagrange / rigid-body constraint
#:  reformulation lands), revisit the tier policy. M5 promotion under this
#:  tier requires a v0b genome that clears the surrogate gates, not refined.
#:
#: ``"unsupported"`` — the current Gen 3 primitive library cannot
#:  faithfully encode the family's intended kinematic, established
#:  by the family's pre-search viability gate
#:  (`scripts/check_family_viability.py`) returning UNSUPPORTED with
#:  a near-unity bypass or sign mismatch. Families in this tier are
#:  captured-negative references: they stay registered in
#:  COMPOSITE_FAMILIES + FAMILY_GATE_POLICY for evidence-trail
#:  purposes, but canonical-pool admission MUST refuse them. NSGA-II
#:  search MUST skip them. M5 ``bridge_compound`` (v0) and
#:  ``bridge_compound_v1`` (v1 P-α) are the current examples — both
#:  achieve |R|≈1.0 against non-unity targets via rigid-frame
#:  kinematic bypass; resolution awaits Q-M5-bridge-primitives.
FAMILY_GATE_POLICY: dict[str, dict] = {
    "lever_then_lever": {
        # Day 90: ``ratio_band`` is preserved as the WLI v0 100:1
        # canonical hardcoded band so existing audit JSON / fixtures
        # remain byte-compatible. ``ratio_band_multiplier`` (new Day 90)
        # is the spec-aware band: ``[target * lo, target * hi]`` derived
        # at audit time via :func:`derive_family_ratio_band`. For WLI v0
        # 100:1 the multiplier produces (70.0, 130.0) — identical to the
        # legacy hardcoded band.
        "ratio_band": (70.0, 130.0),
        "ratio_band_multiplier": (0.7, 1.3),
        "max_stress_mpa": 1200.0,
        "max_vol_frac_above_target": 0.0,  # strict zero
        "n_seg_required": 16,
        # Day 87 reviewer F2: explicit sign contract. WLI v0 motion_transforms[0]
        # has sign="same"; refined_signed_ratio must therefore be positive.
        "expected_sign": +1,
        # Day 87 reviewer F1: authoritative stress field for the policy's
        # max_stress_mpa gate. lever_then_lever is bending-dominated
        # (lever-driven amplification); the bending-only stress proxy
        # is the right gate at WLI v0 fidelity.
        "authoritative_stress_field": "bending",
        # 2026-05-15 Q-CP-1 scaffold-tier decision (no behavior change to
        # this family; field added uniformly across all families).
        "acceptance_tier": "refined",
    },
    "parallel_guide": {
        # Day 85 promotion: target ratio 1.0, band 4x margin per Day 82
        # auto-derive convention narrowed to a tighter [0.5, 2.0] for the
        # canonical-pool admission contract (production seeds must be
        # closer to target than the audit shortlist's broader [0.25, 4.0]).
        # Day 90: ``ratio_band_multiplier`` (0.5, 2.0) reproduces the same
        # band for parallel_guide_v0 target=1.0; future 1:N or N:1 guide
        # variants get the right band auto-derived.
        "ratio_band": (0.5, 2.0),
        "ratio_band_multiplier": (0.5, 2.0),
        "max_stress_mpa": 1200.0,
        "max_vol_frac_above_target": 0.0,
        # parallel_guide colinear blades stabilize at low n_seg; the
        # diagnostic's converged_at_2 verdict is sufficient evidence and
        # the audit_n_seg_used=8 retained-level is the policy contract.
        "n_seg_required": 8,
        # Day 87 reviewer F2: parallel_guide_v0 motion_transforms[0] has
        # sign="same"; refined_signed_ratio must be positive.
        "expected_sign": +1,
        # Day 87 reviewer F1: parallel_guide can be axial-dominated
        # (Day 71-73 showed compound_only/stacked_compound at 5742 MPa
        # axial / 0 MPa bending); the combined stress field
        # max(bending, axial) is the load-bearing gate metric. A future
        # parallel_guide seed with low bending + high axial would silently
        # pass a bending-only gate; combined catches it.
        "authoritative_stress_field": "combined",
        # 2026-05-15 Q-CP-1 scaffold-tier decision: parallel_guide remains
        # production refined-tier (parallel_guide_cand_0001 +
        # parallel_guide_cand_0030 clear refined gates at n_seg=8).
        "acceptance_tier": "refined",
    },
    "compound_parallelogram": {
        # Day 97+ first-class compiler (Task 3 landed Dec commit 64bf8c7).
        # compound_parallelogram is a 1:1 carrier-class collinear translation
        # device (same-sign, same-axis input → output per design spec §2).
        # Ratio band ±5% matches the per-family convention for 1:1 devices
        # (parallel_guide uses 0.5-2.0 with target=1.0; compound_parallelogram
        # target=1.0 gives equivalent [0.95, 1.05] @ multiplier 1.0).
        "ratio_band": (0.95, 1.05),
        "ratio_band_multiplier": (0.95, 1.05),
        "max_stress_mpa": 1200.0,
        "max_vol_frac_above_target": 0.0,
        # Pre-2026-05-15 the field was ``n_seg_required=16`` (refined fidelity
        # parity with lever_then_lever). The Q-CP-1 Option B-Bilateral
        # eigenvector probe (commit ae5beaa) and the 2026-05-15 6-variant
        # remediation harness established that the default v0b candidate has
        # a structural near-mechanism at refined fidelity (mode 0 at
        # λ_min = 0.098, axis_bias 0.660 y, upper_right_blade_NN__tgt cluster
        # translating against output centroid) that no rigid-stub topological
        # remediation can suppress without distorting the actuation kinematics
        # (B3 signed_ratio destroyed in every variant that clears B5). Per
        # the user's 2026-05-15 scaffold-tier policy decision, the family is
        # accepted at surrogate fidelity: kinematics + linear FEA + finite-
        # stroke surrogate ratio. The n_seg_required field is preserved as
        # the LEGACY refined-fidelity contract (Pin B5 stays xfail-strict
        # against this), and a separate ``surrogate_n_seg_required`` field
        # is the active admission gate for surrogate-tier seeds. See
        # docs/workflows/scaffold-tier-acceptance.md for the contract.
        "n_seg_required": 16,
        "surrogate_n_seg_required": 1,
        # Design spec §2: input axis → output axis same-sign carrier translation.
        "expected_sign": +1,
        # 4-blade carrier flexure under collinear load has both bending
        # (perpendicular-to-load blade-pair stiffness) and axial (along-load
        # blade-pair stiffness) contributions; combined stress field is the
        # authoritative gate metric (mirrors parallel_guide policy shape).
        "authoritative_stress_field": "combined",
        # 2026-05-15 Q-CP-1 scaffold-tier decision. compound_parallelogram_v0b
        # is accepted at surrogate fidelity. Pin B5 remains XFAIL-STRICT as a
        # tripwire — if it ever XPASSes (e.g., after a future Lagrange /
        # rigid-body constraint reformulation), revisit the tier policy.
        "acceptance_tier": "surrogate",
    },
    "bridge_compound": {
        # M5 (2026-05-15): bridge_compound_v0 — two angled compound-
        # parallelogram arms converging on a central output bar. 2:1
        # amplification target. SCAFFOLD-TIER ONLY (inherits v0b's
        # structural near-mechanism pathology — each arm contains a
        # compound_parallelogram sub-stage). The legacy n_seg_required
        # = 16 field stays as the refined-tier tripwire (Pin B5-analog
        # at n_seg=16, xfail-strict); refined-fidelity CR convergence
        # is not required for admission.
        # Tightened 2026-05-15 per
        # docs/reviewer/2026-05-15-gen3-m5-bridge-compound-reviewer-packet.md
        # F1: original (0.5, 1.5) band [1.0, 3.0] admitted the M5 search's
        # 1.03-ratio candidates as gate-clear despite the 2.0 target — the
        # executable policy disagreed with the experiment's own verdict
        # ("would launder a ratio mismatch into the canonical pool"). New
        # band (0.85, 1.15) × 2.0 = [1.7, 2.3] enforces a 15% margin
        # around the 2:1 target; cand_0272 at ratio 1.036 now correctly
        # fails admission. A future bridge_compound_v1 wiring that
        # actually delivers ~2:1 (per Q-M5-bridge-wiring) will land in
        # this band; the current wiring will not.
        # 2026-05-15 reframe Commit 3: acceptance_tier changed from
        # "surrogate" to "unsupported". The pre-search viability gate
        # (scripts/check_family_viability.py) returned UNSUPPORTED via
        # near-unity bypass (|R|≈1.0 against target R=2.0). The
        # canonical-pool admission test now refuses promotion regardless
        # of ratio_band values. See docs/family-library.md and
        # docs/OPEN_DESIGN_QUESTIONS.md Q-M5-bridge-primitives.
        "ratio_band": (1.7, 2.3),
        "ratio_band_multiplier": (0.85, 1.15),
        "max_stress_mpa": 1200.0,
        "max_vol_frac_above_target": 0.0,
        "n_seg_required": 16,  # legacy refined-tier tripwire; not exercised under unsupported tier
        "surrogate_n_seg_required": 1,
        "expected_sign": +1,
        "authoritative_stress_field": "combined",
        "acceptance_tier": "unsupported",
    },
    "bridge_compound_v1": {
        # M5-v1 P-α captured-negative reference (2026-05-15). The default
        # genome achieves |R|=1.0002 against target R=0.5 (physical G=2
        # amplifier per interpretation α). The kinematic-path bypass is at
        # the primitive-library level (no pin-jointed truss bar) per
        # docs/OPEN_DESIGN_QUESTIONS.md Q-M5-bridge-primitives; resolution
        # deferred. acceptance_tier="unsupported" formally encodes this:
        # canonical-pool admission refuses regardless of ratio_band values
        # below. NSGA-II search MUST skip via the pre-search viability gate
        # (scripts/check_family_viability.py).
        "ratio_band": (0.425, 0.575),
        "ratio_band_multiplier": (0.85, 1.15),
        "max_stress_mpa": 1200.0,
        "max_vol_frac_above_target": 0.0,
        "n_seg_required": 16,  # legacy field; not exercised under unsupported tier
        "expected_sign": +1,
        "authoritative_stress_field": "combined",
        "acceptance_tier": "unsupported",
    },
}


def derive_family_ratio_band(family_id: str, spec) -> tuple[float, float]:
    """Return the per-spec ratio band for ``family_id``.

    Day 90: production-tier ratio bands are spec-aware. If the family's
    policy declares ``ratio_band_multiplier``, the band is derived as
    ``[target * lo, target * hi]`` from
    ``spec.motion_transforms[0].ratio_input_to_output`` (preferred path —
    works correctly for sibling specs like WLI 50:1 / 200:1 that share
    the same family). Otherwise the policy's hardcoded ``ratio_band`` is
    returned (legacy behaviour).

    Raises ``KeyError`` for unknown ``family_id`` (matches the policy
    dict's natural lookup behaviour).

    Examples:
        >>> from flexure_designer_gen3.wli_v0 import wli_v0_spec
        >>> derive_family_ratio_band("lever_then_lever", wli_v0_spec())
        (70.0, 130.0)
        >>> from flexure_designer_gen3.wli_ratio_variants import wli_50_1_spec
        >>> derive_family_ratio_band("lever_then_lever", wli_50_1_spec())
        (35.0, 65.0)
    """
    policy = FAMILY_GATE_POLICY[family_id]
    multiplier = policy.get("ratio_band_multiplier")
    if multiplier is not None:
        target = abs(float(spec.motion_transforms[0].ratio_input_to_output))
        lo, hi = multiplier
        return (float(lo) * target, float(hi) * target)
    lo, hi = policy["ratio_band"]
    return (float(lo), float(hi))


@dataclass(frozen=True)
class CanonicalSeedRef:
    """Canonical-pool seed reference.

    Day 57 (reviewer Day 55 packet F1): the typed `tier` field is the
    machine-readable tier semantics that previously lived only in
    docstring prose. Tiers:

    - `"production"` — clears the family's declared gate policy
      (see :data:`FAMILY_GATE_POLICY` for per-family ratio band, max
      stress, vol_frac, and n_seg fidelity contracts; e.g. WLI v0
      lever_then_lever uses ratio in [70, 130] @ n_seg=16,
      parallel_guide uses ratio in [0.5, 2.0] @ n_seg=8).
    - `"reserve"` — clears at least one gate but not all; held back
      pending design-side or stress-relief follow-up before promotion.
    - `"reference"` — historical provenance; not gate-clearing, kept
      as an architectural reference / max-amplification baseline.

    Refined-fidelity metric fields (default `None`) carry the policy
    values backing the tier assignment. The original
    `finite_signed_ratio` / `in_plane_stress_mpa` / `closeness` fields
    are retained as IN-LOOP / surrogate-fidelity values from the
    promotion-time Day 47-48 cohort, NOT the refined-fidelity policy
    values; downstream code that needs gate-clearance evidence should
    read the `refined_*` fields.
    """

    candidate_id: str
    archive_path: Path
    family_id: str
    finite_signed_ratio: float
    in_plane_stress_mpa: float
    closeness: float
    note: str
    tier: SeedTier = "production"
    refined_n_seg: Optional[int] = None
    refined_signed_ratio: Optional[float] = None
    refined_max_bending_stress_proxy_in_plane_mpa: Optional[float] = None
    refined_vol_frac_above_1200: Optional[float] = None
    # Day 87 (reviewer Day 86 packet F1 + F2): refined sign-honesty + axial
    # + combined stress evidence so the canonical-pool admission test can
    # enforce family-specific policy without conflating bending-only
    # max_stress with axial-dominated load paths. None defaults preserve
    # backward compat for pre-Day-87 lever_then_lever production entries
    # whose Day 47-Day 57 audits predated Day 73 axial productization.
    refined_sign_ok: Optional[bool] = None
    refined_max_axial_stress_proxy_mpa: Optional[float] = None
    refined_max_combined_stress_proxy_mpa: Optional[float] = None

    @property
    def candidate_dir(self) -> Path:
        return self.archive_path / "candidates" / self.candidate_id


CANONICAL_SEED_POOL_LEVER_THEN_LEVER: tuple[CanonicalSeedRef, ...] = (
    # ---- PRODUCTION TIER (clears all 3 gates at n_seg=16 refined) ----
    CanonicalSeedRef(
        candidate_id="lever_then_lever_cand_0007",
        archive_path=REPO_ROOT / "runs_gen3/wli_v0/20260509T203308Z",
        family_id="lever_then_lever",
        finite_signed_ratio=97.12,
        in_plane_stress_mpa=477.7,
        closeness=0.0288,
        note=(
            "lowest in-loop sub-yield stress in [+70,+130] band "
            "(Day 47 Q41(c) v0.4 seed 99). Refined-fidelity policy "
            "(Day 54): clears all 3 gates at n_seg=16."
        ),
        tier="production",
        refined_n_seg=16,
        refined_signed_ratio=75.25,
        refined_max_bending_stress_proxy_in_plane_mpa=1177.0,
        refined_vol_frac_above_1200=0.0,
        # Day 89 backfill (sign-honesty parity with parallel_guide_cand_0001).
        # Axial reading is high — expected for lever-driven amplification where
        # the rigid couplers transmit large axial loads; bending stays the
        # authoritative_stress_field for lever_then_lever per Day 87 policy.
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=9047.8,
        refined_max_combined_stress_proxy_mpa=9047.8,
    ),
    CanonicalSeedRef(
        candidate_id="lever_then_lever_cand_0024",
        archive_path=REPO_ROOT / "runs_gen3/wli_v0/20260509T203314Z",
        family_id="lever_then_lever",
        finite_signed_ratio=101.71,
        in_plane_stress_mpa=510.6,
        closeness=0.0171,
        note=(
            "seed-137 basin representative (Day 47 Q41(c) v0.4 seed 137). "
            "Refined-fidelity policy (Day 54): clears all 3 gates at "
            "n_seg=16; lowest refined max stress in the pool."
        ),
        tier="production",
        refined_n_seg=16,
        refined_signed_ratio=77.09,
        refined_max_bending_stress_proxy_in_plane_mpa=1093.0,
        refined_vol_frac_above_1200=0.0,
        # Day 89 backfill (sign-honesty parity with parallel_guide_cand_0001).
        # Axial reading is high — expected for lever-driven amplification;
        # bending stays the authoritative_stress_field per Day 87 policy.
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=9331.1,
        refined_max_combined_stress_proxy_mpa=9331.1,
    ),
    CanonicalSeedRef(
        # Day 57 promotion (reviewer Day 55 conditional authorization):
        # cand_0052__t1_n3 replaces baseline cand_0052 in the production
        # tier. Architecture lives in the Day 55 sweep dir; identical
        # genome to cand_0052 except n_blade_pairs 2 → 3 on mount_anchor.
        candidate_id="cand_0052__t1_n3",
        archive_path=REPO_ROOT / "runs_gen3/wli_v0/day55_cand_0052_sweep_20260510T001004Z/tier1_archive",
        family_id="lever_then_lever",
        # In-loop / surrogate-fidelity numbers from the Day 55 surrogate
        # pass on the variant. Used only for backward-compat with
        # consumers that read the legacy fields.
        finite_signed_ratio=88.39,
        in_plane_stress_mpa=379.6,
        closeness=0.116,
        note=(
            "Day 57 cand_0052-lineage replacement (reviewer Day 55 "
            "conditional authorization). Single-step n_blade_pairs change "
            "(2 → 3) on mount_anchor; identical to cand_0052 baseline "
            "otherwise. Refined-fidelity policy (Day 54): clears all 3 "
            "gates at n_seg=16 with converged_at_16 verdict. Replaces "
            "baseline cand_0052 in the production tier; baseline "
            "cand_0052 retained as 'reference' tier for provenance."
        ),
        tier="production",
        refined_n_seg=16,
        refined_signed_ratio=73.1,
        refined_max_bending_stress_proxy_in_plane_mpa=946.0,
        refined_vol_frac_above_1200=0.0,
        # Day 89 backfill (sign-honesty parity with parallel_guide_cand_0001).
        # Axial reading is high — expected for lever-driven amplification;
        # bending stays the authoritative_stress_field per Day 87 policy.
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=8858.3,
        refined_max_combined_stress_proxy_mpa=8858.3,
    ),
    # ---- Day 93: WLI 50:1 first production seed ----
    CanonicalSeedRef(
        # Day 93 promotion (user-authorized 2026-05-10 evening): first
        # production seed for the lever_then_lever family at 50:1
        # amplification target. Selected by lowest refined max bending
        # stress from the 7 sign-ok-in-[35,65] cohort in the Day 90
        # driver smoke (runs_gen3/wli_50_1/20260510T182251Z/). Fresh
        # n_seg=16 audit confirmed all 3 gates clear (ratio in [35, 65]
        # via multiplier 0.7-1.3; bending ≤ 1200 MPa; vol_frac = 0.0).
        # Note: the per-spec ratio band [35, 65] is derived at gate-check
        # time via derive_family_ratio_band(family_id, spec); the hardcoded
        # policy["ratio_band"] = (70, 130) is the WLI v0 100:1 legacy band
        # and does NOT apply to this 50:1 seed. The pool admission test
        # uses derive_family_ratio_band to apply the correct per-spec gate.
        # candidate_id matches the actual on-disk directory name; the archive_path
        # provides spec-disambiguation (50:1 vs 100:1 archives are separate dirs).
        candidate_id="lever_then_lever_cand_0067",
        archive_path=REPO_ROOT / "runs_gen3/wli_50_1/20260510T182251Z",
        family_id="lever_then_lever",
        # In-loop surrogate finite-stroke ratio from the Day 90 FSR pool.
        finite_signed_ratio=58.58,
        in_plane_stress_mpa=700.76,
        closeness=0.1716,  # |target - sr| / target = |50 - 58.58| / 50
        note=(
            "Day 93 first WLI 50:1 production seed. Refined n_seg=16 ratio "
            "56.66 / bending 766.5 MPa / converged_at_2. Lowest-bending-stress "
            "sign-ok candidate from Day 90 driver smoke's [35, 65] cohort "
            "(7 sign-ok in band; cand_0067 wins by bending over cand_0070 "
            "at 803.9 MPa and cand_0049 at 820.6 MPa). Per-spec ratio band "
            "[35, 65] derived via ratio_band_multiplier (0.7, 1.3) × target 50."
        ),
        tier="production",
        refined_n_seg=16,
        refined_signed_ratio=56.6586,
        refined_max_bending_stress_proxy_in_plane_mpa=766.5,
        refined_vol_frac_above_1200=0.0,
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=11595.1,
        refined_max_combined_stress_proxy_mpa=11595.1,
    ),
    # ---- REFERENCE TIER (provenance only; not gate-clearing) ----
    CanonicalSeedRef(
        candidate_id="lever_then_lever_cand_0052",
        archive_path=REPO_ROOT / "runs_gen3/wli_v0/20260509T203308Z",
        family_id="lever_then_lever",
        finite_signed_ratio=99.71,
        in_plane_stress_mpa=491.3,
        closeness=0.0029,
        note=(
            "Day 47 Q41(c) v0.4 seed 99 baseline. Refined-fidelity policy "
            "(Day 54): clears sign + ratio gates (refined ratio 77.38 in "
            "[70,130]) but FAILS stress gate (n_seg=16 max 1243 MPa, "
            "vol_frac_above_1200 ≈ 0.97%). Day 57 demoted from reserve to "
            "reference tier after cand_0052__t1_n3 (single-pair-addition "
            "rescue) was promoted to the production tier in its place."
        ),
        tier="reference",
        refined_n_seg=16,
        refined_signed_ratio=77.38,
        refined_max_bending_stress_proxy_in_plane_mpa=1243.0,
        refined_vol_frac_above_1200=0.0097,
    ),
)


# Day 85 (Q49 b user-authorized post-Day-84 cleanup): first parallel_guide
# production seed. Day 85 driver run + audit on the rebuilt evaluated-path
# round-trip showed cand_0001 as best-in-cohort — refined ratio 1.001,
# bending 14.45 MPa, axial 0.10 MPa, combined 14.45 MPa, all 3 gates clear
# at audit_n_seg_used=8 (convergence_verdict=converged_at_2 — colinear
# blades stabilize earlier than levers; the diagnostic's conditional
# n_seg=16 step wasn't triggered).
# The persisted architecture.json carries non-null `genome_active_params`
# on every edge per the Day 85 reviewer F1 fix, so a reload from this
# archive correctly preserves the rigid-coupler / inactive-blade-param
# search policy (mount_anchor, frame_inner, stage_inner, stage_to_output,
# actuator_stem all locked; blade_top + blade_bottom only mutate
# blade_thickness_mm + n_blade_pairs).
CANONICAL_SEED_POOL_PARALLEL_GUIDE: tuple[CanonicalSeedRef, ...] = (
    # ---- PRODUCTION TIER (clears all 3 gates at refined fidelity) ----
    CanonicalSeedRef(
        candidate_id="parallel_guide_cand_0001",
        archive_path=REPO_ROOT / "runs_gen3/parallel_guide_v0/20260510T145713Z",
        family_id="parallel_guide",
        # In-loop / linear-FEA values: the parallel_guide composite reads
        # ratio=2.192 uniformly at linear-FEA (a known scoring-leverage
        # artifact for this family per Day 81-82 finding). The legacy
        # `finite_signed_ratio` here records the linear-FEA value for
        # backward-compat with consumers that read it; the refined-fidelity
        # values below are what the pool's gate-clearance evidence relies on.
        finite_signed_ratio=2.192,
        in_plane_stress_mpa=14.45,
        closeness=1.192,  # |target_ratio - linear_ratio| for target=1
        note=(
            "Day 85 first parallel_guide_v0 production seed. Refined-"
            "fidelity policy (Day 54 / Day 84): clears all 3 gates at "
            "audit_n_seg_used=8 (the level retained); convergence_verdict="
            "converged_at_2 — the diagnostic's stress proxy stabilizes "
            "by n_seg=2 because parallel_guide's blades are colinear "
            "elements with low rotation. The conditional n_seg=16 step "
            "wasn't needed. Refined ratio 1.001 vs target 1.000; "
            "bending 14.45 MPa and axial 0.10 MPa, both well under the "
            "1200 MPa target_yield. Persisted architecture.json carries "
            "non-null genome_active_params on every edge per Day 85 "
            "reviewer F1 fix; reload preserves the rigid-coupler / "
            "inactive-blade-param search policy."
        ),
        tier="production",
        refined_n_seg=8,
        refined_signed_ratio=1.001,
        refined_max_bending_stress_proxy_in_plane_mpa=14.45,
        refined_vol_frac_above_1200=0.0,
        # Day 87 (reviewer Day 86 F1 + F2): refined sign-honesty + axial
        # + combined stress evidence from Day 85 audit
        # (`day72_refined_audit_per_family.json` cand_0001 row).
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=0.10,
        refined_max_combined_stress_proxy_mpa=14.45,
    ),
    # ---- Day 93: parallel_guide x-stroke first production seed ----
    CanonicalSeedRef(
        # Day 93 promotion (user-authorized 2026-05-10 evening): first
        # production seed for the parallel_guide family's x-stroke variant.
        # Selected by lowest refined combined stress from the 4 gate-clearing
        # candidates in the Day 89 x-stroke driver smoke
        # (runs_gen3/parallel_guide_v0_x/20260510T172914Z/). Fresh audit
        # confirmed all 3 gates clear (ratio 1.0005 in [0.5, 2.0]; combined
        # 14.14 MPa ≤ 1200 MPa; vol_frac = 0.0; converged_at_2 @ n_seg=8).
        # Complements the Day 85 y-stroke seed (parallel_guide_cand_0001)
        # and demonstrates the parallel_guide family is truly axis-general,
        # not y-stroke-only. Same bending-dominated profile (axial = 0.09 MPa,
        # combined ≈ bending) as the y-stroke sibling.
        # candidate_id matches the actual on-disk directory name; the archive_path
        # encodes the x-stroke provenance (parallel_guide_v0_x archive, not y-stroke).
        candidate_id="parallel_guide_cand_0030",
        archive_path=REPO_ROOT / "runs_gen3/parallel_guide_v0_x/20260510T172914Z",
        family_id="parallel_guide",
        # In-loop surrogate finite-stroke ratio from the Day 89 FSR pool.
        finite_signed_ratio=1.0005,
        in_plane_stress_mpa=14.14,
        closeness=0.0005,  # |target - sr| / target = |1.0 - 1.0005| / 1.0
        note=(
            "Day 93 first parallel_guide x-stroke production seed. Refined "
            "ratio 1.0005 / combined 14.14 MPa / converged_at_2 / n_seg=8. "
            "Lowest-combined-stress gate-clearing candidate from the Day 89 "
            "x-stroke driver audit (4/4 cleared; cand_0030 wins by combined "
            "over cand_0017 at 14.15 MPa and cand_0002 at 16.72 MPa). "
            "Complements parallel_guide_cand_0001 (y-stroke Day 85 seed). "
            "The archive_path encodes x-stroke provenance; candidate_id matches "
            "the on-disk directory name (parallel_guide_v0_x archive)."
        ),
        tier="production",
        refined_n_seg=8,
        refined_signed_ratio=1.0005,
        refined_max_bending_stress_proxy_in_plane_mpa=14.14,
        refined_vol_frac_above_1200=0.0,
        refined_sign_ok=True,
        refined_max_axial_stress_proxy_mpa=0.09,
        refined_max_combined_stress_proxy_mpa=14.14,
    ),
)


CANONICAL_SEED_POOL_COMPOUND_PARALLELOGRAM: tuple[CanonicalSeedRef, ...] = (
    # Day 97+ first-class compiler (Task 3 landed commit 64bf8c7).
    # No production-tier seeds yet; the family is fresh on the policy registry
    # (Task 4 2026-05-13). Promotion workflows will follow the parallel_guide /
    # lever_then_lever pattern once search + audit confirms a candidate clears
    # the family's gate policy (ratio [0.95, 1.05], max stress ≤ 1200 MPa @ n_seg=16).
)


CANONICAL_SEED_POOL_BRIDGE_COMPOUND: tuple[CanonicalSeedRef, ...] = (
    # M5 scaffold-tier exploration (2026-05-15): no production seeds.
    # The bridge_compound_v0 family is acceptance_tier="unsupported"
    # (reframe Commit 3, 2026-05-15) — canonical-pool admission refuses
    # regardless of any ratio_band values. The pool stays empty by policy.
    # See docs/family-library.md and docs/OPEN_DESIGN_QUESTIONS.md
    # Q-M5-bridge-primitives for the resolution path.
)


CANONICAL_SEED_POOL_BRIDGE_COMPOUND_V1: tuple[CanonicalSeedRef, ...] = (
    # M5-v1 P-α captured-negative reference (2026-05-15). bridge_compound_v1
    # is acceptance_tier="unsupported" — no canonical-pool seed should
    # ever land here. Promotion is refused by the admission test.
)


def load_canonical_seed_pool(
    family_id: str = "lever_then_lever",
    *,
    include_reserve: bool = False,
    include_reference: bool = False,
) -> tuple[CanonicalSeedRef, ...]:
    """Return the canonical seed pool for the requested family.

    Day 57 (reviewer Day 55 packet F1): the default loader returns
    PRODUCTION-tier seeds only — those that clear all 3 gates at the
    declared verification fidelity (n_seg=16 refined for WLI v0).
    Research workflows that want the broader pool can opt-in via
    `include_reserve=True` (adds reserve-tier seeds) or
    `include_reference=True` (adds reference / historical seeds).

    Day 85: dispatches by `family_id`. Supported families:
      - `"lever_then_lever"` — WLI v0 amplification template.
      - `"parallel_guide"` — parallel_guide_v0 1:1 collinear translation.
      - `"compound_parallelogram"` — Day 97+ first-class carrier flexure (no
        production-tier seeds yet; pool awaits promotion workflow).
      - `"bridge_compound"` — M5 v0 captured-negative reference
        (acceptance_tier="unsupported"; pool always empty by policy).
      - `"bridge_compound_v1"` — M5-v1 P-α captured-negative reference
        (acceptance_tier="unsupported"; pool always empty by policy).

    Returns an empty tuple for unknown family_id values.
    """
    pool: tuple[CanonicalSeedRef, ...]
    if family_id == "lever_then_lever":
        pool = CANONICAL_SEED_POOL_LEVER_THEN_LEVER
    elif family_id == "parallel_guide":
        pool = CANONICAL_SEED_POOL_PARALLEL_GUIDE
    elif family_id == "compound_parallelogram":
        pool = CANONICAL_SEED_POOL_COMPOUND_PARALLELOGRAM
    elif family_id == "bridge_compound":
        pool = CANONICAL_SEED_POOL_BRIDGE_COMPOUND
    elif family_id == "bridge_compound_v1":
        pool = CANONICAL_SEED_POOL_BRIDGE_COMPOUND_V1
    else:
        return ()
    selected: list[CanonicalSeedRef] = []
    for ref in pool:
        if ref.tier == "production":
            selected.append(ref)
        elif ref.tier == "reserve" and include_reserve:
            selected.append(ref)
        elif ref.tier == "reference" and include_reference:
            selected.append(ref)
    return tuple(selected)


def production_seeds(family_id: str = "lever_then_lever") -> tuple[CanonicalSeedRef, ...]:
    """Return production-tier canonical seeds for the requested family.

    Production-tier seeds clear the family's declared gate policy (see
    :data:`FAMILY_GATE_POLICY` for per-family ratio band, max stress,
    vol_frac, and n_seg fidelity contracts). For WLI v0 lever_then_lever
    that's ratio in [70, 130] + max stress ≤ 1200 MPa @ n_seg=16; for
    parallel_guide_v0 it's ratio in [0.5, 2.0] + max stress ≤ 1200 MPa
    @ n_seg=8. This is the same set returned by
    ``load_canonical_seed_pool()`` with default flags. Provided as a
    named helper for callers that want to make the tier semantics
    explicit at the call site.
    """
    return load_canonical_seed_pool(family_id)


def reserve_seeds(family_id: str = "lever_then_lever") -> tuple[CanonicalSeedRef, ...]:
    """Return reserve-tier canonical seeds for the requested family.

    Reserve-tier seeds clear at least one but not all gates; held back
    pending design-side or stress-relief follow-up before promotion.
    The current pool has no reserve-tier members, so this returns an
    empty tuple.
    """
    return tuple(
        ref for ref in load_canonical_seed_pool(family_id, include_reserve=True)
        if ref.tier == "reserve"
    )


def reference_seeds(family_id: str = "lever_then_lever") -> tuple[CanonicalSeedRef, ...]:
    """Return reference-tier canonical seeds for the requested family.

    Reference-tier seeds carry historical / architectural provenance and
    are NOT gate-clearing. The current pool has one reference-tier
    member: baseline ``cand_0052`` (Day 57 demotion).
    """
    return tuple(
        ref for ref in load_canonical_seed_pool(family_id, include_reference=True)
        if ref.tier == "reference"
    )


def assert_pool_artifacts_exist() -> None:
    """Validate that every pool member's candidate dir + architecture.json exists.
    Raises FileNotFoundError if anything is missing.

    Day 57: walks ALL tiers (production + reserve + reference) since
    they all reference on-disk artifacts that must exist.
    Day 85: walks both family pools (lever_then_lever + parallel_guide).
    """
    for pool in (CANONICAL_SEED_POOL_LEVER_THEN_LEVER, CANONICAL_SEED_POOL_PARALLEL_GUIDE):
        for ref in pool:
            arch_json = ref.candidate_dir / "architecture.json"
            if not arch_json.is_file():
                raise FileNotFoundError(
                    f"canonical seed pool member missing artifact: {arch_json}"
                )
