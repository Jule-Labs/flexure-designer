"""Tests for the --progress-json flag on scripts/run_gen3_wli_v0.py (Day 95 Step 1).

All three tests in this file run a real (tiny) driver invocation and are
marked @pytest.mark.slow so default suite-green sweeps can opt out via
`pytest -m "not slow"`.

Each test uses --pop-size 4 --n-gen 1 with parallel_guide_v0_x spec (the
fastest available spec: 1 family, small pop, minimal topology).

Day 95 Step 2: test_driver_accepts_spec_from_json added — verifies that
--spec-from-json <file> produces a valid archive.json without a --spec-module.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

# Path to the driver script
_DRIVER = Path(__file__).resolve().parents[2] / "scripts" / "run_gen3_wli_v0.py"
_SRC = Path(__file__).resolve().parents[2] / "src"

# Common driver flags that make the run small and deterministic.
_FAST_FLAGS = [
    "--spec-module", "flexure_designer_gen3.parallel_guide_v0_x",
    "--pop-size", "4",
    "--n-gen", "1",
    "--no-polish",
    "--no-verify",
    "--no-topology-observation",
    "--finite-stroke-rerank-top-k-per-family", "1",
    # Disable the heavy FSR step to keep the run short
    "--no-finite-stroke-rerank",
]


def _run_driver(extra_args: list[str]) -> subprocess.CompletedProcess:
    """Run the Gen 3 driver subprocess and return the result."""
    cmd = [
        sys.executable, str(_DRIVER),
        *_FAST_FLAGS,
        *extra_args,
    ]
    env = {"PYTHONPATH": str(_SRC), "PYTHONDONTWRITEBYTECODE": "1"}
    full_env = {**os.environ, **env}
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=str(_DRIVER.parents[1]),
        timeout=120,
    )


@pytest.mark.slow
def test_progress_flag_writes_json_on_init():
    """--progress-json must create a JSON file with required keys."""
    progress_path = Path(f"/tmp/test_progress_init_{uuid.uuid4().hex[:8]}.json")
    try:
        result = _run_driver(["--progress-json", str(progress_path)])
        assert result.returncode == 0, (
            f"Driver failed:\nstdout={result.stdout[-2000:]}\nstderr={result.stderr[-2000:]}"
        )
        assert progress_path.exists(), (
            f"Progress file not written at {progress_path}"
        )
        data = json.loads(progress_path.read_text())
        required_keys = [
            "schema_version",
            "phase", "generation", "n_gen_total",
            "best_so_far", "started_at", "elapsed_seconds", "error",
        ]
        for key in required_keys:
            assert key in data, f"Missing key '{key}' in progress JSON: {data}"
        # Day 95 Step 1 reviewer F1: schema_version is the writer↔server
        # contract pin. Step 2's FastAPI poll endpoint will validate this.
        assert data["schema_version"] == 1, (
            f"schema_version pin: expected 1, got {data['schema_version']!r}"
        )
    finally:
        if progress_path.exists():
            progress_path.unlink()


@pytest.mark.slow
def test_progress_phase_done_on_completion():
    """Final progress JSON must have phase == 'done' after a successful run."""
    progress_path = Path(f"/tmp/test_progress_done_{uuid.uuid4().hex[:8]}.json")
    try:
        result = _run_driver(["--progress-json", str(progress_path)])
        assert result.returncode == 0, (
            f"Driver failed:\nstdout={result.stdout[-2000:]}\nstderr={result.stderr[-2000:]}"
        )
        assert progress_path.exists(), f"Progress file not written at {progress_path}"
        data = json.loads(progress_path.read_text())
        assert data["phase"] == "done", (
            f"Expected phase='done', got phase='{data['phase']}'. Full JSON: {data}"
        )
        assert data["error"] is None, f"Expected error=null, got: {data['error']}"
    finally:
        if progress_path.exists():
            progress_path.unlink()


@pytest.mark.slow
def test_progress_omitted_byte_identical_to_baseline():
    """Without --progress-json, no progress file is written and no extra files
    appear in the run directory beyond the baseline set.

    We can't compare archive.json byte-for-byte (timestamps differ), so this
    test simply asserts: no .json file matching 'progress' appears in the run
    dir, and the driver exits successfully either way.
    """
    # Run WITHOUT progress-json flag
    result_no_flag = _run_driver([])
    assert result_no_flag.returncode == 0, (
        f"Baseline driver failed:\nstdout={result_no_flag.stdout[-2000:]}"
        f"\nstderr={result_no_flag.stderr[-2000:]}"
    )

    # Run WITH progress-json flag
    progress_path = Path(f"/tmp/test_progress_cmp_{uuid.uuid4().hex[:8]}.json")
    try:
        result_with_flag = _run_driver(["--progress-json", str(progress_path)])
        assert result_with_flag.returncode == 0, (
            f"Driver with --progress-json failed:\n"
            f"stdout={result_with_flag.stdout[-2000:]}\n"
            f"stderr={result_with_flag.stderr[-2000:]}"
        )
        # Progress file must exist
        assert progress_path.exists(), (
            f"Progress file not written when --progress-json was set"
        )
        # Without flag, a random progress path was NOT created
        # (trivially true since we didn't pass one, but sanity-check that the
        # driver didn't create a default progress file in the run dir).
        # Extract run dir from stdout "Run complete: <path>"
        for line in result_no_flag.stdout.splitlines():
            if line.startswith("Run complete:"):
                run_dir = Path(line.split(":", 1)[1].strip())
                progress_files = list(run_dir.glob("*progress*"))
                assert progress_files == [], (
                    f"Unexpected progress file in run dir without flag: {progress_files}"
                )
                break
    finally:
        if progress_path.exists():
            progress_path.unlink()


@pytest.mark.slow
def test_driver_accepts_spec_from_json(tmp_path: Path) -> None:
    """--spec-from-json must load a JSON spec and produce archive.json.

    Synthesizes a parallel_guide_v0_x spec as JSON via spec_to_json(),
    writes it to a temp file, then runs the driver with --spec-from-json
    instead of --spec-module. Asserts archive.json is produced in a
    runs_gen3/ subdirectory.

    Day 95 Step 2 slow test (per spec §Deliverable 1.5).
    """
    # Add src to sys.path only for spec serialization — the subprocess has
    # its own PYTHONPATH set.
    sys.path.insert(0, str(_SRC))
    try:
        from flexure_designer_gen3.parallel_guide_v0 import parallel_guide_v0_x_spec
        from flexure_designer_gen3.spec import spec_to_json
    finally:
        sys.path.pop(0)

    spec = parallel_guide_v0_x_spec()
    spec_json_path = tmp_path / "test_spec.json"
    spec_json_path.write_text(spec_to_json(spec), encoding="utf-8")

    project_root = _DRIVER.parents[1]
    full_env = {**os.environ, "PYTHONPATH": str(_SRC), "PYTHONDONTWRITEBYTECODE": "1"}

    cmd = [
        sys.executable, str(_DRIVER),
        "--spec-from-json", str(spec_json_path),
        "--families", "parallel_guide",
        "--pop-size", "4",
        "--n-gen", "1",
        "--no-polish",
        "--no-verify",
        "--no-topology-observation",
        "--no-finite-stroke-rerank",
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=str(project_root),
        timeout=120,
    )
    assert result.returncode == 0, (
        f"Driver with --spec-from-json failed:\n"
        f"stdout={result.stdout[-3000:]}\n"
        f"stderr={result.stderr[-3000:]}"
    )

    # Extract run directory from "Run complete: <path>" in stdout.
    run_dir: Path | None = None
    for line in result.stdout.splitlines():
        if line.startswith("Run complete:"):
            run_dir = Path(line.split(":", 1)[1].strip())
            break

    assert run_dir is not None, (
        f"Could not extract run dir from stdout:\n{result.stdout}"
    )
    archive_path = run_dir / "archive.json"
    assert archive_path.exists(), (
        f"archive.json not produced in {run_dir}. stdout={result.stdout[-2000:]}"
    )
    data = json.loads(archive_path.read_text())
    assert "entries" in data, f"archive.json missing 'entries': {data}"
