from flexure_designer_gen3.builder.guide_generation import generation_project
from flexure_designer_gen3.builder.guide_search import GuideSearch, search

from .test_guide_search import payload


def test_ranked_results_become_editable_builder_designs():
    req = GuideSearch(**payload(), locked=["bA"])
    rows = search(req)["results"]
    project = generation_project(
        req,
        [
            {**row, "id": i + 10, "status": "failed" if row["metrics"]["failed"] else "promising"}
            for i, row in enumerate(rows)
        ],
        mode="protected",
        generation=1,
        budget=8,
    )
    assert project["active"] == 10
    assert len({d["label"] for d in project["designs"]}) == len(rows)
    assert len(project["designs"]) == len(rows)
    for design, row in zip(project["designs"], rows, strict=True):
        data = design["data"]
        assert design["route"] == "/builder"
        assert data["composition"] == row["composition"]
        assert data["source"]["pointSource"]["brief"] == req.selection.spec.model_dump()
        assert data["source"]["beamBrief"] == req.brief.model_dump()
        assert data["source"]["guideFamily"] == row["family"]
        assert data["settings"]["tuning"]["locked"] == req.locked
        assert data["settings"]["analysis"]["realizedProcess"] == req.process
