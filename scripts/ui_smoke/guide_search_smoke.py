"""Generate, save and reopen a second guide without touching the parent."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 960})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route(
            "**/api/builder/{modal,coupling,precision,buckling,validate*}", lambda r: r.abort()
        )
        page.goto(BASE + "/studio#library")
        page.locator(".lib-edit").click()

        def compare(frame):
            find = frame.locator
            find("#project-guides summary").click()
            if frame.name == "flexure-view-1":
                find("#project-search [name=objective]").select_option("stress")
                find("#project-search [name=seed]").fill("42")
                find("#project-search [name=budget]").fill("6")
                find("#project-search [name=paired]").check()
            with page.expect_response("**/api/builder/guide-search") as response:
                find("#project-search button").click()
            assert response.value.ok, response.value.text()[:300]
            expect(find("#project-options")).to_contain_text("Direct two-blade guide")
            expect(find("#project-options svg")).to_have_count(2)
            return response.value.json()

        frame = workspace_view(page, 1)
        find = frame.locator
        find("#project-open").click()
        find("#project-gauge").select_option("bA")
        find("#project-lock").click()
        find("#project-gauge").select_option("bB")
        find("#project-width").fill("0.62")
        find("#project-apply-width").click()
        result = compare(frame)
        assert result["settings"]["locked"] == ["bA"]
        if folder := os.getenv("WORKSPACE_SCREENS"):
            page.screenshot(path=Path(folder) / "guides.png")
        frame.get_by_role("button", name="Open copy of Direct two-blade guide").click()
        child = workspace_view(page, 2)
        child.locator("#project-open").click()
        expect(child.locator("#project-lineage")).to_contain_text("Guide proposal")
        path = Path(directory) / "guide.flexure.json"
        saved = save(page, child, path)
        parent, proposal = saved["designs"][-2:]
        assert proposal["parentId"] == parent["id"]
        assert len(proposal["data"]["composition"]["modules"]) == 4
        assert parent["data"]["composition"]["modules"][1]["parameters"]["thickness_mm"] == 0.62
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        restored = workspace_view(page, 3)
        restored.locator("#project-open").click()
        assert compare(restored)["settings"] == result["settings"]
        find = restored.locator
        inherited = find('#project-branch-blades input[value="bA"]')
        expect(inherited).to_be_checked()
        expect(inherited).to_be_disabled()
        expect(find("#project-create-branch")).to_be_disabled()
        find('#project-branch-blades input[value="bB"]').check()
        find("#project-create-branch").click()
        branch = workspace_view(page, 4)
        branch.locator("#project-open").click()
        saved = save(page, branch, path)
        original, copy = saved["designs"][-2:]
        assert copy["parentId"] == original["id"]
        assert original["data"]["settings"]["tuning"]["locked"] == ["bA"]
        assert copy["data"]["settings"]["tuning"]["locked"] == ["bA", "bB"]
        for key in ("composition", "source", "beamBrief"):
            assert copy["data"][key] == original["data"][key]
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        reopened = workspace_view(page, 4)
        reopened.locator("#project-open").click()
        assert compare(reopened)["settings"] == {**result["settings"], "locked": ["bA", "bB"]}
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
