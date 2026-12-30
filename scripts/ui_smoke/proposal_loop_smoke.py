"""Open the default offline proposal in the running app and inspect the restored design."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from playwright.sync_api import sync_playwright
from project_smoke import BASE
from workspace_view import wait_until, workspace_view

from flexure_designer_gen3.proposal_loop import replay


def main():
    report, project = anyio.run(replay, 5.0, 3)
    assert project is not None
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory) / "selected.flexure.json"
        path.write_text(json.dumps(project), encoding="utf-8")
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.goto(BASE + "/studio")
        page.locator("#project-file").set_input_files(path)
        view = workspace_view(page, 1)
        wait_until(
            view, "() => typeof freeformProject !== 'undefined' && !!freeformProject.beamBrief()"
        )
        assert view.evaluate("freeformProject.beamBrief()") == report["brief"]
        assert view.evaluate("freeformTune.save().locked") == ["right_blade"]
        assert view.evaluate("state.realizedProcess") == "wire_edm"
        assert view.evaluate(
            "state.composition.modules.filter(m => m.module_id === 'fixed_guided_blade')"
            ".map(m => m.parameters.thickness_mm)"
        ) == [0.4, 0.5]
        browser.close()


if __name__ == "__main__":
    main()
