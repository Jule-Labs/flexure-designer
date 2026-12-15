"""ClaudeCodeProposer must invoke `claude` WITHOUT ANTHROPIC_API_KEY so the CLI
uses the subscription, not the (possibly depleted) paid API — regression for the
'Credit balance is too low' failure when a server/.env key leaked into the env."""
from __future__ import annotations

import json
import types

from flexure_designer_gen3.builder.proposer import ClaudeCodeProposer


def test_claude_invoked_without_api_key_in_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-be-stripped")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok-should-be-stripped")
    monkeypatch.setenv("PATH_KEEPME", "1")  # an unrelated var must survive
    captured = {}

    def _fake_run(cmd, input=None, capture_output=None, text=None, timeout=None, env=None):
        captured["env"] = env
        env_ok = json.dumps({
            "is_error": False, "result": '{"proposals": []}',
            "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.0,
        })
        return types.SimpleNamespace(returncode=0, stdout=env_ok, stderr="")

    import flexure_designer_gen3.builder.proposer as pmod
    monkeypatch.setattr(pmod.__dict__.setdefault("subprocess", __import__("subprocess")),
                        "run", _fake_run)
    # the local `import subprocess` inside propose() resolves the module; patch it there
    monkeypatch.setattr("subprocess.run", _fake_run)

    ClaudeCodeProposer().propose("test goal", 1, None)
    env = captured["env"]
    assert env is not None
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert env.get("PATH_KEEPME") == "1"  # other env preserved
