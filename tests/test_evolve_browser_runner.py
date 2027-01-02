from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.ui_smoke.run_evolve_browser import discover, run_checks


def test_discover_returns_sorted_evolve_smokes_except_offline_pin(tmp_path: Path):
    filenames = [
        "evolve_zeta_smoke.py",
        "evolve_pin_smoke.py",
        "evolve_workspace_smoke.py",
        "evolve_alpha_smoke.py",
        "other_smoke.py",
        "evolve_notes.txt",
    ]
    for filename in filenames:
        (tmp_path / filename).touch()

    assert discover(tmp_path) == [
        tmp_path / "evolve_alpha_smoke.py",
        tmp_path / "evolve_workspace_smoke.py",
        tmp_path / "evolve_zeta_smoke.py",
    ]


def test_discover_requires_workspace_smoke(tmp_path: Path):
    (tmp_path / "evolve_alpha_smoke.py").touch()

    with pytest.raises(ValueError, match="evolve_workspace_smoke.py"):
        discover(tmp_path)


def test_ci_invokes_evolve_browser_runner():
    workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"

    assert "scripts/ui_smoke/run_evolve_browser.py" in workflow.read_text(encoding="utf-8")


def test_run_checks_propagates_smoke_script_failure(tmp_path: Path):
    script = tmp_path / "evolve_failing_smoke.py"
    script.write_text("raise SystemExit(1)\n", encoding="utf-8")

    with pytest.raises(subprocess.CalledProcessError):
        run_checks([script], "http://127.0.0.1:12345")
