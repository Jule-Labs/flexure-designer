"""The reducer project is a portable, editable Builder document."""

import json
import sys

import pytest

from flexure_designer_gen3.builder.composition import (
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.design_bench.pilot_baselines import (
    s6_reference_two_lever_guided,
)
from flexure_designer_gen3.builder.reducer_project import main, project


def test_project_is_single_active_round_trippable_builder_design():
    saved = project(8.0)
    assert saved["format"] == "flexure-designer-project"
    assert saved["version"] == 1
    assert saved["units"] == "mm"
    assert saved["active"] == 0
    assert len(saved["designs"]) == 1

    design = saved["designs"][0]
    assert design["route"] == "/builder"
    data = design["data"]
    expected = composition_to_dict(s6_reference_two_lever_guided(8.0))
    input_anchor = next(anchor for anchor in expected["anchors"] if anchor["role"] == "input")
    input_anchor["max_stroke_mm"] = 1.0
    assert data["composition"] == expected
    brief = data["source"]["beamBrief"]
    assert (brief["ratio"], brief["tolerance"], brief["max_drift"]) == (100, 30, 1)
    assert brief["max_stress"] == 750
    assert data["settings"]["analysis"]["fields"]["rq-payload"] == "0.32"
    assert data["settings"]["analysis"]["realizedProcess"] == "wire_edm"
    assert "scorecard" not in data
    assert "validation" not in data

    assert composition_to_dict(composition_from_dict(data["composition"])) == data["composition"]


def test_project_composition_is_independent_of_source_and_each_call():
    source = s6_reference_two_lever_guided(8)
    source_saved = composition_to_dict(source)
    first = project(8)["designs"][0]["data"]
    second = project(8)["designs"][0]["data"]
    first["composition"]["modules"][0]["parameters"]["output_arm_mm"] = 6
    assert composition_to_dict(source) == source_saved
    assert second["composition"] != first["composition"]
    assert second["composition"] == second["source"]["composition"]


def test_cli_preserves_existing_project(tmp_path, monkeypatch):
    path = tmp_path / "s6.flexure.json"
    monkeypatch.setattr(sys, "argv", ["project", str(path), "--depth-mm", "12"])
    main()
    assert json.loads(path.read_text()) == project(12)
    path.write_text("keep")
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert path.read_text() == "keep"


@pytest.mark.parametrize(
    "depth_mm", [0, 2.999, 20.001, 25, float("nan"), float("inf"), -float("inf")]
)
def test_project_rejects_depth_outside_supported_range(depth_mm):
    with pytest.raises((TypeError, ValueError)):
        project(depth_mm)
