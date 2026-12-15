"""Tests for topology_observation module."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict
from flexure_designer_gen3.topology_observation import generate_topology_observation
from flexure_designer_gen3.wli_v0 import wli_v0_spec


def _make_entry(
    candidate_id: str,
    verdict: Verdict,
    kq: float = 1.0,
    output_y_mean: float = 1e-3,
    candidate_dir: str = "",
) -> ArchiveEntry:
    return ArchiveEntry(
        candidate_id=candidate_id,
        family_id="compound_only",
        verdict=verdict,
        composite_objectives={
            "kinematic_quality": kq,
            "structural_risk": 0.05,
            "cost_compactness": 1.0,
        },
        raw_metrics={
            "output_y_mean": output_y_mean,
            "transform_input_to_output_ratio": 3.5,
        },
        reason="test",
        candidate_dir=candidate_dir,
    )


def test_topology_observation_generates_for_top_n_only(tmp_path):
    spec = wli_v0_spec()
    entries = [
        _make_entry(f"cand_{i:04d}", Verdict.LINEAR_EVALUATED, kq=float(i + 1))
        for i in range(5)
    ]
    archive = PareteArchive(run_dir=tmp_path, entries=entries)
    obs = generate_topology_observation(archive, spec, top_n=2)
    assert len(obs["top_candidates"]) == 2
    # Should be sorted by kq ascending
    kqs = [c["composite_objectives"]["kinematic_quality"] for c in obs["top_candidates"]]
    assert kqs == sorted(kqs)
    assert kqs[0] < kqs[1]


def test_topology_observation_skips_rejected(tmp_path):
    """REJECTED_TRIAGE and REJECTED_GEOMETRY are excluded; POLISH_REJECTED is included."""
    spec = wli_v0_spec()
    entries = [
        _make_entry("rejected_triage", Verdict.REJECTED_TRIAGE, kq=0.1),
        _make_entry("rejected_geo", Verdict.REJECTED_GEOMETRY, kq=0.05),
        _make_entry("linear_0", Verdict.LINEAR_EVALUATED, kq=1.0),
        _make_entry("linear_1", Verdict.LINEAR_EVALUATED, kq=2.0),
    ]
    archive = PareteArchive(run_dir=tmp_path, entries=entries)
    obs = generate_topology_observation(archive, spec, top_n=4)
    ids = [c["candidate_id"] for c in obs["top_candidates"]]
    assert "rejected_triage" not in ids
    assert "rejected_geo" not in ids
    # Only LINEAR_EVALUATED entries are eligible here
    assert len(obs["top_candidates"]) == 2


def test_topology_observation_classification_fields(tmp_path):
    spec = wli_v0_spec()
    entries = [
        _make_entry("cand_0", Verdict.LINEAR_EVALUATED, kq=1.0),
        _make_entry("cand_1", Verdict.ARCHITECTURAL_PASS, kq=0.5),
    ]
    archive = PareteArchive(run_dir=tmp_path, entries=entries)
    obs = generate_topology_observation(archive, spec, top_n=2)
    required = {
        "family_recognized", "load_path_present", "output_kinematic_active",
        "ratio_within_tolerance", "stiff_plate_warning",
    }
    for tc in obs["top_candidates"]:
        assert required <= set(tc["classification"].keys()), (
            f"Missing fields in {tc['candidate_id']}: "
            f"{required - set(tc['classification'].keys())}"
        )
        assert "narrative" in tc["classification"]


def test_topology_observation_renders_architecture_png(tmp_path):
    spec = wli_v0_spec()
    # Build a real architecture.json in tmp_path
    import json as _json
    cand_dir = tmp_path / "candidates" / "cand_0000"
    cand_dir.mkdir(parents=True)
    arch_payload = {
        "family_id": "compound_only",
        "bodies": [
            {"name": "mount", "role": "mount", "region_hint": None},
            {"name": "input", "role": "input", "region_hint": None},
            {"name": "output", "role": "output", "region_hint": None},
        ],
        "flexures": [
            {
                "name": "stage_compound_parallelogram",
                "source": "input",
                "target": "output",
                "family": "compound_parallelogram",
                "params": {
                    "blade_length_mm": 20.0,
                    "blade_thickness_mm": 0.5,
                    "carrier_height_mm": 5.0,
                    "n_blade_pairs": 2.0,
                },
            },
            {
                "name": "mount_anchor",
                "source": "mount",
                "target": "input",
                "family": "parallel_blade",
                "params": {
                    "blade_length_mm": 10.0,
                    "blade_spacing_mm": 20.0,
                    "blade_thickness_mm": 0.5,
                    "n_blade_pairs": 2.0,
                },
            },
        ],
        "symmetry": "x",
        "global_params": {},
        "compiler_metadata": {"compiler_phase": "param_sensitive_v1"},
    }
    (cand_dir / "architecture.json").write_text(_json.dumps(arch_payload))

    entry = ArchiveEntry(
        candidate_id="cand_0000",
        family_id="compound_only",
        verdict=Verdict.LINEAR_EVALUATED,
        composite_objectives={"kinematic_quality": 1.0, "structural_risk": 0.05, "cost_compactness": 1.0},
        raw_metrics={"output_y_mean": 1e-3, "transform_input_to_output_ratio": 3.5},
        reason="test",
        candidate_dir="candidates/cand_0000",
    )
    archive = PareteArchive(run_dir=tmp_path, entries=[entry])
    generate_topology_observation(archive, spec, top_n=1)
    arch_png = cand_dir / "architecture.png"
    assert arch_png.exists(), "architecture.png should be rendered"
    assert arch_png.stat().st_size > 0


def test_topology_observation_handles_empty_archive(tmp_path):
    spec = wli_v0_spec()
    archive = PareteArchive(run_dir=tmp_path, entries=[])
    obs = generate_topology_observation(archive, spec, top_n=3)
    assert obs["top_candidates"] == []
    assert obs["schema_version"] == 1
    assert "generated_at" in obs


def test_gate1_check_7_passes_when_observation_present(tmp_path):
    """Gate 1 check 7 passes when topology_observation.json exists at run root."""
    import json as _json
    spec = wli_v0_spec()

    # Minimal archive.json
    archive_data = {
        "run_dir": str(tmp_path),
        "entries": [
            {
                "candidate_id": "cand_0",
                "family_id": "compound_only",
                "verdict": "LINEAR_EVALUATED",
                "composite_objectives": {"kinematic_quality": 1.0, "structural_risk": 0.05, "cost_compactness": 1.0},
                "raw_metrics": {"output_y_mean": 1e-3, "transform_input_to_output_ratio": 3.5},
                "reason": "test",
                "candidate_dir": "",
            }
        ],
    }
    (tmp_path / "archive.json").write_text(_json.dumps(archive_data))
    (tmp_path / "config.json").write_text(_json.dumps({"families": ["compound_only", "lever_then_compound", "stacked_compound"]}))

    # Generate and write topology_observation.json
    entries = [
        ArchiveEntry(
            candidate_id="cand_0",
            family_id="compound_only",
            verdict=Verdict.LINEAR_EVALUATED,
            composite_objectives={"kinematic_quality": 1.0, "structural_risk": 0.05, "cost_compactness": 1.0},
            raw_metrics={"output_y_mean": 1e-3, "transform_input_to_output_ratio": 3.5},
            reason="test",
            candidate_dir="",
        )
    ]
    archive = PareteArchive(run_dir=tmp_path, entries=entries)
    obs = generate_topology_observation(archive, spec, top_n=3)
    (tmp_path / "topology_observation.json").write_text(_json.dumps(obs, indent=2))

    # Verify Gate 1 check 7 passes (replicate check inline)
    assert (tmp_path / "topology_observation.json").exists()

    # Also verify via the actual gate1 evaluator
    import importlib.util
    gate1_path = Path(__file__).parents[2] / "scripts" / "gate1_evaluate_gen3_wli_v0.py"
    spec_mod = importlib.util.spec_from_file_location("gate1_evaluate", gate1_path)
    gate1_mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(gate1_mod)
    result = gate1_mod.evaluate(tmp_path)
    assert result["checks"]["7_topology_observation_present"] is True


def _make_polish_rejected_entry(
    candidate_id: str,
    cand_dir_rel: str,
    kq: float = 1.8,
    output_y_mean: float = 5.5e-6,
    post_output_y_mean: float = 9.8e-7,
    pre_ratio: float = 6.675,
    post_ratio: float = 39.612,
) -> ArchiveEntry:
    return ArchiveEntry(
        candidate_id=candidate_id,
        family_id="lever_then_compound",
        verdict=Verdict.POLISH_REJECTED,
        composite_objectives={
            "kinematic_quality": kq,
            "structural_risk": 0.009,
            "cost_compactness": 1.4,
        },
        raw_metrics={
            "output_y_mean": output_y_mean,
            "transform_input_to_output_ratio": pre_ratio,
            "polish_rejected_output_y_mean": post_output_y_mean,
            "polish_rejected_transform_input_to_output_ratio": post_ratio,
            "polish_rejected_kinematic_quality": 3.35,
            "polish_rejected_reason": "kq did not improve",
        },
        reason="polished but rejected",
        candidate_dir=cand_dir_rel,
    )


def test_topology_observation_includes_polish_rejected(tmp_path):
    """POLISH_REJECTED entries appear in top_candidates and have both classification blocks."""
    import numpy as np

    spec = wli_v0_spec()

    # Set up a candidate directory with polished_density.npy on disk
    cand_dir = tmp_path / "candidates" / "pr_cand_0"
    cand_dir.mkdir(parents=True)
    rho = np.ones((20, 20), dtype=float) * 0.5
    np.save(str(cand_dir / "polished_density.npy"), rho)

    pr_entry = _make_polish_rejected_entry(
        "pr_cand_0",
        cand_dir_rel="candidates/pr_cand_0",
    )
    le_entry = _make_entry("le_cand_0", Verdict.LINEAR_EVALUATED, kq=2.0)

    archive = PareteArchive(run_dir=tmp_path, entries=[le_entry, pr_entry])
    obs = generate_topology_observation(archive, spec, top_n=2)

    ids = [c["candidate_id"] for c in obs["top_candidates"]]
    assert "pr_cand_0" in ids, "POLISH_REJECTED entry should be included"
    assert "le_cand_0" in ids, "LINEAR_EVALUATED entry should be included"
    assert len(obs["top_candidates"]) == 2

    # Find the POLISH_REJECTED candidate dict
    pr_dict = next(c for c in obs["top_candidates"] if c["candidate_id"] == "pr_cand_0")

    # Both classification blocks must be present
    assert "classification" in pr_dict
    assert "post_polish_classification" in pr_dict, (
        "POLISH_REJECTED entry must have post_polish_classification"
    )

    # raw_metrics_subset must contain both pre- and post-polish keys
    rms = pr_dict["raw_metrics_subset"]
    assert "output_y_mean" in rms
    assert "transform_input_to_output_ratio" in rms
    assert "polish_rejected_output_y_mean" in rms
    assert "polish_rejected_transform_input_to_output_ratio" in rms
    assert "polish_rejected_kinematic_quality" in rms
    assert "polish_rejected_reason" in rms

    # density.png and binary.png must be rendered (polished_density.npy exists)
    density_png = cand_dir / "density.png"
    binary_png = cand_dir / "binary.png"
    assert density_png.exists(), "density.png should be rendered for POLISH_REJECTED"
    assert binary_png.exists(), "binary.png should be rendered for POLISH_REJECTED"
    assert "density_png" in pr_dict["artifact_paths"]
    assert "binary_png" in pr_dict["artifact_paths"]


def test_topology_observation_post_polish_classifies_independently(tmp_path):
    """post_polish_classification reflects post-polish metrics, not pre-polish."""
    spec = wli_v0_spec()

    # Pre-polish: output_y_mean tiny → output_kinematic_active=False
    # Post-polish: post output large → output_kinematic_active=True
    pr_entry = _make_polish_rejected_entry(
        "pr_flip",
        cand_dir_rel="candidates/pr_flip",
        output_y_mean=1e-8,       # pre: below 1e-4 → inactive
        post_output_y_mean=5e-4,  # post: above 1e-4 → active
    )

    archive = PareteArchive(run_dir=tmp_path, entries=[pr_entry])
    obs = generate_topology_observation(archive, spec, top_n=1)

    pr_dict = obs["top_candidates"][0]
    assert pr_dict["candidate_id"] == "pr_flip"

    pre_active = pr_dict["classification"]["output_kinematic_active"]
    post_active = pr_dict["post_polish_classification"]["output_kinematic_active"]

    assert pre_active is False, "Pre-polish output should be inactive (1e-8 < 1e-4)"
    assert post_active is True, "Post-polish output should be active (5e-4 > 1e-4)"
    assert pre_active != post_active, "Classifications should differ when metrics flip"


def test_topology_observation_post_polish_narrative_uses_um_correctly(tmp_path):
    """Post-polish narrative labels values µm; conversion must be mm * 1e3, mirroring pre-polish.

    Regression for the unit-display bug: the post-polish narrative used `* 1e6`
    (mm -> nm) while labelling the values µm. Pre-polish narrative correctly
    uses `* 1e3` (mm -> µm). This test pins the correct semantics.

    Internal storage of output_y_mean is millimetres throughout the codebase
    (see compiler.py and evaluate.py).
    """
    spec = wli_v0_spec()
    # 5.5e-6 mm -> 0.0055 µm pre, 9.8e-7 mm -> 0.00098 µm post
    pr_entry = _make_polish_rejected_entry(
        "pr_units",
        cand_dir_rel="candidates/pr_units",
        output_y_mean=5.5e-6,
        post_output_y_mean=9.8e-7,
    )
    archive = PareteArchive(run_dir=tmp_path, entries=[pr_entry])
    obs = generate_topology_observation(archive, spec, top_n=1)
    narrative = obs["top_candidates"][0]["post_polish_classification"]["narrative"]
    # Correct conversion: mm * 1e3 -> µm
    # Pre = 5.5e-6 * 1e3 = 0.0055 µm
    # Post = 9.8e-7 * 1e3 = 0.00098 µm
    assert "0.0055 µm" in narrative, (
        f"Expected pre-polish output 0.0055 µm in narrative, got: {narrative!r}"
    )
    assert "0.0010 µm" in narrative, (
        f"Expected post-polish output 0.0010 µm (4 decimals of 0.00098) in narrative, "
        f"got: {narrative!r}"
    )
    # Negative regression: the buggy `* 1e6` would yield 5.5 µm and 0.98 µm
    assert "5.5000 µm" not in narrative, (
        "post-polish narrative still using *1e6 (mm->nm) instead of *1e3 (mm->µm)"
    )
