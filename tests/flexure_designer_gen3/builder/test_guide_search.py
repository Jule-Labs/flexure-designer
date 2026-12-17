"""Fixed ports, reproducible searches and honest misses for both guide layouts."""

from copy import deepcopy

import pytest

from flexure_designer_gen3.builder.composition import composition_from_dict, composition_to_dict
from flexure_designer_gen3.builder.guide_search import GuideSearch, build, widths
from flexure_designer_gen3.builder.library import example

from .test_library_revisions import client, guide

URL = "/api/builder/guide-search"


def payload():
    file = example("guide-6061-laser")["brief"]
    data = guide()
    del data["baseline"]
    data.update(
        selection={"spec": deepcopy(file["spec"]), **file["size"]},
        min_web=0.6,
        process="laser",
        seed=42,
        budget=4,
    )
    return data


def run(data):
    response = client.post(URL, json=data)
    assert response.status_code == 200, response.text[:300]
    return response.json()


def test_replay_and_recheck():
    data = payload()
    data["locked"] = ["bA"]
    data["composition"]["modules"][1]["parameters"]["thickness_mm"] = 0.62
    report = run(data)
    assert run(data) == report
    assert report["matched"] == 1
    folded, direct = report["results"]
    assert folded["metrics"]["force"] < report["baseline"]["force"]
    assert direct["metrics"]["failed"] == ["stress"]
    assert direct["metrics"]["stress"] == pytest.approx(159.22, abs=0.05)
    req = GuideSearch(**data)
    for result in report["results"]:
        assert result["evaluated"] <= req.budget
        candidate = composition_from_dict(result["composition"])
        assert candidate.anchors == composition_from_dict(req.composition).anchors
        assert widths(candidate)["bA"] == 0.6
        assert result["metrics"]["minimum"] >= 0.6
        assert req.brief.compare(candidate)["failed"] == result["metrics"]["failed"]
        assert len(result["paths"]) == len(candidate.modules)
    assert run(data | {"family": "direct", "composition": direct["composition"]})["matched"] == 1


def test_exclusion_and_no_match():
    data = payload()
    report = run(data | {"locked": ["in_cA"]})
    assert len(report["results"]) == 1
    assert "in_cA" in report["excluded"][0]["reason"]
    data["brief"]["max_force"] = 0.0001
    report = run(data)
    assert report["matched"] == 0
    assert all("force" in r["metrics"]["failed"] for r in report["results"])


def test_symmetry_preserves_exact_width():
    data = payload()
    data["composition"]["modules"][0]["parameters"]["thickness_mm"] = 0.63123
    data.update(paired=True, locked=["bA"])
    for row in run(data)["results"]:
        assert row["widths"]["bA"] == row["widths"]["bB"] == 0.63123
    assert not run(data | {"locked": ["bA", "bB"]})["results"]


def test_reject_detached_and_process_change():
    data = payload()
    assert client.post(URL, json=data | {"process": "wire_edm"}).status_code == 422
    data["composition"]["modules"][0]["x_mm"] += 1
    assert client.post(URL, json=data).status_code == 422


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("mirror", [False, True])
def test_orientations(axis, mirror):
    data = payload()
    spec = data["selection"]["spec"]
    spec["axis"] = axis
    for p in spec["points"].values():
        if mirror:
            p["x"] = 150 - p["x"]
        if axis == "x":
            p["x"], p["y"] = p["y"], 150 - p["x"]
    if axis == "x":
        spec["width"], spec["height"] = 90, 150
    data["brief"].update(input_axis=axis, output_axis=axis)
    req = GuideSearch(**data)
    for family in ("compound", "direct"):
        comp = build(req.selection, family)
        assert req.brief.compare(comp)["travel_mm"] == pytest.approx(1, abs=0.002)


def test_both_families_fit_shorter_stroke():
    data = payload()
    data["selection"]["spec"]["stroke"] = data["brief"]["stroke"] = 0.5
    for a in data["composition"]["anchors"]:
        if a["role"] == "input":
            a["max_stroke_mm"] = 0.5
    report = run(data)
    assert report["matched"] == 2
    assert all(not row["metrics"]["failed"] for row in report["results"])


def test_mount_too_close_to_crossbar():
    data = payload()
    data["selection"]["spec"]["points"]["input"]["x"] = 99

    data["composition"] = composition_to_dict(GuideSearch(**data).selection.build())
    report = run(data)
    assert [r["family"] for r in report["results"]] == ["compound"]
    assert "8 mm" in report["excluded"][0]["reason"]
