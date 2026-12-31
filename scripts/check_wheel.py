"""Smoke-test an installed distribution with python -I scripts/check_wheel.py."""

from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import flexure_designer_next.problem
from flexure_designer_gen3 import cli, server
from flexure_designer_gen3.builder.indexer import Request
from flexure_designer_gen3.builder.indexer_plate import FAMILIES, recorded
from flexure_designer_gen3.builder.manufacturability_corpus import load_corpus
from flexure_designer_gen3.builder.proposer_bench import bench_goal_fewshot, load_bench


def main():
    assert server._BUNDLED.is_dir(), "Install the wheel before running this check."
    assert cli.main(["check", "--dry-run"]) == 2, "Wheels should explain the missing source tests."
    assert Path(flexure_designer_next.problem.__file__).is_file()
    assert server.app.version == version("flexure-designer")
    for helper in ("run_gen3_wli_v0", "run_tree_proposer", "audit_geometric_crossings"):
        assert (server._BUNDLED / (helper + ".py")).is_file()
    # `flexure-designer mcp` serves the bundled guide and its Model limits.
    assert (server._HERE / "_docs" / "guide.md").is_file()
    assert len(load_corpus()) >= 3
    for goal in load_bench():
        if goal.known_winner:
            assert bench_goal_fewshot(goal) and bench_goal_fewshot(goal, holdout=True)
    for family in FAMILIES:
        result = recorded(Request(family=family))
        assert result is not None, f"Missing or incompatible plate data for {family}"
    with TemporaryDirectory() as folder, TestClient(server.app) as client:
        for route in ("/studio", "/stage", "/builder", "/static/force-indexer.js"):
            response = client.get(route)
            response.raise_for_status()
            assert response.content
        response = client.post(
            "/api/builder/indexer/pack",
            json={"family": "wide", "brief": {"width_error_mm": 0.015}},
        )
        response.raise_for_status()
        from zipfile import ZipFile

        pack = Path(folder) / "review.zip"
        pack.write_bytes(response.content)
        with ZipFile(pack) as archive:
            assert archive.testzip() is None
            assert "nominal-mm.dxf" in archive.namelist()
    print("Wheel passed package, helper, recorded plate, workspace and workshop checks.")


if __name__ == "__main__":
    main()
