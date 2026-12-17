"""Tests for POST /api/runs/{spec}/{timestamp}/candidates/{cand_id}/verify endpoint.

Three focused tests:
1. POST to a LINEAR_EVALUATED candidate (no deformation) — mock _verify_single to
   avoid a full FEA solve, verify 200 + archive update + deformation.json written.
2. POST to a candidate already with nonlinear_artifact_dir — should 409.
3. POST to a REJECTED_TRIAGE candidate (empty candidate_dir) — should 422.

Teardown: any deformation.json written by test 1 is unlinked so reruns are
idempotent.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Minimal problem spec that survives spec_from_json round-trip
# ---------------------------------------------------------------------------
_PROBLEM_SPEC = {
    "name": "wli_v0",
    "domain_width_mm": 60.0,
    "domain_height_mm": 60.0,
    "plate_thickness_mm": 3.0,
    "material_name": "Al6061T6",
    "mounts": [{"x0": 0.0, "y0": 0.0, "x1": 5.0, "y1": 60.0}],
    "passive_bodies": [
        {
            "name": "input",
            "region": {"x0": 25.0, "y0": 25.0, "x1": 35.0, "y1": 35.0},
            "role": "input",
        },
        {
            "name": "output",
            "region": {"x0": 25.0, "y0": 45.0, "x1": 35.0, "y1": 55.0},
            "role": "output",
        },
    ],
    "load_cases": [{"name": "prod", "forces": [["input", "y", 5.0]]}],
    "motion_targets": [{"port": "output", "dof": "y", "target_mm": 0.01, "band_pct": 30.0}],
    "motion_transforms": [
        {
            "input_port": "input",
            "input_dof": "y",
            "output_port": "output",
            "output_dof": "y",
            "ratio_input_to_output": 100.0,
            "sign": "same",
            "tolerance_pct": 30.0,
        }
    ],
    "parasitic_limits": [],
    "rigid_body_limits": [],
    "fabrication": {
        "min_feature_mm": 0.3,
        "min_gap_mm": 0.5,
        "process": "wire_edm",
    },
}

# ---------------------------------------------------------------------------
# Synthetic archive fixture helpers
# ---------------------------------------------------------------------------

_LINEAR_EVAL_ID = "test_le_cand_0001"
_ALREADY_VERIFIED_ID = "test_verified_cand_0002"
_REJECTED_TRIAGE_ID = "test_rejected_cand_0003"

_ARCHIVE = {
    "run_dir": "runs_gen3/wli_v0/20260101T000000Z",
    "entries": [
        {
            "candidate_id": _LINEAR_EVAL_ID,
            "candidate_dir": f"candidates/{_LINEAR_EVAL_ID}",
            "family_id": "lever_then_compound",
            "verdict": "LINEAR_EVALUATED",
            "composite_objectives": {"kinematic_quality": 5.0, "structural_risk": 100.0, "cost_compactness": 1.0},
            "raw_metrics": {"transform_input_to_output_ratio": 80.0},
            "reason": "",
            "manufacturability_gate": {
                "passed": True,
                "checks_run": ["crossing", "overlap"],
                "process": "wire_edm",
            },
        },
        {
            "candidate_id": _ALREADY_VERIFIED_ID,
            "candidate_dir": f"candidates/{_ALREADY_VERIFIED_ID}",
            "family_id": "lever_then_lever",
            "verdict": "PARETO_SURVIVOR",
            "composite_objectives": {"kinematic_quality": 1.0, "structural_risk": 10.0, "cost_compactness": 0.8},
            "raw_metrics": {
                "nonlinear_artifact_dir": f"candidates/{_ALREADY_VERIFIED_ID}",
                "nonlinear_reached": 1,
            },
            "reason": "",
        },
        {
            "candidate_id": _REJECTED_TRIAGE_ID,
            "candidate_dir": "",  # no dir — rejected before geometry compile
            "family_id": "compound_only",
            "verdict": "REJECTED_TRIAGE",
            "composite_objectives": {},
            "raw_metrics": {},
            "reason": "triage failed",
        },
    ],
}

_ARCH_JSON = {
    "family_id": "lever_then_compound",
    "bodies": [{"name": "mount", "role": "mount", "region_hint": None}],
    "flexures": [],
    "symmetry": "x",
    "global_params": {},
}


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    """Build a minimal synthetic run directory under tmp_path."""
    ts_dir = tmp_path / "runs_gen3" / "wli_v0" / "20260101T000000Z"
    ts_dir.mkdir(parents=True)

    (ts_dir / "archive.json").write_text(json.dumps(_ARCHIVE), encoding="utf-8")
    (ts_dir / "problem_spec.json").write_text(json.dumps(_PROBLEM_SPEC), encoding="utf-8")

    # Create candidate dirs for non-rejected entries
    for cid in (_LINEAR_EVAL_ID, _ALREADY_VERIFIED_ID):
        cand_dir = ts_dir / "candidates" / cid
        cand_dir.mkdir(parents=True)
        (cand_dir / "architecture.json").write_text(json.dumps(_ARCH_JSON), encoding="utf-8")

    return tmp_path


@pytest.fixture
def client(run_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    import flexure_designer_gen3.server as srv
    monkeypatch.setattr(srv, "_GEN3_BASE", run_dir / "runs_gen3")
    from fastapi.testclient import TestClient as TC
    return TC(srv.app)


# ---------------------------------------------------------------------------
# Helpers — build a realistic mock VerificationResult
# ---------------------------------------------------------------------------

def _make_mock_verify_result(cand_dir_rel: str, cand_id: str) -> MagicMock:
    """Return a VerificationResult mock that looks like a successful verify."""
    from flexure_designer_gen3.archive import Verdict

    mock_result = MagicMock()
    mock_result.candidate_id = cand_id
    mock_result.new_verdict = Verdict.PARETO_SURVIVOR
    mock_result.nonlinear_source = "verified"
    mock_result.compile_mode = "parametric"
    mock_result.failure_reason = None
    mock_result.finite_stroke_result = MagicMock()  # non-None → reached solver
    mock_result.metrics = {
        "nonlinear_artifact_dir": cand_dir_rel,
        "nonlinear_reached": 1,
        "nonlinear_source": "verified",
        "nonlinear_compile_mode": "parametric",
        "nonlinear_failure_reason": None,
        "nonlinear_converged": True,
        "nonlinear_transform_input_to_output_ratio": 87.3,
    }
    return mock_result


# ---------------------------------------------------------------------------
# Test 1: POST to LINEAR_EVALUATED candidate → 200, archive updated, deform written
# ---------------------------------------------------------------------------

def test_verify_linear_evaluated_candidate(
    client: TestClient,
    run_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a LINEAR_EVALUATED candidate: expect 200, archive updated, deformation.json written."""
    cid = _LINEAR_EVAL_ID
    ts_dir = run_dir / "runs_gen3" / "wli_v0" / "20260101T000000Z"
    cand_dir = ts_dir / "candidates" / cid
    deform_path = cand_dir / "deformation.json"

    # Ensure deformation.json does not exist before the call
    deform_path.unlink(missing_ok=True)

    mock_result = _make_mock_verify_result(f"candidates/{cid}", cid)

    def fake_verify_single(archive_entry, spec, *, run_dir, n_steps=None):
        # Write a minimal deformation.json to simulate the real verifier
        (run_dir / archive_entry.candidate_dir / "deformation.json").write_text(
            json.dumps({"schema_version": 1, "candidate_id": cid}), encoding="utf-8"
        )
        return mock_result

    with patch(
        "flexure_designer_gen3.nonlinear_verify._verify_single",
        side_effect=fake_verify_single,
    ):
        resp = client.post(
            f"/api/runs/wli_v0/20260101T000000Z/candidates/{cid}/verify"
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    data = resp.json()
    assert data["status"] == "verified"
    assert data["candidate_id"] == cid
    assert data["verdict"] == "PARETO_SURVIVOR"
    assert data["has_deformation"] is True
    assert "nonlinear_transform_input_to_output_ratio" in data["metrics"]

    # Verify archive.json was updated
    updated_archive = json.loads((ts_dir / "archive.json").read_text())
    updated_entry = next(
        e for e in updated_archive["entries"] if e["candidate_id"] == cid
    )
    assert updated_entry["verdict"] == "PARETO_SURVIVOR"
    assert updated_entry["raw_metrics"].get("nonlinear_artifact_dir") == f"candidates/{cid}"

    # Teardown: remove deformation.json so reruns are idempotent
    deform_path.unlink(missing_ok=True)
    # Also reset archive.json to its original state
    (ts_dir / "archive.json").write_text(json.dumps(_ARCHIVE), encoding="utf-8")


# ---------------------------------------------------------------------------
# Test 1b: server rehydration preserves manufacturability_gate end-to-end
# ---------------------------------------------------------------------------

def test_rehydration_preserves_manufacturability_gate(
    client: TestClient,
    run_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reviewer Part-3a-backend F1 (P1): a persisted manufacturability_gate
    must survive the server's archive rehydration onto the reconstructed
    ArchiveEntry. Capture the ArchiveEntry that the endpoint passes into
    _verify_single and assert the field is non-None.
    """
    cid = _LINEAR_EVAL_ID
    ts_dir = run_dir / "runs_gen3" / "wli_v0" / "20260101T000000Z"
    cand_dir = ts_dir / "candidates" / cid
    deform_path = cand_dir / "deformation.json"
    deform_path.unlink(missing_ok=True)

    captured: dict[str, Any] = {}
    mock_result = _make_mock_verify_result(f"candidates/{cid}", cid)

    def fake_verify_single(archive_entry, spec, *, run_dir, n_steps=None):
        captured["entry"] = archive_entry
        (run_dir / archive_entry.candidate_dir / "deformation.json").write_text(
            json.dumps({"schema_version": 1, "candidate_id": cid}), encoding="utf-8"
        )
        return mock_result

    with patch(
        "flexure_designer_gen3.nonlinear_verify._verify_single",
        side_effect=fake_verify_single,
    ):
        resp = client.post(
            f"/api/runs/wli_v0/20260101T000000Z/candidates/{cid}/verify"
        )

    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    entry = captured.get("entry")
    assert entry is not None, "endpoint never invoked _verify_single"
    assert entry.manufacturability_gate is not None, (
        "manufacturability_gate was dropped on server rehydration"
    )
    assert entry.manufacturability_gate["passed"] is True
    assert entry.manufacturability_gate["checks_run"] == ["crossing", "overlap"]

    # Teardown: keep the fixture idempotent
    deform_path.unlink(missing_ok=True)
    (ts_dir / "archive.json").write_text(json.dumps(_ARCHIVE), encoding="utf-8")


# ---------------------------------------------------------------------------
# Test 2: POST to already-verified candidate → 409
# ---------------------------------------------------------------------------

def test_verify_already_verified_candidate_returns_409(client: TestClient) -> None:
    """Candidate already has nonlinear_artifact_dir: expect 409."""
    cid = _ALREADY_VERIFIED_ID
    resp = client.post(
        f"/api/runs/wli_v0/20260101T000000Z/candidates/{cid}/verify"
    )
    assert resp.status_code == 409, f"Expected 409, got {resp.status_code}: {resp.text}"
    detail = resp.json().get("detail", "")
    assert "already" in detail.lower() or "nonlinear_artifact_dir" in detail.lower()


# ---------------------------------------------------------------------------
# Test 3: POST to REJECTED_TRIAGE candidate (no candidate_dir) → 422
# ---------------------------------------------------------------------------

def test_verify_rejected_triage_candidate_returns_422(client: TestClient) -> None:
    """REJECTED_TRIAGE candidate with empty candidate_dir: expect 422."""
    cid = _REJECTED_TRIAGE_ID
    resp = client.post(
        f"/api/runs/wli_v0/20260101T000000Z/candidates/{cid}/verify"
    )
    assert resp.status_code == 422, f"Expected 422, got {resp.status_code}: {resp.text}"
    detail = resp.json().get("detail", "")
    # Should mention no architecture / candidate_dir
    assert "candidate_dir" in detail.lower() or "architecture" in detail.lower() or "rejected" in detail.lower()


def test_archive_lock_blocks_second_holder(tmp_path: Path) -> None:
    """The archive lock works on POSIX and Windows and excludes a second holder."""
    import threading

    from flexure_designer_gen3.server import _exclusive_lock

    lock_path = tmp_path / "archive.json.lock"
    order: list[str] = []
    holding = threading.Event()

    def second() -> None:
        holding.wait()
        with _exclusive_lock(lock_path):
            order.append("second")

    worker = threading.Thread(target=second)
    worker.start()
    with _exclusive_lock(lock_path):
        holding.set()
        worker.join(timeout=0.5)
        assert worker.is_alive(), "second holder entered while the lock was held"
        order.append("first")
    worker.join(timeout=30)
    assert order == ["first", "second"]


def _fake_msvcrt(results: list) -> tuple[object, list]:
    """A stand-in for the Windows ``msvcrt`` module.

    Each LK_LOCK call takes the next entry of ``results``: an exception to raise, or None to
    succeed. Every call is recorded as (mode, nbytes).
    """
    import types

    calls: list = []

    def locking(fd: int, mode: int, nbytes: int) -> None:
        calls.append((mode, nbytes))
        if mode == fake.LK_LOCK:
            outcome = results.pop(0)
            if outcome is not None:
                raise outcome

    fake = types.SimpleNamespace(LK_LOCK=1, LK_UNLCK=0, locking=locking)
    return fake, calls


def test_windows_lock_propagates_a_permanent_error(tmp_path: Path, monkeypatch) -> None:
    """A non-contention OSError (here EBADF) leaves the lock at once instead of retrying forever."""
    import errno
    import sys

    from flexure_designer_gen3 import server

    fake, calls = _fake_msvcrt([OSError(errno.EBADF, "Bad file descriptor")] + [None] * 5)
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(server, "_ON_WINDOWS", True)
    with pytest.raises(OSError) as raised, server._exclusive_lock(tmp_path / "archive.json.lock"):
        pytest.fail("entered the lock after a permanent error")
    assert raised.value.errno == errno.EBADF
    assert calls == [(fake.LK_LOCK, 1)]


def test_windows_lock_retries_contention_then_enters(tmp_path: Path, monkeypatch) -> None:
    """LK_LOCK timing out while another holder has the lock is retried until it succeeds."""
    import sys

    from flexure_designer_gen3 import server

    contended = [OSError(e, "locked") for e in sorted(server._LOCK_CONTENTION_ERRNOS)]
    fake, calls = _fake_msvcrt(contended + [None])
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(server, "_ON_WINDOWS", True)
    entered = False
    with server._exclusive_lock(tmp_path / "archive.json.lock"):
        entered = True
    assert entered
    assert calls == [(fake.LK_LOCK, 1)] * (len(contended) + 1) + [(fake.LK_UNLCK, 1)]


@pytest.mark.skipif(os.name != "nt", reason="needs the real msvcrt module")
def test_real_msvcrt_timeout_counts_as_contention(tmp_path: Path) -> None:
    """On Windows, LK_LOCK on a byte held through another handle times out (about 10 s) with an
    errno that _acquire_with_retry treats as contention, so a waiting request keeps waiting."""
    import msvcrt

    from flexure_designer_gen3.server import _LOCK_CONTENTION_ERRNOS

    lock_path = tmp_path / "archive.json.lock"
    with open(lock_path, "a+b") as holder, open(lock_path, "a+b") as waiter:
        holder.seek(0)
        msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            waiter.seek(0)
            with pytest.raises(OSError) as raised:
                msvcrt.locking(waiter.fileno(), msvcrt.LK_LOCK, 1)
            assert raised.value.errno in _LOCK_CONTENTION_ERRNOS, raised.value
        finally:
            holder.seek(0)
            msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
