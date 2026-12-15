"""End-to-end smoke: running the CLI on the toy spec produces outputs."""

import json
import subprocess
import sys
from pathlib import Path


def test_cli_evolve_produces_outputs(tmp_path: Path):
    out_dir = tmp_path / "runs"
    cmd = [
        sys.executable, "-m", "flexure_designer.cli",
        "evolve", "examples/toy-z-flexure.yaml",
        "--out", str(out_dir),
        "--population", "12", "--generations", "3", "--mesh-size", "3.0",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0, f"CLI failed:\nSTDOUT:\n{res.stdout}\n\nSTDERR:\n{res.stderr}"
    # Expect at least one of each artifact for the best candidate
    best_dir = out_dir / "best"
    assert (best_dir / "candidate.dxf").exists()
    assert (best_dir / "candidate.stl").exists()
    assert (best_dir / "candidate.svg").exists()
    log_path = out_dir / "evolution-log.json"
    assert log_path.exists()
    log = json.loads(log_path.read_text())
    assert "best_score_per_gen" in log
    # candidate.json must be persisted alongside the other artifacts
    cand_json = best_dir / "candidate.json"
    assert cand_json.exists() and cand_json.stat().st_size > 10


def test_cli_render_subcommand_replays_artifacts(tmp_path: Path):
    """Run evolve once, delete the rendered outputs, and verify `render` re-creates them
    from the saved candidate.json — no GA re-run."""
    out_dir = tmp_path / "runs"
    cmd_evolve = [
        sys.executable, "-m", "flexure_designer.cli",
        "evolve", "examples/toy-z-flexure.yaml",
        "--out", str(out_dir),
        "--population", "8", "--generations", "2", "--mesh-size", "4.0",
    ]
    res = subprocess.run(cmd_evolve, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, f"evolve failed: {res.stdout}\n{res.stderr}"

    best_dir = out_dir / "best"
    cand_json = best_dir / "candidate.json"
    assert cand_json.exists()

    # Delete rendered artifacts (keep candidate.json)
    for ext in ("dxf", "stl", "svg"):
        f = best_dir / f"candidate.{ext}"
        if f.exists():
            f.unlink()
        assert not f.exists()

    cmd_render = [
        sys.executable, "-m", "flexure_designer.cli",
        "render", str(out_dir),
        "--spec", "examples/toy-z-flexure.yaml",
    ]
    res = subprocess.run(cmd_render, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"render failed: {res.stdout}\n{res.stderr}"
    for ext in ("dxf", "stl", "svg"):
        f = best_dir / f"candidate.{ext}"
        assert f.exists() and f.stat().st_size > 0
