"""H5 tests - verify_top_n orchestrator + archive integration.

These tests exercise:

a. Selection policy: best LE by kq + transform-improved POLISH_REJECTED +
   best Pareto cost_compactness, deduplicated.
b. Capping at ``n + 1`` (LE baseline + n other selections).
c. Per-candidate finite-stroke + artifact writing.
d. Verdict transitions (TRUE_PASS / PARETO_SURVIVOR / NONLINEAR_FAIL /
   POLISH_REJECTED preserved).
e. POLISH_REJECTED namespacing (``nonlinear_polish_rejected_*``).
f. Density-calibrated mode used when polished_density.npy exists.
g. Unverifiable candidates handled cleanly (no crash; recorded as
   NONLINEAR_FAIL or skipped per source).
h. Apply-to-archive round trip.
i. Gate 1 check 5 passing on metrics, not verdict replacement.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from flexure_designer_gen3.archive import (
    ArchiveEntry,
    PareteArchive,
    Verdict,
    write_archive,
)
from flexure_designer_gen3.nonlinear_finite_stroke import FiniteStrokeResult
from flexure_designer_gen3.nonlinear_verify import (
    VerificationResult,
    _pareto_front_ids,
    _verify_verdict,
    apply_verification_to_archive,
    select_for_verify,
    verify_top_n,
)
from flexure_designer_gen3.spec import FlexureProblemSpec, MotionTransform

from tests.flexure_designer_gen3._fixtures import (
    _build_canonical_lever_candidate,
    _build_canonical_lever_spec,
)


def _wli_style_same_sign_spec() -> FlexureProblemSpec:
    """Canonical lever spec with motion_transforms[0].sign forced to "same",
    matching the WLI v0 production contract used by Q37a tests."""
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_entry(
    cid: str,
    *,
    # Default to a primitive family so the Q37a sign-mismatch filter is a
    # no-op for tests that don't care about the family identity (the
    # filter consults COMPOSITE_TOP_LEVEL_SIGN, which has no entry for
    # primitives). Tests that specifically exercise composite-family
    # behaviour pass family_id explicitly.
    family_id: str = "lever",
    verdict: Verdict = Verdict.LINEAR_EVALUATED,
    kq: float = 1.0,
    sr: float = 0.5,
    cc: float = 1.0,
    pre_violation: float | None = None,
    post_violation: float | None = None,
    extra_raw: dict | None = None,
    candidate_dir: str = "",
) -> ArchiveEntry:
    raw: dict = dict(extra_raw or {})
    if pre_violation is not None:
        raw["polish_accept_pre_transform_violation"] = pre_violation
    if post_violation is not None:
        raw["polish_accept_post_transform_violation"] = post_violation
    return ArchiveEntry(
        candidate_id=cid,
        family_id=family_id,
        verdict=verdict,
        composite_objectives={
            "kinematic_quality": kq,
            "structural_risk": sr,
            "cost_compactness": cc,
        },
        raw_metrics=raw,
        reason="synthetic",
        candidate_dir=candidate_dir,
    )


def _write_lever_architecture(run_dir: Path, candidate_id: str) -> str:
    """Write a canonical lever architecture.json under run_dir/candidates/<cid>/.

    Returns the relative ``candidate_dir`` string (matching the archive
    convention used by polish_top_n).
    """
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


def _make_finite_stroke_result(
    *,
    converged: bool = True,
    ratio: float = 0.2,
    signed_ratio: float | None = None,
    sign_ok: bool | None = True,
    output_stroke: float = 0.5,
    arc_ratio: float = 0.02,
) -> FiniteStrokeResult:
    """Hand-build a FiniteStrokeResult for the verdict-transition tests.

    Convention (post 2026-05-08 reviewer P1 fix): ``ratio`` is the DSL-
    convention magnitude ``abs(input/output)``. ``signed_ratio`` carries
    the sign; defaults to ``-ratio`` to match the canonical lever's
    ``sign="opposite"`` motion_transform.
    """
    if signed_ratio is None:
        # Default to negative signed_ratio so canonical-lever (sign="opposite")
        # tests pick up sign-correct synthetic data without callers writing it.
        signed_ratio = -ratio if not np.isnan(ratio) else float("nan")
    # input_stroke = signed_ratio * output_stroke (since signed_ratio = in/out).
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
        finite_transform_sign_ok=sign_ok,
        arc_error_mm=arc_ratio * abs(output_stroke) if not np.isnan(arc_ratio) else float("nan"),
        arc_error_to_stroke_ratio=arc_ratio,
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
# (a) selection picks LE baseline + transform-improved PR + Pareto-cc
# ---------------------------------------------------------------------------


def test_verify_top_n_selects_le_baseline_pareto_and_polish_rejected():
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=[
        # Best LE by kq (lowest kq among LE)
        _make_entry("le_best", verdict=Verdict.LINEAR_EVALUATED, kq=0.5, cc=2.0),
        # Worse LE
        _make_entry("le_worse", verdict=Verdict.LINEAR_EVALUATED, kq=1.5, cc=1.5),
        # POLISH_REJECTED with transform IMPROVED
        _make_entry(
            "pr_improved",
            verdict=Verdict.POLISH_REJECTED,
            kq=2.0,
            cc=2.5,
            pre_violation=0.8,
            post_violation=0.2,
        ),
        # POLISH_REJECTED with NO transform improvement -> NOT selected
        _make_entry(
            "pr_no_improve",
            verdict=Verdict.POLISH_REJECTED,
            kq=2.5,
            cc=2.5,
            pre_violation=0.5,
            post_violation=0.5,
        ),
        # Best cost_compactness candidate (LE on Pareto front, low cc).
        _make_entry("cc_best", verdict=Verdict.LINEAR_EVALUATED, kq=2.0, cc=0.3),
    ])
    selected = select_for_verify(archive, n=3)
    selected_ids = {e.candidate_id for e in selected}
    assert "le_best" in selected_ids, "best LE by kq must be in selection"
    assert "pr_improved" in selected_ids, "transform-improved PR must be in selection"
    assert "cc_best" in selected_ids, "best cost_compactness Pareto candidate must be selected"
    assert "pr_no_improve" not in selected_ids, "non-improving PR must NOT be selected"


# ---------------------------------------------------------------------------
# (b) deduplication by candidate_id
# ---------------------------------------------------------------------------


def test_verify_top_n_dedupes_by_candidate_id():
    """Best-kq LE is also best-cc on Pareto front; no duplicates in selection."""
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=[
        _make_entry("solo", verdict=Verdict.LINEAR_EVALUATED, kq=0.1, cc=0.1),
        _make_entry("worse", verdict=Verdict.LINEAR_EVALUATED, kq=10.0, cc=10.0),
    ])
    selected = select_for_verify(archive, n=3)
    ids = [e.candidate_id for e in selected]
    assert len(ids) == len(set(ids)), f"duplicates in selection: {ids}"
    assert "solo" in ids


# ---------------------------------------------------------------------------
# (c) cap at n + 1 (LE baseline + n other candidates)
# ---------------------------------------------------------------------------


def test_verify_top_n_caps_at_n_plus_baseline():
    """Many transform-improved POLISH_REJECTED entries; n=3 caps to 4 total."""
    entries = [_make_entry("le_best", verdict=Verdict.LINEAR_EVALUATED, kq=0.5, cc=10.0)]
    for i in range(10):
        entries.append(_make_entry(
            f"pr_{i}",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0 + i,
            cc=1.0 + i,
            pre_violation=0.9,
            post_violation=0.1,
        ))
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=entries)
    selected = select_for_verify(archive, n=3)
    # n + 1 = 4 max total
    assert len(selected) <= 4, f"selection exceeded cap: {len(selected)}"


# ---------------------------------------------------------------------------
# (d) end-to-end: runs finite-stroke per candidate and writes artifacts
# ---------------------------------------------------------------------------


def test_verify_top_n_runs_finite_stroke_per_candidate_and_writes_artifacts(tmp_path):
    spec = _build_canonical_lever_spec()
    cid = "lever_then_compound_cand_synth"
    rel = _write_lever_architecture(tmp_path, cid)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    assert len(results) >= 1
    r = results[0]
    cand_dir = tmp_path / rel
    assert (cand_dir / "nonlinear_model.json").exists()
    assert (cand_dir / "nonlinear_metrics.json").exists()
    assert (cand_dir / "nonlinear_trajectory.csv").exists()
    assert (cand_dir / "nonlinear_load_steps.json").exists()
    metrics_payload = json.loads((cand_dir / "nonlinear_metrics.json").read_text())
    assert "finite_transform_ratio" in metrics_payload
    # The result-level metrics dict carries the namespaced keys
    assert "nonlinear_transform_input_to_output_ratio" in r.metrics
    assert r.metrics["nonlinear_reached"] == 1
    assert r.metrics["nonlinear_source"] == "verified"


# ---------------------------------------------------------------------------
# (e) verdict transition: PARETO_SURVIVOR when finite ratio misses target
# ---------------------------------------------------------------------------


def test_verdict_transition_pareto_survivor_when_finite_stroke_misses_targets():
    spec = _build_canonical_lever_spec()
    # spec ratio_input_to_output is 1/5 = 0.2; tolerance_pct=20% means tol=0.2.
    # DSL convention: ratio is |input/output|. A magnitude of 1.0 (way off
    # from 0.2) must miss.
    fs = _make_finite_stroke_result(
        converged=True,
        ratio=1.0,  # off-target magnitude (DSL target is 0.2)
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    verdict = _verify_verdict(fs, spec)
    assert verdict == Verdict.PARETO_SURVIVOR


# ---------------------------------------------------------------------------
# (f) verdict transition: TRUE_PASS when all targets met
# ---------------------------------------------------------------------------


def test_verdict_transition_true_pass_when_all_targets_met():
    spec = _build_canonical_lever_spec()
    # spec target_mm = 0.01, ratio_input_to_output = 0.2, sign = "opposite".
    # DSL convention: ratio is |input/output| = 0.2 on-target; signed
    # ratio is -0.2 (negative since sign="opposite"). The helper builds
    # signed_ratio = -ratio by default, so this matches the canonical
    # lever's expected behavior.
    fs = _make_finite_stroke_result(
        converged=True,
        ratio=0.2,
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    verdict = _verify_verdict(fs, spec)
    assert verdict == Verdict.TRUE_PASS


# ---------------------------------------------------------------------------
# (g) verdict transition: NONLINEAR_FAIL when solver diverges
# ---------------------------------------------------------------------------


def test_verdict_transition_nonlinear_fail_when_solver_diverges():
    spec = _build_canonical_lever_spec()
    fs = _make_finite_stroke_result(
        converged=False,
        ratio=float("nan"),
        sign_ok=None,
        output_stroke=0.0,
        arc_ratio=float("nan"),
    )
    verdict = _verify_verdict(fs, spec)
    assert verdict == Verdict.NONLINEAR_FAIL


# ---------------------------------------------------------------------------
# (h) POLISH_REJECTED keeps verdict; metrics under nonlinear_polish_rejected_*
# ---------------------------------------------------------------------------


def test_polish_rejected_keeps_verdict_and_adds_namespaced_metrics(tmp_path):
    spec = _build_canonical_lever_spec()
    cid = "pr_cand"
    rel = _write_lever_architecture(tmp_path, cid)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.9,
            post_violation=0.1,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    assert len(results) >= 1
    r = results[0]
    assert r.source_verdict == Verdict.POLISH_REJECTED
    assert r.new_verdict == Verdict.POLISH_REJECTED  # preserved
    assert r.nonlinear_source == "polish_rejected"
    # Namespaced metrics
    assert "nonlinear_polish_rejected_transform_input_to_output_ratio" in r.metrics
    assert r.metrics["nonlinear_reached"] == 1

    # Apply to archive and confirm the entry-level metrics are correctly merged
    apply_verification_to_archive(archive, results)
    entry = archive.entries[0]
    assert entry.verdict == Verdict.POLISH_REJECTED
    assert "nonlinear_polish_rejected_transform_input_to_output_ratio" in entry.raw_metrics
    assert entry.raw_metrics["nonlinear_reached"] == 1
    assert entry.raw_metrics["nonlinear_source"] == "polish_rejected"
    # Original polish_accept_* metrics survived
    assert "polish_accept_pre_transform_violation" in entry.raw_metrics


# ---------------------------------------------------------------------------
# (i) density_calibrated used for POLISH_REJECTED when polished_density present
# ---------------------------------------------------------------------------


def test_density_calibrated_used_for_polish_rejected_when_density_present(tmp_path):
    spec = _build_canonical_lever_spec()
    cid = "pr_with_density"
    rel = _write_lever_architecture(tmp_path, cid)
    # Synthetic polished density: full ones array on the spec domain (5x5
    # is enough for region-mean lookup; the compiler clips to bbox).
    density = np.ones((40, 40), dtype=float)
    np.save(str(tmp_path / rel / "polished_density.npy"), density)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.9,
            post_violation=0.1,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    assert len(results) >= 1
    r = results[0]
    assert r.compile_mode == "density_calibrated", (
        f"expected density_calibrated, got {r.compile_mode}"
    )
    # Without density, fallback to parametric and a warning recorded.
    cid2 = "pr_no_density"
    rel2 = _write_lever_architecture(tmp_path, cid2)
    archive2 = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid2,
            family_id="lever",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.9,
            post_violation=0.1,
            candidate_dir=rel2,
        ),
    ])
    results2 = verify_top_n(archive2, spec, n=3, run_dir=tmp_path, n_steps=5)
    assert results2[0].compile_mode == "parametric"
    assert any("polished_density" in w for w in results2[0].model_warnings), (
        f"expected fallback warning, got warnings: {results2[0].model_warnings}"
    )


# ---------------------------------------------------------------------------
# (j) handles unverifiable candidate cleanly
# ---------------------------------------------------------------------------


def test_verify_top_n_handles_unverifiable_candidate_cleanly(tmp_path):
    spec = _build_canonical_lever_spec()
    # Compose archive with: one good candidate, one with broken
    # architecture.json (malformed payload).
    good_cid = "good_cand"
    good_rel = _write_lever_architecture(tmp_path, good_cid)
    bad_cid = "bad_cand"
    bad_rel = f"candidates/{bad_cid}"
    bad_dir = tmp_path / bad_rel
    bad_dir.mkdir(parents=True, exist_ok=True)
    # Malformed architecture.json -> compile failure path.
    (bad_dir / "architecture.json").write_text("{not valid json")

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            good_cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=good_rel,
        ),
        # Make bad_cand the cost_compactness Pareto pick by giving it the
        # lowest cc value (but make its kq worse so it's not the LE-baseline pick).
        _make_entry(
            bad_cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=2.0,
            cc=0.1,
            candidate_dir=bad_rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    # Both candidates should yield results (no crash).
    by_id = {r.candidate_id: r for r in results}
    assert good_cid in by_id
    assert bad_cid in by_id
    # The bad one must be flagged NONLINEAR_FAIL with a failure reason.
    bad_result = by_id[bad_cid]
    assert bad_result.new_verdict == Verdict.NONLINEAR_FAIL
    assert bad_result.failure_reason is not None
    assert len(bad_result.failure_reason) > 0


# ---------------------------------------------------------------------------
# (k) apply_verification_to_archive round-trip
# ---------------------------------------------------------------------------


def test_apply_verification_to_archive_round_trip(tmp_path):
    spec = _build_canonical_lever_spec()
    cid = "rt_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    write_archive(archive)
    # Reload from disk
    reloaded = json.loads((tmp_path / "archive.json").read_text())
    rt_entry = next(e for e in reloaded["entries"] if e["candidate_id"] == cid)
    # Verdict must be one of the expected post-verify verdicts (TRUE_PASS,
    # PARETO_SURVIVOR, or NONLINEAR_FAIL).
    assert rt_entry["verdict"] in (
        Verdict.TRUE_PASS.value,
        Verdict.PARETO_SURVIVOR.value,
        Verdict.NONLINEAR_FAIL.value,
    )
    # nonlinear_reached present in raw_metrics
    assert rt_entry["raw_metrics"].get("nonlinear_reached") == 1
    assert rt_entry["raw_metrics"].get("nonlinear_source") == "verified"


# ---------------------------------------------------------------------------
# (l) Gate 1 check 5 passes when nonlinear_reached present in metrics
# ---------------------------------------------------------------------------


def test_gate1_check_5_passes_when_nonlinear_reached_via_metrics(tmp_path):
    """Build an archive with mixed verdicts where Phase H reached the
    candidates. Gate 1 check 5 must pass.
    """
    # Build archive directly on disk so the existing Gate 1 evaluator
    # script can read it.
    archive = PareteArchive(run_dir=tmp_path, entries=[
        # Plain LINEAR_EVALUATED with nonlinear_reached metric (verdict
        # doesn't change to NONLINEAR_* but the metric is set).
        _make_entry(
            "le_with_nl",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            extra_raw={"nonlinear_reached": 1, "nonlinear_source": "verified"},
        ),
        # POLISH_REJECTED preserves verdict but carries nonlinear metrics
        _make_entry(
            "pr_with_nl",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.8,
            post_violation=0.2,
            extra_raw={
                "nonlinear_reached": 1,
                "nonlinear_source": "polish_rejected",
                "nonlinear_polish_rejected_transform_input_to_output_ratio": 5.0,
            },
        ),
        # TRUE_PASS (verdict already reflects nonlinear)
        _make_entry(
            "tp_cand",
            verdict=Verdict.TRUE_PASS,
            kq=0.3,
            cc=0.4,
            extra_raw={"nonlinear_reached": 1, "nonlinear_source": "verified"},
        ),
    ])
    write_archive(archive)
    # Drop a topology_observation.json so check 7 doesn't unrelated-fail.
    (tmp_path / "topology_observation.json").write_text(json.dumps({"top_candidates": []}))
    # Drop a config.json so the family-count check uses the entry families.
    (tmp_path / "config.json").write_text(json.dumps({"families": ["lever_then_compound"]}))

    # Import and run the evaluator
    import importlib.util
    repo_root = Path(__file__).resolve().parents[2]
    gate1_path = repo_root / "scripts" / "gate1_evaluate_gen3_wli_v0.py"
    spec_loader = importlib.util.spec_from_file_location(
        "gate1_evaluate_gen3_wli_v0", gate1_path
    )
    module = importlib.util.module_from_spec(spec_loader)
    spec_loader.loader.exec_module(module)
    result = module.evaluate(tmp_path)
    # Check 5 must pass even though we did not flip verdicts to PARETO_SURVIVOR.
    assert result["checks"]["5_reached_nonlinear_1"] is True, (
        f"check 5 failed; full result: {result}"
    )


# ---------------------------------------------------------------------------
# (Day 34 Finding 4) NONLINEAR_FAIL excluded from default Pareto-eligibility
# so reruns of select_for_verify on a verified archive do not re-pick a
# compile-failed candidate. retry_nonlinear_failures=True restores the
# previous behavior for explicit retry workflows.
# ---------------------------------------------------------------------------


def test_select_for_verify_excludes_nonlinear_fail_by_default():
    """A NONLINEAR_FAIL entry whose composite objectives would otherwise
    place it on the Pareto front (and win the cc-best slot) must NOT be
    selected by default. Without this, rerunning ``select_for_verify`` on
    a Day-34-style archive (where verify already promoted some candidates
    to NONLINEAR_FAIL) would re-pick the same compile-failed candidate
    and waste a verification slot.
    """
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=[
        # NONLINEAR_FAIL with cherry-picked dominating objectives: it would
        # win the cc-best Pareto slot if included in the eligibility set.
        _make_entry(
            "nl_fail_dominator",
            verdict=Verdict.NONLINEAR_FAIL,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
        # Genuine LE candidates with worse-but-real objectives.
        _make_entry(
            "le_a",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            sr=0.5,
            cc=1.0,
        ),
        _make_entry(
            "le_b",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            sr=0.4,
            cc=0.8,
        ),
    ])
    front = _pareto_front_ids(list(archive.entries))
    assert "nl_fail_dominator" not in front, (
        "NONLINEAR_FAIL must be excluded from Pareto-front computation by default"
    )
    selected = select_for_verify(archive, n=3)
    selected_ids = {e.candidate_id for e in selected}
    assert "nl_fail_dominator" not in selected_ids, (
        "NONLINEAR_FAIL must not be re-selected by default (rerun stability)"
    )


def test_select_for_verify_includes_nonlinear_fail_when_retry_flag_set():
    """With ``retry_nonlinear_failures=True``, NONLINEAR_FAIL entries
    rejoin the Pareto-eligibility set and can win a cc-best slot if they
    dominate. This is the explicit user-requested retry path: e.g., after
    a fix lands that may unblock previously-failed candidates.
    """
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=[
        # Same dominating NONLINEAR_FAIL entry as the default-excluded test.
        _make_entry(
            "nl_fail_dominator",
            verdict=Verdict.NONLINEAR_FAIL,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
        _make_entry(
            "le_a",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            sr=0.5,
            cc=1.0,
        ),
        _make_entry(
            "le_b",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            sr=0.4,
            cc=0.8,
        ),
    ])
    selected = select_for_verify(archive, n=3, retry_nonlinear_failures=True)
    selected_ids = {e.candidate_id for e in selected}
    assert "nl_fail_dominator" in selected_ids, (
        "with retry_nonlinear_failures=True, NONLINEAR_FAIL becomes "
        "Pareto-eligible and the dominating entry must win the cc-best slot"
    )


# ---------------------------------------------------------------------------
# (P2.1) Pareto-front filter excludes non-evaluated verdicts (REJECTED_GEOMETRY)
# ---------------------------------------------------------------------------


def test_pareto_front_filters_to_evaluated_verdicts():
    """A REJECTED_GEOMETRY entry with cherry-picked dominating objectives
    must NOT appear on the Pareto front, and must NOT win the cc-best
    selection slot. Forward-looking robustness: today rejected entries
    carry sentinel objective values; if a future change leaks real values
    the filter must still keep them out.
    """
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=[
        # Cherry-picked rejected entry that dominates everything: it would
        # win Pareto-cc selection without the filter.
        _make_entry(
            "rejected_dominator",
            verdict=Verdict.REJECTED_GEOMETRY,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
        # Genuine LE candidates with worse-but-real objectives.
        _make_entry(
            "le_a",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            sr=0.5,
            cc=1.0,
        ),
        _make_entry(
            "le_b",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            sr=0.4,
            cc=0.8,
        ),
    ])
    front = _pareto_front_ids(list(archive.entries))
    assert "rejected_dominator" not in front, (
        "REJECTED_GEOMETRY must be excluded from Pareto-front computation"
    )
    # Selection must not pick the rejected entry as the cc-best.
    selected = select_for_verify(archive, n=3)
    selected_ids = {e.candidate_id for e in selected}
    assert "rejected_dominator" not in selected_ids, (
        "REJECTED_GEOMETRY must not win Pareto-cc selection"
    )


# ---------------------------------------------------------------------------
# (P2.2) POLISH_REJECTED entries sorted by violation delta before truncation
# ---------------------------------------------------------------------------


def test_polish_rejected_sorted_by_violation_delta_before_cap():
    """5 PR-improved entries with varying deltas; cap allows at most 2
    PR survivors. The two with the largest pre-post violation deltas
    must survive, regardless of archive iteration order.

    We give all PRs a higher cc than the dominating LE so that the
    cc-best bucket goes to the LE; this isolates PR-bucket sorting from
    Pareto-bucket effects.
    """
    deltas = [0.1, 0.5, 0.2, 0.7, 0.3]  # archive order
    pre = 1.0
    entries = [
        # LE that dominates so it occupies BOTH the LE-baseline slot AND
        # the cc-best slot (de-dupe collapses them). Net: 2 PR slots in cap=3.
        _make_entry("le_dom", verdict=Verdict.LINEAR_EVALUATED, kq=0.01, cc=0.01),
    ]
    for i, d in enumerate(deltas):
        entries.append(_make_entry(
            f"pr_{i}",
            verdict=Verdict.POLISH_REJECTED,
            kq=10.0 + i,
            cc=10.0 + i,
            pre_violation=pre,
            post_violation=pre - d,
        ))
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=entries)
    # cap = n + 1 = 3. LE consumes 1 (and the cc-best slot via dedupe).
    # That leaves 2 slots for PRs: the two largest-delta entries must win.
    selected = select_for_verify(archive, n=2)
    selected_ids = [e.candidate_id for e in selected]
    assert "le_dom" in selected_ids
    # Largest deltas: pr_3 (0.7), pr_1 (0.5)
    assert "pr_3" in selected_ids, (
        f"PR with largest delta (0.7) must survive cap; got {selected_ids}"
    )
    assert "pr_1" in selected_ids, (
        f"PR with second-largest delta (0.5) must survive cap; got {selected_ids}"
    )
    # Lowest-delta PRs must NOT survive.
    assert "pr_0" not in selected_ids, (
        f"PR with smallest delta (0.1) must be dropped; got {selected_ids}"
    )
    assert "pr_2" not in selected_ids, (
        f"PR with delta 0.2 must be dropped; got {selected_ids}"
    )
    assert "pr_4" not in selected_ids, (
        f"PR with delta 0.3 must be dropped (only 2 PR slots); got {selected_ids}"
    )


# ---------------------------------------------------------------------------
# (P2.3) Bucket reservation: cc-best is not silently dropped by PR overflow
# ---------------------------------------------------------------------------


def test_bucket_reservation_preserves_cc_best_under_pr_overflow():
    """Archive: 1 LE baseline + 1 distinct cc-best Pareto pick + 5 PRs;
    n=2 (cap=3). Result must contain LE + cc-best + exactly 1 PR
    (the highest-delta PR). The dropped PRs are the lower-delta ones.
    """
    entries = [
        # LE baseline: best kq.
        _make_entry(
            "le_baseline",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.1,
            sr=0.5,
            cc=5.0,
        ),
        # cc-best Pareto pick: distinct candidate, lowest cc.
        _make_entry(
            "cc_best",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=2.0,
            sr=0.5,
            cc=0.05,
        ),
    ]
    deltas = [0.1, 0.5, 0.2, 0.7, 0.3]
    pre = 1.0
    for i, d in enumerate(deltas):
        entries.append(_make_entry(
            f"pr_{i}",
            verdict=Verdict.POLISH_REJECTED,
            kq=10.0 + i,  # worse-than-baseline so it does not win LE slot
            sr=0.5,
            cc=10.0 + i,  # worse-than-cc_best so does not win cc slot
            pre_violation=pre,
            post_violation=pre - d,
        ))
    archive = PareteArchive(run_dir=Path("/tmp/h5_synth"), entries=entries)
    selected = select_for_verify(archive, n=2)
    selected_ids = [e.candidate_id for e in selected]
    assert len(selected) == 3, (
        f"cap should be n+1=3; got {len(selected)}: {selected_ids}"
    )
    assert "le_baseline" in selected_ids, (
        f"LE baseline must always be reserved; got {selected_ids}"
    )
    assert "cc_best" in selected_ids, (
        f"cc-best must be reserved (P2.3); got {selected_ids}"
    )
    # Exactly one PR slot, going to the largest-delta PR (pr_3, delta=0.7).
    pr_in = [c for c in selected_ids if c.startswith("pr_")]
    assert pr_in == ["pr_3"], (
        f"only the highest-delta PR must survive the remaining slot; got {pr_in}"
    )


# ---------------------------------------------------------------------------
# (P3.4) verify_top_n raises ValueError when spec.motion_transforms is empty
# ---------------------------------------------------------------------------


def test_verify_top_n_raises_when_motion_transforms_empty(tmp_path):
    """A spec without motion_transforms shouldn't reach verify_top_n in
    production; raise loudly so config errors aren't silently masked.
    """
    spec = _build_canonical_lever_spec()
    # FlexureProblemSpec is frozen; build a sibling with empty transforms
    # using the existing with_motion_transforms helper.
    empty_spec = spec.with_motion_transforms(())
    cid = "any_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    with pytest.raises(ValueError, match="motion_transforms"):
        verify_top_n(archive, empty_spec, n=3, run_dir=tmp_path, n_steps=5)


# ---------------------------------------------------------------------------
# (P3.2) Gate 1 check 5 verdict-fallback only fires when metric is absent
# ---------------------------------------------------------------------------


def test_gate1_check_5_verdict_fallback_only_on_missing_metric(tmp_path):
    """An entry with nonlinear_reached=0 (explicit) must NOT count as
    reached even if its verdict happens to be NONLINEAR_FAIL/PARETO_SURVIVOR/
    TRUE_PASS. The verdict fallback exists only for back-compat with
    pre-H5 archives that don't carry the metric at all.
    """
    archive = PareteArchive(run_dir=tmp_path, entries=[
        # Explicit nonlinear_reached=0 with a "post-verify" verdict --
        # must NOT count via the verdict fallback. (Synthetic; this state
        # shouldn't arise in practice but exercises the gating logic.)
        _make_entry(
            "explicit_zero",
            verdict=Verdict.NONLINEAR_FAIL,
            kq=0.5,
            cc=0.5,
            extra_raw={"nonlinear_reached": 0},
        ),
        # Pre-H5-style entry with verdict but no nonlinear_reached metric --
        # back-compat: must count via the verdict fallback.
        _make_entry(
            "pre_h5_legacy",
            verdict=Verdict.PARETO_SURVIVOR,
            kq=0.5,
            cc=0.5,
        ),
    ])
    write_archive(archive)
    (tmp_path / "topology_observation.json").write_text(json.dumps({"top_candidates": []}))
    (tmp_path / "config.json").write_text(json.dumps({"families": ["lever_then_compound"]}))

    import importlib.util
    repo_root = Path(__file__).resolve().parents[2]
    gate1_path = repo_root / "scripts" / "gate1_evaluate_gen3_wli_v0.py"
    spec_loader = importlib.util.spec_from_file_location(
        "gate1_evaluate_gen3_wli_v0_p32", gate1_path
    )
    module = importlib.util.module_from_spec(spec_loader)
    spec_loader.loader.exec_module(module)
    result = module.evaluate(tmp_path)
    # Only the legacy (no metric) entry should count -> reached >= 1 still.
    assert result["summary"]["reached_nonlinear"] == 1, (
        f"only pre-H5 legacy entry should count via fallback; "
        f"explicit nonlinear_reached=0 must not. summary: {result['summary']}"
    )
    assert result["checks"]["5_reached_nonlinear_1"] is True


# ---------------------------------------------------------------------------
# (P1 regression) verdict comparison uses DSL ratio convention
# ---------------------------------------------------------------------------


def test_h5_verdict_uses_dsl_ratio_convention():
    """Regression: H5 ``_verify_verdict`` compares H4's DSL-convention
    ratio to ``spec.ratio_input_to_output``.

    Reviewer caught (2026-05-08 packet) that the pre-fix H4 returned
    ``output/input`` while the verdict logic compared to the DSL field
    ``ratio_input_to_output``. Post-fix, both sides are in the same
    convention. This test pins:

    * A FiniteStrokeResult with magnitude matching the spec target
      yields TRUE_PASS (when other gates also pass).
    * A FiniteStrokeResult with the *reciprocal* magnitude yields
      PARETO_SURVIVOR (verdict reflects the miss).
    """
    spec = _build_canonical_lever_spec()
    target_ratio = float(spec.motion_transforms[0].ratio_input_to_output)
    assert target_ratio == pytest.approx(0.2, rel=1e-9), (
        "fixture invariant: canonical lever DSL target must be 0.2"
    )

    on_target = _make_finite_stroke_result(
        converged=True,
        ratio=target_ratio,  # 0.2 in DSL convention
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    assert _verify_verdict(on_target, spec) == Verdict.TRUE_PASS

    # Reciprocal of the DSL target is 1/0.2 = 5.0 -- this is what the
    # pre-fix H4 would have reported for the same physical lever. Under
    # the corrected convention it is far off-target and must NOT pass.
    reciprocal = _make_finite_stroke_result(
        converged=True,
        ratio=1.0 / target_ratio,  # 5.0 -- the reciprocal of the target
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    assert _verify_verdict(reciprocal, spec) == Verdict.PARETO_SURVIVOR


# ---------------------------------------------------------------------------
# (P2 regression) H5 emits witness finite-stroke transform metrics
# ---------------------------------------------------------------------------


def test_h5_emits_witness_transform_metrics_for_composite_candidate(tmp_path):
    """Regression for P2 (Finding 2 in 2026-05-08 reviewer packet): H5
    must emit witness transform metrics (one per ``model.witness_motion_
    transforms`` entry), not only the top-level ``input_to_output``.

    Strategy: build a synthetic composite by extending the canonical
    lever's NonlinearModel with a witness motion_transform whose endpoints
    map to nodes that already exist (input -> output, same DOF tuple). The
    H5 metrics dict must carry per-witness ratio, signed_ratio, and
    sign_ok keys with the linear-stack key shape.
    """
    spec = _build_canonical_lever_spec()
    cid = "composite_witness_synth"
    rel = _write_lever_architecture(tmp_path, cid)

    # Build the model and inject a witness directly so we don't have to
    # invent a new compiler path. (The canonical lever has only one
    # stage so its compiler emits zero witnesses; we synthesize one for
    # the regression.) We monkey-patch within _verify_single by writing
    # a pre-compiled NonlinearModel injection point: easiest route is to
    # subclass-style replace via dataclass.replace inside the verify
    # call. To keep the test self-contained, we directly invoke the
    # helper that builds the metrics dict from a synthesized fs_result
    # with a witness_transforms field populated.
    from dataclasses import replace as dataclass_replace

    from flexure_designer_gen3.nonlinear_finite_stroke import (
        WitnessTransformResult,
    )
    from flexure_designer_gen3.nonlinear_verify import _build_metrics_dict

    fs = _make_finite_stroke_result(
        converged=True,
        ratio=0.2,
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    # Add two witness transforms: input->carrier and carrier->output.
    witness = (
        WitnessTransformResult(
            input_port="input",
            output_port="carrier",
            ratio=0.5,  # |in/out| at this stage
            signed_ratio=-0.5,
            sign_ok=True,
            final_input_stroke_mm=-0.005,
            final_output_stroke_mm=0.01,
        ),
        WitnessTransformResult(
            input_port="carrier",
            output_port="output",
            ratio=0.4,
            signed_ratio=0.4,
            sign_ok=True,
            final_input_stroke_mm=0.004,
            final_output_stroke_mm=0.01,
        ),
    )
    fs_with_witness = dataclass_replace(fs, witness_transforms=witness)

    metrics = _build_metrics_dict(fs_with_witness, namespace="nonlinear")
    # Linear-stack key shape: nonlinear_transform_<input>_to_<output>_ratio etc.
    assert metrics["nonlinear_transform_input_to_carrier_ratio"] == pytest.approx(0.5)
    assert metrics["nonlinear_transform_input_to_carrier_signed_ratio"] == pytest.approx(-0.5)
    assert metrics["nonlinear_transform_input_to_carrier_sign_ok"] is True
    assert metrics["nonlinear_transform_carrier_to_output_ratio"] == pytest.approx(0.4)
    assert metrics["nonlinear_transform_carrier_to_output_signed_ratio"] == pytest.approx(0.4)
    assert metrics["nonlinear_transform_carrier_to_output_sign_ok"] is True

    # POLISH_REJECTED namespacing: keys gain the polish_rejected prefix.
    pr_metrics = _build_metrics_dict(
        fs_with_witness, namespace="nonlinear_polish_rejected"
    )
    assert "nonlinear_polish_rejected_transform_input_to_carrier_ratio" in pr_metrics
    assert "nonlinear_polish_rejected_transform_carrier_to_output_ratio" in pr_metrics


# ---------------------------------------------------------------------------
# (Day 33 H6 fingerprint) family-aware witness sign semantics for
# lever_then_compound: each stage individually behaves opposite-signed,
# and with family-aware metadata both witness sign_ok values report True.
# Pre-fix: each witness inherited the top-level "same" sign from
# spec.motion_transforms[0], so the H6 archive recorded
# nonlinear_transform_input_to_carrier_sign_ok = False and
# nonlinear_transform_carrier_to_output_sign_ok = False even though both
# stages performed real, sign-correct kinematic work.
# Post-fix: family metadata declares stage_a_lever -> opposite and
# stage_b_compound_parallelogram -> opposite, so the witness sign_ok
# values correctly report True.
# ---------------------------------------------------------------------------


def test_h6_lever_then_compound_witness_sign_ok_after_family_aware_metadata():
    """Day 33 H6 fingerprint regression: ``lever_then_compound`` witness
    sign_ok must be True for both stages when each stage's ratio sign
    matches its family-declared kinematics.

    Numbers from
    ``docs/experiments/2026-05-08-gen3-v1-day33-phase-h-bounded-negative.md``:
    input/carrier signed ratio ≈ -2.0; carrier/output signed ratio ≈ -0.5.

    The test synthesises a CorotationalResult whose dof_map and final
    displacement vector reproduce that fingerprint, then routes it
    through :func:`_compute_witness_transform_results` against the
    NonlinearModel produced by the (post-fix) compiler. The compiler's
    witness motion_transforms must declare ``sign="opposite"`` per the
    family-aware metadata so the per-witness sign_ok comes out True.
    """
    import numpy as np

    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.nonlinear import NonlinearModel
    from flexure_designer_gen3.nonlinear_corotational import CorotationalResult
    from flexure_designer_gen3.nonlinear_finite_stroke import (
        _compute_witness_transform_results,
    )
    from flexure_designer_gen3.wli_v0 import wli_v0_spec

    spec = wli_v0_spec()
    candidate = build_composite_candidate("lever_then_compound", spec=spec)
    compiled = compile_candidate(spec, candidate)

    # Build a minimal NonlinearModel that just carries the witness
    # motion_transforms compiled above (no nodes/elements needed for the
    # witness-result helper). The helper only reads dof_map and the
    # witness_motion_transforms list off the model.
    witness_payload = tuple(
        {
            "input_port": mt.input_port,
            "input_dof": mt.input_dof,
            "output_port": mt.output_port,
            "output_dof": mt.output_dof,
            "ratio_input_to_output": mt.ratio_input_to_output,
            "sign": mt.sign,
            "tolerance_pct": mt.tolerance_pct,
        }
        for mt in compiled.witness_motion_transforms
    )

    model = NonlinearModel(
        nodes=(),
        elements=(),
        input_port="input",
        output_port="output",
        motion_transforms=(),
        witness_motion_transforms=witness_payload,
        mode="parametric",
        model_warnings=(),
    )

    # Synthetic dof_map: one (ux, uy, theta) triplet per body. The H6
    # fingerprint cares about uy displacements; all uy slots get
    # H6-matching values, ux/theta are zero.
    #   input  uy = -0.005 mm (input is "going up" sign-relatively, but
    #          the helper's ratio is in/out; H6 records signed
    #          input/carrier = -2.0, which means input and carrier go
    #          opposite ways).
    #   carrier uy = +0.0025 mm  -> input/carrier = -0.005 / 0.0025 = -2.0 ✓
    #   output  uy = -0.005 mm   -> carrier/output = 0.0025 / -0.005 = -0.5 ✓
    dof_map = {
        "input": (0, 1, 2),
        "carrier": (3, 4, 5),
        "output": (6, 7, 8),
    }
    n_dof = 9
    final = np.zeros(n_dof, dtype=float)
    final[1] = -0.005   # input  uy
    final[4] = +0.0025  # carrier uy
    final[7] = -0.005   # output uy

    cr = CorotationalResult(
        displacements_mm=final,
        trajectory=[np.zeros(n_dof), final],
        converged=True,
        iterations_per_step=[3],
        residual_norm_per_step=[1e-9],
        converged_at_step=0,
        failure_reason="",
        dof_map=dof_map,
    )

    results = _compute_witness_transform_results(model, cr)
    by_endpoints = {(w.input_port, w.output_port): w for w in results}

    assert ("input", "carrier") in by_endpoints, (
        "compiler must emit input -> carrier witness for lever_then_compound"
    )
    assert ("carrier", "output") in by_endpoints, (
        "compiler must emit carrier -> output witness for lever_then_compound"
    )

    in_carrier = by_endpoints[("input", "carrier")]
    carrier_out = by_endpoints[("carrier", "output")]

    # Magnitudes match the H6 fingerprint.
    assert in_carrier.signed_ratio == pytest.approx(-2.0, rel=1e-6)
    assert carrier_out.signed_ratio == pytest.approx(-0.5, rel=1e-6)

    # Family-aware sign metadata makes both checks pass: the lever stage
    # is declared opposite, and the compound stage in this composition
    # is also declared opposite (per the Day 33 H6 fingerprint).
    assert in_carrier.sign_ok is True, (
        f"lever-stage witness sign_ok must be True under family-aware "
        f"metadata; got {in_carrier.sign_ok!r} (signed_ratio="
        f"{in_carrier.signed_ratio!r}). Pre-fix the witness inherited "
        f"the top-level 'same' sign and would report False here."
    )
    assert carrier_out.sign_ok is True, (
        f"compound-stage witness sign_ok must be True under family-aware "
        f"metadata; got {carrier_out.sign_ok!r} (signed_ratio="
        f"{carrier_out.signed_ratio!r}). Pre-fix the witness inherited "
        f"the top-level 'same' sign and would report False here."
    )


# ---------------------------------------------------------------------------
# Q35 rotation diagnostic (Day 36 reviewer Finding 3) -- archive persistence
# ---------------------------------------------------------------------------


def test_h5_persists_max_rotation_in_archive_metrics(tmp_path):
    """The four Q35 rotation-diagnostic fields must land in
    ``raw_metrics`` for both the ``nonlinear_*`` namespace (verified
    sources) and the ``nonlinear_polish_rejected_*`` namespace
    (POLISH_REJECTED sources). Pass-through via ``_build_metrics_dict``;
    no recomputation, no clamp on values.
    """
    from dataclasses import replace as dc_replace

    from flexure_designer_gen3.nonlinear_verify import _build_metrics_dict

    # Build a synthetic FS result carrying the four rotation fields.
    fs = _make_finite_stroke_result(
        converged=True,
        ratio=0.2,
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    fs_with_rot = dc_replace(
        fs,
        max_abs_element_rotation_rad=0.42,
        max_abs_element_rotation_element_id="seg_1",
        max_abs_element_rotation_step=4,
        max_abs_element_rotation_warn=False,
    )

    # nonlinear_* namespace (verified source)
    metrics_v = _build_metrics_dict(fs_with_rot, namespace="nonlinear")
    assert metrics_v["nonlinear_max_abs_element_rotation_rad"] == pytest.approx(
        0.42
    )
    assert metrics_v["nonlinear_max_abs_element_rotation_element_id"] == "seg_1"
    assert metrics_v["nonlinear_max_abs_element_rotation_step"] == 4
    assert metrics_v["nonlinear_max_abs_element_rotation_warn"] is False

    # nonlinear_polish_rejected_* namespace
    metrics_pr = _build_metrics_dict(
        fs_with_rot, namespace="nonlinear_polish_rejected"
    )
    pr_prefix = "nonlinear_polish_rejected_max_abs_element_rotation"
    assert metrics_pr[f"{pr_prefix}_rad"] == pytest.approx(0.42)
    assert metrics_pr[f"{pr_prefix}_element_id"] == "seg_1"
    assert metrics_pr[f"{pr_prefix}_step"] == 4
    assert metrics_pr[f"{pr_prefix}_warn"] is False

    # End-to-end through verify_top_n + apply_verification_to_archive on
    # the canonical lever -- the four fields must be present in the
    # archive entry's raw_metrics under the verified namespace.
    spec = _build_canonical_lever_spec()
    cid = "rot_diag_cand"
    rel = _write_lever_architecture(tmp_path, cid)
    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    rm = archive.entries[0].raw_metrics
    assert "nonlinear_max_abs_element_rotation_rad" in rm
    assert "nonlinear_max_abs_element_rotation_element_id" in rm
    assert "nonlinear_max_abs_element_rotation_step" in rm
    assert "nonlinear_max_abs_element_rotation_warn" in rm
    # Real run: rotation magnitude finite/non-negative.
    assert isinstance(rm["nonlinear_max_abs_element_rotation_rad"], float)
    assert rm["nonlinear_max_abs_element_rotation_rad"] >= 0.0
    assert isinstance(
        rm["nonlinear_max_abs_element_rotation_element_id"], str
    )
    # POLISH_REJECTED variant: same fields under the pr namespace.
    cid_pr = "rot_diag_pr_cand"
    rel_pr = _write_lever_architecture(tmp_path, cid_pr)
    archive_pr = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid_pr,
            family_id="lever",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.9,
            post_violation=0.1,
            candidate_dir=rel_pr,
        ),
    ])
    results_pr = verify_top_n(
        archive_pr, spec, n=3, run_dir=tmp_path, n_steps=5
    )
    apply_verification_to_archive(archive_pr, results_pr)
    rm_pr = archive_pr.entries[0].raw_metrics
    pr_prefix_full = "nonlinear_polish_rejected_max_abs_element_rotation"
    assert f"{pr_prefix_full}_rad" in rm_pr
    assert f"{pr_prefix_full}_element_id" in rm_pr
    assert f"{pr_prefix_full}_step" in rm_pr
    assert f"{pr_prefix_full}_warn" in rm_pr


def test_h5_persists_unwrapped_diagnostics_in_archive_metrics():
    """The unwrapped Q35 chord + theta_bar fields (Day 37 reviewer
    Finding 2, 2026-05-08) must land in ``raw_metrics`` for both the
    ``nonlinear_*`` namespace and the ``nonlinear_polish_rejected_*``
    namespace, via :func:`_build_metrics_dict` pass-through.
    """
    from dataclasses import replace as dc_replace

    from flexure_designer_gen3.nonlinear_verify import _build_metrics_dict

    fs = _make_finite_stroke_result(
        converged=True,
        ratio=0.2,
        sign_ok=True,
        output_stroke=0.01,
        arc_ratio=0.02,
    )
    fs_unwrapped = dc_replace(
        fs,
        max_abs_unwrapped_chord_rotation_rad=12.566,        # ~ 4*pi
        max_abs_unwrapped_chord_rotation_element_id="seg_2",
        max_abs_unwrapped_chord_rotation_step=7,
        max_abs_unwrapped_theta_bar_rad=12.500,
        max_abs_unwrapped_theta_bar_element_id="seg_2",
        max_abs_unwrapped_theta_bar_step=7,
    )
    metrics_v = _build_metrics_dict(fs_unwrapped, namespace="nonlinear")
    assert metrics_v["nonlinear_max_abs_unwrapped_chord_rotation_rad"] == pytest.approx(12.566)
    assert metrics_v["nonlinear_max_abs_unwrapped_chord_rotation_element_id"] == "seg_2"
    assert metrics_v["nonlinear_max_abs_unwrapped_chord_rotation_step"] == 7
    assert metrics_v["nonlinear_max_abs_unwrapped_theta_bar_rad"] == pytest.approx(12.500)
    assert metrics_v["nonlinear_max_abs_unwrapped_theta_bar_element_id"] == "seg_2"
    assert metrics_v["nonlinear_max_abs_unwrapped_theta_bar_step"] == 7

    metrics_pr = _build_metrics_dict(
        fs_unwrapped, namespace="nonlinear_polish_rejected"
    )
    pr = "nonlinear_polish_rejected_max_abs_unwrapped"
    assert metrics_pr[f"{pr}_chord_rotation_rad"] == pytest.approx(12.566)
    assert metrics_pr[f"{pr}_chord_rotation_element_id"] == "seg_2"
    assert metrics_pr[f"{pr}_chord_rotation_step"] == 7
    assert metrics_pr[f"{pr}_theta_bar_rad"] == pytest.approx(12.500)
    assert metrics_pr[f"{pr}_theta_bar_element_id"] == "seg_2"
    assert metrics_pr[f"{pr}_theta_bar_step"] == 7


# ---------------------------------------------------------------------------
# (Finding 5 from 2026-05-08 H6 reviewer packet) NONLINEAR_FAIL audit trail
# ---------------------------------------------------------------------------
# These four tests pin that ``apply_verification_to_archive`` durably persists
# the five-field audit trail (``nonlinear_reached``, ``nonlinear_source``,
# ``nonlinear_failure_reason``, ``nonlinear_compile_mode``,
# ``nonlinear_artifact_dir``) into ``raw_metrics`` for every verified entry,
# regardless of verdict. Without these, the summary count can say "1
# NONLINEAR_FAIL" while the durable archive cannot explain why.


def test_apply_verification_to_archive_persists_nonlinear_fail_details(
    tmp_path, monkeypatch
):
    """Solver-divergence path: candidate compiles OK, then verify_finite_stroke
    returns a non-converged result. The archive entry must persist the failure
    reason, nonlinear_reached=1 (verifier reached the candidate), source
    "verified", compile_mode "parametric", and an artifact dir pointer (the
    artifacts are still written for failed runs in the current implementation).
    """
    spec = _build_canonical_lever_spec()
    cid = "diverge_cand"
    rel = _write_lever_architecture(tmp_path, cid)

    diverged_fs = _make_finite_stroke_result(
        converged=True,  # _make_finite_stroke_result default; we replace below
    )
    # Build the actual diverged result using the helper but override
    # convergence + failure_reason. The dataclass is frozen, so use replace.
    from dataclasses import replace as dc_replace
    diverged_fs = dc_replace(
        diverged_fs,
        converged=False,
        failure_reason="line-search backtrack exhausted at step 3",
        finite_transform_ratio=float("nan"),
        finite_transform_signed_ratio=float("nan"),
        finite_transform_sign_ok=None,
        arc_error_mm=float("nan"),
        arc_error_to_stroke_ratio=float("nan"),
    )

    # Monkeypatch verify_finite_stroke (as imported into nonlinear_verify) to
    # return our pre-baked diverged result without engaging the real solver.
    import flexure_designer_gen3.nonlinear_verify as nv

    def _fake_verify_finite_stroke(*args, **kwargs):
        return diverged_fs

    monkeypatch.setattr(nv, "verify_finite_stroke", _fake_verify_finite_stroke)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    entry = archive.entries[0]
    rm = entry.raw_metrics

    # Verdict transitioned to NONLINEAR_FAIL (solver diverged).
    assert entry.verdict == Verdict.NONLINEAR_FAIL
    # The five-field audit trail.
    assert rm.get("nonlinear_reached") == 1, (
        f"verifier did reach candidate; expected nonlinear_reached=1, got {rm!r}"
    )
    assert rm.get("nonlinear_source") == "verified"
    nl_fr = rm.get("nonlinear_failure_reason")
    assert isinstance(nl_fr, str) and len(nl_fr) > 0, (
        f"expected non-empty failure_reason; got {nl_fr!r}"
    )
    assert "line-search" in nl_fr, (
        f"expected the synthetic divergence reason to be propagated; got {nl_fr!r}"
    )
    assert rm.get("nonlinear_compile_mode") == "parametric", (
        f"compile_mode should reflect the mode that was actually used; got "
        f"{rm.get('nonlinear_compile_mode')!r}"
    )
    # Artifacts are written even for diverged runs in the current impl, so the
    # pointer should equal the relative candidate_dir. (Implementer's choice
    # documented in nonlinear_verify.py: solver-failure path writes artifacts.)
    assert rm.get("nonlinear_artifact_dir") == rel, (
        f"expected artifact_dir to point at {rel!r}; got "
        f"{rm.get('nonlinear_artifact_dir')!r}"
    )


def test_apply_verification_to_archive_persists_compile_failure_details(tmp_path):
    """Compile-failure path: architecture.json is malformed, so compilation
    fails before the solver is reached. The archive entry must record:
    verdict NONLINEAR_FAIL, nonlinear_reached=0 (verifier did NOT reach the
    candidate), a compile-time failure reason, compile_mode "failed", and a
    None artifact_dir (no artifacts were written).
    """
    spec = _build_canonical_lever_spec()
    cid = "compile_fail_cand"
    rel = f"candidates/{cid}"
    cand_dir = tmp_path / rel
    cand_dir.mkdir(parents=True, exist_ok=True)
    (cand_dir / "architecture.json").write_text("{not valid json")

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    entry = archive.entries[0]
    rm = entry.raw_metrics

    assert entry.verdict == Verdict.NONLINEAR_FAIL
    assert rm.get("nonlinear_reached") == 0, (
        f"compile failure means verifier never reached solver; got {rm!r}"
    )
    nl_fr = rm.get("nonlinear_failure_reason")
    assert isinstance(nl_fr, str) and len(nl_fr) > 0, (
        f"expected non-empty compile-time failure_reason; got {nl_fr!r}"
    )
    # Mode selection itself never completed -> "failed".
    assert rm.get("nonlinear_compile_mode") == "failed", (
        f"compile_mode should be 'failed' before mode selection; got "
        f"{rm.get('nonlinear_compile_mode')!r}"
    )
    assert rm.get("nonlinear_artifact_dir") is None, (
        f"no artifacts written on compile failure; got "
        f"{rm.get('nonlinear_artifact_dir')!r}"
    )
    assert rm.get("nonlinear_source") == "verified"


def test_apply_verification_to_archive_persists_compile_mode_for_polish_rejected(
    tmp_path,
):
    """POLISH_REJECTED entry verified successfully. The archive entry must
    record compile_mode "density_calibrated" (because polished_density.npy is
    present) and no failure_reason.
    """
    spec = _build_canonical_lever_spec()
    cid = "pr_density_audit"
    rel = _write_lever_architecture(tmp_path, cid)
    density = np.ones((40, 40), dtype=float)
    np.save(str(tmp_path / rel / "polished_density.npy"), density)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.POLISH_REJECTED,
            kq=1.0,
            cc=1.0,
            pre_violation=0.9,
            post_violation=0.1,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    entry = archive.entries[0]
    rm = entry.raw_metrics

    assert entry.verdict == Verdict.POLISH_REJECTED  # preserved
    assert rm.get("nonlinear_reached") == 1
    assert rm.get("nonlinear_source") == "polish_rejected"
    assert rm.get("nonlinear_compile_mode") == "density_calibrated", (
        f"polished_density.npy present -> density_calibrated; got "
        f"{rm.get('nonlinear_compile_mode')!r}"
    )
    # Successful verification: no failure_reason.
    assert rm.get("nonlinear_failure_reason") is None
    # Artifacts written.
    assert rm.get("nonlinear_artifact_dir") == rel


def test_apply_verification_to_archive_round_trip_preserves_failure_reason(
    tmp_path, monkeypatch
):
    """Round-trip extension: after JSON serialize -> reload, the
    nonlinear_failure_reason persisted on a NONLINEAR_FAIL entry must
    survive intact.
    """
    spec = _build_canonical_lever_spec()
    cid = "rt_diverge_cand"
    rel = _write_lever_architecture(tmp_path, cid)

    base_fs = _make_finite_stroke_result(converged=True)
    from dataclasses import replace as dc_replace
    diverged_fs = dc_replace(
        base_fs,
        converged=False,
        failure_reason="newton residual exceeded ceiling at step 7",
        finite_transform_ratio=float("nan"),
        finite_transform_signed_ratio=float("nan"),
        finite_transform_sign_ok=None,
        arc_error_mm=float("nan"),
        arc_error_to_stroke_ratio=float("nan"),
    )
    import flexure_designer_gen3.nonlinear_verify as nv

    def _fake_verify_finite_stroke(*args, **kwargs):
        return diverged_fs

    monkeypatch.setattr(nv, "verify_finite_stroke", _fake_verify_finite_stroke)

    archive = PareteArchive(run_dir=tmp_path, entries=[
        _make_entry(
            cid,
            family_id="lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            cc=0.5,
            candidate_dir=rel,
        ),
    ])
    results = verify_top_n(archive, spec, n=3, run_dir=tmp_path, n_steps=5)
    apply_verification_to_archive(archive, results)
    write_archive(archive)

    reloaded = json.loads((tmp_path / "archive.json").read_text())
    rt_entry = next(e for e in reloaded["entries"] if e["candidate_id"] == cid)
    assert rt_entry["verdict"] == Verdict.NONLINEAR_FAIL.value
    rm = rt_entry["raw_metrics"]
    assert rm.get("nonlinear_reached") == 1
    nl_fr = rm.get("nonlinear_failure_reason")
    assert isinstance(nl_fr, str) and len(nl_fr) > 0
    assert "newton residual" in nl_fr, (
        f"failure_reason did not survive round-trip; got {nl_fr!r}"
    )
    assert rm.get("nonlinear_compile_mode") == "parametric"
    assert rm.get("nonlinear_source") == "verified"


# ---------------------------------------------------------------------------
# (Q37a operational closure, Day 36 reviewer Finding 2, 2026-05-08)
# select_for_verify excludes families whose declared top-level kinematic
# sign disagrees with the spec's primary motion_transform sign. The family
# stays in the architecture library + WLI_V0_ENABLED_COMPOSITES (search
# and polish unaffected); the filter is verify-only. An opt-in
# include_sign_mismatched_families=True flag bypasses the filter for
# diagnostic runs.
# ---------------------------------------------------------------------------


def test_select_for_verify_excludes_sign_mismatched_families_by_default():
    """A ``compound_then_lever`` entry that would otherwise win Pareto-cc
    selection must NOT be selected when the spec's primary
    motion_transform sign is "same" (WLI v0 contract). The family declares
    top-level "opposite", so it cannot satisfy the spec sign at finite
    stroke and verify slots are wasted on guaranteed sign-fails.
    """
    same_sign_spec = _wli_style_same_sign_spec()
    archive = PareteArchive(run_dir=Path("/tmp/h5_q37a"), entries=[
        # Sign-mismatched family with cherry-picked dominating objectives:
        # would win cc-best slot if not filtered.
        _make_entry(
            "ctl_dominator",
            family_id="compound_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
        # Sign-matched family entries with worse-but-real objectives.
        _make_entry(
            "le_a",
            family_id="lever_then_compound",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            sr=0.5,
            cc=1.0,
        ),
        _make_entry(
            "le_b",
            family_id="lever_then_compound",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            sr=0.4,
            cc=0.8,
        ),
    ])
    selected = select_for_verify(archive, n=3, spec=same_sign_spec)
    selected_ids = {e.candidate_id for e in selected}
    assert "ctl_dominator" not in selected_ids, (
        "compound_then_lever (top-level 'opposite') must not be selected "
        "for a spec with sign='same' under the default filter"
    )
    # Sign-matched candidates remain eligible.
    assert "le_a" in selected_ids or "le_b" in selected_ids


def test_select_for_verify_includes_sign_mismatched_when_flag_set():
    """With ``include_sign_mismatched_families=True``, the
    compound_then_lever entry rejoins the eligibility set (diagnostic
    bypass for explicit research runs)."""
    same_sign_spec = _wli_style_same_sign_spec()
    archive = PareteArchive(run_dir=Path("/tmp/h5_q37a"), entries=[
        _make_entry(
            "ctl_dominator",
            family_id="compound_then_lever",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
        _make_entry(
            "le_a",
            family_id="lever_then_compound",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.5,
            sr=0.5,
            cc=1.0,
        ),
        _make_entry(
            "le_b",
            family_id="lever_then_compound",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=1.0,
            sr=0.4,
            cc=0.8,
        ),
    ])
    selected = select_for_verify(
        archive,
        n=3,
        spec=same_sign_spec,
        include_sign_mismatched_families=True,
    )
    selected_ids = {e.candidate_id for e in selected}
    assert "ctl_dominator" in selected_ids, (
        "with include_sign_mismatched_families=True, sign-mismatched "
        "families must rejoin the eligibility set"
    )


def test_select_for_verify_keeps_sign_matched_families_always():
    """``lever_then_compound`` (top-level 'same') must be selected even
    under the default sign-mismatch filter when the spec sign is 'same'."""
    same_sign_spec = _wli_style_same_sign_spec()
    archive = PareteArchive(run_dir=Path("/tmp/h5_q37a"), entries=[
        _make_entry(
            "ltc_winner",
            family_id="lever_then_compound",
            verdict=Verdict.LINEAR_EVALUATED,
            kq=0.1,
            sr=0.0,
            cc=0.0,
        ),
    ])
    selected = select_for_verify(archive, n=3, spec=same_sign_spec)
    selected_ids = {e.candidate_id for e in selected}
    assert "ltc_winner" in selected_ids, (
        "sign-matched family must remain selectable under default filter"
    )


def test_compound_then_lever_passes_through_search_and_polish_unaffected():
    """The Q37a filter is verify-only: ``compound_then_lever`` must remain
    in the WLI v0 enabled-composites whitelist and in the architecture
    library so search and polish continue to explore it (the family stays
    available for its diagnostic value and may be valid for other specs
    that accept opposite-direction output).
    """
    from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES
    from flexure_designer_gen3.wli_v0 import WLI_V0_ENABLED_COMPOSITES

    assert "compound_then_lever" in COMPOSITE_FAMILIES, (
        "Q37a filter is verify-only; family must remain in the architecture "
        "library"
    )
    assert "compound_then_lever" in WLI_V0_ENABLED_COMPOSITES, (
        "Q37a filter is verify-only; family must remain whitelisted for "
        "WLI v0 search and polish"
    )
