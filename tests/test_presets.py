"""Tests for the curated preset library endpoints.

Covers:
- /api/presets returns the full preset list (>= 4 entries).
- /api/presets/{name} returns YAML that round-trips through load_spec.
- Unknown preset names yield 404.
- Every shipped preset YAML actually validates via load_spec.
- End-to-end seed→FEA correctness smoke tests for each single-output preset
  (locks in BCM/FEA agreement and oracle pass/fail per the v1 audit).
"""

from __future__ import annotations

import tempfile
import warnings
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flexure_designer.analysis import evaluate_candidate
from flexure_designer.optimizer import (
    seed_compound_parallelogram,
    seed_parallel_double_blade,
)
from flexure_designer.server import _PRESETS, _PRESETS_DIR, app
from flexure_designer.spec import load_spec
from flexure_designer.topology import parse_topology
from flexure_designer.geometry import realize_candidate

# FEA mesher emits noisy warnings on degenerate seeds; we silence them within
# the smoke tests since we only care about the numerical verdict.
warnings.filterwarnings("ignore")

client = TestClient(app)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _yaml_text_loads(yaml_text: str) -> None:
    """Helper: write yaml_text to a temp file and run load_spec on it."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(yaml_text)
        tmp = Path(f.name)
    try:
        load_spec(tmp)
    finally:
        tmp.unlink(missing_ok=True)


def test_list_presets_returns_at_least_four_entries() -> None:
    resp = client.get("/api/presets")
    assert resp.status_code == 200
    data = resp.json()
    assert "presets" in data
    presets = data["presets"]
    assert isinstance(presets, list)
    assert len(presets) >= 4
    for entry in presets:
        assert {"name", "file", "tagline", "description"} <= entry.keys()
        assert isinstance(entry["name"], str) and entry["name"]
        assert isinstance(entry["file"], str) and entry["file"]
        assert isinstance(entry["tagline"], str) and entry["tagline"]
        assert isinstance(entry["description"], str)


def test_get_preset_parallel_blade_toy_returns_loadable_yaml() -> None:
    resp = client.get("/api/presets/parallel-blade-toy")
    assert resp.status_code == 200
    yaml_text = resp.text
    assert "project:" in yaml_text
    assert "parallel-blade-toy" in yaml_text
    # Must round-trip through load_spec without raising.
    _yaml_text_loads(yaml_text)


def test_get_preset_unknown_returns_404() -> None:
    resp = client.get("/api/presets/does-not-exist-xyz")
    assert resp.status_code == 404


@pytest.mark.parametrize("entry", _PRESETS, ids=lambda e: e["name"])
def test_each_preset_yaml_loads_via_load_spec(entry: dict) -> None:
    path = _PRESETS_DIR / entry["file"]
    assert path.exists(), f"preset file missing: {path}"
    spec = load_spec(path)
    assert spec.project.name
    # Description is required by the spec ("a short paragraph explaining what
    # this preset does"); we set it on every preset.
    assert spec.project.description, f"{entry['name']}: missing project.description"


def test_each_preset_endpoint_yaml_loads_via_load_spec() -> None:
    for entry in _PRESETS:
        resp = client.get(f"/api/presets/{entry['name']}")
        assert resp.status_code == 200, f"{entry['name']}: {resp.status_code}"
        _yaml_text_loads(resp.text)


# ---------------------------------------------------------------------------
# Single-output preset audit: end-to-end seed→FEA correctness smoke tests.
# These lock in the v1 audit findings (April 2026) so future regressions in
# parametric.py / analysis.py / oracle.py surface immediately.
#
# What "healthy" means per topology family (audit-prescribed):
#   parallel-blade / compound:  parasitic_ratio > 50, amp ≈ 1,
#                               peak_stress < yield/SF.
# Stroke-in-tolerance is *not* required by the audit metrics: the parametric
# parallel-blade default (blade_width_mm=2.0) makes the toy presets ~2x more
# compliant than spec, but the GA tightens the blade during optimisation. We
# therefore only assert audit metrics here, not stroke band.
# ---------------------------------------------------------------------------


def _measure(spec, seeder):
    cand = seeder(spec)
    fea = evaluate_candidate(cand, spec, is_top_n=True)
    shape = realize_candidate(cand, spec)
    graph = parse_topology(shape, spec)
    return cand, fea, graph


def test_toy_z_flexure_seed_meets_audit_metrics() -> None:
    spec = load_spec(REPO_ROOT / "examples" / "toy-z-flexure.yaml")
    _, fea, graph = _measure(spec, seed_parallel_double_blade)
    # Parallel-blade family: ground + platform = 2 bodies, 2 mirrored necks.
    assert len(graph.bodies) == 2, f"bodies={len(graph.bodies)} (expected 2)"
    assert len(graph.necks) == 2, f"necks={len(graph.necks)} (expected 2)"
    assert fea.parasitic_ratio > 50, f"parasitic_ratio={fea.parasitic_ratio}"
    assert 0.5 < fea.achieved_amplification < 1.5, (
        f"achieved_amp={fea.achieved_amplification}"
    )
    yield_limit = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    assert fea.peak_stress_mpa < yield_limit, (
        f"peak_stress={fea.peak_stress_mpa} >= {yield_limit}"
    )


def test_parallel_blade_toy_seed_meets_audit_metrics() -> None:
    spec = load_spec(REPO_ROOT / "examples" / "presets" / "parallel-blade-toy.yaml")
    _, fea, graph = _measure(spec, seed_parallel_double_blade)
    assert len(graph.bodies) == 2
    assert len(graph.necks) == 2
    assert fea.parasitic_ratio > 50, f"parasitic_ratio={fea.parasitic_ratio}"
    assert 0.5 < fea.achieved_amplification < 1.5
    yield_limit = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    assert fea.peak_stress_mpa < yield_limit, (
        f"peak_stress={fea.peak_stress_mpa}"
    )


def test_compound_z_stage_seed_meets_audit_metrics() -> None:
    """compound-z-stage uses parallel_double_blade as its seeder (the AP is on
    the platform, so the optimizer's compound auto-split does NOT fire). The
    audit therefore validates the parallel-blade family on this preset.
    """
    spec = load_spec(REPO_ROOT / "examples" / "presets" / "compound-z-stage.yaml")
    _, fea, graph = _measure(spec, seed_parallel_double_blade)
    assert len(graph.bodies) == 2
    assert len(graph.necks) == 2
    assert fea.parasitic_ratio > 50, f"parasitic_ratio={fea.parasitic_ratio}"
    assert 0.5 < fea.achieved_amplification < 1.5
    yield_limit = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    assert fea.peak_stress_mpa < yield_limit, (
        f"peak_stress={fea.peak_stress_mpa}"
    )


@pytest.mark.xfail(
    reason=(
        "Compound parametric template (CompoundParallelogramParams) has a "
        "structural mismatch with FEA: BCM predicts parasitic_ratio ~2200 but "
        "FEA measures ~3-7 across all parameter sweeps for the mid-plate AP "
        "case. Cannot be fixed without modifying parametric.py or the BCM "
        "model — flagged in the v1 audit (April 2026) as deferred."
    ),
    strict=True,
)
def test_mid_plate_actuator_seed_meets_audit_metrics() -> None:
    spec = load_spec(REPO_ROOT / "examples" / "presets" / "mid-plate-actuator.yaml")
    _, fea, graph = _measure(spec, seed_compound_parallelogram)
    # Compound family: ground + intermediate + platform = 3 bodies, 4 necks.
    assert len(graph.bodies) == 3, f"bodies={len(graph.bodies)}"
    assert len(graph.necks) == 4, f"necks={len(graph.necks)}"
    assert fea.parasitic_ratio > 50, f"parasitic_ratio={fea.parasitic_ratio}"
    yield_limit = spec.plate.material.yield_mpa / spec.fitness.yield_safety_factor
    assert fea.peak_stress_mpa < yield_limit


def test_mid_plate_actuator_compound_seed_parses_as_compound_topology() -> None:
    """Even though mid-plate-actuator currently fails the audit metrics (see
    xfail above), the compound seeder must at least parse into the expected
    3-body / 4-neck topology — that's the structural invariant of the family.
    """
    spec = load_spec(REPO_ROOT / "examples" / "presets" / "mid-plate-actuator.yaml")
    _, _, graph = _measure(spec, seed_compound_parallelogram)
    assert len(graph.bodies) == 3, f"bodies={len(graph.bodies)}"
    assert len(graph.necks) == 4, f"necks={len(graph.necks)}"


def test_v1_precision_zstage_preset_loads() -> None:
    spec = load_spec(REPO_ROOT / "examples" / "presets" / "v1-precision-zstage.yaml")
    assert spec.fitness.formulation == "v1_precision"
    assert spec.fitness.stroke_constraint_mode == "penalty"
    assert spec.fitness.stroke_tolerance_pct == 10.0
    assert spec.fitness.parasitic_compliance_weight == 1.0
    assert spec.motion.target_stroke == 0.020
    assert spec.motion.cross_coupling_max == 0.01


def test_v1_precision_zstage_runs_pipeline() -> None:
    """Smoke: tiny GA on the V1 preset must run without exceptions."""
    from flexure_designer.optimizer import run_ga

    spec = load_spec(REPO_ROOT / "examples" / "presets" / "v1-precision-zstage.yaml")
    spec.optimizer.population = 8
    spec.optimizer.generations = 3
    spec.optimizer.workers = 1
    # Reduce seeding to cooperate with pop=8
    from flexure_designer.spec import SeedTemplate, SeederTemplate
    spec.optimizer.seeding = [
        SeedTemplate(template=SeederTemplate.PARALLEL_DOUBLE_BLADE, count=4),
        SeedTemplate(template=SeederTemplate.RANDOM, count=4),
    ]
    result = run_ga(spec, target_mesh_size=3.0, workers=1)
    assert "best_score" in result
    assert result["resolved_population"] >= 1


def test_seed_parallel_double_blade_produces_in_band_stroke() -> None:
    """Phase 5 audit-fix: ``seed_parallel_double_blade`` is now amplitude-aware.

    Previously the seeder hard-coded ``blade_width_mm = max(2.0, 1.5*min_web)``
    regardless of the spec's stroke/force budget, so the toy presets came out
    of the seeder ~2× more compliant than target. After the fix, the seed
    produces an FEA-measured stroke at design force within [0.5, 1.5] × the
    spec's ``target_stroke`` for each toy parallel-blade preset.
    """
    presets = [
        REPO_ROOT / "examples" / "toy-z-flexure.yaml",
        REPO_ROOT / "examples" / "presets" / "parallel-blade-toy.yaml",
        REPO_ROOT / "examples" / "presets" / "compound-z-stage.yaml",
    ]
    for path in presets:
        spec = load_spec(path)
        cand, fea, _ = _measure(spec, seed_parallel_double_blade)
        F = spec.motion.max_actuator_force_n
        target = spec.motion.target_stroke
        realised = fea.intended_compliance * F
        ratio = realised / target
        assert 0.5 <= ratio <= 1.5, (
            f"{path.name}: realised stroke {realised:.3f} mm "
            f"(ratio {ratio:.2f}) outside [0.5, 1.5] × target ({target} mm); "
            f"blade_width_mm={cand.topology.blade_width_mm:.3f}"
        )
