"""Search, transfer and recheck both guided studies across a browser restart."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=30000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "toggle.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 980})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def check(editor, button, status="pass"):
            with page.expect_response("**/api/builder/force-design") as response:
                editor.locator(button).click()
            assert response.value.ok, response.value.text()
            expect(editor.locator("#fd-status")).to_have_attribute("data-state", status)
            expect(editor.locator("#fd-result svg")).to_have_count(2)
            return response.value.json()

        browser, page = launch("/builder#force-design")
        find = page.locator
        expect(find("#force-design-dialog")).to_be_visible()
        find("#fd-controls summary").click()
        for rise in (4, 7):
            check(page, f'[data-rise="{rise}"]', "miss")
            expect(find("#fd-status")).to_contain_text("stability")
        latch = check(page, "#fd-search")
        assert find(".fd-header").bounding_box()["y"] < find(".fd-tabs").bounding_box()["y"]
        page.screenshot(path="/tmp/force-latch.png")
        find("#fd-force_n").fill("120")
        expect(find("#fd-open-toggle")).to_be_disabled()
        check(page, "#fd-recheck", "miss")
        find("#fd-force_n").fill("100")
        assert check(page, "#fd-recheck")["curve"] == latch["curve"]
        find("#fd-tab-clamp").click()
        clamp = check(page, "#fd-search")
        expect(find("#fd-result table")).to_contain_text("Toggle alone")
        page.screenshot(path="/tmp/force-clamp.png")
        find("#fd-open-toggle").click()
        editor = workspace_view(page, 1)
        editor.locator("#project-open").click()
        saved = save(page, editor, path)
        assert len(page.context.pages) == 1
        data = saved["designs"][1]["data"]
        assert data["composition"]["modules"] == clamp["composition"]["modules"]
        for result in (clamp, latch):
            study = data["forceStudy"]["studies"][result["goal"]["kind"]]
            assert study["geometry"] == result["geometry"]
            assert "composition" not in study["result"]
        browser.close()

        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        editor = workspace_view(page, 2)
        find = editor.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#fd-status")).to_have_attribute("data-state", "history")
        expect(find("#fd-open-toggle")).to_be_disabled()
        for result in (clamp, latch):
            find("#fd-tab-" + result["goal"]["kind"]).click()
            replay = check(editor, "#fd-recheck")
            expect(find("#fd-result")).to_contain_text("32 elements")
            assert replay["evaluated"] == 1
            assert replay["geometry"] == result["geometry"]
            assert replay["curve"] == result["curve"]
        page.set_viewport_size({"width": 390, "height": 844})
        expect(find("#fd-search")).to_be_visible()
        assert find("#force-design-dialog").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        page.screenshot(path="/tmp/force-mobile.png")
        browser.close()
        assert not errors, errors
        print("PASS", latch["metrics"], clamp["metrics"])


if __name__ == "__main__":
    main()
