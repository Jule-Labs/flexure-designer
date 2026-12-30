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


def test_gallery_separates_new_trials_from_retained_parents():
    from flexure_designer_gen3.builder.guide_generation import gallery

    start = {
        "id": 0,
        "generation": 0,
        "parent": None,
        "family": "direct",
        "widths": {"bA": 0.6, "bB": 0.7},
        "status": "promising",
        "metrics": {"force": 1, "stress": 20, "failed": []},
    }
    child = {
        **start,
        "id": 1,
        "generation": 1,
        "parent": 0,
        "family": "compound",
        "widths": {"bA": 0.6, "bB": 0.8, "in_cA": 0.6, "in_cB": 0.6},
        "status": "failed",
        "metrics": {"failed": ["stress", "drift", "z", "k_z"], "force": 3, "stress": 180},
    }
    back = {**start, "id": 2, "generation": 2, "parent": 1}
    run = {"mode": "structural", "trials": [start, child, back], "survivors": [[0], [0, 1], [0]]}
    html = gallery(
        {"seed": 1, "generations": 3, "budget_per_mode": 12, "locked": [], "runs": [run]}
    )
    details = [block.split("</details>")[0] for block in html.split("<details>")[1:]]
    first, second, third = details
    assert "bA 0.6 mm" in first
    assert second.count("<li>") == 1 and "<b>#1 · compound" in second
    assert "From #0 · direct → compound" in second
    assert "bB 0.7 → 0.8 mm" in second and "added in_cA at 0.6 mm" in second
    warning = (
        "stress, drift, z (out-of-plane stiffness ratio), k_z (out-of-plane stiffness in N/mm)"
    )
    assert warning in second
    assert html.count(f"failed</strong> {warning}") == 2  # Survivor and new trial
    assert child["metrics"]["failed"] == ["stress", "drift", "z", "k_z"]
    assert "From #1 · compound → direct" in third
    assert "removed in_cA" in third and "not retained" in third


def test_gallery_links_repeated_trial_ids_to_strategy_scoped_original_parent():
    from flexure_designer_gen3.builder.guide_generation import gallery

    start = {
        "id": 0,
        "generation": 0,
        "parent": None,
        "family": "direct",
        "widths": {"bA": 0.6, "bB": 0.7},
        "status": "promising",
        "metrics": {"force": 1.0, "stress": 20.0, "failed": []},
    }
    child = {
        **start,
        "id": 1,
        "generation": 1,
        "parent": 0,
        "family": "compound",
        "status": "promising",
        "metrics": {"force": 0.9, "stress": 18.0, "failed": []},
    }
    new_trials = [
        {**child, "id": trial_id, "generation": 2, "parent": 1}
        for trial_id in range(2, 6)
    ]

    def run(mode):
        return {
            "mode": mode,
            "trials": [start, child, *new_trials],
            "survivors": [[0], [1], [1]],
        }
    html = gallery(
        {
            "seed": 1,
            "generations": 3,
            "budget_per_mode": 12,
            "locked": [],
            "runs": [run("structural"), run("protected")],
        }
    )

    for mode in ("structural", "protected"):
        parent_id = f"survivor-{mode}-0-0"
        assert html.count(f"id='{parent_id}'") == 1
        assert html.count(f"href='#{parent_id}'") == 2
        assert f"href='#survivor-{mode}-1-0'" not in html
