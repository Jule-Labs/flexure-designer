import json
from types import SimpleNamespace

from flexure_designer_gen3.builder import reducer_starts as experiment
from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.connectivity import build_connectivity_graph


def test_starts_pair_each_topology_at_both_widths():
    cases = experiment.starts()
    assert [(family, width) for family, width, _ in cases] == [
        ("platform", 0.35),
        ("platform", 0.38),
        ("intermediate", 0.35),
        ("intermediate", 0.38),
    ]
    for family, width, comp in cases:
        modules = {m.instance_id: m for m in comp.modules}
        for name in ("in_bA", "in_bB", "in_in_cA", "in_in_cB"):
            assert modules[name].parameters["thickness_mm"] == width
        for name in ("cpl1", "coupler"):
            assert modules[name].parameters["thickness_mm"] == 0.4
        for m in comp.modules:
            if m.module_id != "rigid_island":
                assert m.parameters["out_of_plane_thickness_mm"] == 8
        assert next(a for a in comp.anchors if a.role == "input").max_stroke_mm == 1
        contacts = build_connectivity_graph(comp).neighbors("coupler.guided_end")
        prefix = "in_in_stage2." if family == "platform" else "in_stage1."
        assert any(ref.startswith(prefix) for ref in contacts)


def test_screen_retains_failed_attempt_and_replayable_inputs(monkeypatch):
    evaluated = []

    def evaluate(comp, req, *, tier, timeout_s):
        assert tier == "fast" and timeout_s == 300
        assert req.spec_id == experiment.SPEC
        evaluated.append(comp)
        verdict = "error" if len(evaluated) == 1 else "unjudgeable"
        return SimpleNamespace(to_dict=lambda: {"verdict": verdict, "tier": tier})

    monkeypatch.setattr(experiment, "bounded_evaluate", evaluate)
    report = json.loads(json.dumps(experiment.screen(), allow_nan=False))
    assert len(report["starts"]) == 4
    assert report["starts"][0]["scorecard"]["verdict"] == "error"
    for row, comp in zip(report["starts"], evaluated, strict=True):
        assert composition_from_dict(row["composition"]) == comp
