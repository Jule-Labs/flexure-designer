"""Check released detents, controlled travel, insufficient actuation and saved geometry."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=30000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "indexer.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1080})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def check(button, state):
            with page.expect_response("**/api/builder/detent") as response:
                find(button).click()
            assert response.value.ok, response.value.text()
            expect(find("#det-status")).to_have_attribute("data-state", state)
            return response.value.json()

        browser, page = launch("/builder#detent")
        find = page.locator
        expect(find("#fd-tab-detent")).to_have_attribute("aria-selected", "true")
        first = check("#det-size", "pass")
        assert first["passed"]
        expect(find("#det-moves tbody tr")).to_have_count(4)
        expect(find("#det-moves td").filter(has_text="Yes")).to_have_count(4)
        expect(find("#det-stroke")).to_have_attribute("aria-valuetext", "0 mm travel · 0 N drive")
        find(".det-stops button").last.click()
        expect(find("#det-command")).to_contain_text("1.2486 mm")
        shape = find("#det-pair path").first.get_attribute("d")
        page.screenshot(path="/tmp/detent-overview.png")
        find("#det-energy").click()
        expect(find("#det-curve")).to_contain_text("Stored energy relative to centre")
        expect(find("#det-curve circle")).to_have_count(6)
        expect(find("#det-notes")).to_contain_text("relative well depths as unresolved")
        page.screenshot(path="/tmp/detent-energy.png")
        find("#det-stroke").press("Home")
        expect(find("#det-command")).to_contain_text("−1.2486 mm")
        assert shape != find("#det-pair path").first.get_attribute("d")
        find("#det-capacity_n").fill("15")
        expect(find("#det-results")).to_be_hidden()
        assert not check("#det-recheck", "miss")["passed"]
        expect(find("#det-moves td").filter(has_text="No")).to_have_count(4)
        find("#det-capacity_n").fill("25")
        find("#det-spring_n_mm").fill("1")
        assert not check("#det-recheck", "miss")["resolved"]
        expect(find("#det-results")).to_be_hidden()
        find("#det-spring_n_mm").fill(str(first["geometry"]["spring_n_mm"]))
        find(".fd-close").click()
        find("#project-open").click()
        data = save(page, page, path)
        study = data["designs"][0]["data"]["forceStudy"]
        assert study["detent"]["geometry"] == first["geometry"]
        assert "curve" not in study["detent"]
        browser.close()
        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        view = workspace_view(page, 1)
        find = view.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#det-status")).to_contain_text("Recheck these dimensions")
        expect(find("#det-results")).to_be_hidden()
        replay = check("#det-recheck", "pass")
        assert replay["metrics"] == first["metrics"]
        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#force-design-dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        find("#det-pair").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/detent-mobile.png")
        assert not errors, errors
        browser.close()
        print("PASS", first["metrics"])


if __name__ == "__main__":
    main()
