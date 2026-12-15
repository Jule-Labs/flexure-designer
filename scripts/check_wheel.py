"""Smoke-test an installed distribution with python -I scripts/check_wheel.py."""

from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import flexure_designer_next.problem
from flexure_designer_gen3 import server
from flexure_designer_gen3.builder.indexer import Request
from flexure_designer_gen3.builder.indexer_plate import FAMILIES, recorded


def main():
    assert server._BUNDLED.is_dir(), "Install the wheel before running this check."
    assert Path(flexure_designer_next.problem.__file__).is_file()
    assert server.app.version == version("flexure-designer")
    for helper in ("run_gen3_wli_v0", "run_tree_proposer", "audit_geometric_crossings"):
        assert (server._BUNDLED / (helper + ".py")).is_file()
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
