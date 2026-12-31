"""Open the default offline proposal in the running app and inspect the restored design."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from mcp import Client
from playwright.sync_api import sync_playwright
from project_smoke import BASE
from workspace_view import wait_until, workspace_view

from flexure_designer_gen3.mcp_server import build_server
from flexure_designer_gen3.proposal_loop import replay


async def session_project(brief):
    async with Client(build_server()) as client:
        seed = await client.call_tool("freeform_new", {"example_id": "parallel_guide"})
        assert not seed.is_error
        design = seed.structured_content
        result = await client.call_tool(
            "freeform_project",
            {
                "design_id": design["design_id"],
                "revision": design["revision"],
                "process": "laser",
                "locked": ["left_blade"],
                "brief": brief,
            },
        )
        assert not result.is_error
        return result.structured_content["project"]


def main():
    report, project = anyio.run(replay, 5.0, 3)
    assert project is not None
    editable = anyio.run(session_project, report["brief"])
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory) / "selected.flexure.json"
        browser = pw.chromium.launch(channel="chrome", headless=True)
        for payload, lock, process, widths in [
            (project, "right_blade", "wire_edm", [0.4, 0.5]),
            (editable, "left_blade", "laser", [0.5, 0.5]),
        ]:
            path.write_text(json.dumps(payload), encoding="utf-8")
            page = browser.new_page()
            page.goto(BASE + "/studio")
            page.locator("#project-file").set_input_files(path)
            view = workspace_view(page, 1)
            wait_until(
                view,
                "() => typeof freeformProject !== 'undefined' && !!freeformProject.beamBrief()",
            )
            assert view.evaluate("freeformProject.beamBrief()") == report["brief"]
            assert view.evaluate("freeformTune.save().locked") == [lock]
            assert view.evaluate("state.realizedProcess") == process
            assert (
                view.evaluate(
                    "state.composition.modules.filter(m => m.module_id === 'fixed_guided_blade')"
                    ".map(m => m.parameters.thickness_mm)"
                )
                == widths
            )
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
