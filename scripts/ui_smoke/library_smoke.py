"""Exercise the mechanism library and Freeform project revisions in Chrome."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1360, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(90000)
        expect.set_options(timeout=60000)
        page.goto(BASE + "/studio#library")
        panel = page.locator("#mechanism-library")
        expect(panel.locator("nav button")).to_have_count(9)
        for button in panel.locator("nav button").all():
            button.click()
            expect(panel.locator("article")).to_be_visible()
            expect(panel.locator("h3")).to_have_text(button.inner_text())
        panel.locator("[data-field=family]").select_option(label="Translation")
        expect(panel.locator("nav button")).to_have_count(5)
        expect(panel.locator("h3")).to_have_text("Parallel guide")
        panel.locator(".lib-point").click()
        points = workspace_view(page, 1)
        expect(points.locator("[name=width]")).to_have_value("150")
        points.locator(".library-open").click()
        panel = points.locator("#mechanism-library")
        expect(panel.locator("h3")).to_have_text("Parallel guide")
        panel.locator(".lib-edit").click()
        editor = workspace_view(page, 2)
        find = editor.locator
        find("#project-open").click()
        find("#project-check").click()
        expect(find("#project-report")).to_contain_text("direction verified")
        find("#project-gauge").select_option("bA")
        find("#project-lock").click()
        find("#project-gauge").select_option("bB")
        find("#project-width").fill("0.62")
        find("#project-apply-width").click()
        expect(find("#project-report")).to_contain_text("Historical")
        expect(find("#project-lineage")).to_contain_text("Linked thickness")
        find("#project-revise > summary").click()
        find("#project-spec [name=direction]").select_option("opposite")
        find("#project-spec button").click()
        revision = workspace_view(page, 3)
        find = revision.locator
        find("#project-open").click()
        find("#project-check").click()
        expect(find("#project-report")).to_contain_text("contradiction")
        path = Path(directory) / "guide.flexure.json"
        doc = save(page, revision, path)
        parent, child = doc["designs"][-2:]
        assert child["parentId"] == parent["id"]
        assert child["data"]["settings"]["tuning"]["locked"] == ["bA"]
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        reopened = workspace_view(page, 4)
        find = reopened.locator
        find("#project-open").click()
        expect(find("#project-report")).to_contain_text("Historical")
        expect(find("#project-lineage")).to_contain_text("Locked: bA")
        find("#project-check").click()
        expect(find("#project-report")).to_contain_text("contradiction")
        # Simulate splitting one blade into two serial blades in an external editor.
        doc["active"] = parent["id"]
        modules = parent["data"]["composition"]["modules"]
        blade = next(m for m in modules if m["instance_id"] == "bB")
        blade["parameters"]["length_mm"] = 22
        modules.append({**deepcopy(blade), "instance_id": "bC", "x_mm": 78, "label": "bC"})
        path.write_text(json.dumps(doc))
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        detached = workspace_view(page, 3)
        find = detached.locator
        find("#project-open").click()
        expect(find("#project-lineage")).to_contain_text("Independent geometry")
        find("#project-check").click()
        expect(find("#project-report")).to_contain_text("direction verified")
        saved = save(page, detached, path)["designs"][-2]
        assert saved["data"]["beamBrief"] == parent["data"]["beamBrief"]
        assert saved["data"]["composition"]["modules"] == modules
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
