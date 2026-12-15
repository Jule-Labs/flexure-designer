"""Tests for builder/tree_robustness.py — fabrication-tolerance robustness scoring.

Coverage
--------
1. Depth-2 chained lever→guide: wire_edm report has survival_frac == 1.0
   (small perturbations shouldn't kill a healthy design) and ratio_std > 0.
2. fdm ratio_std > wire_edm ratio_std  (t³ sensitivity; FDM σ is 20× larger).
3. Determinism: same seed → identical to_dict output.
4. A tree near a kill boundary (tight tilt gate) shows survival_frac < 1.0 under fdm.
5. JSON round-trip of to_dict: all values JSON-serializable; round-trip lossless.

Notes
-----
- n_samples=12 in all tests to keep the suite fast.
- Wall time per report at n=30 is measured and reported via the final print.
"""
from __future__ import annotations

import json
import time

import pytest

import flexure_designer_gen3.builder  # noqa: F401 — registration side-effect

from flexure_designer_gen3.builder.tree import Leaf, Node
from flexure_designer_gen3.builder.tree_robustness import (
    TOLERANCE_REGIMES,
    RobustnessReport,
    robustness_compare,
    robustness_report,
)
from flexure_designer_gen3.builder.tree_screen import ScreenSpec

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_LEVER_P = {
    "input_arm_mm": 8.0,
    "output_arm_mm": 24.0,
    "hinge_len_mm": 4.0,
    "hinge_t_mm": 0.5,
}
_GUIDE_Y_P = {
    "blade_len_mm": 20.0,
    "blade_t_mm": 0.5,
    "span_mm": 16.0,
    "motion_axis": "y",
}


def _lever_guide_tree() -> Node:
    """Depth-2 chained(lever, guide) — the healthy reference tree."""
    return Node(
        op="nest_chained",
        outer=Leaf(kind="lever", params=_LEVER_P, label="outer_lever"),
        inner=Leaf(kind="guide", params=_GUIDE_Y_P, label="inner_guide"),
        coupler_len_mm=6.0,
        coupler_t_mm=0.2,
        label="lever_guide",
    )


def _chained_spec() -> ScreenSpec:
    """Generous spec that passes the healthy lever→guide tree."""
    return ScreenSpec(
        target_ratio=0.335,
        ratio_rel_tol=0.5,
        expected_sign="opposite",
        max_parasitic_frac=0.05,
        max_tilt_rad_per_mm=5e-3,
        min_buckling_load_factor=4.0,
    )


# ---------------------------------------------------------------------------
# Test 1: wire_edm survival_frac == 1.0 and ratio_std > 0
# ---------------------------------------------------------------------------

def test_wire_edm_healthy_tree_survival_and_ratio_spread():
    """Healthy lever→guide: wire_edm perturbations all survive and ratio_std > 0.

    Wire-EDM σ values are small (7.5 µm / 10 µm), so the perturbed trees
    should all clear the generous ScreenSpec.  But params DO change, so
    ratio_std must be strictly positive (a flat zero would mean perturbations
    are not being applied).
    """
    tree = _lever_guide_tree()
    spec = _chained_spec()

    report = robustness_report(tree, spec, regime="wire_edm", n_samples=12, seed=0)

    assert isinstance(report, RobustnessReport)
    assert report.regime == "wire_edm"
    assert report.n_samples == 12

    # All small wire-EDM perturbations should survive the generous gate
    assert report.survival_frac == 1.0, (
        f"Expected wire_edm survival_frac=1.0 for healthy tree; "
        f"got {report.survival_frac:.3f}  (n_kills={report.n_screen_kills})"
    )

    # ratio_std > 0 proves perturbations are landing on params
    assert report.ratio_std is not None, "ratio_std should not be None when all samples survive"
    assert report.ratio_std > 0.0, (
        f"ratio_std={report.ratio_std} must be > 0 to confirm params are being perturbed"
    )

    # Nominal record should also pass
    assert report.nominal_record.verdict == "pass", (
        f"Nominal record should pass; got: {report.nominal_record.kill_reasons}"
    )

    print(
        f"\n[test 1] wire_edm  survival={report.survival_frac:.3f}  "
        f"ratio_std={report.ratio_std:.6e}  n_kills={report.n_screen_kills}"
    )


# ---------------------------------------------------------------------------
# Test 2: fdm ratio_std > wire_edm ratio_std
# ---------------------------------------------------------------------------

def test_fdm_ratio_std_exceeds_wire_edm():
    """FDM σ is 20× larger → fdm ratio_std must exceed wire_edm ratio_std.

    Because stiffness scales as t³, even a modest increase in σ for thickness
    produces a much larger spread in ratio.  This test quantifies the
    fabrication advantage of wire-EDM over FDM.
    """
    tree = _lever_guide_tree()
    spec = _chained_spec()
    # Use a very generous spec so neither regime kills samples (to avoid
    # survival_frac differences confounding the std comparison)
    generous_spec = ScreenSpec(
        max_parasitic_frac=1.0,       # essentially unlimited
        max_tilt_rad_per_mm=1.0,      # essentially unlimited
        min_buckling_load_factor=0.0,
    )

    report_fdm     = robustness_report(tree, generous_spec, regime="fdm",      n_samples=12, seed=42)
    report_edm     = robustness_report(tree, generous_spec, regime="wire_edm", n_samples=12, seed=42)

    assert report_fdm.ratio_std is not None,     "fdm ratio_std is None (no survivors?)"
    assert report_edm.ratio_std is not None,     "wire_edm ratio_std is None (no survivors?)"

    assert report_fdm.ratio_std > report_edm.ratio_std, (
        f"Expected fdm.ratio_std ({report_fdm.ratio_std:.6e}) > "
        f"wire_edm.ratio_std ({report_edm.ratio_std:.6e})"
    )

    print(
        f"\n[test 2] fdm.ratio_std={report_fdm.ratio_std:.6e}  "
        f"wire_edm.ratio_std={report_edm.ratio_std:.6e}  "
        f"ratio={report_fdm.ratio_std / report_edm.ratio_std:.1f}×"
    )


# ---------------------------------------------------------------------------
# Test 3: determinism — same seed → identical to_dict
# ---------------------------------------------------------------------------

def test_determinism_same_seed():
    """Two calls with the same seed must produce byte-identical to_dict output."""
    tree = _lever_guide_tree()
    spec = _chained_spec()

    r1 = robustness_report(tree, spec, regime="wire_edm", n_samples=12, seed=7)
    r2 = robustness_report(tree, spec, regime="wire_edm", n_samples=12, seed=7)

    d1 = r1.to_dict()
    d2 = r2.to_dict()

    assert d1 == d2, (
        "Same seed should produce identical to_dict output.\n"
        f"Diff keys: {[k for k in d1 if d1[k] != d2[k]]}"
    )

    # Different seed should (almost certainly) differ in numeric stats
    r3 = robustness_report(tree, spec, regime="wire_edm", n_samples=12, seed=99)
    d3 = r3.to_dict()
    # ratio_mean should differ from r1 (probabilistically certain for 12 samples)
    # We don't assert this strictly — just print for human review
    print(
        f"\n[test 3] seed=7 ratio_mean={d1['ratio_mean']:.8f}  "
        f"seed=99 ratio_mean={d3['ratio_mean']:.8f}  "
        f"match={d1['ratio_mean'] == d3['ratio_mean']}"
    )


# ---------------------------------------------------------------------------
# Test 4: tight tilt gate → fdm survival_frac < 1.0
# ---------------------------------------------------------------------------

def test_tight_tilt_gate_kills_under_fdm():
    """A tight tilt gate shows survival_frac < 1.0 under FDM.

    The chained lever→guide has nominal tilt ≈ 1.23e-4 rad/mm.  We set
    max_tilt_rad_per_mm = 2× nominal so some FDM perturbations push tilt
    above the gate.  Wire-EDM perturbations (20× smaller σ) should
    produce a higher survival rate.

    We first probe the nominal tilt to set an appropriately tight gate,
    then verify that:
      - fdm survival_frac < 1.0
      - wire_edm survival_frac >= fdm survival_frac

    If the nominal tilt is None (solve failed), the test is skipped.
    """
    from flexure_designer_gen3.builder.tree_screen import screen_tree

    tree = _lever_guide_tree()
    # First, determine the nominal tilt
    nominal_rec = screen_tree(tree, _chained_spec())
    if nominal_rec.tilt_rad_per_mm is None:
        pytest.skip("Nominal tilt unavailable — cannot construct tight gate")

    nominal_tilt = nominal_rec.tilt_rad_per_mm
    # Set gate to 2.5× nominal tilt: comfortably passes nominal, but FDM perturbations
    # to the blade thickness (t³ → tilt) can push across this margin.
    tight_tilt = 2.5 * nominal_tilt

    tight_spec = ScreenSpec(
        max_parasitic_frac=1.0,          # don't kill on parasitic
        max_tilt_rad_per_mm=tight_tilt,  # tight on tilt only
        min_buckling_load_factor=0.0,    # don't kill on buckling
    )

    # Use many samples so we reliably see kills (n=12 might be too few for borderline)
    report_fdm = robustness_report(tree, tight_spec, regime="fdm",      n_samples=12, seed=0)
    report_edm = robustness_report(tree, tight_spec, regime="wire_edm", n_samples=12, seed=0)

    # FDM must kill at least one sample (survival_frac < 1.0)
    # If not with n=12, bump n in the assertion message to explain.
    assert report_fdm.survival_frac < 1.0, (
        f"Expected fdm survival_frac < 1.0 under tight tilt gate "
        f"(gate={tight_tilt:.3e}, nominal={nominal_tilt:.3e}); "
        f"got {report_fdm.survival_frac:.3f}  n_kills={report_fdm.n_screen_kills}"
        f"\nConsider: gate may be too generous; tighten tight_tilt multiplier."
    )

    # wire_edm should survive at least as well as fdm
    assert report_edm.survival_frac >= report_fdm.survival_frac, (
        f"wire_edm survival ({report_edm.survival_frac:.3f}) < "
        f"fdm survival ({report_fdm.survival_frac:.3f}) — unexpected"
    )

    print(
        f"\n[test 4] nominal_tilt={nominal_tilt:.4e}  gate={tight_tilt:.4e}  "
        f"fdm_surv={report_fdm.survival_frac:.3f}  edm_surv={report_edm.survival_frac:.3f}"
    )


# ---------------------------------------------------------------------------
# Test 5: JSON round-trip of to_dict
# ---------------------------------------------------------------------------

def test_json_roundtrip_to_dict():
    """to_dict() must produce a JSON-serializable dict and round-trip losslessly.

    Checks:
    - json.dumps succeeds (no unserializable types).
    - json.loads + second json.dumps → identical string (lossless round-trip).
    - Key schema is complete (all documented fields present).
    """
    tree = _lever_guide_tree()
    spec = _chained_spec()

    report = robustness_report(tree, spec, regime="fdm", n_samples=12, seed=0)
    d = report.to_dict()

    # Must be JSON-serializable
    text = json.dumps(d)
    assert isinstance(text, str)

    # Round-trip: parse back and re-dump; must be identical
    d2 = json.loads(text)
    text2 = json.dumps(d2)
    assert text == text2, "JSON round-trip is not lossless"

    # Schema completeness: all documented fields must be present
    required_keys = {
        "regime", "n_samples", "n_screen_kills", "survival_frac", "nominal_record",
        "ratio_mean", "ratio_std", "ratio_p95_abs_err_vs_nominal",
        "parasitic_mean", "parasitic_std", "parasitic_worst",
        "tilt_mean", "tilt_std", "tilt_worst",
    }
    missing = required_keys - set(d.keys())
    assert not missing, f"to_dict missing keys: {missing}"

    # nominal_record must be a dict (the ScreenRecord.to_dict() result)
    assert isinstance(d["nominal_record"], dict)
    assert "verdict" in d["nominal_record"]

    print(f"\n[test 5] JSON bytes={len(text)}  all required keys present")


# ---------------------------------------------------------------------------
# Auxiliary tests: robustness_compare convenience wrapper
# ---------------------------------------------------------------------------

def test_robustness_compare_returns_both_regimes():
    """robustness_compare returns a dict with 'fdm' and 'wire_edm' keys."""
    tree = _lever_guide_tree()
    spec = _chained_spec()

    results = robustness_compare(tree, spec, n_samples=6, seed=0)

    assert set(results.keys()) == {"fdm", "wire_edm"}, (
        f"Expected keys 'fdm' and 'wire_edm'; got {set(results.keys())}"
    )
    for regime, rep in results.items():
        assert isinstance(rep, RobustnessReport)
        assert rep.regime == regime
        assert rep.n_samples == 6


def test_unknown_regime_raises_key_error():
    """Requesting an unknown regime raises KeyError with the valid list."""
    tree = _lever_guide_tree()
    spec = _chained_spec()

    with pytest.raises(KeyError, match="laser_sintering"):
        robustness_report(tree, spec, regime="laser_sintering", n_samples=6, seed=0)


# ---------------------------------------------------------------------------
# Wall-time benchmark (informational — always passes)
# ---------------------------------------------------------------------------

def test_wall_time_n30_informational():
    """Measure wall time for n_samples=30 at wire_edm; always passes — just prints.

    Provides the performance number required by the task spec.
    """
    tree = _lever_guide_tree()
    spec = _chained_spec()

    t0 = time.monotonic()
    report = robustness_report(tree, spec, regime="wire_edm", n_samples=30, seed=0)
    wall_s = time.monotonic() - t0

    # Always pass — this is informational
    print(
        f"\n[wall-time] n=30 wire_edm: {wall_s:.3f}s  "
        f"({1000*wall_s/30:.1f} ms/sample)  "
        f"survival={report.survival_frac:.3f}  ratio_std={report.ratio_std}"
    )

    # Soft sanity: should complete in under 60 s even on a slow CI machine
    assert wall_s < 60.0, f"n=30 wire_edm took {wall_s:.1f}s > 60s timeout"
