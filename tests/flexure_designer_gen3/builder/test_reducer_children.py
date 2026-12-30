import json
from types import SimpleNamespace

from flexure_designer_gen3.builder import reducer_children, reducer_mutations
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec


def test_screen_scores_all_unique_children_and_preserves_strategy_charges(monkeypatch):
    seed = 17
    generated = reducer_mutations.generation(seed)
    calls = []

    def evaluate(comp, req, *, tier, timeout_s):
        index = len(calls)
        calls.append((comp, req, tier, timeout_s))
        return SimpleNamespace(
            to_dict=lambda: {
                "tier": tier,
                "verdict": "error" if index == 0 else "unjudgeable",
                "index": index,
            }
        )

    monkeypatch.setattr(reducer_children, "bounded_evaluate", evaluate)
    report = reducer_children.screen(seed)

    assert len(calls) == 5
    req = load_pilot_spec(reducer_children.SPEC)
    for (comp, got_req, tier, timeout_s), child in zip(calls, generated["children"], strict=True):
        assert got_req == req
        assert tier == "fast" and timeout_s == 300
        assert composition_to_dict(comp) == child["composition"]
    assert report["strategies"] == generated["strategies"]
    assert report["strategies"]["structural"][-1] == report["strategies"]["protected"][-1]
    assert report["strategies"]["dimensions"][-1] != report["strategies"]["structural"][-1]
    assert report["attempts_per_strategy"] == dict.fromkeys(generated["strategies"], 4)
    assert report["scope"] != generated["scope"]
    assert "screen" in report["scope"].lower()
    assert report["requirements"] == req.to_dict()

    for index, (scored, original) in enumerate(
        zip(report["children"], generated["children"], strict=True)
    ):
        assert {key: value for key, value in scored.items() if key != "scorecard"} == original
        assert scored["scorecard"] == {
            "tier": "fast",
            "verdict": "error" if index == 0 else "unjudgeable",
            "index": index,
        }

    assert json.loads(json.dumps(report, allow_nan=False)) == report
