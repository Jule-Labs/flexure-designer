"""Exercise the Evolve run picker against the local desktop server."""

import os

from playwright.sync_api import expect, sync_playwright


def wait_for_run(page, count):
    expect(page.locator("#ev-runs option")).to_have_count(count, timeout=30000)
    expect(page.locator("#ev-run")).to_be_visible(timeout=30000)


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible(timeout=20000)

        # Run from the bundled baseline, then branch twice from real survivors.
        wait_for_run(page, 1)
        expect(page.locator("#ev-runs")).to_be_hidden()
        page.locator("#ev-count").fill("2")
        page.locator("#ev-history button").first.click()
        page.locator("#ev-grid button").last.click()
        original_name = page.locator("#ev-name").inner_text()
        page.locator("#ev-pin").click()
        original = page.locator("#ev-trials").input_value()
        page.locator("#ev-widths input").first.check()
        page.locator("#ev-branch").click()
        wait_for_run(page, 2)
        page.locator("#ev-widths input").nth(1).check()
        page.locator("#ev-branch").click()
        wait_for_run(page, 3)

        expect(page.locator("#ev-pin")).to_contain_text("run 1")
        expect(page.locator("#ev-widths input").nth(1)).to_be_checked()
        latest_selection = page.locator("#ev-trials").input_value()
        latest_name = page.locator("#ev-name").inner_text()
        latest_locks = [box.is_checked() for box in page.locator("#ev-widths input").all()]
        expect(page.locator("#ev-runs")).to_have_value("2")

        # Picker values are zero based: baseline is 0, newest branch is 2.
        page.locator("#ev-runs").select_option("0")
        expect(page.locator("#ev-runs")).to_have_value("0")
        expect(page.locator("#ev-trials")).to_have_value(original)
        expect(page.locator("#ev-widths input").first).to_be_checked()
        expect(page.locator("#ev-name")).to_have_text(original_name)
        expect(page.locator("#ev-widths input").nth(1)).not_to_be_checked()
        with page.expect_download() as download:
            page.locator("#ev-save").click()
        assert download.value.suggested_filename == "evolve-17-run1-g0.flexure.json"
        expect(page.locator("#ev-back")).to_be_visible()
        page.locator("#ev-back").click()
        expect(page.locator("#ev-runs")).to_have_value("2")
        expect(page.locator("#ev-trials")).to_have_value(latest_selection)
        expect(page.locator("#ev-name")).to_have_text(latest_name)
        assert [box.is_checked() for box in page.locator("#ev-widths input").all()] == latest_locks
        browser.close()


if __name__ == "__main__":
    main()
