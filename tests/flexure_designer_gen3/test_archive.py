from __future__ import annotations

import json
from pathlib import Path

from flexure_designer_gen3.archive import (
    ArchiveEntry,
    PareteArchive,
    Verdict,
    write_archive,
)
from flexure_designer_gen3.families import build_composite_candidate


def test_archive_entry_roundtrip():
    candidate = build_composite_candidate("compound_only")
    entry = ArchiveEntry(
        candidate_id="cand_0001",
        family_id="compound_only",
        verdict=Verdict.ARCHITECTURAL_PASS,
        composite_objectives={"kinematic_quality": 0.1, "structural_risk": 0.5, "cost_compactness": 0.3},
        raw_metrics={"output_y_mean": 0.0095, "output_x_mean": 1e-12},
        reason="passed all gates",
        candidate_dir="cand_0001/",
    )
    payload = entry.to_json()
    parsed = json.loads(payload)
    assert parsed["candidate_id"] == "cand_0001"
    assert parsed["verdict"] == "ARCHITECTURAL_PASS"


def test_archive_writes_directory(tmp_path: Path):
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            ArchiveEntry(
                candidate_id="cand_0001", family_id="compound_only",
                verdict=Verdict.ARCHITECTURAL_PASS,
                composite_objectives={"k": 0.1, "s": 0.5, "c": 0.3},
                raw_metrics={"a": 1.0},
                reason="ok", candidate_dir="cand_0001/",
            ),
        ],
    )
    write_archive(archive)
    assert (tmp_path / "archive.json").exists()
    parsed = json.loads((tmp_path / "archive.json").read_text())
    assert len(parsed["entries"]) == 1


def test_archive_json_is_strict_nan_safe(tmp_path: Path):
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            ArchiveEntry(
                candidate_id="cand_0001", family_id="compound_only",
                verdict=Verdict.ARCHITECTURAL_PASS,
                composite_objectives={"k": 0.1, "s": 0.5, "c": 0.3},
                # a non-finite leak that plain json.dumps would emit as NaN
                raw_metrics={"a": 1.0, "bad": float("nan")},
                reason="ok", candidate_dir="cand_0001/",
            ),
        ],
    )
    write_archive(archive)
    data = json.loads((tmp_path / "archive.json").read_text())
    # re-dumping with allow_nan=False must not raise (no NaN/Inf leaked)
    json.dumps(data, allow_nan=False)


def test_archive_entry_carries_manufacturability_gate(tmp_path: Path):
    gate = {"passed": True, "checks_run": ["slot_width", "min_radius"]}
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            ArchiveEntry(
                candidate_id="cand_0001", family_id="compound_only",
                verdict=Verdict.ARCHITECTURAL_PASS,
                composite_objectives={"k": 0.1, "s": 0.5, "c": 0.3},
                raw_metrics={"a": 1.0},
                reason="ok", candidate_dir="cand_0001/",
                manufacturability_gate=gate,
            ),
        ],
    )
    write_archive(archive)
    parsed = json.loads((tmp_path / "archive.json").read_text())
    entry = parsed["entries"][0]
    assert entry["manufacturability_gate"] == gate


def test_manufacturability_gate_survives_write_read_reconstruct(tmp_path: Path):
    """Round-trip regression: a persisted manufacturability_gate must survive
    write_archive -> read archive.json -> server-style ArchiveEntry
    reconstruction. Mirrors the server's rehydration at server.py L1706.

    Reviewer Part-3a-backend F1 (P1): the field was serialized but dropped on
    rehydration, making it dead end-to-end.
    """
    gate = {
        "passed": True,
        "checks_run": ["crossing", "overlap"],
        "process": "wire_edm",
    }
    archive = PareteArchive(
        run_dir=tmp_path,
        entries=[
            ArchiveEntry(
                candidate_id="cand_0001", family_id="compound_only",
                verdict=Verdict.PARETO_SURVIVOR,
                composite_objectives={"k": 0.1, "s": 0.5, "c": 0.3},
                raw_metrics={"a": 1.0},
                reason="ok", candidate_dir="cand_0001/",
                manufacturability_gate=gate,
            ),
        ],
    )
    write_archive(archive)

    # Read archive.json back from disk.
    parsed = json.loads((tmp_path / "archive.json").read_text())
    raw_entry = parsed["entries"][0]

    # Reconstruct the ArchiveEntry the SAME way the server does
    # (flexure_designer_gen3/server.py rehydration site).
    reconstructed = ArchiveEntry(
        candidate_id=raw_entry["candidate_id"],
        family_id=raw_entry.get("family_id", ""),
        verdict=Verdict(raw_entry["verdict"]),
        composite_objectives=raw_entry.get("composite_objectives", {}),
        raw_metrics=raw_entry.get("raw_metrics", {}),
        reason=raw_entry.get("reason", "") or "",
        candidate_dir=raw_entry.get("candidate_dir", ""),
        manufacturability_gate=raw_entry.get("manufacturability_gate"),
    )

    assert reconstructed.manufacturability_gate is not None
    assert reconstructed.manufacturability_gate["passed"] is True
    assert reconstructed.manufacturability_gate["checks_run"] == ["crossing", "overlap"]


def test_per_candidate_dir_layout(tmp_path: Path):
    from flexure_designer_gen3.archive import write_candidate_artifacts

    write_candidate_artifacts(
        run_dir=tmp_path,
        candidate_id="cand_0001",
        architecture_payload={"family_id": "compound_only"},
        triage_payload={"verdict": "ACCEPT"},
        linear_metrics={"output_y_mean": 0.01},
    )
    cand_dir = tmp_path / "candidates" / "cand_0001"
    assert (cand_dir / "architecture.json").exists()
    assert (cand_dir / "triage.json").exists()
    assert (cand_dir / "linear_metrics.json").exists()


def test_candidate_artifacts_are_strict_nan_safe(tmp_path):
    # reviewer Part-3a-backend F2: per-candidate metric JSON must not leak NaN/Inf.
    import json as _json
    from flexure_designer_gen3.archive import write_candidate_artifacts
    cand_dir = write_candidate_artifacts(
        tmp_path, "cand_x",
        linear_metrics={"ratio": float("nan"), "ok": True},
        nonlinear_metrics={"stress": float("inf")},
    )
    for fname in ("linear_metrics.json", "nonlinear_metrics.json"):
        data = _json.loads((cand_dir / fname).read_text())
        _json.dumps(data, allow_nan=False)  # must not raise (NaN/Inf -> None)
