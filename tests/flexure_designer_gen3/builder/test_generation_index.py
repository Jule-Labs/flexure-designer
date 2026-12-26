from flexure_designer_gen3.builder.guide_generation import _generation_index


def test_index_counts_retained_parents_and_distinguishes_empty_from_stopped():
    direct = {"family": "direct", "status": "promising"}
    folded = {"family": "compound", "status": "failed"}
    structural = {
        "mode": "structural",
        "trials": [direct, folded, direct, folded],
        "survivors": [[0, 1], [0, 2, 3]],
    }
    protected = {
        "mode": "protected",
        "trials": [folded, direct, folded],
        "survivors": [[0, 2], []],
    }
    html = _generation_index({"generations": 3, "runs": [structural, protected]})
    for generation in range(3):
        assert f"href='#generation-{generation}'" in html
    assert "1 direct · 1 compound · 1 promising" in html
    assert "0 direct · 2 compound · 0 promising" in html
    assert "2 direct · 1 compound · 2 promising" in html
    assert html.count("No survivors") == 1
    assert html.count("Stopped") == 2
