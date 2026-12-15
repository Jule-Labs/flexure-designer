"""Generate, tune and save a linked design. Also tune a native Freeform example."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    guided = bool(os.environ.get("CHECK_PLATE"))
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.on("weberror", lambda error: errors.append(str(error.error)))
        stage = context.new_page()
        stage.goto(base + "/stage?example=inputSupport")
        with stage.expect_response("**/api/stage/search", timeout=120000) as search:
            stage.locator("#generate-button").click()
        assert search.value.ok, search.value.text()
        if guided:
            stage.locator("#stock-stage").click()
        stage.locator("#stock-edit" if guided else "#edit-stage").click()
        stage.set_default_timeout(120000)
        builder = workspace_view(stage, 1)
        find = builder.locator
        expect(find("#stage-reference-heading")).to_have_text(
            "Editable stage approximation", timeout=120000
        )
        dialog = find("#freeform-tune-dialog")

        def save():
            with stage.expect_download() as downloaded:
                find("#comp-save-btn").click()
            path = Path(downloaded.value.path())
            return path, json.loads(path.read_text())

        def solve(plate=False):
            url = "**/api/builder/tune" + ("/plate-search" if plate else "")
            with stage.expect_response(url, timeout=360000) as response:
                find("#freeform-tune-run").click()
            assert response.value.ok, response.value.text()[:400]
            data = response.value.json()
            expect(find("#freeform-tune-results")).to_be_visible()
            return data

        _, original = save()
        find("#comp-tune-btn").click()
        expect(find("#freeform-tune-ratio")).to_have_value("20")
        expect(find("#freeform-tune-model")).to_have_value("stage")
        lock = dialog.locator("input[data-instance-id]").first
        locked_id = lock.get_attribute("data-instance-id")
        dialog.locator(".ft-hit").first.click()
        expect(lock).to_be_checked()
        expect(dialog.locator(".ft-locked").first).to_be_visible()
        assert (
            dialog.locator(".ft-header").bounding_box()["y"]
            < dialog.locator(".ft-body").bounding_box()["y"]
        )
        if guided:
            expect(dialog.locator("input[data-instance-id]").nth(1)).to_be_checked()
            find("#freeform-tune-plate-guide").check()
        if folder := os.environ.get("TUNE_SCREEN"):
            dialog.screenshot(path=folder + "-dialog.png")
        result = solve(guided)
        print(result["model"], result["evaluated"], len(result["changes"]), flush=True)
        assert result["changes"] and all(c["id"] != locked_id for c in result["changes"])
        if guided:
            assert result["verification"]["improved"]
            with stage.expect_download() as dxf:
                find("#freeform-tune-dxf").click()
            assert Path(dxf.value.path()).stat().st_size > 1000
        if folder:
            dialog.screenshot(path=folder + "-result.png")
        find("#freeform-tune-apply").click()
        expect(dialog).to_be_hidden()
        path, tuned = save()
        assert original["modules"] != tuned["modules"]
        if guided and (destination := os.environ.get("TUNE_ARTIFACTS")):
            directory = Path(destination)
            directory.mkdir(parents=True, exist_ok=True)
            original["flexure_tuning"] = tuned["flexure_tuning"]
            for name, data in [("before", original), ("tuned", tuned), ("comparison", result)]:
                (directory / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
            dxf.value.save_as(directory / "tuned.dxf")
        find("#undo-btn").click()
        assert save()[1]["modules"] == original["modules"]
        find("#redo-btn").click()
        assert save()[1]["modules"] == tuned["modules"]
        stage.reload()
        find = stage.locator
        dialog = find("#freeform-tune-dialog")
        lock = dialog.locator("input[data-instance-id]").first
        find("#comp-load-input").set_input_files(path)
        expect(find("#comp-name-input")).to_have_value(tuned["label"])
        find("#comp-tune-btn").click()
        expect(lock).to_be_checked()
        expect(find("#freeform-tune-model")).to_have_value("stage")
        if guided:
            find("#freeform-tune-plate-guide").uncheck()
        find("#freeform-tune-lock-all").click()
        measured = solve()
        assert not measured["changes"]
        assert abs(measured["before"]["force"] - result["after"]["force"]) < 1e-6
        stage.keyboard.press("Escape")
        with stage.expect_response("**/api/builder/examples/precision_reducer"):
            find("#example-select").select_option("precision_reducer")
        expect(find('[data-tree-id="gB"]')).to_be_attached()
        find("#comp-tune-btn").click()
        expect(find("#freeform-tune-model")).to_be_hidden()
        dialog.locator('input[data-instance-id="gB"]').check()
        find("#freeform-tune-ratio").fill("100")
        find("#freeform-tune-min-web").fill("0.1")
        find("#freeform-tune-objective").select_option("stress")
        manual = solve()
        assert manual["after"]["stress"] < manual["before"]["stress"]
        assert all(c["id"] != "gB" for c in manual["changes"])
        stage.set_viewport_size({"width": 390, "height": 760})
        assert dialog.evaluate("e => e.scrollWidth <= e.clientWidth")
        assert not errors, errors
        print("Verified locks, Apply, undo/redo, save, reload, and manual seed.")
        browser.close()


if __name__ == "__main__":
    main()
