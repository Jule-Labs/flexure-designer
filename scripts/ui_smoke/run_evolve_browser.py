"""Run live Evolve checks in Chrome against one isolated local server."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread

import uvicorn


def discover(directory: Path) -> list[Path]:
    if not (directory / "evolve_workspace_smoke.py").is_file():
        raise ValueError("Missing evolve_workspace_smoke.py")
    # The offline pin test takes a generated gallery file instead of STUDIO_BASE.
    return sorted(
        path
        for path in directory.glob("evolve_*_smoke.py")
        if path.name != "evolve_pin_smoke.py" and path.is_file()
    )


def run_checks(checks: list[Path], base: str) -> None:
    env = dict(os.environ, STUDIO_BASE=base)
    for check in checks:
        print(f"Running {check.name}", flush=True)
        subprocess.run([sys.executable, str(check)], env=env, check=True, timeout=180)


def main() -> None:
    checks = discover(Path(__file__).resolve().parent)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config("flexure_designer_gen3.server:app", access_log=False)
        server = uvicorn.Server(config)
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 60
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Evolve server failed to start")
                time.sleep(0.1)
            run_checks(checks, f"http://127.0.0.1:{sock.getsockname()[1]}")
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
