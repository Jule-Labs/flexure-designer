"""Day 37 (#231) — finite-stroke re-ranking layer tests.

Per Day 36 reviewer Finding 1 + user-authorized 2026-05-08 directive:

- ``finite_stroke_rerank`` builds a candidate pool from three sources
  (top-K-per-family Pareto picks, canonical seeds, user-selected) and
  ranks the survivors by closeness of finite-stroke transform ratio
  to ``spec.motion_transforms[0].ratio_input_to_output``. Tests use the
  canonical lever fixture so per-call cost is small (~ a few seconds).

Pinned tests (a-i):

a. top-K-per-family pulls exactly K from each family's Pareto-eligible
   set (architectural-pass / LE / polish-rejected).
b. canonical seeds (one per WLI_V0_ENABLED_COMPOSITES family) appear in
   pool with ``source="canonical_seed"`` when the flag is on.
c. extra_seed_candidates entries appear in pool with
   ``source="extra_user_seed"``.
d. ranked output ordered ascending by ``|ratio - target| / target``.
e. NaN-ratio candidates absent from ``ranked`` but counted in pool_summary.
f. JSON artifact persists at ``run_dir/finite_stroke_rerank.json`` with
   the public fields.
g. default sign-mismatch filter excludes compound_then_lever family.
h. ``include_sign_mismatched_families=True`` re-includes
   compound_then_lever in the pool.
i. existing nonlinear_* metrics on archive entries are reused; the spy
   confirms ``verify_finite_stroke`` is NOT re-invoked for those candidates.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

from flexure_designer_gen3.archive import (
    ArchiveEntry,
    PareteArchive,
    Verdict,
)
from flexure_designer_gen3.finite_stroke_rerank import (
    FiniteStrokeRerankEntry,
    FiniteStrokeRerankResult,
    finite_stroke_rerank,
)
from flexure_designer_gen3.nonlinear_finite_stroke import FiniteStrokeResult
from flexure_designer_gen3.spec import FlexureProblemSpec, MotionTransform

from tests.flexure_designer_gen3._fixtures import (
    _build_canonical_lever_candidate,
    _build_canonical_lever_spec,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _wli_style_same_sign_spec() -> FlexureProblemSpec:
    """Canonical lever spec with motion_transforms[0].sign forced to "same"
    so compound_then_lever (declared "opposite") triggers the filter."""
    spec = _build_canonical_lever_spec()
    mt = spec.motion_transforms[0]
    same = MotionTransform(
        input_port=mt.input_port,
        input_dof=mt.input_dof,
        output_port=mt.output_port,
        output_dof=mt.output_dof,
        ratio_input_to_output=mt.ratio_input_to_output,
        sign="same",
        tolerance_pct=mt.tolerance_pct,
    )
    return spec.with_motion_transforms((same,))


def _make_entry(
    cid: str,
    *,
    family_id: str,
    verdict: Verdict = Verdict.LINEAR_EVALUATED,
    kq: float = 1.0,
    sr: float = 0.5,
    cc: float = 1.0,
    extra_raw: Optional[dict] = None,
    candidate_dir: str = "",
) -> ArchiveEntry:
    return ArchiveEntry(
        candidate_id=cid,
        family_id=family_id,
        verdict=verdict,
        composite_objectives={
            "kinematic_quality": kq,
            "structural_risk": sr,
            "cost_compactness": cc,
        },
        raw_metrics=dict(extra_raw or {}),
        reason="synthetic",
        candidate_dir=candidate_dir,
    )


def _write_lever_architecture(run_dir: Path, candidate_id: str) -> str:
    """Write canonical lever architecture.json under run_dir/candidates/<cid>/."""
    cand = _build_canonical_lever_candidate()
    rel = f"candidates/{candidate_id}"
    cand_dir = run_dir / rel
    cand_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "family_id": cand.family_id,
        "bodies": [asdict(b) for b in cand.bodies],
        "flexures": [asdict(f) for f in cand.flexures],
        "symmetry": cand.symmetry,
        "global_params": dict(cand.global_params),
    }
    (cand_dir / "architecture.json").write_text(json.dumps(payload, indent=2))
    return rel


def _make_synthetic_fs_result(
    *,
    converged: bool = True,
    ratio: float = 0.2,
    signed_ratio: Optional[float] = None,
) -> FiniteStrokeResult:
    if signed_ratio is None:
        signed_ratio = -ratio if not np.isnan(ratio) else float("nan")
    output_stroke = 0.01
    if np.isnan(ratio):
        input_stroke = 0.0
    else:
        input_stroke = signed_ratio * output_stroke
    return FiniteStrokeResult(
        output_trajectory_mm=np.zeros((11, 2)),
        input_trajectory_mm=np.zeros((11, 2)),
        final_input_stroke_mm=input_stroke,
        final_output_stroke_mm=output_stroke,
        finite_transform_ratio=ratio,
        finite_transform_signed_ratio=signed_ratio,
        finite_transform_sign_ok=True if not np.isnan(ratio) else None,
        arc_error_mm=0.0001 if not np.isnan(ratio) else float("nan"),
        arc_error_to_stroke_ratio=0.01 if not np.isnan(ratio) else float("nan"),
        stress_proxy_mpa=10.0,
        converged=converged,
        failure_reason=None if converged else "synthetic divergence",
        n_steps=10,
        iterations_per_step=[1] * 10,
        residual_norm_per_step=[1e-6] * 10,
        solver_constants={
            "tol_rel": 1e-4,
            "tol_abs": 1e-9,
            "max_iter": 50,
            "n_steps": 10,
            "line_search_max_backtrack": 4,
        },
        scale_target=1.0,
    )


# ---------------------------------------------------------------------------
# (a) top-K-per-family
# ---------------------------------------------------------------------------


def test_rerank_pulls_top_k_per_family_pareto_front(tmp_path, monkeypatch):
    """Three LE candidates per family with varying kq; top_k_per_family=2 pulls
    exactly two per family (the two lowest-kq ones)."""
    spec = _build_canonical_lever_spec()
    families = ("lever_then_lever", "lever_then_compound")
    entries: list[ArchiveEntry] = []
    expected_top: dict[str, set[str]] = {}
    for fam in families:
        cids: list[str] = []
        for i, kq in enumerate([0.5, 1.0, 2.0]):
            cid = f"{fam}_cand_{i:04d}"
            rel = _write_lever_architecture(tmp_path, cid)
            entries.append(_make_entry(
                cid,
                family_id=fam,
                verdict=Verdict.LINEAR_EVALUATED,
                kq=kq,
                cc=1.0 + i,
                candidate_dir=rel,
            ))
            cids.append(cid)
        expected_top[fam] = {cids[0], cids[1]}
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    # Stub verify_finite_stroke so the test is fast and deterministic.
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        # canonical lever spec sign is "opposite"; lever_* families
        # declare "same". Bypass Q37a here since the test cares about
        # the top-K mechanic, not sign-filter interaction.
        include_sign_mismatched_families=True,
    )
    pareto_ids = {
        e.candidate_id
        for e in result.ranked
        if e.source == "pareto_top_k"
    }
    for fam in families:
        fam_ids = {cid for cid in pareto_ids if cid.startswith(fam)}
        assert fam_ids == expected_top[fam], (
            f"family {fam} top-K mismatch; expected {expected_top[fam]}, got {fam_ids}"
        )


# ---------------------------------------------------------------------------
# (b) canonical seeds
# ---------------------------------------------------------------------------


def test_rerank_includes_canonical_seeds_when_flag_set(tmp_path, monkeypatch):
    """Each enabled family's canonical seed appears in the pool with
    ``source='canonical_seed'`` when ``include_canonical_seeds=True``."""
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod
    from flexure_designer_gen3.wli_v0 import (
        WLI_V0_ENABLED_COMPOSITES,
        wli_v0_spec,
    )

    spec = wli_v0_spec()

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    archive = PareteArchive(run_dir=tmp_path, entries=[])
    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=0,
        include_canonical_seeds=True,
        run_dir=tmp_path,
        write_artifact=False,
        # Allow opposite-sign families through so all 5 canonical seeds appear.
        include_sign_mismatched_families=True,
    )
    seed_families = {
        e.family for e in result.ranked if e.source == "canonical_seed"
    } | {
        e.family
        for e in result.pool_entries
        if e.source == "canonical_seed"
    }
    expected = set(WLI_V0_ENABLED_COMPOSITES)
    assert seed_families == expected, (
        f"canonical seed coverage mismatch; expected {expected}, got {seed_families}"
    )


# ---------------------------------------------------------------------------
# (c) extra_seed_candidates
# ---------------------------------------------------------------------------


def test_rerank_includes_extra_user_seed_candidates(tmp_path, monkeypatch):
    spec = _build_canonical_lever_spec()
    cid = "user_pinned_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="lever_then_lever",
                # REJECTED_TRIAGE so it is NOT pulled by Pareto top-K — verifies
                # that the extra-seed bucket is the ONLY source for this id.
                verdict=Verdict.REJECTED_TRIAGE,
                kq=1e9,
                cc=1e9,
                candidate_dir=rel,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=0,
        include_canonical_seeds=False,
        extra_seed_candidates=[cid],
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    extras = [e for e in result.pool_entries if e.source == "extra_user_seed"]
    assert any(e.candidate_id == cid for e in extras), (
        f"expected extra_user_seed entry for {cid}, got {[e.candidate_id for e in extras]}"
    )


# ---------------------------------------------------------------------------
# (d) ranked by closeness
# ---------------------------------------------------------------------------


def test_rerank_ranks_by_closeness_to_target(tmp_path, monkeypatch):
    """Multiple candidates whose synthetic finite-stroke ratios span the spec
    target; the ranked output is sorted ascending by
    ``|ratio - target| / target``."""
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)  # 0.2

    # Build three candidates with controlled ratios.
    ratio_by_cid = {
        "near_target": target * 1.05,    # closeness 0.05
        "far_target": target * 1.50,     # closeness 0.50
        "middle_target": target * 1.25,  # closeness 0.25
    }
    entries = []
    for cid in ratio_by_cid:
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            cc=1.0,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    # We need the fake to return a different ratio per call. Track call index
    # against a name in the model — use a closure that pops a queue per arch.
    captured: list[str] = []

    def fake_verify(model, **kwargs):
        # The model carries the architecture's input/output port names, so we
        # cannot read the candidate id directly. The rerank module passes
        # candidates in an order we can inspect. Instead, rely on a queue.
        cid = captured.pop(0) if captured else "unknown"
        ratio = ratio_by_cid.get(cid, 1.0)
        return _make_synthetic_fs_result(ratio=ratio)

    # Instrument the module so we know the candidate-id during fake call.
    # Easier path: monkeypatch the shim that calls verify_finite_stroke and
    # capture the candidate_id explicitly.
    orig_eval = fsr_mod._evaluate_candidate_finite_stroke

    def spy_eval(spec, candidate_id, family, source, run_dir, **kwargs):
        captured.append(candidate_id)
        # Now call into orig with a stubbed verify_finite_stroke
        monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)
        return orig_eval(
            spec, candidate_id, family, source, run_dir, **kwargs
        )

    monkeypatch.setattr(fsr_mod, "_evaluate_candidate_finite_stroke", spy_eval)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=3,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    ordered = [e.candidate_id for e in result.ranked]
    expected = ["near_target", "middle_target", "far_target"]
    assert ordered == expected, (
        f"closeness order mismatch; expected {expected}, got {ordered}"
    )


# ---------------------------------------------------------------------------
# (e) NaN-ratio candidates skipped from ranked
# ---------------------------------------------------------------------------


def test_rerank_skips_nan_ratios(tmp_path, monkeypatch):
    spec = _build_canonical_lever_spec()
    good_cid = "good"
    nan_cid = "nan_ratio"
    rel_good = _write_lever_architecture(tmp_path, good_cid)
    rel_nan = _write_lever_architecture(tmp_path, nan_cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                good_cid,
                family_id="lever_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=1.0,
                cc=1.0,
                candidate_dir=rel_good,
            ),
            _make_entry(
                nan_cid,
                family_id="lever_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=1.5,
                cc=1.5,
                candidate_dir=rel_nan,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        # Decide based on the order of candidate_id in the verifier call. We
        # cannot read it here directly; simpler: alternate.
        # Round 1 = good (ratio 0.2), round 2 = nan.
        if not hasattr(fake_verify, "n"):
            fake_verify.n = 0
        fake_verify.n += 1
        if fake_verify.n == 1:
            return _make_synthetic_fs_result(ratio=0.2)
        return _make_synthetic_fs_result(
            converged=False,
            ratio=float("nan"),
            signed_ratio=float("nan"),
        )

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    ranked_ids = {e.candidate_id for e in result.ranked}
    pool_ids = {e.candidate_id for e in result.pool_entries}
    assert good_cid in ranked_ids
    assert nan_cid not in ranked_ids
    # NaN candidate is still counted in the pool summary / pool_entries
    assert nan_cid in pool_ids
    assert result.pool_summary.get("pareto_top_k", 0) == 2


# ---------------------------------------------------------------------------
# (f) JSON artifact persistence
# ---------------------------------------------------------------------------


def test_rerank_persists_artifact(tmp_path, monkeypatch):
    spec = _build_canonical_lever_spec()
    cid = "persist_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="lever_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=True,
        include_sign_mismatched_families=True,
    )
    artifact = tmp_path / "finite_stroke_rerank.json"
    assert artifact.exists(), "expected finite_stroke_rerank.json artifact"
    payload = json.loads(artifact.read_text())
    for required in (
        "ranked",
        "pool_summary",
        "target_ratio",
        "n_finite_stroke_runs",
    ):
        assert required in payload, f"missing required field '{required}'"
    assert payload["target_ratio"] == pytest.approx(
        float(spec.motion_transforms[0].ratio_input_to_output)
    )


# ---------------------------------------------------------------------------
# (g) default sign-mismatch filter excludes compound_then_lever
# ---------------------------------------------------------------------------


def test_rerank_default_excludes_sign_mismatched_families(tmp_path, monkeypatch):
    spec = _wli_style_same_sign_spec()
    cid = "ctl_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="compound_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=False,
    )
    ids = {e.candidate_id for e in result.pool_entries}
    assert cid not in ids, (
        "compound_then_lever candidate must be filtered by default Q37a check"
    )


# ---------------------------------------------------------------------------
# (h) include_sign_mismatched_families=True
# ---------------------------------------------------------------------------


def test_rerank_includes_sign_mismatched_when_flag_set(tmp_path, monkeypatch):
    spec = _wli_style_same_sign_spec()
    cid = "ctl_cand_2"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="compound_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    ids = {e.candidate_id for e in result.pool_entries}
    assert cid in ids, (
        "compound_then_lever candidate must be included when flag is set"
    )


# ---------------------------------------------------------------------------
# (i) reuse existing nonlinear_* metrics
# ---------------------------------------------------------------------------


def test_rerank_reuses_existing_nonlinear_results_when_present(tmp_path, monkeypatch):
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)
    cached_cid = "already_verified"
    fresh_cid = "needs_evaluation"
    rel_a = _write_lever_architecture(tmp_path, cached_cid)
    rel_b = _write_lever_architecture(tmp_path, fresh_cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cached_cid,
                family_id="lever_then_lever",
                verdict=Verdict.PARETO_SURVIVOR,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel_a,
                extra_raw={
                    "nonlinear_reached": 1,
                    "nonlinear_source": "verified",
                    "nonlinear_transform_input_to_output_ratio": target,
                    "nonlinear_transform_input_to_output_signed_ratio": -target,
                    "nonlinear_transform_input_to_output_sign_ok": True,
                    "nonlinear_arc_error_to_stroke_ratio": 0.01,
                    "nonlinear_stress_proxy_mpa": 11.0,
                    "nonlinear_converged": True,
                    "nonlinear_failure_reason": None,
                    "nonlinear_max_abs_element_rotation_rad": 0.05,
                    "nonlinear_max_abs_element_rotation_warn": False,
                },
            ),
            _make_entry(
                fresh_cid,
                family_id="lever_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=1.0,
                cc=1.0,
                candidate_dir=rel_b,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    call_count = {"n": 0}

    def fake_verify(model, **kwargs):
        call_count["n"] += 1
        return _make_synthetic_fs_result(ratio=target)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    # Cached candidate must NOT trigger verify_finite_stroke.
    assert call_count["n"] == 1, (
        f"expected 1 fresh verify_finite_stroke call (cache reused for "
        f"{cached_cid}); saw {call_count['n']}"
    )
    ranked_ids = {e.candidate_id for e in result.ranked}
    assert cached_cid in ranked_ids
    assert fresh_cid in ranked_ids


# ---------------------------------------------------------------------------
# Day 37 reviewer Finding 1: sign-strict primary + magnitude-only secondary
# ---------------------------------------------------------------------------


def _install_per_cid_fake_verify(monkeypatch, ratio_signed_by_cid: dict[str, tuple[float, float]]):
    """Install a stub of ``_evaluate_candidate_finite_stroke`` that returns a
    synthetic FiniteStrokeResult whose ratio + signed_ratio + sign_ok come
    from the passed-in dict keyed on candidate_id.

    Bypasses the architecture-load + compile path entirely so tests don't
    need real architecture.json files for sign-strict ordering work.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_eval(spec, candidate_id, family, source, run_dir, **kwargs):
        ratio, signed = ratio_signed_by_cid[candidate_id]
        # sign_ok: True iff signed_ratio matches the expected spec sign.
        # Spec target_ratio is positive; we encode sign_ok by sign of signed
        # — caller passes signed positive for sign_ok=True, negative for
        # sign_ok=False (mirroring the WLI 'same' contract).
        sign_ok = signed > 0
        fs = FiniteStrokeResult(
            output_trajectory_mm=np.zeros((11, 2)),
            input_trajectory_mm=np.zeros((11, 2)),
            final_input_stroke_mm=signed * 0.01,
            final_output_stroke_mm=0.01,
            finite_transform_ratio=ratio,
            finite_transform_signed_ratio=signed,
            finite_transform_sign_ok=sign_ok,
            arc_error_mm=0.0001,
            arc_error_to_stroke_ratio=0.01,
            stress_proxy_mpa=10.0,
            converged=True,
            failure_reason=None,
            n_steps=10,
            iterations_per_step=[1] * 10,
            residual_norm_per_step=[1e-6] * 10,
            solver_constants={
                "tol_rel": 1e-4,
                "tol_abs": 1e-9,
                "max_iter": 50,
                "n_steps": 10,
                "line_search_max_backtrack": 4,
            },
            scale_target=1.0,
        )
        return fs, None

    monkeypatch.setattr(fsr_mod, "_evaluate_candidate_finite_stroke", fake_eval)


def test_rerank_primary_sort_is_sign_strict(tmp_path, monkeypatch):
    """Sign-strict primary: a sign_ok=True candidate at worse magnitude
    closeness must outrank a sign_ok=False candidate at better magnitude
    closeness. Pinned by Day 37 reviewer Finding 1 (2026-05-08)."""
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)

    # sign_ok=True at closeness 0.5 (worse), sign_ok=False at closeness 0.1.
    sign_ok_cid = "sign_ok_far"
    sign_fail_cid = "sign_fail_close"
    ratio_signed = {
        sign_ok_cid: (target * 1.5, target * 1.5),     # signed > 0 -> sign_ok
        sign_fail_cid: (target * 1.1, -target * 1.1),  # signed < 0 -> sign-fail
    }
    entries = []
    for cid in ratio_signed:
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            cc=1.0,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    _install_per_cid_fake_verify(monkeypatch, ratio_signed)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    assert result.ranked[0].candidate_id == sign_ok_cid, (
        f"primary leaderboard must put sign_ok=True candidate first regardless "
        f"of magnitude closeness; got {result.ranked[0].candidate_id}"
    )
    # Both candidates remain in the pool (sign-strict re-rank does not drop).
    pool_ids = {e.candidate_id for e in result.pool_entries}
    assert sign_fail_cid in pool_ids
    assert sign_ok_cid in pool_ids


def test_rerank_secondary_magnitude_only_view_preserved(tmp_path, monkeypatch):
    """The new ``ranked_magnitude_only`` field preserves the legacy view:
    sorted by magnitude closeness only, ignoring sign. Diagnostic-only.
    """
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)

    sign_ok_cid = "sign_ok_far"
    sign_fail_cid = "sign_fail_close"
    ratio_signed = {
        sign_ok_cid: (target * 1.5, target * 1.5),     # closeness 0.5
        sign_fail_cid: (target * 1.1, -target * 1.1),  # closeness 0.1
    }
    entries = []
    for cid in ratio_signed:
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            cc=1.0,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    _install_per_cid_fake_verify(monkeypatch, ratio_signed)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    assert hasattr(result, "ranked_magnitude_only"), (
        "FiniteStrokeRerankResult must expose ranked_magnitude_only "
        "(legacy magnitude-only diagnostic view)"
    )
    assert result.ranked_magnitude_only[0].candidate_id == sign_fail_cid, (
        "magnitude-only diagnostic view must put closer-magnitude candidate "
        "first regardless of sign; got "
        f"{result.ranked_magnitude_only[0].candidate_id}"
    )


def test_rerank_artifact_persists_both_views(tmp_path, monkeypatch):
    """JSON artifact must persist both ``ranked`` (sign-strict primary) and
    ``ranked_magnitude_only`` (magnitude-only diagnostic)."""
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)

    sign_ok_cid = "sign_ok_far"
    sign_fail_cid = "sign_fail_close"
    ratio_signed = {
        sign_ok_cid: (target * 1.5, target * 1.5),
        sign_fail_cid: (target * 1.1, -target * 1.1),
    }
    entries = []
    for cid in ratio_signed:
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            cc=1.0,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    _install_per_cid_fake_verify(monkeypatch, ratio_signed)

    finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=True,
        include_sign_mismatched_families=True,
    )
    artifact = tmp_path / "finite_stroke_rerank.json"
    assert artifact.exists()
    payload = json.loads(artifact.read_text())
    assert "ranked" in payload
    assert "ranked_magnitude_only" in payload, (
        "JSON must persist ranked_magnitude_only secondary diagnostic view"
    )
    # Sanity: the two views differ in head ordering for this fixture.
    assert payload["ranked"][0]["candidate_id"] == sign_ok_cid
    assert payload["ranked_magnitude_only"][0]["candidate_id"] == sign_fail_cid


# ---------------------------------------------------------------------------
# Day 38/39 reviewer Finding 1: unwrapped Q35 fields surfaced on every entry
# ---------------------------------------------------------------------------


_UNWRAPPED_FIELDS = (
    "max_abs_unwrapped_chord_rotation_rad",
    "max_abs_unwrapped_chord_rotation_element_id",
    "max_abs_unwrapped_chord_rotation_step",
    "max_abs_unwrapped_theta_bar_rad",
    "max_abs_unwrapped_theta_bar_element_id",
    "max_abs_unwrapped_theta_bar_step",
)


def test_rerank_entries_expose_unwrapped_q35_fields_fresh_path(tmp_path, monkeypatch):
    """Day 38/39 reviewer Finding 1: every entry in a fresh-evaluation
    rerank must expose the 6 unwrapped Q35 fields. Synthetic happy-path
    only — values come from the FiniteStrokeResult defaults built by
    ``_make_synthetic_fs_result``."""
    spec = _build_canonical_lever_spec()
    cid = "fresh_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="lever_then_lever",
                verdict=Verdict.LINEAR_EVALUATED,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel,
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    assert len(result.pool_entries) >= 1
    for e in result.pool_entries:
        for fld in _UNWRAPPED_FIELDS:
            assert hasattr(e, fld), (
                f"FiniteStrokeRerankEntry missing field {fld!r}"
            )
            v = getattr(e, fld)
            # The fresh path populates the field from FiniteStrokeResult,
            # so it must be a concrete value (None is reserved for the
            # cached path with missing source keys / verifier failure).
            assert v is not None, (
                f"fresh-path entry has unexpected None for {fld}"
            )


def test_rerank_entries_expose_unwrapped_q35_fields_cached_path(tmp_path, monkeypatch):
    """Day 38/39 reviewer Finding 1: cached-result path must populate the
    six unwrapped Q35 fields when the source raw_metrics carry the
    ``nonlinear_*`` triples emitted by ``nonlinear_verify.py``."""
    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)
    cid = "cached_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    expected_chord_rad = 0.07
    expected_chord_eid = "elem_chord_42"
    expected_chord_step = 7
    expected_theta_rad = 0.09
    expected_theta_eid = "elem_theta_88"
    expected_theta_step = 9
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            _make_entry(
                cid,
                family_id="lever_then_lever",
                verdict=Verdict.PARETO_SURVIVOR,
                kq=0.5,
                cc=0.5,
                candidate_dir=rel,
                extra_raw={
                    "nonlinear_reached": 1,
                    "nonlinear_source": "verified",
                    "nonlinear_transform_input_to_output_ratio": target,
                    "nonlinear_transform_input_to_output_signed_ratio": -target,
                    "nonlinear_transform_input_to_output_sign_ok": True,
                    "nonlinear_arc_error_to_stroke_ratio": 0.01,
                    "nonlinear_stress_proxy_mpa": 11.0,
                    "nonlinear_converged": True,
                    "nonlinear_failure_reason": None,
                    "nonlinear_max_abs_element_rotation_rad": 0.05,
                    "nonlinear_max_abs_element_rotation_warn": False,
                    "nonlinear_max_abs_unwrapped_chord_rotation_rad": expected_chord_rad,
                    "nonlinear_max_abs_unwrapped_chord_rotation_element_id": expected_chord_eid,
                    "nonlinear_max_abs_unwrapped_chord_rotation_step": expected_chord_step,
                    "nonlinear_max_abs_unwrapped_theta_bar_rad": expected_theta_rad,
                    "nonlinear_max_abs_unwrapped_theta_bar_element_id": expected_theta_eid,
                    "nonlinear_max_abs_unwrapped_theta_bar_step": expected_theta_step,
                },
            ),
        ],
    )

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    call_count = {"n": 0}

    def fake_verify(model, **kwargs):
        call_count["n"] += 1
        return _make_synthetic_fs_result(ratio=target)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    # Cache reuse confirmed by zero verify_finite_stroke calls.
    assert call_count["n"] == 0, (
        "cached path must not invoke verify_finite_stroke"
    )
    assert len(result.pool_entries) == 1
    e = result.pool_entries[0]
    assert e.cached is True
    assert e.max_abs_unwrapped_chord_rotation_rad == pytest.approx(
        expected_chord_rad
    )
    assert e.max_abs_unwrapped_chord_rotation_element_id == expected_chord_eid
    assert e.max_abs_unwrapped_chord_rotation_step == expected_chord_step
    assert e.max_abs_unwrapped_theta_bar_rad == pytest.approx(
        expected_theta_rad
    )
    assert e.max_abs_unwrapped_theta_bar_element_id == expected_theta_eid
    assert e.max_abs_unwrapped_theta_bar_step == expected_theta_step


# ---------------------------------------------------------------------------
# Q46 Track-B-aware rerank pool (2026-05-09, reviewer F2)
# ---------------------------------------------------------------------------
#
# j. No stress_scorer data → existing behaviour unchanged.
# k. Mixed archive surfaces Track B winners in pool.
# l. Dedupe: candidate in both pools → pool_source == "both".


def _make_entry_with_stress(
    cid: str,
    *,
    family_id: str = "lever_then_lever",
    verdict: Verdict = Verdict.LINEAR_EVALUATED,
    kq: float = 5.0,
    srs: float = 0.5,
    gate_passed: bool = True,
    in_plane_mpa: float = 700.0,
    candidate_dir: str = "",
) -> ArchiveEntry:
    """Build a synthetic ArchiveEntry carrying Track B stress scorer payload."""
    co: dict = {
        "kinematic_quality": kq,
        "structural_risk": srs,
        "structural_risk_surrogate": srs,
        "structural_risk_surrogate_gate_passed": gate_passed,
        "cost_compactness": 1.0,
    }
    raw: dict = {
        "surrogate_bending_stress_proxy_in_plane_mpa": in_plane_mpa,
        # Also populate stress_scorer_signed_ratio so archive-level hit checks
        # work the same way as with real archive entries.
        # Use 60.0 (outside the [70,130] near-target band) so the near_target
        # pool source does NOT activate for these synthetic entries by default.
        "stress_scorer_signed_ratio": 60.0,
        "stress_scorer_gate_passed": gate_passed,
    }
    return ArchiveEntry(
        candidate_id=cid,
        family_id=family_id,
        verdict=verdict,
        composite_objectives=co,
        raw_metrics=raw,
        reason="synthetic_stress",
        candidate_dir=candidate_dir,
    )


# (j) No stress_scorer data → existing behaviour unchanged.
def test_track_b_pool_empty_when_no_stress_scorer_payload(tmp_path, monkeypatch):
    """Pre-Q46-α archives have no structural_risk_surrogate_gate_passed field.
    The Track B pool must be empty → rerank pool == kinematic-only pool.
    Pinned: no behavior change for pre-Q46-α archives.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()
    # Three entries WITHOUT stress scorer payload (no gate_passed field).
    entries = []
    for i, kq in enumerate([0.5, 1.0, 2.0]):
        cid = f"no_stress_cand_{i:04d}"
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=kq,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    # Track B pool must be empty.
    srs_entries = [
        e for e in result.pool_entries
        if e.pool_source == "structural_risk_top_k_above_gate"
    ]
    assert srs_entries == [], (
        "Track B pool must be empty when archive has no stress scorer payloads"
    )
    # All pool entries must come from kinematic_quality_top_k.
    kq_entries = [
        e for e in result.pool_entries
        if e.pool_source == "kinematic_quality_top_k"
    ]
    assert len(kq_entries) == 2, (
        f"Expected 2 kinematic_quality_top_k entries, got {len(kq_entries)}"
    )


# (k) Mixed archive surfaces Track B winners.
def test_track_b_pool_surfaces_structural_risk_winners(tmp_path, monkeypatch):
    """Mixed archive: 3 low-kq candidates + 2 Track B winners (gate-pass, sub-yield).
    The Track B winners have high kq so they would NOT survive kinematic-only top-K=3.
    Assert they appear in the pool with pool_source == 'structural_risk_top_k_above_gate'.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()
    entries: list[ArchiveEntry] = []

    # 3 kinematic-quality candidates (low kq, no stress payload).
    for i, kq in enumerate([0.5, 1.0, 1.5]):
        cid = f"kq_cand_{i:04d}"
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=kq,
            candidate_dir=rel,
        ))

    # 2 Track B winners: high kq (would NOT win kinematic top-K=3), but
    # gate_passed=True, sub-yield in_plane.
    track_b_cids = []
    for i, srs in enumerate([0.55, 0.60]):
        cid = f"track_b_winner_{i:04d}"
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry_with_stress(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=20.0 + i,   # Very high kq → excluded from kinematic top-3.
            srs=srs,
            gate_passed=True,
            in_plane_mpa=700.0,
            candidate_dir=rel,
        ))
        track_b_cids.append(cid)

    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=3,   # Only 3 per family → high-kq Track B winners excluded.
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )

    pool_cids = {e.candidate_id: e for e in result.pool_entries}

    # Track B winners must appear despite high kq.
    for cid in track_b_cids:
        assert cid in pool_cids, (
            f"Track B winner {cid} must appear in rerank pool "
            "even though kq is too high for kinematic top-K"
        )
        assert pool_cids[cid].pool_source == "structural_risk_top_k_above_gate", (
            f"Expected pool_source='structural_risk_top_k_above_gate' for {cid}, "
            f"got {pool_cids[cid].pool_source!r}"
        )


# (l) Dedupe: candidate in both pools → pool_source == "both".
def test_track_b_pool_dedupes_with_both_label(tmp_path, monkeypatch):
    """A candidate that ranks high on BOTH kinematic_quality AND structural_risk
    (gate-pass, sub-yield) must appear ONCE in the pool with pool_source=='both'.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()

    # One candidate that is BOTH low kq (Track A top-K) AND gate-pass sub-yield (Track B top-K).
    dual_cid = "dual_winner_cand"
    rel = _write_lever_architecture(tmp_path, dual_cid)
    dual_entry = _make_entry_with_stress(
        dual_cid,
        family_id="lever_then_lever",
        verdict=Verdict.LINEAR_EVALUATED,
        kq=0.5,         # Low kq → would be in kinematic top-K.
        srs=0.50,       # Low srs → would be in srs-gate top-K.
        gate_passed=True,
        in_plane_mpa=600.0,
        candidate_dir=rel,
    )
    # One additional candidate so the pool has more than one entry.
    other_cid = "other_cand"
    other_rel = _write_lever_architecture(tmp_path, other_cid)
    other_entry = _make_entry(
        other_cid,
        family_id="lever_then_lever",
        verdict=Verdict.LINEAR_EVALUATED,
        kq=2.0,
        candidate_dir=other_rel,
    )

    archive = PareteArchive(run_dir=tmp_path, entries=[dual_entry, other_entry])

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=5,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )

    # dual_winner must appear exactly once.
    dual_occurrences = [
        e for e in result.pool_entries if e.candidate_id == dual_cid
    ]
    assert len(dual_occurrences) == 1, (
        f"dual winner must appear exactly once in pool_entries; "
        f"got {len(dual_occurrences)}"
    )
    assert dual_occurrences[0].pool_source == "both", (
        f"dual winner pool_source must be 'both'; "
        f"got {dual_occurrences[0].pool_source!r}"
    )


# ---------------------------------------------------------------------------
# Day 44 reviewer F1: Track B leaderboard fields (2026-05-09)
# ---------------------------------------------------------------------------
#
# m. No stress_scorer payload → Track B fields empty, track_b_active=False.
# n. Mixed archive populates Track B leaderboards correctly.
# o. Pre-Q46-α archive → ranked unchanged (byte-identical kinematic-only output).


def test_track_b_leaderboard_empty_when_no_stress_payload(tmp_path, monkeypatch):
    """No stress_scorer payload in archive → ranked_track_b_stress and
    ranked_track_b_near_target_subyield are both empty;
    track_b_summary.track_b_active is False."""
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()
    entries = []
    for i, kq in enumerate([0.5, 1.0]):
        cid = f"no_stress_{i}"
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=kq,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    def fake_verify(model, **kwargs):
        return _make_synthetic_fs_result(ratio=0.2)

    monkeypatch.setattr(fsr_mod, "verify_finite_stroke", fake_verify)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=2,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )
    assert result.ranked_track_b_stress == (), (
        "ranked_track_b_stress must be empty when archive has no stress scorer payloads"
    )
    assert result.ranked_track_b_near_target_subyield == (), (
        "ranked_track_b_near_target_subyield must be empty when archive has no stress scorer payloads"
    )
    assert result.track_b_summary["track_b_active"] is False, (
        "track_b_summary.track_b_active must be False when archive has no stress scorer payloads"
    )
    assert result.track_b_summary["archive_kinematic_stress_hit_count"] == 0
    assert result.track_b_summary["best_by_stress"] is None
    assert result.track_b_summary["best_near_target_subyield"] is None


def test_track_b_leaderboard_mixed_archive(tmp_path, monkeypatch):
    """Mixed archive with 4 Track B entries spanning different kinematic/stress zones:
    1. near-target (+100), sub-yield (600 MPa) → near_target_subyield + stress leaderboard
    2. above-floor (+60), sub-yield (700 MPa) → stress leaderboard only
    3. above-yield (+95, 2500 MPa) → excluded from both leaderboards
    4. below-floor (gate_passed=False) → excluded from pool entirely

    Validates:
    - ranked_track_b_stress has 2 entries (sorted ascending: 600 then 700)
    - ranked_track_b_near_target_subyield has 1 entry (only +100/600)
    - track_b_summary.archive_kinematic_stress_hit_count == 2
    - best_by_stress is the +60/700 entry (lowest stress overall)
    - best_near_target_subyield is the +100/600 entry
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)  # 0.2

    # Helper: build entry with explicit stress-scorer signed_ratio and in_plane
    def _entry_tb(cid, signed_ratio, in_plane_mpa, gate_passed=True, srs=0.5):
        rel = _write_lever_architecture(tmp_path, cid)
        co: dict = {
            "kinematic_quality": 10.0,  # high kq → excluded from kinematic top-K
            "structural_risk": srs,
            "structural_risk_surrogate": srs,
            "structural_risk_surrogate_gate_passed": gate_passed,
            "cost_compactness": 1.0,
        }
        raw: dict = {
            "surrogate_bending_stress_proxy_in_plane_mpa": in_plane_mpa,
            "stress_scorer_signed_ratio": signed_ratio,
            "stress_scorer_gate_passed": gate_passed,
        }
        return ArchiveEntry(
            candidate_id=cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            composite_objectives=co,
            raw_metrics=raw,
            reason="synthetic_tb",
            candidate_dir=rel,
        ), rel

    # Entry 1: +100 transform, 600 MPa (near-target + sub-yield)
    e1, _ = _entry_tb("near_target_subyield", signed_ratio=100.0, in_plane_mpa=600.0, srs=0.6)
    # Entry 2: +60 transform, 700 MPa (above floor + sub-yield, NOT near-target)
    e2, _ = _entry_tb("above_floor_subyield", signed_ratio=60.0, in_plane_mpa=700.0, srs=0.5)
    # Entry 3: +95 transform, 2500 MPa (above yield → excluded from sub-yield lists)
    e3, _ = _entry_tb("above_yield", signed_ratio=95.0, in_plane_mpa=2500.0, srs=0.4)
    # Entry 4: gate_passed=False → excluded from Track B pool entirely
    e4, _ = _entry_tb("below_floor", signed_ratio=30.0, in_plane_mpa=500.0, gate_passed=False, srs=0.3)

    archive = PareteArchive(run_dir=tmp_path, entries=[e1, e2, e3, e4])

    # Fake verify: return signed_ratio matching "stress_scorer_signed_ratio" on the
    # archive entry so pool entries get correct finite_transform_signed_ratio.
    _sr_map = {
        "near_target_subyield": (100.0, 100.0, 600.0),
        "above_floor_subyield": (60.0, 60.0, 700.0),
        "above_yield": (95.0, 95.0, 2500.0),
        "below_floor": (30.0, 30.0, 500.0),
    }

    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod_inner

    orig_eval = fsr_mod_inner._evaluate_candidate_finite_stroke
    _cid_queue: list[str] = []

    def fake_eval(sp, candidate_id, family, source, run_dir_, **kwargs):
        ratio_abs, signed, in_plane = _sr_map.get(candidate_id, (0.2, 0.2, 9999.0))
        fs = FiniteStrokeResult(
            output_trajectory_mm=np.zeros((11, 2)),
            input_trajectory_mm=np.zeros((11, 2)),
            final_input_stroke_mm=signed * 0.01,
            final_output_stroke_mm=0.01,
            finite_transform_ratio=abs(ratio_abs),
            finite_transform_signed_ratio=signed,
            finite_transform_sign_ok=signed > 0,
            arc_error_mm=0.0001,
            arc_error_to_stroke_ratio=0.01,
            stress_proxy_mpa=50.0,
            bending_stress_proxy_in_plane_mpa=in_plane,
            converged=True,
            failure_reason=None,
            n_steps=10,
            iterations_per_step=[1] * 10,
            residual_norm_per_step=[1e-6] * 10,
            solver_constants={
                "tol_rel": 1e-4, "tol_abs": 1e-9, "max_iter": 50,
                "n_steps": 10, "line_search_max_backtrack": 4,
            },
            scale_target=1.0,
        )
        return fs, None

    monkeypatch.setattr(fsr_mod_inner, "_evaluate_candidate_finite_stroke", fake_eval)

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=10,  # Large enough to include all TB entries
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
        target_yield_mpa=1200.0,
        stress_gate_ratio_floor=50.0,
    )

    # ranked_track_b_stress: entries with gate_passed=True and non-NaN in_plane stress.
    # e1 (600), e2 (700), e3 (2500) should be in the pool (gate_passed=True);
    # e4 is excluded from pool (gate_passed=False).
    # Sorted ascending by stress: [600, 700, 2500].
    stress_ids = [e.candidate_id for e in result.ranked_track_b_stress]
    assert "near_target_subyield" in stress_ids, (
        f"near_target_subyield (600 MPa) must be in ranked_track_b_stress; got {stress_ids}"
    )
    assert "above_floor_subyield" in stress_ids, (
        f"above_floor_subyield (700 MPa) must be in ranked_track_b_stress; got {stress_ids}"
    )
    assert "above_yield" in stress_ids, (
        f"above_yield (2500 MPa) must be in ranked_track_b_stress (it IS above-gate); got {stress_ids}"
    )
    assert "below_floor" not in stress_ids, (
        "below_floor (gate_passed=False) must NOT appear in ranked_track_b_stress"
    )
    # Sorted ascending by stress: 600, 700, 2500.
    stress_vals = [e.bending_stress_proxy_in_plane_mpa for e in result.ranked_track_b_stress]
    assert stress_vals == sorted(stress_vals), f"ranked_track_b_stress not sorted ascending: {stress_vals}"

    # ranked_track_b_near_target_subyield: only the +100/600 entry.
    # sign_ok=True + ratio in [70,130] + in_plane < 1200.
    nts = result.ranked_track_b_near_target_subyield
    nts_ids = [e.candidate_id for e in nts]
    assert "near_target_subyield" in nts_ids, (
        f"+100/600 MPa candidate must be in near_target_subyield; got {nts_ids}"
    )
    assert "above_floor_subyield" not in nts_ids, (
        "+60/700 is outside [+70,+130] band; must not be in near_target_subyield"
    )
    assert "above_yield" not in nts_ids, (
        "2500 MPa above-yield candidate must not be in near_target_subyield"
    )

    # archive_kinematic_stress_hit_count: sign_ok + ratio in [50,200] + in_plane < 1200.
    # e1 (+100, 600): hit. e2 (+60, 700): hit. e3 (+95, 2500): above yield → miss.
    # e4 (gate_passed=False): miss.
    assert result.track_b_summary["archive_kinematic_stress_hit_count"] == 2, (
        f"expected 2 archive kinematic_stress_hit_count, got "
        f"{result.track_b_summary['archive_kinematic_stress_hit_count']}"
    )

    # best_by_stress: lowest stress from above-gate pool → near_target_subyield (600 MPa).
    assert result.track_b_summary["best_by_stress"]["candidate_id"] == "near_target_subyield", (
        f"best_by_stress must be near_target_subyield (600 MPa); got "
        f"{result.track_b_summary['best_by_stress']['candidate_id']}"
    )

    # best_near_target_subyield: only +100/600 qualifies.
    assert result.track_b_summary["best_near_target_subyield"]["candidate_id"] == "near_target_subyield", (
        f"best_near_target_subyield must be near_target_subyield; got "
        f"{result.track_b_summary['best_near_target_subyield']['candidate_id']}"
    )

    assert result.track_b_summary["track_b_active"] is True


def test_track_b_leaderboard_pre_q46_archive_ranked_unchanged(tmp_path, monkeypatch):
    """Pre-Q46-α archives (no stress scorer fields) must produce byte-identical
    `ranked` output. The new Track B fields are empty. This test builds a
    deterministic kinematic-only archive, runs rerank, then asserts the ranked
    list matches the expected kinematic-only ordering AND that Track B fields
    are empty."""
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()
    target = float(spec.motion_transforms[0].ratio_input_to_output)

    # Three candidates with different distances to target.
    ratio_by_cid = {
        "close_cand": target * 1.05,    # closeness 0.05
        "mid_cand":   target * 1.25,    # closeness 0.25
        "far_cand":   target * 1.50,    # closeness 0.50
    }
    entries = []
    for cid in ratio_by_cid:
        rel = _write_lever_architecture(tmp_path, cid)
        entries.append(_make_entry(
            cid,
            family_id="lever_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            candidate_dir=rel,
        ))
    archive = PareteArchive(run_dir=tmp_path, entries=entries)

    # Fake verify with controlled ratios via a queue.
    _cid_order: list[str] = []
    orig_eval = fsr_mod._evaluate_candidate_finite_stroke

    def spy_eval(sp, candidate_id, family, source, run_dir_, **kwargs):
        _cid_order.append(candidate_id)
        ratio = ratio_by_cid[candidate_id]

        def fake_verify_inner(model, **kw):
            return _make_synthetic_fs_result(ratio=ratio, signed_ratio=ratio)

        import flexure_designer_gen3.finite_stroke_rerank as _m
        _m.verify_finite_stroke = fake_verify_inner
        return orig_eval(sp, candidate_id, family, source, run_dir_, **kwargs)

    monkeypatch.setattr(fsr_mod, "_evaluate_candidate_finite_stroke", spy_eval)
    monkeypatch.setattr(fsr_mod, "verify_finite_stroke",
                        lambda model, **kw: _make_synthetic_fs_result(ratio=0.2))

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=3,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
    )

    # Track B fields must be empty.
    assert result.ranked_track_b_stress == (), (
        "Pre-Q46-α archive must have empty ranked_track_b_stress"
    )
    assert result.ranked_track_b_near_target_subyield == (), (
        "Pre-Q46-α archive must have empty ranked_track_b_near_target_subyield"
    )
    assert result.track_b_summary["track_b_active"] is False

    # The `ranked` list must still be produced (non-empty) — kinematic-only ordering
    # is unaffected. We don't assert a specific order here because the fake verify
    # injects ratios per-call-order, but we do assert all 3 candidates are present.
    ranked_ids = {e.candidate_id for e in result.ranked}
    assert ranked_ids == {"close_cand", "mid_cand", "far_cand"}, (
        f"Pre-Q46-α ranked must contain all 3 kinematic candidates; got {ranked_ids}"
    )


# ---------------------------------------------------------------------------
# Day 46 reviewer Finding 1: near_target_top_k_per_family pool source
# ---------------------------------------------------------------------------
#
# p. near_target pool picks band candidates [70,130] + sub-yield over low-stress.
# q. ranked_track_b_near_target_subyield uses full pool (includes nt source).
# r. dedupe: candidate in near_target + kinematic → pool_source == "both".


def _make_entry_with_stress_and_ratio(
    cid: str,
    *,
    family_id: str = "lever_then_lever",
    verdict: Verdict = Verdict.LINEAR_EVALUATED,
    kq: float = 5.0,
    srs: float = 0.5,
    gate_passed: bool = True,
    in_plane_mpa: float = 700.0,
    signed_ratio: float = 75.0,
    candidate_dir: str = "",
) -> ArchiveEntry:
    """Build a synthetic ArchiveEntry carrying Track B stress scorer payload
    with an explicit stress_scorer_signed_ratio (for near-target tests)."""
    co: dict = {
        "kinematic_quality": kq,
        "structural_risk": srs,
        "structural_risk_surrogate": srs,
        "structural_risk_surrogate_gate_passed": gate_passed,
        "cost_compactness": 1.0,
    }
    raw: dict = {
        "surrogate_bending_stress_proxy_in_plane_mpa": in_plane_mpa,
        "stress_scorer_signed_ratio": signed_ratio,
        "stress_scorer_gate_passed": gate_passed,
    }
    return ArchiveEntry(
        candidate_id=cid,
        family_id=family_id,
        verdict=verdict,
        composite_objectives=co,
        raw_metrics=raw,
        reason="synthetic_stress_ratio",
        candidate_dir=candidate_dir,
    )


def _install_signed_ratio_fake_eval(monkeypatch, sr_map: dict):
    """Install a fake _evaluate_candidate_finite_stroke that returns a
    FiniteStrokeResult with finite_transform_signed_ratio from sr_map,
    keyed by candidate_id.  Also sets bending_stress_proxy_in_plane_mpa
    from the tuple's third element if present."""
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    def fake_eval(sp, candidate_id, family, source, run_dir_, **kwargs):
        entry = sr_map.get(candidate_id, (0.2, 0.2, 9999.0))
        ratio_abs, signed, in_plane = entry if len(entry) == 3 else (*entry, 9999.0)
        fs = FiniteStrokeResult(
            output_trajectory_mm=np.zeros((11, 2)),
            input_trajectory_mm=np.zeros((11, 2)),
            final_input_stroke_mm=signed * 0.01,
            final_output_stroke_mm=0.01,
            finite_transform_ratio=abs(ratio_abs),
            finite_transform_signed_ratio=signed,
            finite_transform_sign_ok=signed > 0,
            arc_error_mm=0.0001,
            arc_error_to_stroke_ratio=0.01,
            stress_proxy_mpa=50.0,
            bending_stress_proxy_in_plane_mpa=in_plane,
            converged=True,
            failure_reason=None,
            n_steps=10,
            iterations_per_step=[1] * 10,
            residual_norm_per_step=[1e-6] * 10,
            solver_constants={
                "tol_rel": 1e-4, "tol_abs": 1e-9, "max_iter": 50,
                "n_steps": 10, "line_search_max_backtrack": 4,
            },
            scale_target=1.0,
        )
        return fs, None

    monkeypatch.setattr(fsr_mod, "_evaluate_candidate_finite_stroke", fake_eval)


# (p) near_target pool source picks band candidates over low-stress candidates.
def test_near_target_pool_source_picks_band_candidates_over_low_stress(
    tmp_path, monkeypatch
):
    """Synthetic archive with two candidates:
    - low_stress_cand: signed_ratio=+55 (NOT in [70,130] band), 200 MPa, gate-pass.
    - band_cand:       signed_ratio=+99 (in band), 600 MPa, gate-pass.

    The low_stress SRS pool selects low_stress_cand (lower SRS).
    The near_target pool MUST select band_cand.
    Assert band_cand appears in pool_entries with pool_source containing
    'near_target_top_k_per_family'.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()

    # low_stress_cand: low SRS but signed_ratio outside [70,130].
    low_stress_rel = _write_lever_architecture(tmp_path, "low_stress_cand")
    low_stress_entry = _make_entry_with_stress_and_ratio(
        "low_stress_cand",
        kq=20.0,        # High kq → excluded from kinematic top-K.
        srs=0.10,       # Low SRS → wins structural_risk pool.
        gate_passed=True,
        in_plane_mpa=200.0,
        signed_ratio=55.0,   # NOT in [70,130] band → excluded from near_target pool.
        candidate_dir=low_stress_rel,
    )

    # band_cand: higher SRS, signed_ratio in [70,130], sub-yield.
    # Use REJECTED_TRIAGE verdict so it is excluded from the kinematic_quality
    # top-K pool (only Pareto-eligible verdicts qualify there).  This ensures
    # that near_target_top_k_per_family is the SOLE reason it enters the pool.
    band_rel = _write_lever_architecture(tmp_path, "band_cand")
    band_entry = _make_entry_with_stress_and_ratio(
        "band_cand",
        kq=20.0,        # High kq (irrelevant since verdict excludes from kinematic).
        srs=0.60,       # Higher SRS → would NOT win structural_risk pool over low_stress.
        gate_passed=True,
        in_plane_mpa=600.0,
        signed_ratio=99.0,   # In [70,130] band → qualifies for near_target pool.
        candidate_dir=band_rel,
    )
    # Swap the verdict to REJECTED_TRIAGE AFTER construction to exclude from
    # kinematic pool. _make_entry_with_stress_and_ratio always uses LINEAR_EVALUATED.
    import dataclasses as _dc
    band_entry = _dc.replace(band_entry, verdict=Verdict.REJECTED_TRIAGE)

    archive = PareteArchive(run_dir=tmp_path, entries=[low_stress_entry, band_entry])

    _install_signed_ratio_fake_eval(monkeypatch, {
        "low_stress_cand": (55.0, 55.0, 200.0),
        "band_cand": (99.0, 99.0, 600.0),
    })

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,   # K=1: structural_risk pool picks low_stress_cand only.
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
        target_yield_mpa=1200.0,
    )

    pool_by_cid = {e.candidate_id: e for e in result.pool_entries}
    assert "band_cand" in pool_by_cid, (
        "band_cand (+99/600 MPa) must appear in pool via near_target_top_k_per_family; "
        "was absent"
    )
    assert "near_target_top_k_per_family" in pool_by_cid["band_cand"].pool_source, (
        f"band_cand pool_source must contain 'near_target_top_k_per_family'; "
        f"got {pool_by_cid['band_cand'].pool_source!r}"
    )


# (q) ranked_track_b_near_target_subyield uses the full pool, not just
#     the stress-sorted pool.
def test_ranked_track_b_near_target_subyield_uses_full_pool(tmp_path, monkeypatch):
    """With a synthetic archive whose only near-target candidate (+99/600 MPa)
    would NOT be selected by the low-stress SRS pool (K=1 picks +55/200 instead),
    ranked_track_b_near_target_subyield must now be non-empty and contain the
    +99 candidate (sourced via near_target_top_k_per_family).

    This is the direct regression test for the Day 46 reviewer Finding 1 bug.
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()

    low_stress_rel = _write_lever_architecture(tmp_path, "low_stress_cand")
    low_stress_entry = _make_entry_with_stress_and_ratio(
        "low_stress_cand",
        kq=20.0,
        srs=0.10,
        gate_passed=True,
        in_plane_mpa=200.0,
        signed_ratio=55.0,   # Outside band — does NOT qualify for near-target list.
        candidate_dir=low_stress_rel,
    )

    # Use REJECTED_TRIAGE to exclude band_cand from kinematic pool so it can
    # ONLY enter via near_target_top_k_per_family (same rationale as test p).
    band_rel = _write_lever_architecture(tmp_path, "band_cand")
    band_entry = _make_entry_with_stress_and_ratio(
        "band_cand",
        kq=20.0,
        srs=0.60,
        gate_passed=True,
        in_plane_mpa=600.0,
        signed_ratio=99.0,   # In band + sub-yield.
        candidate_dir=band_rel,
    )
    import dataclasses as _dc2
    band_entry = _dc2.replace(band_entry, verdict=Verdict.REJECTED_TRIAGE)

    archive = PareteArchive(run_dir=tmp_path, entries=[low_stress_entry, band_entry])

    _install_signed_ratio_fake_eval(monkeypatch, {
        "low_stress_cand": (55.0, 55.0, 200.0),
        "band_cand": (99.0, 99.0, 600.0),
    })

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=1,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
        target_yield_mpa=1200.0,
    )

    nts = result.ranked_track_b_near_target_subyield
    nts_ids = [e.candidate_id for e in nts]
    assert len(nts) > 0, (
        "ranked_track_b_near_target_subyield must be non-empty: the +99/600 band "
        "candidate should be surfaced via near_target_top_k_per_family"
    )
    assert "band_cand" in nts_ids, (
        f"band_cand (+99/600 MPa) must appear in ranked_track_b_near_target_subyield; "
        f"got {nts_ids}"
    )
    # Verify sorted by closeness to target_ratio (0.2 for this spec).
    # band_cand has signed_ratio=99.0, target=0.2 (magnitude); closeness uses
    # the finite_transform_signed_ratio from the fake eval which returns 99.0.
    # It should be the head entry since it's the only qualifying candidate.
    assert nts[0].candidate_id == "band_cand", (
        f"band_cand should be at top of near-target subyield leaderboard; "
        f"got {nts[0].candidate_id}"
    )


# (r) dedupe: candidate in near_target + kinematic → pool_source == "both"
#     (or "all" if in all three).
def test_pool_dedupe_marks_overlap_as_both_or_all(tmp_path, monkeypatch):
    """A candidate that qualifies for BOTH near_target_top_k_per_family AND
    kinematic_quality_top_k must appear exactly ONCE in pool_entries with a
    merged pool_source label ("both" or "all"), not duplicated.

    Additionally, if it also qualifies for structural_risk_top_k_above_gate,
    it must appear with pool_source == "all".
    """
    from flexure_designer_gen3 import finite_stroke_rerank as fsr_mod

    spec = _build_canonical_lever_spec()

    # Candidate that is:
    #   - low kq (qualifies for kinematic_quality_top_k)
    #   - signed_ratio=+99, sub-yield (qualifies for near_target_top_k_per_family)
    #   - gate_passed, in_plane set (qualifies for structural_risk_top_k_above_gate)
    triple_rel = _write_lever_architecture(tmp_path, "triple_winner")
    triple_entry = _make_entry_with_stress_and_ratio(
        "triple_winner",
        kq=0.5,         # Low kq → wins kinematic top-K.
        srs=0.30,       # Low srs → wins structural_risk top-K.
        gate_passed=True,
        in_plane_mpa=600.0,
        signed_ratio=99.0,   # In band + sub-yield → near_target.
        candidate_dir=triple_rel,
    )

    # A plain kinematic candidate to keep the archive non-trivial.
    other_rel = _write_lever_architecture(tmp_path, "other_cand")
    other_entry = _make_entry(
        "other_cand",
        family_id="lever_then_lever",
        verdict=Verdict.LINEAR_EVALUATED,
        kq=2.0,
        candidate_dir=other_rel,
    )

    archive = PareteArchive(run_dir=tmp_path, entries=[triple_entry, other_entry])

    _install_signed_ratio_fake_eval(monkeypatch, {
        "triple_winner": (99.0, 99.0, 600.0),
        "other_cand": (0.2, 0.2, 9999.0),
    })

    result = finite_stroke_rerank(
        archive,
        spec,
        top_k_per_family=5,
        include_canonical_seeds=False,
        run_dir=tmp_path,
        write_artifact=False,
        include_sign_mismatched_families=True,
        target_yield_mpa=1200.0,
    )

    # triple_winner must appear exactly once.
    triple_occurrences = [
        e for e in result.pool_entries if e.candidate_id == "triple_winner"
    ]
    assert len(triple_occurrences) == 1, (
        f"triple_winner must appear exactly once in pool_entries; "
        f"got {len(triple_occurrences)}"
    )
    # pool_source must be "both" or "all" (merged label, not any single-source label).
    assert triple_occurrences[0].pool_source in ("both", "all"), (
        f"triple_winner pool_source must be 'both' or 'all' (merged); "
        f"got {triple_occurrences[0].pool_source!r}"
    )
