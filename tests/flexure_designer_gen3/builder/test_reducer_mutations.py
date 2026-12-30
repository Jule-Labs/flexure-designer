import json

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    check_port_connectivity,
)
from flexure_designer_gen3.builder.reducer_mutations import generation


@pytest.mark.parametrize("seed", [17, 42, 73])
def test_matched_edits_and_single_drive_switch(seed):
    report = json.loads(json.dumps(generation(seed), allow_nan=False))
    assert report == generation(seed)
    children = {row["id"]: row for row in report["children"]}
    assert len(children) == 5
    assert len({json.dumps(c["composition"], sort_keys=True) for c in children.values()}) == 5
    strategies = report["strategies"]
    assert strategies["protected"] == strategies["structural"]
    switched = 0
    for parent, dim, alt in zip(
        report["parents"], strategies["dimensions"], strategies["structural"], strict=True
    ):
        a, b = children[dim], children[alt]
        assert a["parent"] == b["parent"] == parent["id"]
        assert a["family"] == parent["family"]
        assert a["changed_blades"] == b["changed_blades"]
        assert a["to_mm"] == b["to_mm"] != a["from_mm"]
        switched += a["family"] != b["family"]
        for child in (a, b):
            comp = composition_from_dict(child["composition"])
            graph = build_connectivity_graph(comp)
            assert check_port_connectivity(comp, graph) == ([], [])
            target = "in_stage1." if child["family"] == "intermediate" else "in_in_stage2."
            assert any(n.startswith(target) for n in graph.neighbors("coupler.guided_end"))
            widths = {
                m.instance_id: m.parameters["thickness_mm"]
                for m in comp.modules
                if m.module_id == "fixed_guided_blade"
            }
            assert widths.pop("coupler") == widths.pop("cpl1") == 0.4
            assert len(widths) == 4
            assert len(child["changed_blades"]) == 2
            for name, value in widths.items():
                assert value == (a["to_mm"] if name in a["changed_blades"] else a["from_mm"])
    assert switched == 1


def test_seeds_change_children_but_keep_the_same_parents():
    a, b = generation(17), generation(42)
    assert a["parents"] == b["parents"]
    assert a["children"] != b["children"]
