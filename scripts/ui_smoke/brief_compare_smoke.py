"""Compare the parallel guide and an edited copy against one brief, then reopen (#70)."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def compare(page, frame):
    find = frame.locator
    find("#project-open").click()
    find("#project-compare summary").click()
    with page.expect_response("**/api/builder/brief-compare") as response:
        find("#project-against button").click()
    assert response.value.ok, response.value.text()[:300]
    expect(find("#project-against-report table")).to_contain_text("Signed output (mm)")
    return response.value.json()


def main():
    expect.set_options(timeout=60000)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 1100})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route(
            "**/api/builder/{modal,coupling,precision,buckling,validate*}", lambda r: r.abort()
        )
        page.goto(BASE + "/studio#library")
        page.locator(".lib-edit").click()

        # Change one dimension in a copy of the library guide.
        original = workspace_view(page, 1)
        original.locator("#project-open").click()
        original.get_by_role("button", name="Duplicate").click()
        copy = workspace_view(page, 2)
        find = copy.locator
        find("#project-open").click()
        find("#project-gauge").select_option("bA")
        find("#project-width").fill("0.5")
        find("#project-apply-width").click()
        find("#project-close").click()

        first = compare(page, copy)
        assert first["flags"] == [] and len(first["designs"]) == 2
        assert first["ranking"] and set(first["ranking"]) == {d["label"] for d in first["designs"]}
        assert all(d["recheck"] == [] for d in first["designs"])
        if folder := os.getenv("WORKSPACE_SCREENS"):
            find("#project-against-report").scroll_into_view_if_needed()
            page.screenshot(path=Path(folder) / "brief-compare.png")

        # Reopen the project and reproduce the comparison.
        path = Path(directory) / "guides.flexure.json"
        save(page, copy, path)
        page.goto(BASE + "/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        restored = workspace_view(page, 3)
        assert compare(page, restored) == first

        # Change one requirement. The earlier designs keep their saved brief.
        brief = restored.locator("#project-spec")
        restored.locator("#project-revise > summary").click()
        brief.locator("[name=max_stress]").fill("50")
        brief.locator("button[type=submit]").click()
        revised = workspace_view(page, 4)
        third = compare(page, revised)
        rows = {d["label"]: d for d in third["designs"]}
        assert len(rows) == 3
        stale = [d for d in third["designs"] if d["recheck"]]
        assert len(stale) == 2
        for row in stale:
            assert [c["field"] for c in row["recheck"]] == ["max_stress"]
        expect(revised.locator("#project-against-report")).to_contain_text(
            "max_stress → stress verdict"
        )
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
