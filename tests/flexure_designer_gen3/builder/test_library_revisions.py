"""Editable catalogue and revision checks use the same source geometry."""

from copy import deepcopy

import pytest

from flexure_designer_gen3.builder import indexer, indexer_plate
from flexure_designer_gen3.builder.beam_brief import BeamBrief
from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.freeform_seed import evaluate
from flexure_designer_gen3.builder.plate_limits import PlateLimits

from .test_freeform_tune import client

URL = "/api/builder/project-check"


def guide():
    entry = client.get("/api/library/guide-6061-laser").json()
    comp = entry["data"]["composition"]
    spec = entry["brief"]["spec"]
    brief = {key: spec[key] for key in BeamBrief.model_fields if key in spec}
    brief.update(
        input_id="in_drive",
        output_id="in_readout",
        mounts=["mA", "mB"],
        input_axis="y",
        output_axis="y",
        direction="same",
    )
    return {"composition": comp, "baseline": deepcopy(comp), "brief": brief}


def test_library():
    expected_force = {
        "Parallel guide": 1.02754,
        "Folded reducer": 0.53705,
        "Double parallelogram": 2.94182,
        "Watt linkage": 2.19326,
        "Roberts linkage": 1.54236,
        "Printed guide": 1.00737,
        "Serpentine spring": 1.34180,
        "Cross-spring pivot": 0.46079,
    }
    entries = client.get("/api/library").json()
    assert len(entries) == len({e["key"] for e in entries}) == 9
    for entry in entries:
        item = client.get("/api/library/" + entry["key"]).json()
        rest, end = (item["preview"][key] for key in ("rest", "end"))
        assert rest != end and list(map(len, rest)) == list(map(len, end))
        if "project" in item:
            assert entry["evidence"] == "Unresolved"
            for design in item["project"]["designs"]:
                req = indexer.Request(**design["data"]["forceStudy"]["indexer"])
                assert indexer.evaluate(req)["passed"]
                # The plate check now accepts the outline (#8). Its full solve takes
                # minutes, so only the limits are checked here.
                outline = indexer_plate.inputs(req)[0]
                assert indexer_plate.geometry_limit_detail(outline, PlateLimits()) == ""
        else:
            if item["brief"]:
                file = item["brief"]
                body = {"spec": file["spec"], **file["size"]}
                restored = client.post("/api/studio/restore", json=body).json()["candidates"][0]
                assert restored["composition"] == item["data"]["composition"]
            comp = composition_from_dict(item["data"]["composition"])
            reading = evaluate(comp, item["stroke"])
            assert reading["output_sign"] == 1
            assert reading["force"] == pytest.approx(expected_force[entry["title"]], rel=0.001)
            assert item["data"]["composition"] == item["data"]["source"]["composition"]
            assert item["data"]["source"]["libraryKey"] == entry["key"]
    assert client.get("/api/library/unknown").status_code == 404


def test_recheck():
    data = guide()
    blade = next(m for m in data["composition"]["modules"] if m["instance_id"] == "bA")
    blade["parameters"]["thickness_mm"] = 0.62
    result = client.post(URL, json=data).json()
    assert result["before"]["failed"] == []
    assert result["before"]["travel_mm"] == pytest.approx(0.999885, abs=1e-5)
    assert result["before"]["force"] < result["after"]["force"]
    assert result["after"]["direction"] == "verified"
    data["brief"].update(direction="opposite", max_force=0.1, min_cross=5000)
    assert {"force", "direction", "cross"} <= set(
        client.post(URL, json=data).json()["before"]["failed"]
    )
    del data["brief"]["direction"]
    assert client.post(URL, json=data).json()["after"]["direction"] == "unchecked"
    data["composition"]["anchors"][0]["id"] = "missing"
    response = client.post(URL, json=data)
    assert response.status_code == 422 and "ports" in response.text


def test_tune_locked():
    data = guide()
    del data["baseline"]
    blade = next(m for m in data["composition"]["modules"] if m["instance_id"] == "bB")
    blade["parameters"]["thickness_mm"] = 0.62
    data.update(locked=["bA"], min_web=0.6, ratio=1, stroke=1, objective="force")
    url = "/api/builder/tune"
    result = client.post(url, json=data)
    assert result.status_code == 200, result.text
    assert [c["id"] for c in result.json()["changes"]] == ["bB"]
    assert result.json()["after"]["force"] < result.json()["before"]["force"]
    assert client.post(url, json=data | {"stroke": 0.5}).status_code == 422
    data["brief"]["min_cross"] = 1e6
    assert "cross" in client.post(url, json=data).json()["before"]["failed"]


@pytest.mark.parametrize("stroke", [-5, -3, 0, 3, 5])
def test_crossed_leaf_motion(stroke):
    from shapely.geometry import Polygon

    from flexure_designer_gen3.builder.fe_preview import fe_preview
    from flexure_designer_gen3.builder.library import example

    comp = composition_from_dict(example("printed-cross-pivot-petg")["data"]["composition"])
    result = fe_preview(comp, stroke)
    pivot, arm = result["per_module"]
    material = pivot["material_preview"]
    (rest,) = material["outline"]
    (moved,) = material["deformed_outline"]
    holes = material["deformed_holes"]
    assert len(holes) == 2
    assert Polygon(moved, holes).is_valid
    # Lower pad is fixed, upper pad follows the arm's welded port.
    bottom = [p for p, q in zip(moved, rest, strict=True) if q[1] == 15]
    assert all(y == pytest.approx(15) for x, y in bottom)
    top = {p for p, q in zip(moved, rest, strict=True) if q[1] == 45 and q[0] in (25, 55)}
    assert len(top) == 2
    weld = arm["port_positions"][0]
    assert sum(x for x, y in top) / 2 == pytest.approx(weld["deformed_x_mm"], abs=1e-6)
    if stroke:
        assert all(a != b for a, b in zip(holes, material["holes"], strict=True))
    else:
        assert moved == rest and holes == material["holes"]
