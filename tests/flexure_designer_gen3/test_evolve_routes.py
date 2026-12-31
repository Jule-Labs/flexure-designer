import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from flexure_designer_gen3 import evolve_routes
from flexure_designer_gen3.builder import guide_evolution, guide_search


def _client(monkeypatch):
    def check(req, comp):
        return {
            "direction": "verified",
            "failed": [],
            "force": sum(guide_search.widths(comp).values()),
            "error": 0.0,
        }

    monkeypatch.setattr(guide_search, "_check", check)
    monkeypatch.setattr(evolve_routes.studio, "_motion", lambda comp, stroke: {"stroke": stroke})
    app = FastAPI()
    app.include_router(evolve_routes.router)
    return TestClient(app)


def _request(**updates):
    return {
        "seed": 17,
        "generations": 2,
        "mode": "dimensions",
        "locked": [],
        "start": None,
        **updates,
    }


def test_evolve_streams_new_generation_rows_with_project_data(monkeypatch):
    client = _client(monkeypatch)
    response = client.post("/api/builder/evolve", json=_request())
    lines = [json.loads(line) for line in response.text.splitlines()]

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert [line["generation"] for line in lines] == [0, 1]
    assert [len(line["trials"]) for line in lines] == [4, 4]
    assert all("preview" in row and "data" in row for line in lines for row in line["trials"])
    assert all(
        row["data"]["composition"]["kind"] == "builder_composition"
        for line in lines
        for row in line["trials"]
    )


def test_evolve_stream_steps_pin_the_package_software_version(monkeypatch):
    from flexure_designer_gen3 import __version__

    client = _client(monkeypatch)
    response = client.post("/api/builder/evolve", json=_request(generations=1))
    steps = [json.loads(line) for line in response.text.splitlines()]
    assert len(steps) == 1
    assert steps[0]["software_version"] == __version__


def test_custom_start_preserves_locked_inner_blade_and_precedes_four_children(monkeypatch):
    client = _client(monkeypatch)
    req = guide_evolution.control(17)
    base = guide_search.build(req.selection, "compound")
    widths = guide_search.widths(base)
    response = client.post(
        "/api/builder/evolve",
        json=_request(
            mode="structural",
            locked=["in_cA"],
            start={"family": "compound", "widths": widths},
        ),
    )
    lines = [json.loads(line) for line in response.text.splitlines()]

    assert [line["generation"] for line in lines] == [0, 1]
    assert [len(line["trials"]) for line in lines] == [1, 4]
    assert lines[0]["trials"][0]["parent"] is None
    assert lines[0]["trials"][0]["data"]["source"]["search"]["budget"] == 5
    assert all(row["family"] == "compound" for row in lines[1]["trials"])
    assert all(row["widths"]["in_cA"] == widths["in_cA"] for row in lines[1]["trials"])
    assert all(row["parent"] == lines[0]["trials"][0]["id"] for row in lines[1]["trials"])


def test_evolve_returns_error_line_for_invalid_widths_and_no_unlocked_blade(monkeypatch):
    client = _client(monkeypatch)
    req = guide_evolution.control(17)
    widths = guide_search.widths(guide_search.build(req.selection, "direct"))
    bad_widths = {**widths, "unknown": 1.0}
    bad = client.post(
        "/api/builder/evolve",
        json=_request(start={"family": "direct", "widths": bad_widths}),
    )
    all_locked = client.post(
        "/api/builder/evolve",
        json=_request(locked=list(widths), start={"family": "direct", "widths": widths}),
    )

    assert json.loads(bad.text) == {
        "error": "direct widths must have exactly these blade IDs: bA, bB."
    }
    assert "at least one unlocked blade" in json.loads(all_locked.text)["error"]


def test_verify_rebuilds_selected_family_and_returns_verification(monkeypatch):
    client = _client(monkeypatch)
    widths = guide_search.widths(
        guide_search.build(guide_evolution.control(17).selection, "direct")
    )
    checked = {"status": "verified", "checks": [], "notes": []}
    monkeypatch.setattr(evolve_routes.guide_finalists, "_verify", lambda selection, comp: checked)

    response = client.post(
        "/api/builder/evolve/verify", json={"family": "direct", "widths": widths}
    )

    assert response.json() == checked


def test_stream_matches_benchmark_and_yields_before_next_batch(monkeypatch):
    _client(monkeypatch)
    calls = []
    check = guide_search._check

    def track(req, comp):
        calls.append(comp)
        return check(req, comp)

    monkeypatch.setattr(guide_search, "_check", track)
    for mode in guide_evolution.MODES:
        calls.clear()
        stream = evolve_routes._stream(_request(mode=mode, locked=["bA"], generations=3))
        first = json.loads(next(stream))
        assert len(calls) == 4
        search = first["trials"][0]["data"]["source"]["search"]
        assert search["budget"] == 12 and search["budget_scope"] == "run"
        steps = [first, *map(json.loads, stream)]
        control = guide_evolution.run(guide_evolution.control(17, True), mode, 3)
        assert [step["survivors"] for step in steps] == control["survivors"]
        rows = [r for step in steps for r in step["trials"]]
        for trial, expected in zip(rows, control["trials"], strict=True):
            assert all(trial[key] == value for key, value in expected.items())


def test_bad_parameters_rejected_before_screening(monkeypatch):
    client = _client(monkeypatch)
    for changes in [
        {"mode": "unknown"},
        {"generations": 0},
        {"generations": 13},
        {"seed": True},
        {"locked": ["in_cA"]},
        {"locked": ["bA", "bA"]},
        {"start": {"family": "direct", "widths": {"bA": 0.59, "bB": 0.6}}},
    ]:
        response = client.post("/api/builder/evolve", json=_request(**changes))
        assert "error" in response.json()
