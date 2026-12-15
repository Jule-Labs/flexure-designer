"""Check pivot curves, stale-result invalidation and saved study settings."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=60000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        project = Path(directory) / "pivot.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1030})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def check(page, find):
            with page.expect_response("**/api/builder/pivot-study", timeout=60000) as response:
                find("#fp-run").click()
            assert response.value.ok, response.value.text()
            expect(find("#fp-result table")).to_be_visible()
            return response.value.json()

        browser, page = launch("/builder#pivot")
        find = page.locator
        expect(find("#fd-tab-pivot")).to_have_attribute("aria-selected", "true")
        first = check(page, find)
        assert [study["id"] for study in first["variants"]] == ["nominal", "compensated"]
        assert any(study["passed"] for study in first["variants"]), first["request"]
        expect(find("#fp-result .fp-limit")).to_have_count(2)
        expect(find("#fp-result .fp-nominal")).to_have_count(2)
        expect(find("#fp-result .fp-compensated")).to_have_count(2)
        expect(find("#fp-angle")).to_have_attribute("aria-valuetext", "0 °")
        find("#fp-angle").press("End")
        expect(find("#fp-angle")).to_have_attribute(
            "aria-valuetext", f"{first['request']['angle_deg']:g} °"
        )
        expect(find("#fp-result polyline.fp-geometry-leaf")).to_have_count(2)
        page.screenshot(path="/tmp/pivot-overview.png")
        find("#fp-quantity").select_option("centre")
        expect(find("#fp-result")).to_contain_text("Instantaneous centre migration (mm)")
        expect(find("#fp-result .fp-limit")).to_have_count(0)
        find("#fp-angle_deg").fill("0.5")
        find("#fp-allowable_drift_mm").fill("0.0044")
        expect(find("#fp-result svg")).to_have_count(0)
        comparison = check(page, find)
        assert [study["passed"] for study in comparison["variants"]] == [False, True]
        expect(find("#fp-result .fp-outcome")).to_contain_text("Compensated aim meets")
        find("#fp-allowable_drift_mm").fill("0.000001")
        expect(find("#fp-result svg")).to_have_count(0)
        missed = check(page, find)
        assert not any(study["passed"] for study in missed["variants"])
        expect(find("#fp-result .fp-outcome")).to_contain_text("misses")
        find(".fd-close").click()
        find("#project-open").click()
        data = save(page, page, project)
        study = data["designs"][0]["data"]["forceStudy"]
        assert study["active"] == "pivot"
        assert study["pivot"] == {"settings": missed["request"]}
        browser.close()

        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(project)
        editor = workspace_view(page, 1)
        find = editor.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#fd-tab-pivot")).to_have_attribute("aria-selected", "true")
        expect(find("#fp-allowable_drift_mm")).to_have_value("0.000001")
        expect(find("#fp-result svg")).to_have_count(0)
        expect(find("#fp-status")).to_contain_text("Check the pivot to regenerate results")
        check(page, find)
        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#force-design-dialog").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert not errors, errors
        browser.close()
        print("PASS", first["recommended_variant"], missed["recommended_variant"])


if __name__ == "__main__":
    main()
