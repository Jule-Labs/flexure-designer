"""Focused contract tests for the S6 reducer guide width verification helper."""

from __future__ import annotations

import json
import sys

import pytest

from flexure_designer_gen3.builder import reducer_width_verify as verify_width

GUIDE_IDS = {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}


class _Card:
    def __init__(self, *, verdict="pass", tier="full", spec_id="S6_reducer_100x_edm"):
        self.payload = {"verdict": verdict, "tier": tier, "spec_id": spec_id, "marker": 17}

    def to_dict(self):
        return dict(self.payload)


def test_changes_only_four_guide_widths_and_uses_full_bounded_evaluation(monkeypatch):
    captured = []
    card = _Card()

    def evaluate(comp, req, *, tier, timeout_s):
        captured.append({"comp": comp, "req": req, "tier": tier, "timeout_s": timeout_s})
        return card

    monkeypatch.setattr(verify_width, "bounded_evaluate", evaluate)
    result = verify_width.verify(0.65)

    base = verify_width.s6_reference_two_lever_guided(8.0)
    assert len(captured) == 1
    assert captured[0]["req"].spec_id == "S6_reducer_100x_edm"
    before = {m.instance_id: m for m in base.modules}
    after = {m.instance_id: m for m in captured[0]["comp"].modules}
    assert set(before) == set(after)
    changed = {iid for iid in before if before[iid] != after[iid]}
    assert changed == GUIDE_IDS
    assert {after[iid].parameters["thickness_mm"] for iid in GUIDE_IDS} == {0.65}
    # Plate depth and coupler geometry stay at the S6 reference values.
    assert result["depth_mm"] == 8.0
    assert after["cpl1"].parameters["thickness_mm"] == 0.4
    assert after["coupler"].parameters["thickness_mm"] == 0.4
    for iid in GUIDE_IDS:
        assert after[iid].parameters == {**before[iid].parameters, "thickness_mm": 0.65}
    assert all(call["tier"] == "full" for call in captured)
    assert all(call["timeout_s"] == 300 for call in captured)
    assert result["scorecard"] == card.payload
    assert result["guide_width_mm"] == 0.65
    assert result["status"] == "pass"


@pytest.mark.parametrize("width", [0, -0.01, float("nan"), float("inf"), -float("inf")])
def test_rejects_nonpositive_or_nonfinite_width(width, monkeypatch):
    monkeypatch.setattr(
        verify_width, "bounded_evaluate", lambda *a, **k: pytest.fail("must validate first")
    )
    with pytest.raises(ValueError):
        verify_width.verify(width)


@pytest.mark.parametrize(
    ("verdict", "status"),
    [
        ("pass", "pass"),
        ("fail", "fail"),
        ("error", "inconclusive"),
        ("unjudgeable", "inconclusive"),
    ],
)
def test_maps_evaluation_verdict_to_status(verdict, status, monkeypatch):
    monkeypatch.setattr(verify_width, "bounded_evaluate", lambda *a, **k: _Card(verdict=verdict))
    assert verify_width.verify(0.6)["status"] == status


@pytest.mark.parametrize(
    "tier,spec_id", [("fast", "S6_reducer_100x_edm"), ("full", "S3_reducer_10x")]
)
def test_mismatched_scorecard_identity_is_inconclusive(tier, spec_id, monkeypatch):
    monkeypatch.setattr(
        verify_width,
        "bounded_evaluate",
        lambda *a, **k: _Card(verdict="pass", tier=tier, spec_id=spec_id),
    )
    result = verify_width.verify(0.6)
    assert result["status"] == "inconclusive"
    assert result["scorecard"]["tier"] == tier
    assert result["scorecard"]["spec_id"] == spec_id


@pytest.mark.parametrize(("verdict", "code"), [("pass", 0), ("fail", 1), ("error", 2)])
def test_cli_retains_scorecard_on_nonpass(monkeypatch, capsys, verdict, code):
    monkeypatch.setattr(sys, "argv", ["reducer_width_verify", "0.38"])
    monkeypatch.setattr(verify_width, "bounded_evaluate", lambda *a, **k: _Card(verdict=verdict))
    assert verify_width.main() == code
    report = json.loads(capsys.readouterr().out)
    assert report["guide_width_mm"] == 0.38
    assert report["scorecard"]["verdict"] == verdict


@pytest.mark.parametrize("independent_miss, code", [(False, 2), (True, 1)])
def test_mesh_ambiguity_preserves_independent_failures(monkeypatch, capsys, independent_miss, code):
    card = _Card(verdict="fail")
    card.payload["diagnostics"] = [
        {"metric": "realized_not_mesh_converged", "margin_frac": -1},
        {"metric": "realized_parasitic_not_mesh_converged", "margin_frac": -1},
        {"metric": "stress", "margin_frac": -0.1 if independent_miss else 0.1},
    ]
    monkeypatch.setattr(verify_width, "bounded_evaluate", lambda *a, **k: card)
    monkeypatch.setattr(sys, "argv", ["reducer_width_verify", "2.381"])
    assert verify_width.main() == code
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == ("fail" if independent_miss else "inconclusive")
    assert report["scorecard"] == card.payload
