"""Run against local Studio with Playwright and Chrome installed.

STUDIO_BASE=http://127.0.0.1:8789 .venv/bin/python scripts/ui_smoke/stage_smoke.py
"""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def main():
    with sync_playwright() as playwright, TemporaryDirectory() as directory:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(120000)
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.goto(os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/studio")
        moving_stage = page.get_by_role("link", name="Moving stage")
        moving_stage.click()
        stage = workspace_view(page, 1)
        expect(stage.locator("#generate-button")).to_be_enabled()
        assert len(page.context.pages) == 1
        page.go_back()
        expect(moving_stage).to_be_visible()
        page.go_forward()
        stage = workspace_view(page, 1)
        find = stage.locator
        expect(find("#generate-button")).to_be_enabled()
        expect(find("#stage-geometry polyline")).to_have_count(3)

        def generate():
            with page.expect_response("**/api/stage/search") as response:
                find("#generate-button").click()
            assert response.value.ok, response.value.text()
            find(".stage-solid").wait_for()
            return response.value.json()["candidates"][0]

        def check():
            with page.expect_response("**/api/stage/check") as response:
                find("#crosscheck-button").click()
            assert response.value.ok, response.value.text()
            find("#crosscheck-result").wait_for()
            result = response.value.json()
            assert result["converged"] and not result["failed"], result["failed"]
            return result

        def download(button):
            with page.expect_download() as downloaded:
                find(button).click()
            path = Path(directory) / downloaded.value.suggested_filename
            downloaded.value.save_as(path)
            return path

        best = generate()
        assert best["family"] == "mirror" and not best["failed"]
        assert "End guide web" in best["dimensions"]
        find("#show-deformation").check()
        assert find(".stage-motion-line").count() > 0
        find("#zoom-in").click()
        find("#fit-view").click()
        find("#show-deformation").uncheck()
        if path := os.environ.get("STAGE_SCREEN"):
            page.screenshot(path=path + ".png")
        check()
        stage.get_by_text("Moving-face load tests", exact=True).click()
        expect(find(".stage-load-profile")).to_be_visible()
        if path:
            find(".stage-crosscheck").screenshot(path=path + "-loads.png")
        results = json.loads(download("#download-results").read_text())
        assert results["candidates"][0]["plateCheck"]["plate"]["spread"] <= 25
        find(".row-button").nth(1).click()
        expect(find("#crosscheck-result")).to_be_hidden()
        find("#quick-design").select_option(index=0)
        expect(find("#crosscheck-result")).to_be_visible()
        find("#quick-design").select_option(index=1)
        project = download("#save-button")
        find("select[name=preset]").select_option("piezo")
        find("#face-selector").get_by_text("Left", exact=True).click()
        expect(find("#crosscheck-button")).to_be_disabled()
        expect(find("#stage-form input[name=height]")).to_have_value("130")
        assert generate()["stack"]
        expect(find(".stage-stack")).to_be_visible()
        checked = check()
        assert checked["contraction"]["compression"] > 0
        assert checked["plate"]["reverse_compression"] > 0
        expect(find("#crosscheck-result .stage-warning")).to_be_visible()
        with page.expect_response("**/api/stage/search"):
            find("#load-file").set_input_files(project)
        expect(find(".row-button").nth(1)).to_have_attribute("aria-pressed", "true")
        expect(find("#crosscheck-result")).to_be_hidden()
        page.set_viewport_size({"width": 390, "height": 844})
        if path:
            page.screenshot(path=path + "-mobile.png", full_page=True)
        assert stage.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
