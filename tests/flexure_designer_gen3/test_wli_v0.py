from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_evaluator():
    path = Path(__file__).parents[2] / "scripts" / "gate1_evaluate_gen3_wli_v0.py"
    spec = importlib.util.spec_from_file_location("gate1_eval", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["gate1_eval"] = module
    spec.loader.exec_module(module)
    return module


def test_gate1_evaluator_pass(tmp_path: Path):
    # Note: ARCHITECTURAL_PASS in fake-archive tests stands for a future explicit-threshold-passed verdict.
    # In real runs, candidates reaching linear FEA are marked LINEAR_EVALUATED, not ARCHITECTURAL_PASS.
    # This test uses ARCHITECTURAL_PASS for simplicity to verify the evaluator logic.
    archive = {
        "entries": [
            {"verdict": "ARCHITECTURAL_PASS", "family_id": "compound_only", "reason": "ok"},
        ] * 50 + [
            {"verdict": "ARCHITECTURAL_PASS", "family_id": "lever_then_compound", "reason": "ok"},
        ] * 5 + [
            {"verdict": "PARETO_SURVIVOR", "family_id": "stacked_compound", "reason": "polished + verified"},
        ] * 3
    }
    (tmp_path / "archive.json").write_text(json.dumps(archive))
    # Write config.json with 3 families so the family count check passes
    config = {"families": ["compound_only", "lever_then_compound", "stacked_compound"]}
    (tmp_path / "config.json").write_text(json.dumps(config))
    # Gate 1 check 7 requires topology_observation.json to be present
    (tmp_path / "topology_observation.json").write_text(json.dumps({"observation": "recognized as flexure"}))
    ev = _load_evaluator()
    result = ev.evaluate(tmp_path)
    assert result["verdict"] == "GATE1_PASS"


def test_gate1_evaluator_fail_no_composite(tmp_path: Path):
    archive = {
        "entries": [
            {"verdict": "ARCHITECTURAL_PASS", "family_id": "compound_only", "reason": "ok"},
        ] * 60
    }
    (tmp_path / "archive.json").write_text(json.dumps(archive))
    # Write config.json with only 1 family to match the test's setup
    config = {"families": ["compound_only"]}
    (tmp_path / "config.json").write_text(json.dumps(config))
    ev = _load_evaluator()
    result = ev.evaluate(tmp_path)
    assert result["verdict"] == "GATE1_FAIL"
    assert not result["checks"]["8_composite_reached_fea_when_100to1"]
