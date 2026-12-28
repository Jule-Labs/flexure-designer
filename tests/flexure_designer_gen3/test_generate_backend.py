"""The Generate endpoint must default to the Claude Code CLI (subscription)
backend, not the paid Anthropic API — regression for the credit-balance failure."""
from __future__ import annotations

from fastapi.testclient import TestClient

import flexure_designer_gen3.server as srv


def _client() -> TestClient:
    return TestClient(srv.app)


def test_generate_start_defaults_to_claudecli_no_api_key(monkeypatch, tmp_path):
    # No ANTHROPIC_API_KEY in the env; claude CLI is present -> claudecli proceeds.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("FLEXURE_ENABLE_PROPOSER", "1")
    monkeypatch.setattr(srv, "_anthropic_key_env", lambda: {})  # no key available
    monkeypatch.setattr(srv.shutil if hasattr(srv, "shutil") else __import__("shutil"),
                        "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", tmp_path)
    captured = {}

    class _FakeProc:
        pid = 4321

        def wait(self):
            return 0

        def poll(self):
            return 0

    def _fake_popen(cmd, **kw):
        captured["cmd"] = cmd
        return _FakeProc()

    monkeypatch.setattr(srv.subprocess, "Popen", _fake_popen)
    r = _client().post("/api/generate/start", json={"goal": "100:1 reducer"})
    assert r.status_code == 200, r.text
    cmd = captured["cmd"]
    assert "--proposer" in cmd and cmd[cmd.index("--proposer") + 1] == "claudecli"


def test_generate_start_anthropic_without_key_409(monkeypatch, tmp_path):
    monkeypatch.setenv("FLEXURE_ENABLE_PROPOSER", "1")
    monkeypatch.setattr(srv, "_anthropic_key_env", lambda: {})  # no key
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", tmp_path)
    r = _client().post("/api/generate/start",
                       json={"goal": "x", "proposer": "anthropic"})
    assert r.status_code == 409
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_generate_start_rejects_unknown_backend(monkeypatch, tmp_path):
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", tmp_path)
    r = _client().post("/api/generate/start", json={"goal": "x", "proposer": "bogus"})
    assert r.status_code == 400

def test_external_proposals_are_off_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("FLEXURE_ENABLE_PROPOSER", raising=False)
    monkeypatch.setattr(srv, "GENERATE_RUNS_ROOT", tmp_path)
    for backend in ("anthropic", "claudecli"):
        r = _client().post("/api/generate/start", json={"goal":"test", "proposer":backend})
        assert r.status_code == 409
        assert "FLEXURE_ENABLE_PROPOSER" in r.json()["detail"]
    assert not list(tmp_path.iterdir())
