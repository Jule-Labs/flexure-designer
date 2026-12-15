"""Exercise the slotted plate search, selection, exports and project restore."""

import json
import os

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def downloaded_json(page, selector):
    with page.expect_download() as downloaded:
        page.locator(selector).click()
    return json.loads(downloaded.value.path().read_text())


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    expect.set_options(timeout=120_000)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1480, "height": 990})
        context.set_default_timeout(120_000)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/stage?example=railStiffness")
        find = page.locator
        with page.expect_response("**/api/stage/search"):
            find("#generate-button").click()
        with page.expect_response("**/api/stage/stock") as initial:
            find("#stock-stage").click()
        standard = initial.value.json()
        expect(find("#stock-objective")).to_have_value("rotation")
        find("#stock-objective").select_option("force")
        find("#stock-optimize").click()
        expect(find("#stock-progress")).to_be_visible()
        find("#stock-stop").click()
        expect(find("#stock-search-status")).to_have_text("Search stopped.")
        expect(find("#stock-optimize")).to_be_enabled()
        find("#stock-objective").select_option("rotation")
        find("#stock-optimize").click()
        expect(find("#stock-options")).to_be_visible()
        radios = find("#stock-options input[type=radio]")
        assert radios.count() > 1, "The fixture should return a nonstandard finalist."
        expect(find("#stock-option-list")).to_contain_text("neck stress")
        expect(find("#stock-profile")).to_contain_text("Center width cap")
        if find("#stock-option-list label").filter(has_text="· Recommended").count():
            expect(
                find("#stock-option-list label").filter(has_text="· Recommended").locator("input")
            ).to_be_checked()

        expect(find("#stock-edit")).to_be_enabled()
        if radios.nth(1).is_checked():
            radios.first.check()
            expect(find("#stock-preview path")).to_have_attribute("d", standard["path"])
        with page.expect_response("**/api/stage/stock") as preview:
            radios.nth(1).check()
        geometry = preview.value.json()
        variant = preview.value.request.post_data_json["variant"]
        assert geometry["path"] != standard["path"]
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        expect(find("#stock-results")).to_contain_text("Standard slotted")
        expect(find("#stock-results")).to_contain_text("Est. neck stress (MPa)")
        expect(find("#stock-detail circle")).to_be_visible()
        expect(find("#stock-peak")).to_contain_text("MPa")
        find("#stock-original").check()
        expect(find("#stock-stress")).to_be_hidden()
        find("#stock-original").uncheck()
        expect(find("#stock-stress")).to_be_visible()
        page.screenshot(path="/tmp/stage-optimize-desktop.png")

        find("#stock-kerf").fill("0.3")
        expect(find("#stock-search-status")).to_contain_text("Run again for a recommendation")
        expect(find("#stock-edit")).to_be_enabled()
        for fmt, marker in (("svg", b"<path"), ("dxf", b"LWPOLYLINE")):
            expect(find("#stock-" + fmt)).to_be_enabled()
            with (
                page.expect_download() as downloaded,
                page.expect_request("**/api/stage/stock/" + fmt) as export,
            ):
                find("#stock-" + fmt).click()
            assert export.value.post_data_json["variant"] == variant
            assert marker in downloaded.value.path().read_bytes()

        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#stock-dialog").evaluate("el => el.scrollWidth <= el.clientWidth")
        find("#stock-options").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/stage-optimize-mobile.png")
        with page.expect_request("**/api/stage/primitives") as edit:
            find("#stock-edit").click()
        assert edit.value.post_data_json["variant"] == variant
        builder = workspace_view(page, 1)
        expect(builder.locator("#stage-reference-heading")).to_have_text(
            "Editable stage approximation"
        )
        expect(builder.locator("#preview-provenance")).to_have_text(
            "Linear piezo beam", timeout=30000
        )
        builder.locator("#show-reference").check()
        expect(builder.locator("#stage-underlay path")).to_have_attribute("d", geometry["path"])
        stack_polygons = builder.locator("#stage-underlay polygon")
        expect(stack_polygons).to_have_count(len(geometry["stacks"]))
        for polygon, corners in zip(stack_polygons.all(), geometry["stacks"], strict=True):
            points = [
                [float(v) for v in point.split(",")]
                for point in polygon.get_attribute("points").split()
            ]
            assert points == corners
        builder.locator("#reopen-stage").click()
        stage_from_builder = workspace_view(page, 2)
        expect(stage_from_builder.locator("#quick-design")).to_have_value(
            project_id := initial.value.request.post_data_json["id"]
        )
        stage_from_builder.locator("#stock-stage").click()
        expect(stage_from_builder.locator("#stock-preview path")).to_have_attribute(
            "d", geometry["path"]
        )
        page.go_back()
        expect(workspace_view(page, 1).locator("#stage-reference-heading")).to_be_visible()
        page.go_back()
        expect(find("#stock-dialog")).to_be_visible()
        find("#stock-close").click()

        results = downloaded_json(page, "#download-results")
        selected = next(
            option for option in results["candidates"] if option["id"] == results["selected"]
        )
        assert selected["slottedPlate"]["variant"] == variant
        assert selected["slottedPlate"]["optimization"]["objective"] == "rotation"
        assert selected["slottedPlate"]["kerf"] == 0.3
        assert selected["slottedPlateCheck"]["plate"]["neck_stress"] > 0
        project = downloaded_json(page, "#save-button")
        assert project["slottedPlate"]["variant"] == variant
        assert project["slottedPlate"]["id"] == project_id

        find("#stock-stage").click()
        expect(radios.nth(1)).to_be_checked()
        expect(find("#stock-kerf")).to_have_value("0.3")
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        find("#stock-close").click()
        with page.expect_response("**/api/stage/stock"):
            find("#load-file").set_input_files(
                {
                    "name": "optimized-stage.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(project).encode(),
                }
            )
        find("#stock-stage").click()
        expect(find("#stock-options")).to_be_hidden()
        expect(find("#stock-kerf")).to_have_value("0.3")
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        expect(find("#stock-check")).to_be_enabled()
        with page.expect_response("**/api/stage/stock/check") as solve:
            find("#stock-check").click()
        assert solve.value.request.post_data_json["variant"] == variant
        expect(find("#stock-results")).to_contain_text("Standard slotted")
        assert not errors, errors
        print("Slot search, cancellation, variant selection, exports, handoff and restore passed")
        browser.close()


if __name__ == "__main__":
    main()
