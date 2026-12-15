"""Switch between paired transmissions at one fixed angle and check the winner."""

import json
import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 1060})
        page.set_default_timeout(150000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(
            os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/stage?example=pairedCrank"
        )
        find = page.locator
        expect(find("#generate-button")).to_be_enabled()
        path = find("[name=pair_path]")
        seats = find("[name=pair_seats]")
        expect(path).to_have_value("auto")
        expect(seats).to_have_value("guided")
        with page.expect_response("**/api/stage/search") as response:
            find("#generate-button").click()
        assert response.value.ok, response.value.text()
        choices = response.value.json()["candidates"]
        winner = choices[0]
        print(winner["name"], winner["failed"], flush=True)
        assert winner["family"] == "crank" and not winner["failed"]
        assert all(c["angles"]["Stack angle"] == 67 for c in choices)
        straight = next(c for c in choices if c["family"] == "inclined")
        expect(find(".stage-crank")).to_have_count(2)
        expect(find("#legend-crank")).to_be_visible()
        expect(find(".stage-slider")).to_have_count(2)
        if os.environ.get("STAGE_SCREEN"):
            page.screenshot(path=os.environ["STAGE_SCREEN"])
        find("#quick-design").select_option(straight["id"])
        expect(find(".stage-crank")).to_have_count(0)
        expect(find("#legend-crank")).to_be_hidden()
        find("#quick-design").select_option(winner["id"])
        with page.expect_response("**/api/stage/check") as response:
            find("#crosscheck-button").click()
        assert response.value.ok, response.value.text()
        result = response.value.json()
        assert result["converged"] and not result["failed"]
        print("Plate", result["plate"]["travel_mm"], flush=True)
        with page.expect_download() as downloaded:
            find("#save-button").click()
        project = downloaded.value.path()
        assert json.loads(project.read_text())["spec"]["pair_path"] == "auto"
        path.select_option("straight")
        seats.select_option("direct")
        path.select_option("crank")
        expect(seats).to_have_value("guided")
        expect(seats.locator('[value="direct"]')).to_have_js_property("disabled", True)
        with page.expect_response("**/api/stage/search"):
            find("#load-file").set_input_files(
                {
                    "name": "crank.json",
                    "mimeType": "application/json",
                    "buffer": project.read_bytes(),
                }
            )
        expect(find("#quick-design")).to_have_value(winner["id"])
        expect(find(".stage-crank")).to_have_count(2)
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        find("[name=preset]").select_option("crankAmplifier")
        expect(path).to_have_value("crank")
        expect(find("[name=ratio]")).to_have_value("3")
        expect(find("[name=orientation]")).to_have_value("explore")
        assert not errors, errors
        page.context.close()
        browser.close()


if __name__ == "__main__":
    main()
