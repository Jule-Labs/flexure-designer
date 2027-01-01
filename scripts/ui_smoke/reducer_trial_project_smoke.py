"""Open and save the seed 17 reducer family in Chrome."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save

from flexure_designer_gen3.builder.composition import composition_from_dict
from flexure_designer_gen3.builder.reducer_project import trial_project


def main():
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        project = trial_project(17, "c3-switch")
        path = Path(directory) / "trials.flexure.json"
        path.write_text(json.dumps(project))
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        view = page.frame_locator("iframe[data-workspace-active]")
        view.locator("#project-open").click(timeout=15000)
        expect(view.locator(".project-design.selected small")).to_contain_text("p3")
        expect(view.locator(".project-design.selected")).to_contain_text("c3-switch")
        sibling = view.locator(".project-design").filter(has_text="S6 c3 · intermediate")
        sibling.get_by_role("button", name="Open", exact=True).click()
        view.locator("#project-open").click(timeout=15000)
        expect(view.locator(".project-design.selected")).to_contain_text("S6 c3 · intermediate")
        expect(view.locator(".project-design.selected small")).to_contain_text("p3")
        saved = save(page, view, Path(directory) / "saved.flexure.json")
        assert len(saved["designs"]) == 9
        active = next(d for d in saved["designs"] if d["id"] == saved["active"])
        assert "S6 c3 · intermediate" in active["label"]
        parent = next(d for d in saved["designs"] if d["id"] == active["parentId"])
        assert "p3" in parent["label"]
        # Freeform omits the standalone composition file headers when saving.
        by_label = {d["label"]: d for d in saved["designs"]}
        for expected in project["designs"]:
            actual = by_label[expected["label"]]
            assert actual["data"]["source"]["s6Trial"] == expected["data"]["source"]["s6Trial"]
            assert composition_from_dict(actual["data"]["composition"]) == composition_from_dict(
                expected["data"]["composition"]
            )
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
