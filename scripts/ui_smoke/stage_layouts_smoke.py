"""Exercise the layout search and carry a competing layout through the stage tools."""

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
    scope = os.environ.get("STAGE_SCOPE", "layouts")
    assert scope in ("layouts", "explore")
    errors = []
    expect.set_options(timeout=600_000)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1480, "height": 990})
        context.set_default_timeout(600_000)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/stage?example=railStiffness")
        find = page.locator
        with page.expect_response("**/api/stage/search") as search:
            find("#generate-button").click()
        with page.expect_response("**/api/stage/stock") as initial:
            find("#stock-stage").click()
        design_id = initial.value.request.post_data_json["id"]
        source = next(item for item in search.value.json()["candidates"] if item["id"] == design_id)

        expect(find("#stock-scope")).to_have_value("profile")
        find("#stock-scope").select_option(scope)
        find("#stock-objective").select_option("force")
        expect(find("#stock-optimize")).to_have_text(
            "Explore layouts" if scope == "explore" else "Compare layouts"
        )
        find("#stock-optimize").click()
        expect(find("#stock-progress")).to_be_visible()
        find("#stock-stop").click()
        expect(find("#stock-search-status")).to_have_text("Search stopped.")
        with page.expect_response("**/api/stage/stock/optimize") as completed:
            find("#stock-optimize").click()
        assert completed.value.request.post_data_json["scope"] == scope
        expect(find("#stock-options")).to_be_visible()
        events = [json.loads(line) for line in completed.value.text().splitlines() if line.strip()]
        assert any("progress" in event for event in events)
        result = next(event["result"] for event in events if "result" in event)
        assert result["scope"] == scope and len(result["architectures"]) > 1
        expect(find("#stock-architectures")).to_be_visible()
        find("#stock-architectures summary").click()
        for architecture in result["architectures"]:
            entry = find("#stock-architectures-list li").filter(has_text=architecture["label"])
            expect(entry).to_contain_text(architecture["status"])
            if architecture["reason"]:
                expect(entry).to_contain_text(architecture["reason"])
        radios = find("#stock-option-list input")
        expect(radios).to_have_count(len(result["options"]))
        assert 3 <= len(result["options"]) <= 6, result["options"]
        winner = result["options"][result["recommended"]]
        control_plate = result["options"][result["control"]]["check"]["plate"]
        assert "folded guides" in winner["label"]
        assert winner["check"]["plate"]["force"] < control_plate["force"]
        expect(radios.nth(result["recommended"])).to_be_checked()
        expect(find("#stock-clearance")).to_contain_text("Sampled clearance")
        expect(find("#stock-limit")).to_have_value("25")
        expect(find("#stock-scenario")).to_contain_text("folded guides")
        plot = find("#stock-preview").bounding_box()
        assert plot["y"] + plot["height"] <= find("#stock-original").bounding_box()["y"] + 1
        find("#stock-limit").fill("15")
        page.screenshot(path="/tmp/stage-tradeoffs.png")
        expect(find("#stock-scenario")).to_contain_text("two guide rows")
        expect(find("#stock-scenario")).to_contain_text("Preview only")
        expect(radios.nth(result["recommended"])).to_be_checked()
        find("#stock-reset-limit").click()
        expect(find("#stock-scenario")).to_contain_text("folded guides")
        find("#stock-sensitivity summary").click()
        with page.expect_response("**/api/stage/stock/sensitivity") as tolerance:
            find("#stock-test-width").click()
        assert tolerance.value.ok
        assert len(tolerance.value.json()["cases"]) == 2
        expect(find("#stock-width-results")).to_contain_text("travel")
        page.screenshot(path="/tmp/stage-finalists.png")
        option_index, option = next(
            (index, option)
            for index, option in enumerate(result["options"])
            if index not in (0, result.get("control"))
            and option["eligible"]
            and option["variant"].get("layout")
        )
        expect(find("#stock-edit")).to_be_enabled()
        radios.first.check()
        expect(find("#stock-preview path")).to_have_attribute("d", initial.value.json()["path"])
        with page.expect_response("**/api/stage/stock") as preview:
            radios.nth(option_index).check()
        geometry = preview.value.json()
        variant = option["variant"]
        assert preview.value.request.post_data_json["variant"] == variant
        assert geometry["path"] != initial.value.json()["path"]
        expect(find("#stock-layout-name")).to_contain_text(geometry["layout_label"])
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        control = result.get("control")
        baseline = (
            "Current layout · optimized"
            if control is not None and result["options"][control]["check"]
            else "Standard slotted"
        )
        expect(find("#stock-results").get_by_role("columnheader", name=baseline)).to_be_visible()
        find("#stock-original").check()
        expect(find("#stock-preview path")).to_have_attribute("d", source["path"])
        find("#stock-original").uncheck()
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])

        for fmt, marker in (("svg", b"<path"), ("dxf", b"LWPOLYLINE")):
            with (
                page.expect_download() as downloaded,
                page.expect_request("**/api/stage/stock/" + fmt) as export,
            ):
                find("#stock-" + fmt).click()
            assert export.value.post_data_json["variant"] == variant
            assert marker in downloaded.value.path().read_bytes()

        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#stock-dialog").evaluate("el => el.scrollWidth <= el.clientWidth")
        with page.expect_request("**/api/stage/primitives") as edit:
            find("#stock-edit").click()
        assert edit.value.post_data_json["variant"] == variant
        builder = workspace_view(page, 1)
        expect(builder.locator("#stage-reference-name")).to_contain_text(geometry["layout_label"])
        builder.locator("#show-reference").check()
        expect(builder.locator("#stage-underlay path")).to_have_attribute("d", geometry["path"])
        stack_polygons = builder.locator("#stage-underlay polygon")
        expect(stack_polygons).to_have_count(len(geometry["stacks"]))
        for polygon, corners in zip(stack_polygons.all(), geometry["stacks"], strict=True):
            points = [
                [float(coordinate) for coordinate in point.split(",")]
                for point in polygon.get_attribute("points").split()
            ]
            assert points == corners
        page.go_back()
        expect(find("#stock-dialog")).to_be_visible()
        find("#stock-close").click()

        results = downloaded_json(page, "#download-results")
        selected = next(item for item in results["candidates"] if item["id"] == results["selected"])
        assert selected["slottedPlate"]["variant"] == variant
        assert selected["slottedPlate"]["optimization"]["scope"] == scope
        project = downloaded_json(page, "#save-button")
        assert project["slottedPlate"]["variant"] == variant
        with page.expect_request("**/api/stage/stock") as restore:
            find("#load-file").set_input_files(
                {
                    "name": "layout-stage.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(project).encode(),
                }
            )
        assert restore.value.post_data_json["variant"] == variant
        find("#stock-stage").click()
        expect(find("#stock-scope")).to_have_value(scope)
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        with page.expect_response("**/api/stage/stock/check") as solve:
            find("#stock-check").click()
        assert solve.value.request.post_data_json["variant"] == variant
        assert solve.value.ok, solve.value.text()
        expect(find("#stock-results")).to_contain_text("Standard slotted")
        assert not errors, errors
        print("Layout search, finalist comparison, exports, handoff and restore passed")
        browser.close()


if __name__ == "__main__":
    main()
