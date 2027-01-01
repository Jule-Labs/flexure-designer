import json
from types import SimpleNamespace

from flexure_designer_gen3.builder import reducer_mutations, reducer_selection
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.design_bench.pilot_specs import load_pilot_spec


def _card(ratio=100.0):
    return {
        "tier": "fast",
        "verdict": "unjudgeable",
        "diagnostics": [],
        "gate_inputs": {
            "G2.realized_ratio_in_over_out": {"value": ratio},
            "G5.payload_f1_hz": {"value": 150.0},
            "G5.oop_f1_hz": {"value": 300.0},
        },
    }


def _select(monkeypatch, cards):
    generated = reducer_mutations.generation(17)
    candidates = generated["parents"] + generated["children"]
    calls = []

    def evaluate(comp, req, *, tier, timeout_s):
        assert tier == "fast" and timeout_s == 300
        row = candidates[len(calls)]
        assert composition_to_dict(comp) == row["composition"]
        calls.append(row["id"])
        return SimpleNamespace(to_dict=lambda: cards(row))

    monkeypatch.setattr(reducer_selection, "bounded_evaluate", evaluate)
    result = reducer_selection.select(17)
    assert len(calls) == len(set(calls)) == 9
    assert result["attempts_per_strategy"] == dict.fromkeys(generated["strategies"], 8)
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    return result


def test_protection_reserves_two_per_family_and_preserves_rank_order(monkeypatch):
    result = _select(monkeypatch, lambda row: _card(100 if row["family"] == "platform" else 110))
    assert result["survivors"] == {
        "dimensions": ["c0", "c1", "p0", "p1"],
        "structural": ["c0", "c1", "c3-switch", "p0"],
        "protected": ["c0", "c1", "c2", "p2"],
    }


def test_unresolved_screens_cannot_fill_empty_slots(monkeypatch):
    def cards(row):
        card = _card()
        if row["id"] == "p0":
            card["verdict"] = "error"
        elif row["id"] == "p1":
            card["diagnostics"].append({"metric": "realized_readout_flags", "margin_frac": None})
        elif row["id"] != "p2":
            del card["gate_inputs"]["G5.oop_f1_hz"]
        return card

    report = _select(monkeypatch, cards)
    assert all(ids == ["p2"] for ids in report["survivors"].values())
    assert all(row["excluded"] for row in report["children"])


def test_ratio_sign_band_edges_and_payload_misses_count_once():
    req = load_pilot_spec(reducer_mutations.SPEC)
    for edge in (70, 130):
        assert reducer_selection._rank(_card(edge), req)["rank"] == [0, 30]
    card = _card(-100)
    card["gate_inputs"]["G5.payload_f1_hz"]["value"] = 80
    card["diagnostics"] = [{"metric": "payload_f1_hz", "margin_frac": -0.5}]
    assert reducer_selection._rank(card, req)["rank"] == [2, 200]
