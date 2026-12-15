"""Day 83 — light regression test for the Day 82 audit-band auto-derive.

Reviewer Day 81 packet recommended adding a regression test for the
``scripts/day71_parallel_guide_v0_audit.py`` ratio-band default
``[target/4, target*4]`` since the audit script is now part of the
production evidence path.

Day 84 (reviewer F2 followup): tests now call the actual
``_derive_ratio_band`` helper extracted from the script's ``main()`` rather
than recomputing the formula locally; if the script regressed to a
hardcoded band, these tests would fire.

Day 92 (reviewer F1 followup — no change needed here):
The day71_parallel_guide_v0_audit.py script uses ``_derive_ratio_band``
(target/4, target*4) for its **audit shortlist** band — intentionally
*wider* than the canonical-pool admission band from
``derive_family_ratio_band`` in canonical_seed_pool.py.

Contrast:
  - ``_derive_ratio_band(spec, None, None)`` for target=100 → [25, 400]
    (audit shortlist; 4× margin accommodates linear-FEA over/under-predict)
  - ``derive_family_ratio_band("lever_then_lever", spec_100)`` → [70, 130]
    (canonical-pool admission band; tighter 0.7–1.3× multiplier)

These serve different purposes:
  * The audit shortlist is a pre-filter that ensures candidates with
    marginal linear-FEA readings aren't excluded before refined-fidelity
    verification. A wider band reduces false-negatives at shortlist time.
  * The canonical-pool admission band is the post-refine gate: only seeds
    that cleared the tight band at refined fidelity are promoted to the pool.

Wiring ``derive_family_ratio_band`` into the day71 audit's *shortlist*
filter would over-tighten it and reject candidates that would pass at
refined fidelity (Day 38 K=2 hiding lesson). The Day 92 F1 recommendation
was inspected and the audit-shortlist band is confirmed intentionally
different; no code change is required in this script.

The ``audit_canonical_pool.py`` script's gate uses
``derive_family_ratio_band`` (Day 92 F1) because that script operates on
*already-refined* results where the tighter band is appropriate.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_audit_module():
    """Import the audit script as a module so we can call its helpers
    directly (rather than launching the full CLI)."""
    sys.path.insert(0, str(REPO_ROOT / "src"))
    audit_path = REPO_ROOT / "scripts" / "day71_parallel_guide_v0_audit.py"
    spec = importlib.util.spec_from_file_location("day71_audit", audit_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_spec(target_ratio: float):
    """Construct a minimal FlexureProblemSpec with a single motion transform
    that has the requested ratio."""
    from flexure_designer_gen3.spec import (
        FabricationLimits, FlexureProblemSpec, LoadCaseSpec, MotionTarget,
        MotionTransform, ParasiticLimit, PassiveBodySpec, Region,
        RigidBodyLimit,
    )
    return FlexureProblemSpec(
        name=f"test_target_{target_ratio}",
        domain_width_mm=60.0, domain_height_mm=60.0, plate_thickness_mm=3.0,
        material_name="Al6061T6",
        mounts=(Region(0.0, 0.0, 60.0, 6.0),),
        passive_bodies=(
            PassiveBodySpec("input", Region(25.0, 6.0, 35.0, 12.0), "input"),
            PassiveBodySpec("output", Region(0.0, 50.0, 60.0, 60.0), "output"),
        ),
        load_cases=(LoadCaseSpec(name="prod", forces=(("input", "y", 5.0),)),),
        motion_targets=(MotionTarget(port="output", dof="y", target_mm=0.500, band_pct=10.0),),
        motion_transforms=(MotionTransform(
            input_port="input", input_dof="y",
            output_port="output", output_dof="y",
            ratio_input_to_output=target_ratio, sign="same", tolerance_pct=5.0,
        ),),
        parasitic_limits=(ParasiticLimit(port="output", intended_dof="y", forbidden_dof="x", max_ratio=0.01),),
        rigid_body_limits=(RigidBodyLimit(port="output", max_tilt_to_stroke_rms=0.5),),
        fabrication=FabricationLimits(min_feature_mm=0.3, min_gap_mm=0.5, process="wire_edm"),
    )


def test_derive_ratio_band_for_wli_v0_target():
    """Auto-derived band for target_ratio=100 (WLI v0 spec) is [25, 400]."""
    audit = _load_audit_module()
    spec = _make_spec(100.0)
    lo, hi = audit._derive_ratio_band(spec, None, None)
    assert lo == 25.0
    assert hi == 400.0


def test_derive_ratio_band_for_parallel_guide_v0_target():
    """Auto-derived band for target_ratio=1 (parallel_guide_v0 spec) is
    [0.25, 4.0]. Captures the Day 81 motivating case where linear-FEA
    reads ~2.19 (well outside the pre-Day-82 hardcoded [0.5, 2.0])."""
    audit = _load_audit_module()
    spec = _make_spec(1.0)
    lo, hi = audit._derive_ratio_band(spec, None, None)
    assert lo == 0.25
    assert hi == 4.0
    # Day 81 linear-FEA reading 2.192 is inside the band.
    assert lo <= 2.192 <= hi


def test_derive_ratio_band_explicit_overrides_auto_derive():
    """When --ratio-lo / --ratio-hi are explicitly passed, the helper
    returns those values without consulting the spec ratio."""
    audit = _load_audit_module()
    spec = _make_spec(100.0)
    # Pass explicit values; expect them returned verbatim.
    lo, hi = audit._derive_ratio_band(spec, 0.5, 2.0)
    assert lo == 0.5
    assert hi == 2.0


def test_derive_ratio_band_partial_override():
    """If only one bound is overridden, the other auto-derives. Catches
    a regression where the helper wrongly fills both from defaults."""
    audit = _load_audit_module()
    spec = _make_spec(50.0)
    lo, hi = audit._derive_ratio_band(spec, 5.0, None)
    assert lo == 5.0  # explicit
    assert hi == 200.0  # auto: 50 * 4


def test_resolve_signed_ratio_prefers_linear():
    """Pin: when raw_metrics has a populated linear-FEA signed ratio, the
    selector must use it (no-op for legacy pre-Day-89 archives)."""
    audit = _load_audit_module()
    rm = {
        "transform_input_to_output_signed_ratio": 75.5,
        "transform_input_to_output_sign_ok": 1.0,
        "surrogate_finite_transform_signed_ratio": 80.0,  # different; must NOT win
        "surrogate_finite_transform_sign_ok": True,
    }
    sr, source = audit._resolve_signed_ratio(rm)
    assert sr == 75.5
    assert source == "linear"
    assert audit._resolve_sign_ok(rm, source) is True


def test_resolve_signed_ratio_falls_back_to_surrogate_when_linear_none():
    """Pin (Day 89): parallel_guide x-stroke archives have linear ratio
    None but surrogate_finite_transform_signed_ratio populated. The
    selector must fall back rather than dropping the candidate."""
    audit = _load_audit_module()
    rm = {
        "transform_input_to_output_signed_ratio": None,
        "transform_input_to_output_sign_ok": None,
        "surrogate_finite_transform_signed_ratio": 1.0026,
        "surrogate_finite_transform_sign_ok": True,
    }
    sr, source = audit._resolve_signed_ratio(rm)
    assert sr == 1.0026
    assert source == "surrogate"
    assert audit._resolve_sign_ok(rm, source) is True


def test_resolve_signed_ratio_falls_back_to_nonlinear_when_no_surrogate():
    """Pin: when both linear and surrogate are absent but the H3 verifier
    ran, the selector falls back to the verified ratio."""
    audit = _load_audit_module()
    rm = {
        "transform_input_to_output_signed_ratio": None,
        "nonlinear_transform_input_to_output_signed_ratio": 99.7,
        "nonlinear_transform_input_to_output_sign_ok": True,
    }
    sr, source = audit._resolve_signed_ratio(rm)
    assert sr == 99.7
    assert source == "nonlinear"
    assert audit._resolve_sign_ok(rm, source) is True


def test_resolve_signed_ratio_returns_none_when_no_source():
    """Pin: when no source field is populated, resolution returns None
    so the selector can drop the candidate cleanly."""
    audit = _load_audit_module()
    rm = {}
    sr, source = audit._resolve_signed_ratio(rm)
    assert sr is None
    assert source is None
    assert audit._resolve_sign_ok(rm, source) is None


def test_select_top_k_selects_x_stroke_via_surrogate_fallback():
    """End-to-end pin: an archive whose entries have linear ratio None
    but surrogate ratio populated must yield non-empty selection (Day 89
    workaround for parallel_guide x-stroke; before this fallback the
    audit-script selector returned 0 for these archives)."""
    audit = _load_audit_module()
    archive = {
        "entries": [
            {
                "candidate_id": "cand_a",
                "family_id": "parallel_guide",
                "raw_metrics": {
                    "transform_input_to_output_signed_ratio": None,
                    "surrogate_finite_transform_signed_ratio": 1.0005,
                    "surrogate_finite_transform_sign_ok": True,
                },
                "composite_objectives": {"kinematic_quality": 0.001},
            },
            {
                "candidate_id": "cand_b",
                "family_id": "parallel_guide",
                "raw_metrics": {
                    "transform_input_to_output_signed_ratio": None,
                    "surrogate_finite_transform_signed_ratio": -0.95,  # wrong sign
                    "surrogate_finite_transform_sign_ok": False,
                },
                "composite_objectives": {"kinematic_quality": 0.002},
            },
            {
                "candidate_id": "cand_c",
                "family_id": "parallel_guide",
                "raw_metrics": {
                    "transform_input_to_output_signed_ratio": None,
                    "surrogate_finite_transform_signed_ratio": 5.0,  # outside band
                    "surrogate_finite_transform_sign_ok": True,
                },
                "composite_objectives": {"kinematic_quality": 0.003},
            },
        ],
    }
    selected = audit._select_top_k(archive, k=10, ratio_lo=0.25, ratio_hi=4.0)
    selected_ids = [e["candidate_id"] for e in selected]
    assert selected_ids == ["cand_a"], (
        f"only cand_a passes (sign_ok + in band); got {selected_ids}"
    )
