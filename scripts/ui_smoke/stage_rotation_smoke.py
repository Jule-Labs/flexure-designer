"""Exercise a matched direction comparison and a round trip through Freeform."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    screenshots = os.environ.get("WORKSPACE_SCREENS")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1480, "height": 990})
        context.set_default_timeout(145000)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        stage = context.new_page()
        stage.goto(base + "/stage?example=railStiffness")
        expect(stage.locator("[name=crank_direction]")).to_have_value("auto")
        expect(stage.locator("#stage-form [name=min_rotation]")).to_have_value("1500")
        with stage.expect_response("**/api/stage/search") as search:
            stage.locator("#generate-button").click()
        winner = search.value.json()["candidates"][0]
        assert winner["architecture"]["direction"] == "outward"
        assert not winner["failed"]
        expect(stage.locator(".stage-rail-link")).to_have_count(2)
        expect(stage.locator("#quick-design")).to_have_value(winner["id"])
        if screenshots:
            stage.screenshot(path=Path(screenshots) / "stage-rotation.png")
        stage.get_by_role("button", name="View inward drive").click()
        expect(stage.locator("#quick-design")).to_have_value(winner["compare_id"])
        stage.get_by_role("button", name="View outward drive").click()
        stage.locator("#trace-stage").click()
        freeform = workspace_view(stage, 1)
        expect(freeform.locator("#stage-underlay path")).to_have_attribute("d", winner["path"])
        expect(freeform.locator("#stage-underlay polygon")).to_have_count(2)
        expect(freeform.locator("#env-width-input")).to_have_value("130")
        expect(freeform.locator("#env-height-input")).to_have_value("60")
        expect(freeform.locator("#empty-state-overlay")).to_be_hidden()
        if screenshots:
            stage.screenshot(path=Path(screenshots) / "freeform-reference.png")
        freeform.locator("#show-reference").uncheck()
        expect(freeform.locator("#stage-underlay")).to_have_count(0)
        freeform.locator("#show-reference").check()
        expect(freeform.locator("#stage-underlay path")).to_be_visible()
        freeform.locator("#reopen-stage").click()
        restored = workspace_view(stage, 2)
        expect(restored.locator("#quick-design")).to_have_value(winner["id"], timeout=30000)
        stage.go_back()
        expect(workspace_view(stage, 1).locator("#stage-underlay path")).to_be_visible()
        freeform.locator("#prims-dd-btn").click()
        freeform.locator(".dd-prim-item").first.click()
        expect(freeform.locator("#stage-underlay path")).to_have_attribute("d", winner["path"])
        with stage.expect_download() as downloaded:
            freeform.locator("#comp-save-btn").click()
        composition = json.loads(downloaded.value.path().read_text())
        assert composition["modules"]
        assert winner["path"] not in json.dumps(composition)
        assert composition["envelope"]["width_mm"] == 130
        freeform.locator("#remove-reference").click()
        expect(freeform.locator("#empty-state-overlay")).to_be_hidden()
        expect(freeform.locator("#stage-underlay")).to_have_count(0)
        stage.go_back()
        expect(stage.locator("#quick-design")).to_have_value(winner["id"])
        with stage.expect_response("**/api/stage/check") as crosscheck:
            stage.locator("#crosscheck-button").click()
        checked = crosscheck.value.json()
        assert checked["converged"] and not checked["failed"]
        assert checked["plate"]["rotation"] >= 1500
        print("Verified", winner["name"], checked["plate"]["rotation"])
        for width in (390, 1024):
            stage.set_viewport_size({"width": width, "height": 844})
            assert stage.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
