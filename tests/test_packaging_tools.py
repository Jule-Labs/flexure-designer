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


@pytest.mark.skipif(os.name != "posix", reason="Bash launcher")
def test_launcher_identity_is_independent_of_time_zone(tmp_path):
    script = shutil.copy(ROOT / "server.sh", tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    pid = "123456789"
    command = "python -m uvicorn flexure_designer_gen3.server:app --host host"
    (logs / "server.pid").write_text(pid)
    (logs / "server.identity").write_text(f"UTC {command}")
    ps = tmp_path / "ps"
    ps.write_text(
        f"""#!/bin/sh
case "$*" in
    *lstart*) printf '%s ' "$TZ" ;;
esac
echo '{command}'
"""
    )
    ps.chmod(0o755)
    curl = tmp_path / "curl"
    curl.write_text("#!/bin/sh\nexit 0\n")
    curl.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TZ": "Europe/Berlin"}
    status = subprocess.run(
        ["bash", script, "status"], capture_output=True, text=True, env=env, check=True
    )
    assert f"running (PID {pid})" in status.stdout

    stale = f"old timestamp {command}"
    (logs / "server.identity").write_text(stale)
    for action in ("stop", "start", "restart", "status"):
        result = subprocess.run(["bash", script, action], capture_output=True, text=True, env=env)
        assert result.returncode == 1
        assert "start time differs" in result.stderr
        assert (logs / "server.pid").read_text() == pid
        assert (logs / "server.identity").read_text() == stale


@pytest.mark.parametrize("route", ["modal", "plate_ratio", "realized_deformation"])
def test_missing_gmsh_keeps_reason_and_explains_plate_extra(monkeypatch, route):
    import sys

    import anyio.to_process
    from fastapi.testclient import TestClient

    from flexure_designer_gen3 import server
    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.builder.examples import get_example

    # A worker process would import its own copy of the installed Gmsh.
    # Run the same solver locally so this test models a base install.
    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(anyio.to_process, "run_sync", inline)
    monkeypatch.setitem(sys.modules, "gmsh", None)
    body = composition_to_dict(get_example("parallel_guide"))
    result = TestClient(server.app).post(f"/api/builder/{route}", json=body).json()
    key = "error" if route == "realized_deformation" else "reason"
    assert result[key] == "gmsh_unavailable"
    assert "flexure-designer[plate]" in result["install_hint"]
