"""Contracts for the local launcher and the installed command."""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import Mock

import pytest

from flexure_designer_gen3 import cli

ROOT = Path(__file__).resolve().parents[1]


def test_wheel_check_explains_missing_test_suite(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_ROOT", tmp_path)
    assert cli.main(["check"]) == 2
    assert "source checkout" in capsys.readouterr().err


def test_source_check_uses_project_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    call = Mock(return_value=0)
    monkeypatch.setattr(cli.subprocess, "call", call)
    assert cli.main(["check"]) == 0
    call.assert_called_once_with([cli.sys.executable, *cli.BUILDER_TIER], cwd=ROOT)


def test_solver_extras_are_optional():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    for package, extra in (("gmsh", "plate"), ("scikit-learn", "surrogate")):
        assert not any(name.startswith(package) for name in project["dependencies"])
        for group in (extra, "dev"):
            assert any(name.startswith(package) for name in project["optional-dependencies"][group])


@pytest.mark.skipif(os.name != "posix", reason="Bash launcher")
def test_launcher_rejects_missing_environment_and_stale_identity(tmp_path):
    script = shutil.copy(ROOT / "server.sh", tmp_path)
    start = subprocess.run(["bash", script, "start"], capture_output=True, text=True)
    assert start.returncode == 1
    assert "uv sync --locked --extra dev" in start.stderr
    logs = tmp_path / "logs"
    (logs / "server.pid").write_text("123456789")
    (logs / "server.identity").write_text("stale server")
    fake_ps = tmp_path / "ps"
    fake_ps.write_text(
        "#!/bin/sh\necho 'new process -m uvicorn flexure_designer_gen3.server:app --host host'\n"
    )
    fake_ps.chmod(0o755)
    stop = subprocess.run(
        ["bash", script, "stop"],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        check=True,
    )
    assert "No matching server process" in stop.stdout
    assert not (logs / "server.pid").exists()


def test_default_server_port_matches_cli():
    port = cli.build_parser().parse_args(["serve"]).port
    assert port == 8078
    assert f"FLEXURE_SERVER_PORT:-{port}" in (ROOT / "server.sh").read_text()
