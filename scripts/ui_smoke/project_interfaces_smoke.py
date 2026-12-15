"""Preserve a fixed drive and rail around an edited slotted stage."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=60000)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory) / "locked.flexure.json"

        def launch(url):
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 940})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        browser, page = launch("/stage?example=railStiffness")
        find = page.locator
        with page.expect_response("**/api/stage/search", timeout=120000) as search:
            find("#generate-button").click()
        winner = search.value.json()["candidates"][0]
        expect(find("#quick-design")).to_have_value(winner["id"])
        find("#stage-interfaces").click()
        find(".stage-interface-segments label").filter(has_text="Fixed").click()
        with page.expect_response("**/api/stage/search", timeout=120000) as search:
            page.get_by_role("button", name="Apply and generate").click()
        assert search.value.ok, search.value.text()
        chosen = search.value.json()["candidates"][0]
        assert chosen["contacts"] == winner["contacts"]
        find("#stock-stage").click()
        find("#stock-edit").click()
        builder = workspace_view(page, 1)
        expect(builder.locator("#stage-reference-heading")).to_have_text(
            "Editable stage approximation"
        )
        builder.locator("#project-open").click()
        width = float(builder.locator("#project-width").input_value())
        builder.locator("#project-width").fill(str(width + 0.005))
        builder.locator("#project-apply-width").click()
        saved = save(page, builder, path)
        assert saved["units"] == "mm"
        stage, edit = [d["data"] for d in saved["designs"]]
        locked = stage["evaluated"]["interfaces"]
        assert locked["mode"] == "fixed" and locked["contacts"] == winner["contacts"]
        assert edit["reference"]["tuning"]["spec"]["interfaces"] == locked
        assert edit["composition"] != edit["source"]["composition"]
        browser.close()
        browser, page = launch("/builder")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        builder = workspace_view(page, 2)
        expect(builder.locator("#stage-reference-heading")).to_have_text(
            "Editable stage approximation"
        )
        builder.locator("#project-open").click()
        builder.locator("#project-source").click()
        original = workspace_view(page, 3)
        expect(original.locator("#stage-reference-heading")).to_have_text(
            "Editable stage approximation"
        )
        original.locator("#project-open").click()
        restored = save(page, original, path)
        assert restored["designs"][2]["data"]["composition"] == edit["source"]["composition"]
        assert restored["designs"][1]["data"]["composition"] == edit["composition"]
        assert restored["designs"][1]["data"]["reference"] == edit["reference"]
        original.locator("#project-close").click()
        original.locator(".workspace-nav [href='/stage']").click()
        restored_stage = workspace_view(page, 1)
        expect(restored_stage.locator("#quick-design")).to_have_value(chosen["id"])
        restored_stage.locator("#stock-project").click()
        stage_copy = save(page, restored_stage, path)["designs"][0]["data"]
        assert stage_copy["evaluated"] == stage["evaluated"]
        assert stage_copy["draft"]["interfaces"] == locked
        assert not errors, errors
        print("Fixed contacts and reaction seats restored across restart", locked["contacts"])
        browser.close()


if __name__ == "__main__":
    main()
