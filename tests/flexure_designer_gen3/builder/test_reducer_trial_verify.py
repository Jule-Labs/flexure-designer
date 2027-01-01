from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from flexure_designer_gen3.builder import reducer_trial_verify as verify_trials
from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.reducer_mutations import generation

SPEC_ID = "S6_reducer_100x_edm"


def _evaluation(card):
    return SimpleNamespace(to_dict=lambda: card)


def test_verifies_requested_seed17_trials_in_order_with_exact_geometry(monkeypatch):
    source = generation(17)
    expected_rows = {row["id"]: row for row in (*source["parents"], *source["children"])}
    calls = []
    cards = [
        {"spec_id": SPEC_ID, "tier": "full", "verdict": "pass", "diagnostics": [], "index": i}
        for i in range(3)
    ]

    def evaluate(comp, req, *, tier, timeout_s):
        calls.append((comp, req, tier, timeout_s))
        return _evaluation(cards[len(calls) - 1])

    monkeypatch.setattr(verify_trials, "bounded_evaluate", evaluate)
    result = verify_trials.verify(17, ["c3-switch", "p0", "c3"])

    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["seed"] == 17
    assert result["spec_sha256"] == source["spec_sha256"]
    assert result["requirements"] == calls[0][1].to_dict()
    assert [trial["id"] for trial in result["trials"]] == ["c3-switch", "p0", "c3"]
    assert len(calls) == 3
    for i, (trial, call, trial_id) in enumerate(
        zip(result["trials"], calls, ["c3-switch", "p0", "c3"], strict=True)
    ):
        original = expected_rows[trial_id]
        assert {k: v for k, v in trial.items() if k not in {"status", "scorecard"}} == original
        assert trial["status"] == "pass"
        assert trial["scorecard"] == cards[i]
        evaluated_comp, req, tier, timeout_s = call
        assert evaluated_comp == composition_from_dict(original["composition"])
        assert req.spec_id == SPEC_ID
        assert (tier, timeout_s) == ("full", 300)


@pytest.mark.parametrize(
    ("card", "status"),
    [
        (
            {
                "spec_id": SPEC_ID,
                "tier": "full",
                "verdict": "fail",
                "diagnostics": [{"metric": "realized_not_mesh_converged", "margin_frac": -0.2}],
            },
            "inconclusive",
        ),
        (
            {
                "spec_id": SPEC_ID,
                "tier": "full",
                "verdict": "fail",
                "diagnostics": [{"metric": "ratio_in_out", "margin_frac": -0.2}],
            },
            "fail",
        ),
        ({"spec_id": SPEC_ID, "tier": "full", "verdict": "pass", "diagnostics": []}, "pass"),
        ({"spec_id": SPEC_ID, "tier": "full", "verdict": "error"}, "inconclusive"),
        ({"spec_id": SPEC_ID, "tier": "fast", "verdict": "pass"}, "inconclusive"),
    ],
)
def test_status_uses_full_card_and_treats_mesh_only_failure_as_inconclusive(
    monkeypatch, card, status
):
    monkeypatch.setattr(verify_trials, "bounded_evaluate", lambda *a, **k: _evaluation(card))
    result = verify_trials.verify(17, ["p0"])
    assert result["trials"][0]["status"] == status
    assert result["trials"][0]["scorecard"] == card


@pytest.mark.parametrize("ids", [[], ["missing"], ["p0", "p0"], ["p0", "missing"]])
def test_rejects_empty_unknown_or_duplicate_ids_before_evaluation(monkeypatch, ids):
    def forbidden(*args, **kwargs):
        pytest.fail("composition conversion and evaluation must not run for invalid IDs")

    monkeypatch.setattr(verify_trials, "composition_from_dict", forbidden)
    monkeypatch.setattr(verify_trials, "bounded_evaluate", forbidden)
    with pytest.raises(ValueError):
        verify_trials.verify(17, ids)


def test_switch_depends_on_seed_and_worker_error_preserves_later_results(monkeypatch):
    cards = iter(
        {"spec_id": SPEC_ID, "tier": "full", "verdict": verdict, "diagnostics": []}
        for verdict in ("error", "pass")
    )
    monkeypatch.setattr(verify_trials, "bounded_evaluate", lambda *a, **k: _evaluation(next(cards)))
    with pytest.raises(ValueError, match="c3-switch"):
        verify_trials.verify(4, ["c3-switch"])
    report = verify_trials.verify(4, ["c1-switch", "c1"])
    assert [row["status"] for row in report["trials"]] == ["inconclusive", "pass"]
    assert report["trials"][0]["scorecard"]["verdict"] == "error"


def test_output_rejects_bad_ids_and_existing_files_without_solver_calls(tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    argv = ["verify", "--seed", "17", "--output", str(path), "unknown"]
    monkeypatch.setattr("sys.argv", argv)
    calls = []

    def evaluate(*args, **kwargs):
        calls.append(1)
        return _evaluation({"spec_id": SPEC_ID, "tier": "full", "verdict": "pass"})

    monkeypatch.setattr(verify_trials, "bounded_evaluate", evaluate)
    with pytest.raises(SystemExit):
        verify_trials.main()
    assert not path.exists()
    argv[-1] = "c3"
    verify_trials.main()
    saved = path.read_bytes()
    assert json.loads(saved)["trials"][0]["id"] == "c3"
    with pytest.raises(SystemExit):
        verify_trials.main()
    assert path.read_bytes() == saved
    assert len(calls) == 1
