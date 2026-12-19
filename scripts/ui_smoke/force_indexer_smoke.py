"""One-piece indexer, from a brief to plate evidence, ZIP, CSV and restored project."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=65000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "indexer.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1480, "height": 1100})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        browser, page = launch("/builder#indexer")
        find = page.locator
        expect(find("#fi-status")).to_have_attribute("data-state", "pass")
        expect(find("#fi-pack")).to_be_enabled()
        expect(find("#fi-unverified")).to_be_hidden()
        page.screenshot(path="/tmp/fi-landing.png")
        find("#fi-up").click()
        expect(find("#fi-readout")).to_contain_text("−2 mm")
        xy = find("#fi-plate .fi-output").get_attribute("transform")
        find("#fi-down").click()
        assert xy != find("#fi-plate .fi-output").get_attribute("transform")
        find("#fi-other summary").click()
        find("#fi-alternate").click()
        expect(find("#fi-readout")).to_contain_text("Both cells switched")
        find("#fi-centre").click()
        find("#fi-energy").click()
        expect(find("#fi-chart")).to_contain_text("Stored energy")
        chart = find("#fi-chart").bounding_box()
        page.mouse.click(chart["x"] + chart["width"] * 0.95, chart["y"] + chart["height"] * 0.5)
        expect(find("#fi-down")).to_have_attribute("aria-pressed", "true")
        find("#fi-force").click()
        find("#fi-run").click()
        expect(find("#fi-choices tbody tr")).to_have_count(5)
        expect(find("#fi-pack")).to_be_enabled()
        find("#fi-choices button").last.click()
        expect(find("#fi-status")).to_contain_text("outer rest")
        expect(find("#fi-pack")).to_be_disabled()
        # Both plate meshes finished without an outer rest: a miss, so no outline either.
        expect(find("#fi-unverified")).to_be_hidden()
        find("#fi-choices button").first.click()
        page.screenshot(path="/tmp/fi-compare.png")
        find("#fi-error").fill(".015")
        find("#fi-vary").click()
        expect(find("#fi-variations")).to_contain_text("Miss")
        with page.expect_download() as downloaded:
            find("#fi-pack").click()
        with ZipFile(downloaded.value.path()) as archive:
            assert len(archive.namelist()) == 6
            assert "nominal-mm.dxf" in archive.namelist()
            assert json.loads(archive.read("recipe.json"))["report"]["plate_check"]["passed"]
        find("#fi-measured summary").click()
        find("#fi-measured input").set_input_files(
            {
                "name": "measurement.csv",
                "mimeType": "text/csv",
                "buffer": b"travel_mm,force_n\n-1,-3\n0,0\n1,4\n",
            }
        )
        expect(find("#fi-key")).to_contain_text("Measured")
        if os.environ.get("CHECK_PLATE"):
            find("#fi-verify").click()
            expect(find("#fi-basis")).to_contain_text("Recomputed locally", timeout=395000)
            expect(find("#fi-pack")).to_be_enabled()
        find("#fi-apply").click()
        expect(find("#fi-choices tbody tr")).to_have_count(5, timeout=120000)
        expect(find("#fi-choices tbody tr").first).to_contain_text("Width miss")
        expect(find("#fi-pack")).to_be_enabled()
        expect(find("#fi-title")).to_contain_text("Wider leaves")
        expect(find("#fi-evidence")).to_contain_text("Plate +0.015 mm")
        expect(find("#fi-key")).to_contain_text("Plate at width limits")
        page.screenshot(path="/tmp/fi-bias.png")
        find("#fi-width_error_mm").fill(".014")
        find("#fi-run").click()
        expect(find("#fi-next")).to_be_enabled(timeout=120000)
        find("#fi-next").click()
        expect(find("#fi-cancel")).to_be_visible()
        find("#fi-cancel").click()
        expect(find("#fi-pack")).to_be_disabled()
        find("#fi-wide").click()
        expect(find("#fi-title")).to_contain_text("Wider leaves")
        expect(find("#fi-variations")).to_contain_text("Included in selection")
        expect(find("#fi-pack")).to_be_enabled()
        find("#fi-reset").click()
        expect(find("#fi-title")).to_contain_text("S-curve")
        expect(find("#fi-pack")).to_be_enabled()
        # A changed outline has no plate result yet: beam pass, unverified outline only.
        find("#fi-camber").fill(".0249")
        find("#fi-recheck").click()
        expect(find("#fi-status")).to_have_attribute("data-state", "pass")
        expect(find("#fi-pack")).to_be_disabled()
        expect(find("#fi-unverified")).to_be_enabled()
        expect(find("#fi-pack-note")).to_contain_text("unverified nominal outline")
        with page.expect_download() as downloaded:
            find("#fi-unverified").click()
        assert downloaded.value.suggested_filename.endswith("-unverified.zip")
        with ZipFile(downloaded.value.path()) as archive:
            assert "unverified-nominal-mm.dxf" in archive.namelist()
            assert archive.read("UNVERIFIED.txt").startswith(b"UNVERIFIED")
        find("#fi-camber").fill("0")
        expect(find("#fi-result")).to_be_hidden()
        find("#fi-recheck").click()
        expect(find("#fi-status")).to_have_attribute("data-state", "miss")
        expect(find("#fi-result")).to_be_hidden()
        find("#fi-camber").fill(".025")
        find(".fd-close").click()
        find("#project-open").click()
        saved = save(page, page, path)["designs"][0]["data"]["forceStudy"]["indexer"]
        assert saved["geometry"]["camber"] == 0.025 and "plate" not in saved
        browser.close()
        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        view = workspace_view(page, 1)
        find = view.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#fi-result")).to_be_hidden()
        find("#fi-recheck").click()
        expect(find("#fi-pack")).to_be_enabled()
        page.set_viewport_size({"width": 390, "height": 844})
        find("#fi-plate").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/fi-mobile.png")
        assert find("#force-design-dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        assert not errors, errors
        print("PASS", saved)
        browser.close()


if __name__ == "__main__":
    main()
