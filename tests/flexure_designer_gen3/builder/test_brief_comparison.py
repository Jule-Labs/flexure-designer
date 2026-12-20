"""Two guide layouts against one saved brief (#70)."""

import json
from copy import deepcopy

import pytest

from flexure_designer_gen3.builder.beam_brief import BeamBrief
from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.guide_search import GuideSearch, build

from .test_guide_search import payload
from .test_library_revisions import client, guide

URL = "/api/builder/brief-compare"


def blade(comp, key):
    return next(m for m in comp["modules"] if m["instance_id"] == key)


def designs():
    """The library parallel guide and a copy with one blade changed."""
    data = guide()
    copy = deepcopy(data["composition"])
    blade(copy, "bA")["parameters"]["thickness_mm"] = 0.5
    blade(copy, "bB")["parameters"]["thickness_mm"] = 0.5
    common = {"brief": data["brief"], "process": "laser"}
    return data["brief"], [
        {
            "label": "Parallel guide",
            "revision": "Original",
            "composition": data["composition"],
            **common,
        },
        {
            "label": "Copy",
            "revision": "From Parallel guide · bA, bB 0.5 mm",
            "composition": copy,
            **common,
        },
    ]


def run(body, status=200):
    response = client.post(URL, json=body)
    assert response.status_code == status, response.text[:300]
    return response.json()


def test_guide_and_edited_copy():
    brief, items = designs()
    report = run({"brief": brief, "designs": items})
    assert report["flags"] == []
    original, copy = report["designs"]
    a, b = original["metrics"], copy["metrics"]
    # Library reference values (docs/family-library.md, aluminum reference).
    assert a["force"] == pytest.approx(1.028, abs=0.001)
    assert a["stress"] == pytest.approx(62.91, abs=0.01)
    assert b["force"] < a["force"] and b["stress"] < a["stress"]
    for m in (a, b):
        assert m["stroke_mm"] == 1
        assert m["output_mm"] == pytest.approx(m["travel_mm"]) and m["output_mm"] > 0
        assert m["footprint_w_mm"] > 0 and m["footprint_h_mm"] > 0
        assert m["footprint_mm2"] == pytest.approx(m["footprint_w_mm"] * m["footprint_h_mm"])
    assert report["ranking"] == ["Copy", "Parallel guide"]
    assert report["ranking_rows"] == [1, 0]
    for row, item in zip(report["designs"], items, strict=True):
        assert row["brief"] == BeamBrief(**item["brief"]).model_dump()
        assert row["revision"] == item["revision"]
        assert row["evidence"]["direction"] == "verified"
        assert row["evidence"]["verification"].startswith("Unverified")
        assert row["load_direction"]["required"] == "same"
        assert row["recheck"] == []


@pytest.mark.parametrize("winner", [0, 1])
def test_duplicate_labels_rank_by_row(winner):
    """Two designs with the same display label: the ranking names the row that won."""
    brief, items = designs()
    items[1]["label"] = items[0]["label"]
    if winner == 0:
        # Swap so the thinner-blade copy (lower force) is the first row.
        items[0]["composition"], items[1]["composition"] = (
            items[1]["composition"], items[0]["composition"])
        items[0]["revision"], items[1]["revision"] = items[1]["revision"], items[0]["revision"]
    report = run({"brief": brief, "designs": items})
    assert report["flags"] == []
    assert report["ranking"] == ["Parallel guide", "Parallel guide"]
    assert report["ranking_rows"] == [winner, 1 - winner]
    rows = report["designs"]
    won, lost = rows[winner], rows[1 - winner]
    assert won["metrics"]["force"] < lost["metrics"]["force"]
    assert won["revision"] == "From Parallel guide · bA, bB 0.5 mm"
    assert lost["revision"] == "Original"
    # Reopening the same request gives the same rows.
    assert run(json.loads(json.dumps({"brief": brief, "designs": items}))) == report


def test_two_guide_layouts():
    data = payload()
    req = GuideSearch(**data)
    direct = composition_to_dict(build(req.selection, "direct"))
    brief, items = designs()
    items[1] = items[1] | {"label": "Direct", "composition": direct}
    report = run({"brief": brief, "designs": items, "objective": "stress"})
    assert report["flags"] == []
    folded, two = report["designs"]
    assert two["metrics"]["stress"] == pytest.approx(159.22, abs=0.05)
    assert two["evidence"]["failed"] == ["stress"]
    assert report["ranking"] == ["Parallel guide", "Direct"]


def test_reproducible_after_save_and_reopen():
    brief, items = designs()
    body = {"brief": brief, "designs": items}
    first = run(body)
    reopened = json.loads(json.dumps(body))
    assert run(reopened) == first


@pytest.mark.parametrize(
    ("edit", "category"),
    [
        (lambda c, i: blade(c, "bA")["parameters"].update(out_of_plane_thickness_mm=2.0), "stock"),
        (lambda c, i: blade(c, "bA")["parameters"].update(material="Ti6Al4V"), "stock"),
        (lambda c, i: i.update(process="wire_edm"), "stock"),
        (lambda c, i: c["anchors"][0].update(x_mm=101.0), "mounts"),
        # Bolted mounts (#83): ground type and bolt geometry are part of the mount.
        (lambda c, i: c["anchors"][0].update(ground="bolted"), "mounts"),
        (
            lambda c, i: c["anchors"][0].update(
                ground="bolted",
                bolt_holes=[{"id": "h1", "x_mm": c["anchors"][0]["x_mm"],
                             "y_mm": c["anchors"][0]["y_mm"], "diameter_mm": 3.2}],
            ),
            "mounts",
        ),
        (lambda c, i: c["anchors"][2].update(x_mm=71.0), "load"),
        (lambda c, i: c["anchors"][3].update(motion_axis="x"), "axes"),
    ],
)
def test_flags_before_ranking(edit, category):
    brief, items = designs()
    edit(items[1]["composition"], items[1])
    report = run({"brief": brief, "designs": items})
    assert category in {f["category"] for f in report["flags"]}
    assert all(f["design"] == "Copy" and f["row"] == 1 for f in report["flags"])
    assert report["ranking"] is None
    assert report["ranking_rows"] is None
    assert category in report["ranking_note"]


def test_changed_requirement_lists_results_to_recheck():
    brief, items = designs()
    revised = deepcopy(brief) | {"max_stress": 50}
    report = run({"brief": revised, "designs": items})
    for row in report["designs"]:
        assert row["recheck"] == [
            {"field": "max_stress", "saved": 138, "reference": 50, "affects": ["stress verdict"]}
        ]
        assert row["evidence"]["failed"] == ["stress"]
    stroke = deepcopy(brief) | {"stroke": 0.5}
    (row, *_) = run({"brief": stroke, "designs": items})["designs"]
    assert row["recheck"][0]["field"] == "stroke"
    assert "force" in row["recheck"][0]["affects"]
    items[0]["brief"] = None
    row = run({"brief": brief, "designs": items})["designs"][0]
    assert row["recheck"][0]["field"] == "brief"


def test_unresolved_design_is_not_ranked():
    brief, items = designs()
    items[1]["composition"]["anchors"][3]["id"] = "elsewhere"
    report = run({"brief": brief, "designs": items})
    assert report["designs"][1]["metrics"] is None
    assert "ports" in report["designs"][1]["unresolved"]
    assert report["ranking"] is None
    assert "Copy (From Parallel guide" in report["ranking_note"]


def test_rejects_single_design():
    brief, items = designs()
    run({"brief": brief, "designs": items[:1]}, 422)
