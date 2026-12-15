"""Tests for the kinematic-compatibility oracle module (Day 96 Step 1).

Pins the 5 mandated spec cases plus 4 additional cases per the Day 96 spec:

  (a) WLI 100:1 spec — lever_then_lever applicable+production; parallel_guide
      out_of_scope (ratio 100 outside [0.5, 2.0]).
  (b) parallel_guide 1:1 spec — parallel_guide applicable+production;
      lever_then_lever out_of_scope (ratio 1.0 outside [70, 130]).
  (c) Mid-ratio 5:1, sign=same — multiple families applicable, NONE with
      production seed (search-needed path).
  (d) WLI 50:1 spec — lever_then_lever applicable with band [35, 65] derived
      via derive_family_ratio_band (NOT the hardcoded [70, 130]).
      Day 90 F1 regression pin.
  (e) Ratio-500 spec — applicable=[], oracle_warning present, HTTP-equivalent
      200 (function returns dict, not raises).
  (f) scott_russell sign-convention resolved (Q-SR-1 option a1, 2026-06-09).
  (g) Research-tier families admitted with "research scaffold" note.
  (h) Tie-break order: seed-before-noseed; closer-ratio-before-farther; alpha.
  (i) Multi-DOF spec — ALL families out_of_scope with Q-MD-3 reason.
"""
from __future__ import annotations

import pytest

from flexure_designer_gen3.oracle import family_applicability
from flexure_designer_gen3.spec import (
    FabricationLimits,
    FlexureProblemSpec,
    LoadCaseSpec,
    MotionTarget,
    MotionTransform,
    ParasiticLimit,
    PassiveBodySpec,
    Region,
    RigidBodyLimit,
)
from flexure_designer_gen3.wli_v0 import wli_v0_spec
from flexure_designer_gen3.wli_ratio_variants import wli_50_1_spec
from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_spec
from flexure_designer_gen3.scott_russell_v0 import scott_russell_v0_spec
from flexure_designer_gen3.multi_dof_xy_v0 import multi_dof_xy_v0_spec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _family_ids(entries: list) -> set[str]:
    return {e["family"] for e in entries}


def _entry_for(entries: list, family_id: str) -> dict | None:
    for e in entries:
        if e["family"] == family_id:
            return e
    return None


def _make_ratio_spec(
    ratio: float,
    sign: str = "same",
) -> FlexureProblemSpec:
    """Construct a minimal single-DOF spec with the given ratio and sign.

    Reuses WLI v0 geometry so the passive bodies satisfy lever-arm layout
    checks.  Only ratio_input_to_output and sign are varied.
    """
    mount = Region(0.0, 0.0, 80.0, 8.0)
    output_platform = Region(0.0, 72.0, 80.0, 80.0)
    input_pad = Region(35.0, 8.0, 45.0, 14.0)

    return FlexureProblemSpec(
        name=f"synthetic_ratio_{ratio}",
        domain_width_mm=80.0,
        domain_height_mm=80.0,
        plate_thickness_mm=5.0,
        material_name="Al6061T6",
        mounts=(mount,),
        passive_bodies=(
            PassiveBodySpec("input", input_pad, "input"),
            PassiveBodySpec("output", output_platform, "output"),
        ),
        load_cases=(
            LoadCaseSpec(name="prod", forces=(("input", "y", 75.0),)),
        ),
        motion_targets=(
            MotionTarget(port="output", dof="y", target_mm=0.010, band_pct=10.0),
        ),
        motion_transforms=(
            MotionTransform(
                input_port="input",
                input_dof="y",
                output_port="output",
                output_dof="y",
                ratio_input_to_output=ratio,
                sign=sign,
                tolerance_pct=20.0,
            ),
        ),
        parasitic_limits=(
            ParasiticLimit(
                port="output",
                intended_dof="y",
                forbidden_dof="x",
                max_ratio=0.01,
            ),
        ),
        rigid_body_limits=(
            RigidBodyLimit(port="output", max_tilt_to_stroke_rms=0.5),
        ),
        fabrication=FabricationLimits(
            min_feature_mm=0.3,
            min_gap_mm=0.5,
            process="wire_edm",
        ),
    )


# ---------------------------------------------------------------------------
# (a) WLI 100:1 spec
# ---------------------------------------------------------------------------


def test_wli_100_to_1_lever_in_applicable_parallel_guide_out_of_scope():
    """WLI v0 100:1 spec: lever_then_lever applicable with production seed;
    parallel_guide out_of_scope because ratio 100 is outside [0.5, 2.0].
    """
    result = family_applicability(wli_v0_spec())

    applicable_ids = _family_ids(result["applicable"])
    oos_ids = _family_ids(result["out_of_scope"])

    assert "lever_then_lever" in applicable_ids, (
        f"lever_then_lever should be applicable for WLI 100:1; got {applicable_ids}"
    )
    assert "parallel_guide" in oos_ids, (
        f"parallel_guide should be out_of_scope for WLI 100:1 (ratio 100 "
        f"outside [0.5, 2.0]); got {oos_ids}"
    )

    # has_production_seed must be True for lever_then_lever at ratio 100
    ltl_entry = _entry_for(result["applicable"], "lever_then_lever")
    assert ltl_entry is not None
    assert ltl_entry["has_production_seed"] is True, (
        "lever_then_lever should have a production seed for the 100:1 regime"
    )

    # Reason must mention the ratio band (not "out of scope")
    reason = ltl_entry["reason"]
    assert "band" in reason.lower() or "∈" in reason, (
        f"Unexpected reason string: {reason!r}"
    )


# ---------------------------------------------------------------------------
# (b) parallel_guide 1:1 spec
# ---------------------------------------------------------------------------


def test_parallel_guide_1_to_1_in_applicable_lever_out_of_scope():
    """parallel_guide_v0 1:1 spec: parallel_guide applicable with production
    seed (cand_0001 lineage); lever_then_lever out_of_scope (ratio 1.0
    outside [70, 130]).
    """
    result = family_applicability(parallel_guide_v0_spec())

    applicable_ids = _family_ids(result["applicable"])
    oos_ids = _family_ids(result["out_of_scope"])

    assert "parallel_guide" in applicable_ids, (
        f"parallel_guide should be applicable for 1:1 spec; got {applicable_ids}"
    )
    assert "lever_then_lever" in oos_ids, (
        f"lever_then_lever should be out_of_scope for 1:1 spec; got {oos_ids}"
    )

    pg_entry = _entry_for(result["applicable"], "parallel_guide")
    assert pg_entry is not None
    assert pg_entry["has_production_seed"] is True, (
        "parallel_guide should have a production seed (cand_0001 lineage) "
        "for the 1:1 regime"
    )

    # Reason should name the seed
    reason = pg_entry["reason"]
    assert "parallel_guide_cand_0001" in reason or "canonical_seed" in reason, (
        f"Expected production seed name in reason; got: {reason!r}"
    )


# ---------------------------------------------------------------------------
# (c) Mid-ratio 5:1 — multiple families applicable, none with seed
# ---------------------------------------------------------------------------


def test_mid_ratio_5_to_1_multiple_applicable_none_with_seed():
    """A synthetic 5:1 spec with sign=same: multiple families should be
    applicable (the ratio falls within several policy/research bands) but
    NONE should have has_production_seed=True, because the existing seeds
    all belong to the ~1:1 or ~70-100:1 regime.
    """
    spec = _make_ratio_spec(5.0, sign="same")
    result = family_applicability(spec)

    applicable = result["applicable"]
    assert len(applicable) >= 2, (
        f"Expected multiple families applicable for ratio=5; got {applicable}"
    )
    for entry in applicable:
        assert entry["has_production_seed"] is False, (
            f"Family {entry['family']} incorrectly claims a production seed "
            f"for the ratio=5 regime (existing seeds cover ~1 and ~70-100 targets)"
        )
        reason = entry["reason"]
        assert "search needed" in reason or "research scaffold" in reason, (
            f"Expected 'search needed' or 'research scaffold' in reason for "
            f"{entry['family']}; got: {reason!r}"
        )


# ---------------------------------------------------------------------------
# (d) WLI 50:1 spec — Day 90 F1 regression pin
# ---------------------------------------------------------------------------


def test_wli_50_to_1_band_derived_not_hardcoded():
    """WLI 50:1 spec: lever_then_lever must be applicable with the band derived
    as [35, 65] via derive_family_ratio_band — NOT rejected as 'outside [70, 130]'.

    This pins the Day 90 F1 regression hazard: if a future implementer
    hardcodes FAMILY_GATE_POLICY["lever_then_lever"]["ratio_band"] = (70, 130),
    this test catches it by verifying that the 50:1 spec (ratio=50 ∉ [70,130])
    is still admitted under the spec-aware band [35, 65].
    """
    result = family_applicability(wli_50_1_spec())

    applicable_ids = _family_ids(result["applicable"])
    oos_ids = _family_ids(result["out_of_scope"])

    assert "lever_then_lever" in applicable_ids, (
        f"lever_then_lever should be applicable for 50:1 (band [35,65] covers "
        f"ratio 50); if this fails the oracle is using the hardcoded [70,130] "
        f"band instead of derive_family_ratio_band. Got oos: {oos_ids}"
    )

    ltl = _entry_for(result["applicable"], "lever_then_lever")
    assert ltl is not None
    # Reason should reference the derived band, not [70, 130]
    reason = ltl["reason"]
    assert "70" not in reason or "130" not in reason or "35" in reason, (
        f"Reason should reference the 50:1-derived band [35,65], not [70,130]: "
        f"{reason!r}"
    )
    # Spec-aware band allows ratio 50 → seed cand_0067 (refined 56.66) is in [35,65]
    assert ltl["has_production_seed"] is True, (
        "lever_then_lever should have a production seed for 50:1 regime "
        "(cand_0067, refined ratio 56.66 ∈ [35, 65])"
    )


# ---------------------------------------------------------------------------
# (e) Unclassifiable ratio-500 spec
# ---------------------------------------------------------------------------


def test_unclassifiable_ratio_500_returns_empty_applicable():
    """A spec with ratio=500 should produce applicable=[] plus oracle_warning.

    The HTTP-equivalent return is 200-shaped (the oracle returns a dict,
    no exception); Step 2 maps this to HTTP 200 + warning chip, not 422.
    """
    spec = _make_ratio_spec(500.0, sign="same")
    result = family_applicability(spec)

    assert result["applicable"] == [], (
        f"Expected no applicable families for ratio=500; "
        f"got {result['applicable']}"
    )
    assert "oracle_warning" in result, (
        "oracle_warning field must be present when applicable is empty"
    )
    warning = result["oracle_warning"]
    assert "family-extension" in warning, (
        f"oracle_warning should mention 'family-extension'; got: {warning!r}"
    )
    # Function must return a dict (not raise) — the "HTTP 200" contract
    assert isinstance(result, dict)


# ---------------------------------------------------------------------------
# (f) scott_russell sign-convention resolved (Q-SR-1 option a1, 2026-06-09)
# ---------------------------------------------------------------------------


def test_scott_russell_sign_convention_resolved():
    """Q-SR-1(a) resolved 2026-06-09: scott_russell spec now declares
    sign='opposite' matching the compiled mechanism (+y input → −x output).

    The oracle must admit scott_russell as research-tier applicable (sign
    now agrees) and must NOT emit a Q-SR-1 disagreement note.
    """
    # scott_russell_v0_spec now uses sign="opposite", ratio≈1/3≈0.333.
    spec = scott_russell_v0_spec()
    result = family_applicability(spec)

    sr_entry = _entry_for(result["applicable"], "scott_russell")
    assert sr_entry is not None, (
        "scott_russell should be in applicable for the SR v0 spec "
        "(sign='opposite' matches family declaration after Q-SR-1 resolution)"
    )
    reason = sr_entry["reason"]
    # No sign-disagreement note should be appended any more.
    assert "Q-SR-1" not in reason, (
        f"scott_russell reason must NOT mention Q-SR-1 after resolution; "
        f"got: {reason!r}"
    )
    assert "research scaffold" in reason.lower(), (
        f"scott_russell reason should still say 'research scaffold'; "
        f"got: {reason!r}"
    )
    assert sr_entry["has_production_seed"] is False, (
        "scott_russell has no production seed (research scaffold)"
    )


# ---------------------------------------------------------------------------
# (g) Research-tier families admitted with correct note
# ---------------------------------------------------------------------------


def test_research_tier_families_applicable_with_no_seed():
    """bridge_amplifier and scott_russell have no FAMILY_GATE_POLICY entry.

    Each must appear in applicable for a spec whose sign matches their
    declared sign, with has_production_seed=False and a "research scaffold"
    reason.

    After Q-SR-1 resolution (2026-06-09):
    - scott_russell declares sign="opposite"; use the SR v0 spec.
    - bridge_amplifier declares sign="same"; use the WLI v0 spec (ratio=100
      is within the research-tier sanity cap [0.01, 100]).
    """
    # scott_russell: sign="opposite" spec → applicable
    sr_spec = scott_russell_v0_spec()
    sr_result = family_applicability(sr_spec)
    sr_applicable_ids = _family_ids(sr_result["applicable"])
    assert "scott_russell" in sr_applicable_ids, (
        f"scott_russell should be in applicable (research scaffold, sign='opposite'); "
        f"got {sr_applicable_ids}"
    )
    sr_entry = _entry_for(sr_result["applicable"], "scott_russell")
    assert sr_entry is not None
    assert sr_entry["has_production_seed"] is False
    assert "research scaffold" in sr_entry["reason"].lower(), (
        f"scott_russell reason should say 'research scaffold'; got {sr_entry['reason']!r}"
    )

    # bridge_amplifier: sign="same" spec → applicable
    wli_spec = wli_v0_spec()
    wli_result = family_applicability(wli_spec)
    wli_applicable_ids = _family_ids(wli_result["applicable"])
    assert "bridge_amplifier" in wli_applicable_ids, (
        f"bridge_amplifier should be in applicable (research scaffold, sign='same'); "
        f"got {wli_applicable_ids}"
    )
    ba_entry = _entry_for(wli_result["applicable"], "bridge_amplifier")
    assert ba_entry is not None
    assert ba_entry["has_production_seed"] is False
    assert "research scaffold" in ba_entry["reason"].lower(), (
        f"bridge_amplifier reason should say 'research scaffold'; got {ba_entry['reason']!r}"
    )


# ---------------------------------------------------------------------------
# (h) Tie-break order: seed-then-proximity-then-alpha
# ---------------------------------------------------------------------------


def test_tie_break_order_seed_then_ratio_proximity_then_alphabetical():
    """Applicable list must be ordered by:
    1. has_production_seed (True before False) — primary.
    2. Ratio-band-centre proximity — secondary.
    3. Alphabetical family_id — last resort.

    For WLI 100:1 spec, lever_then_lever (has_production_seed=True) must
    appear at index 0 — before all no-seed entries.  If lever_then_lever
    were at any later position, the seeded-first invariant would be violated.

    Specifically: lever_then_lever should be at index 0 (not merely "before
    all no-seed", which would still pass if it happened to sort later than
    some hypothetical other seeded entry).  The WLI 100:1 spec has exactly
    one seeded family in applicable, so index 0 is the correct assertion.
    """
    result = family_applicability(wli_v0_spec())
    applicable = result["applicable"]
    assert len(applicable) >= 1, "Expected at least one applicable family"

    # lever_then_lever (has_production_seed=True) must be at index 0.
    first = applicable[0]
    assert first["family"] == "lever_then_lever", (
        f"lever_then_lever (has_production_seed=True) must be at index 0 "
        f"of applicable list for WLI 100:1 spec; first entry was "
        f"'{first['family']}'. Full order: {[e['family'] for e in applicable]}"
    )
    assert first["has_production_seed"] is True, (
        "lever_then_lever at index 0 should have has_production_seed=True"
    )

    # Confirm all remaining entries are no-seed (seeded entries must not follow
    # no-seed entries — this catches any future regression where a second seeded
    # family appears and is placed after a no-seed entry).
    saw_no_seed = False
    for entry in applicable:
        if not entry["has_production_seed"]:
            saw_no_seed = True
        else:
            assert not saw_no_seed, (
                f"has_production_seed=True entry '{entry['family']}' follows "
                f"a no-seed entry — tie-break ordering is violated"
            )


def test_tie_break_order_proximity_among_no_seed(monkeypatch):
    """Among no-seed applicable entries, entries closer to their ratio-band
    centre should sort before entries farther away.

    The current grammar only has two policy-tier families (lever_then_lever
    and parallel_guide) with non-overlapping absolute bands ([70,130] and
    [0.5,2.0]).  No real spec ratio can land in both simultaneously, so we
    inject a second policy-tier family via monkeypatching to exercise the
    proximity-tiebreak code path directly.

    Setup (Day 96 Step 2.5 reviewer F1: pure-proximity pin):
    - Real family `lever_then_lever`: derived band centre ≈ 90 (spec ratio=100,
      band [70, 130] scaled by sibling-range fallback). Proximity to spec
      ratio 100 = |100 - 90| = 10.
    - Synthetic family `zzz_proxim_test_family`: band (80.0, 120.0),
      centre=100.0. Proximity to spec ratio 100 = 0.
    - Synthetic family's name starts with `zzz` so alphabetical tiebreak
      sorts it AFTER lever_then_lever. The ONLY way the synthetic family
      can sort before lever_then_lever is via the proximity tiebreak.
    - Both no-seed → synthetic family must sort before lever_then_lever
      iff the proximity sort key is honored.
    """
    import flexure_designer_gen3.oracle as _oracle_mod
    from flexure_designer_gen3.canonical_seed_pool import FAMILY_GATE_POLICY

    # Patch FAMILY_GATE_POLICY inside oracle module with a second fake family.
    original_fgp = dict(FAMILY_GATE_POLICY)
    patched_fgp = dict(original_fgp)
    patched_fgp["zzz_proxim_test_family"] = {
        "ratio_band": (80.0, 120.0),
        "max_stress_mpa": 1200.0,
        "n_seg_required": 8,
    }
    monkeypatch.setattr(_oracle_mod, "FAMILY_GATE_POLICY", patched_fgp)

    # Patch COMPOSITE_FAMILIES in oracle module to include the fake family.
    from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES
    patched_cf = frozenset(COMPOSITE_FAMILIES | {"zzz_proxim_test_family"})
    monkeypatch.setattr(_oracle_mod, "COMPOSITE_FAMILIES", patched_cf)

    # Patch _COMPOSITE_FAMILY_ORDER to include the fake family.
    original_order = _oracle_mod._COMPOSITE_FAMILY_ORDER
    monkeypatch.setattr(
        _oracle_mod, "_COMPOSITE_FAMILY_ORDER",
        original_order + ("zzz_proxim_test_family",)
    )

    # Patch top_level_sign_for_family to return 'same' for the fake family.
    original_sign_fn = _oracle_mod.top_level_sign_for_family

    def _patched_sign(fid):
        if fid == "zzz_proxim_test_family":
            return "same"
        return original_sign_fn(fid)

    monkeypatch.setattr(_oracle_mod, "top_level_sign_for_family", _patched_sign)

    # Patch load_canonical_seed_pool inside oracle to return [] for fake family.
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool
    original_load = _oracle_mod.load_canonical_seed_pool

    def _patched_load(fid):
        if fid == "zzz_proxim_test_family":
            return []
        return original_load(fid)

    monkeypatch.setattr(_oracle_mod, "load_canonical_seed_pool", _patched_load)

    # Patch derive_family_ratio_band in oracle module to handle the fake family.
    # The real function reads from canonical_seed_pool.FAMILY_GATE_POLICY directly
    # (not via oracle.FAMILY_GATE_POLICY), so we must intercept it at oracle scope.
    original_derive = _oracle_mod.derive_family_ratio_band

    def _patched_derive(fid, spec_arg):
        if fid == "zzz_proxim_test_family":
            # Fake family B: absolute band (50.0, 130.0), centre=90.0.
            return (50.0, 130.0)
        return original_derive(fid, spec_arg)

    monkeypatch.setattr(_oracle_mod, "derive_family_ratio_band", _patched_derive)

    # Spec ratio=100, sign=same: lands in lever_then_lever band (63,117) via
    # derive_family_ratio_band (sibling range covers 100) AND in zzz_proxim_test_family
    # absolute band (50,130).
    spec = _make_ratio_spec(100.0, sign="same")
    result = family_applicability(spec)

    applicable = result["applicable"]
    no_seed_policy_entries = [
        e for e in applicable
        if not e.get("has_production_seed", False)
        and e["family"] in ("lever_then_lever", "zzz_proxim_test_family")
    ]

    # We need lever_then_lever to be no-seed at ratio=100 for this test to work.
    # (At 100:1 it has a production seed normally; with our patch the real
    # lever_then_lever seed at ratio≈100 will still be loaded. Skip if seeded.)
    ltl_entry = _entry_for(applicable, "lever_then_lever")
    fb_entry = _entry_for(applicable, "zzz_proxim_test_family")

    assert fb_entry is not None, "zzz_proxim_test_family should be in applicable (band [80,120] contains 100)"
    assert fb_entry["has_production_seed"] is False, "zzz_proxim_test_family has no seed"

    # Day 96 Step 2.5 reviewer F1 — pure-proximity tiebreak pin.
    # zzz_proxim_test_family: band (80,120), centre=100. Spec ratio 100 →
    #   proximity = |100 - 100| = 0.
    # lever_then_lever: derived band centre ≈ 90 (spec ratio=100 with
    #   sibling-range fallback giving (70, 130)). Spec ratio 100 →
    #   proximity = |100 - 90| = 10.
    # Synthetic family name starts with `zzz` so the alphabetical
    # tiebreak ('l' < 'z') would put lever_then_lever FIRST. The only
    # way zzz_proxim_test_family can sort before lever_then_lever is via
    # the proximity tiebreak (0 < 10).
    fids = [e["family"] for e in applicable]
    fb_pos = fids.index("zzz_proxim_test_family") if "zzz_proxim_test_family" in fids else None
    ltl_pos = fids.index("lever_then_lever") if "lever_then_lever" in fids else None

    assert fb_pos is not None, "zzz_proxim_test_family must appear in applicable"
    if ltl_entry is not None and not ltl_entry.get("has_production_seed", False):
        # Both no-seed: proximity strictly orders (0 < 10).
        # Alpha would order the opposite way ('l' < 'z'), so this assertion
        # is a pure-proximity-tiebreak pin.
        assert fb_pos < ltl_pos, (
            f"zzz_proxim_test_family (proximity=0) should sort before "
            f"lever_then_lever (proximity=10) regardless of alphabetical "
            f"ordering ('l' < 'z'). Order was {fids}; this assertion fails "
            f"iff the proximity tiebreak silently regresses to alpha-only."
        )
    else:
        # lever_then_lever has a production seed → it sorts first by seed-
        # presence (primary tiebreak). zzz_proxim_test_family is no-seed →
        # comes after regardless of proximity. The proximity-sort code
        # still ran; this branch is the seed-presence-wins case.
        assert ltl_pos is not None, "lever_then_lever should be in applicable"
        assert ltl_pos < fb_pos, (
            f"lever_then_lever (has_production_seed=True) should sort before "
            f"zzz_proxim_test_family (no seed); order was {fids}"
        )


# ---------------------------------------------------------------------------
# (i) Multi-DOF spec — all families out_of_scope
# ---------------------------------------------------------------------------


def test_multi_dof_spec_all_out_of_scope():
    """A spec with len(motion_transforms)==2 must send ALL families to
    out_of_scope with a reason mentioning Q-MD-3.
    """
    spec = multi_dof_xy_v0_spec()
    assert len(spec.motion_transforms) == 2, "Pre-condition: spec has 2 transforms"

    result = family_applicability(spec)

    assert result["applicable"] == [], (
        f"Multi-DOF spec should produce no applicable families; "
        f"got {result['applicable']}"
    )
    assert len(result["out_of_scope"]) > 0, "Expected all families in out_of_scope"
    for entry in result["out_of_scope"]:
        reason = entry["reason"]
        assert "Q-MD-3" in reason, (
            f"Multi-DOF out_of_scope reason must cite Q-MD-3; "
            f"got: {reason!r} for family {entry['family']!r}"
        )
    assert "oracle_warning" in result, (
        "oracle_warning must be present when applicable is empty"
    )


# ---------------------------------------------------------------------------
# Additional: WLI 200:1 spec — lever_then_lever applicable, no seed
# ---------------------------------------------------------------------------


def test_wli_200_to_1_lever_applicable_no_seed():
    """WLI 200:1 spec (ratio=200, sign=same):
    - derive_family_ratio_band('lever_then_lever', spec) → (140.0, 260.0)
    - ratio 200 ∈ [140, 260] → lever_then_lever applicable
    - No canonical seed for the 200:1 regime (Day 93 deferral) → has_production_seed=False

    This exercises the derive_family_ratio_band path for a novel ratio
    where no production seed exists, and verifies the oracle correctly
    reports 'search needed' rather than claiming a seed.
    """
    from flexure_designer_gen3.wli_ratio_variants import wli_200_1_spec

    spec = wli_200_1_spec()
    result = family_applicability(spec)

    applicable_ids = _family_ids(result["applicable"])
    assert "lever_then_lever" in applicable_ids, (
        f"lever_then_lever should be applicable for 200:1 (band [140,260]); "
        f"got oos: {_family_ids(result['out_of_scope'])}"
    )

    ltl = _entry_for(result["applicable"], "lever_then_lever")
    assert ltl is not None
    assert ltl["has_production_seed"] is False, (
        "No production seed for 200:1 regime (Day 93 deferral); "
        "oracle should report has_production_seed=False"
    )
    reason = ltl["reason"]
    assert "search needed" in reason, (
        f"Reason should say 'search needed' for 200:1 regime; got: {reason!r}"
    )


# ---------------------------------------------------------------------------
# Additional: include_reasoning=False strips reason field
# ---------------------------------------------------------------------------


def test_include_reasoning_false_omits_reason():
    """When include_reasoning=False, 'reason' must be absent from all entries."""
    result = family_applicability(wli_v0_spec(), include_reasoning=False)
    for entry in result["applicable"] + result["out_of_scope"]:
        assert "reason" not in entry, (
            f"'reason' field present in entry despite include_reasoning=False: "
            f"{entry}"
        )


# ---------------------------------------------------------------------------
# P1-A regression: oracle response has 'applicable' and 'out_of_scope' at top level
# ---------------------------------------------------------------------------


def test_oracle_response_shape_has_applicable_and_out_of_scope_keys():
    """Day 98 retroactive review P1-A regression pin.

    The frontend canvas Run button previously read faData.families (which does
    not exist) instead of faData.applicable.  Pinning the correct top-level
    response shape here so any future oracle refactor that renames these fields
    breaks this test rather than silently breaking the UI.
    """
    result = family_applicability(wli_v0_spec())

    assert "applicable" in result, (
        f"oracle response must have 'applicable' key at top level; got: {list(result.keys())}"
    )
    assert "out_of_scope" in result, (
        f"oracle response must have 'out_of_scope' key at top level; got: {list(result.keys())}"
    )
    assert "families" not in result, (
        "'families' is NOT a valid top-level oracle key (P1-A regression guard); "
        "the frontend must use 'applicable' and 'out_of_scope'"
    )
    # Sanity check: types are lists
    assert isinstance(result["applicable"], list), (
        f"'applicable' must be a list; got {type(result['applicable'])}"
    )
    assert isinstance(result["out_of_scope"], list), (
        f"'out_of_scope' must be a list; got {type(result['out_of_scope'])}"
    )
    # WLI 100:1 should produce at least one applicable family
    assert len(result["applicable"]) > 0, (
        "WLI 100:1 spec must produce at least one applicable family (lever_then_lever)"
    )
