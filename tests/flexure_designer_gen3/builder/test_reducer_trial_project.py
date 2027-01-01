"""Trial-project serialization for the unchecked S6 reducer generation."""

import json
import sys
from copy import deepcopy

import pytest

from flexure_designer_gen3.builder import reducer_mutations, reducer_project


def test_trial_project_preserves_generation_order_geometry_and_parent_links():
    seed = 17
    generated = reducer_mutations.generation(seed)
    trial = reducer_project.trial_project(seed, active="c3-switch")
    original = generated["parents"] + generated["children"]

    assert trial["format"] == "flexure-designer-project"
    assert trial["version"] == 1
    assert trial["units"] == "mm"
    assert [design["id"] for design in trial["designs"]] == list(range(9))
    ids = {row["id"]: index for index, row in enumerate(original)}
    assert trial["active"] == ids["c3-switch"]
    settings = reducer_project.project(8)["designs"][0]["data"]["settings"]
    for design, source in zip(trial["designs"], original, strict=True):
        assert "unchecked" in design["label"].lower()
        assert source["id"] in design["label"]
        assert design["data"]["composition"] == source["composition"]
        assert design["data"]["settings"] == settings
        assert design["data"]["source"]["s6Trial"] == {
            "seed": seed,
            "trialId": source["id"],
            "spec_sha256": generated["spec_sha256"],
        }
        assert "scorecard" not in design["data"]
        assert "scorecard" not in design
        parent = source.get("parent")
        expected_parent = None if parent is None else ids[parent]
        assert design["parentId"] == expected_parent


def test_trial_designs_have_independent_editable_data():
    trial = reducer_project.trial_project(17)
    first, second = trial["designs"][:2]
    before = deepcopy(second["data"])
    first["data"]["composition"]["modules"][0]["parameters"]["thickness_mm"] = 999
    first["data"]["settings"]["tuning"]["stroke"] = 999
    assert second["data"] == before


@pytest.mark.parametrize("active", ["missing", "c4", "", None, 2])
def test_trial_project_rejects_unknown_active_trial_id(active):
    with pytest.raises(ValueError):
        reducer_project.trial_project(17, active=active)


def test_cli_writes_trial_project_without_overwriting_existing_file(tmp_path, monkeypatch):
    output = tmp_path / "trial.json"
    sentinel = "keep this file\n"
    output.write_text(sentinel, encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["reducer_project", str(output), "--seed", "17", "--active", "c3-switch"],
    )
    with pytest.raises(SystemExit):
        reducer_project.main()
    assert output.read_text(encoding="utf-8") == sentinel

    output.unlink()
    reducer_project.main()
    assert json.loads(output.read_text()) == reducer_project.trial_project(17, "c3-switch")
