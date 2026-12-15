"""Search, move, download and reopen a detent with self-guiding carriages."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=45000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "plate.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1060})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def check(button, state):
            with page.expect_response("**/api/builder/detent/plate", timeout=45000) as response:
                find(button).click()
            assert response.value.ok, response.value.text()
            expect(find("#det-status")).to_have_attribute("data-state", state)
            return response.value.json()

        browser, page = launch("/builder#detent-plate")
        find = page.locator
        expect(find("#det-plate")).to_have_attribute("aria-pressed", "true")
        data = check("#det-size", "pass")
        expect(find("#det-comparison tbody tr")).to_have_count(3)
        expect(find("#det-factor")).to_have_value("1.6")
        expect(find("#det-dxf")).to_be_enabled()
        page.screenshot(path="/tmp/detent-plate.png")
        leaf = find("#det-pair path").nth(1)
        shape = leaf.get_attribute("d")
        find(".det-stops button").last.click()
        assert shape != leaf.get_attribute("d")
        find("#det-blank").click()
        expect(find("#det-results")).to_be_hidden()
        expect(find("#det-outline path")).to_have_count(1)
        with page.expect_download() as downloaded:
            find("#det-dxf").click()
        assert downloaded.value.path().read_bytes() == data["nominal_dxf"].encode()
        find("#det-working").click()
        find("#det-margin_mm").fill("1.5")
        expect(find("#det-views")).to_be_hidden()
        assert "nominal_dxf" not in check("#det-check-plate", "miss")
        expect(find("#det-dxf")).to_be_disabled()
        expect(find("#det-comparison")).to_contain_text("0 mm")
        find("#det-margin_mm").fill("6")
        find(".fd-close").click()
        find("#project-open").click()
        saved = save(page, page, path)["designs"][0]["data"]["forceStudy"]["detent"]
        assert saved["plateMode"] and saved["settings"]["factor"] == 1.6
        assert "nominal_dxf" not in path.read_text()
        browser.close()

        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        view = workspace_view(page, 1)
        find = view.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#det-views")).to_be_hidden()
        expect(find("#det-factor")).to_have_value("1.6")
        replay = check("#det-check-plate", "pass")
        assert replay["rings"] == data["rings"]
        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#force-design-dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        find("#det-pair").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/detent-plate-mobile.png")
        find("#det-stock_mm").fill("7")
        expect(find("#det-views")).to_be_hidden()
        stock = check("#det-size", "pass")
        assert stock["attempts"][0]["depth_mm"] == 7
        assert 1.6 < float(find("#det-factor").input_value()) < 1.63
        print("7 mm stock", stock["attempts"][0], flush=True)
        find("#det-guided").click()
        expect(find("#det-views")).to_be_hidden()
        expect(find("#det-size")).to_have_text("Size pair")
        assert not errors, errors
        browser.close()
        print("PASS", data["attempts"][2]["metrics"])


if __name__ == "__main__":
    main()
