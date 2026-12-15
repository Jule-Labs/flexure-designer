"""Exercise the stage architecture presets, ranked plate checks and project compatibility."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw, TemporaryDirectory() as folder:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 1060})
        page.set_default_timeout(150000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(
            os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/stage?example=autoAmplifier"
        )
        find = page.locator
        expect(find("#generate-button")).to_be_enabled()
        preset = find("select[name=preset]")
        expect(preset).to_have_value("autoAmplifier")
        path = os.environ.get("STAGE_SCREEN")

        def generate(name):
            preset.select_option(name)
            with page.expect_response("**/api/stage/search") as response:
                find("#generate-button").click()
            assert response.value.ok, response.value.text()
            result = response.value.json()
            find(".stage-solid").wait_for()
            page.evaluate("window.scrollTo(0,0)")
            if path:
                page.screenshot(path=path + name + ".png")
            print(name, result["evolution"], result["candidates"][0]["name"], flush=True)
            assert not result["candidates"][0]["failed"]
            return result["candidates"]

        designs = generate("transverseAmplifier")
        assert designs[0]["architecture"]["guided_seats"]
        expect(find("[name=motion_mode]")).to_have_value("amplification")
        expect(find("input[name=ratio]")).to_have_value("2")
        expect(find("#target-travel")).to_contain_text("40 µm")
        expect(find(".stage-input-arrow")).to_have_count(2)
        expect(find(".stage-drive-seat")).to_have_count(1)
        expect(find(".stage-reaction-seat")).to_have_count(1)
        with page.expect_download() as downloaded:
            find("#save-button").click()
        saved = Path(folder) / "amplifier.json"
        downloaded.value.save_as(saved)
        assert json.loads(saved.read_text())["spec"]["ratio"] == 0.5
        with page.expect_response("**/api/stage/check") as response:
            find("#crosscheck-button").click()
        assert response.value.ok, response.value.text()
        checked = response.value.json()
        assert checked["converged"] and not checked["failed"]
        assert checked["plate"]["seat_skew"] <= 1
        expect(find("#crosscheck-result")).to_contain_text("Seat gap variation")
        assert generate("cascadedReducer")[0]["architecture"]["banks"] == 2
        assert generate("nestedGuide")[0]["architecture"]["guide"] == "Nested return"
        with page.expect_response("**/api/stage/search"):
            find("#load-file").set_input_files(saved)
        expect(find(".stage-drive-seat")).to_have_count(1)
        expect(find("input[name=ratio]")).to_have_value("2")
        expect(find("#crosscheck-result")).to_be_hidden()
        choices = generate("autoAmplifier")
        assert {c["family"] for c in choices} == {"cascade", "transverse", "mirror"}
        find("#check-ranked").click()
        expect(find("#check-ranked")).to_have_text("Find first plate match", timeout=240000)
        print(find("#crosscheck-status").inner_text(), flush=True)
        with page.expect_download() as downloaded:
            find("#download-results").click()
        data = json.loads(downloaded.value.path().read_text())
        selected = next(c for c in data["candidates"] if c["id"] == data["selected"])
        assert selected["plateCheck"]["converged"] and not selected["plateCheck"]["failed"]
        assert not selected["failed"]
        print("Matched", selected["name"], selected["plateCheck"]["plate"]["travel_mm"])
        if path:
            Path(path + "results.json").write_text(json.dumps(data))
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
