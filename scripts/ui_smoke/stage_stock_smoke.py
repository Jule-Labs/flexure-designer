"""Generate and inspect a slotted stage, compare plates and download contours."""

import os

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1480, "height": 990})
        context.set_default_timeout(120000)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/stage?example=railStiffness")
        find = page.locator
        with page.expect_response("**/api/stage/search") as search:
            find("#generate-button").click()
        winner = search.value.json()["candidates"][0]
        with page.expect_response("**/api/stage/stock") as preview:
            find("#stock-stage").click()
        geometry = preview.value.json()
        assert geometry["drawing"]["eligible"], geometry
        expect(find("#stock-preview path")).to_have_attribute("d", geometry["path"])
        find("#stock-original").check()
        expect(find("#stock-preview path")).to_have_attribute("d", winner["path"])
        find("#stock-original").uncheck()
        find("#stock-kerf").fill("1")
        expect(find("#stock-screen")).to_contain_text("Check kerf")
        expect(find("#stock-svg")).to_be_disabled()
        find("#stock-kerf").fill("0.25")
        expect(find("#stock-dxf")).to_be_enabled()
        for fmt in ("svg", "dxf"):
            with page.expect_download() as downloaded:
                find("#stock-" + fmt).click()
            data = downloaded.value.path().read_bytes()
            assert (b"LWPOLYLINE" if fmt == "dxf" else b"<path") in data
        with page.expect_response("**/api/stage/stock/check") as solve:
            find("#stock-check").click()
        answer = solve.value.json()
        assert answer["converged"] and not answer["failed"]
        print("Travel and stiffness", answer["plate"]["travel_mm"], answer["plate"]["rotation"])
        expect(find("#stock-check")).to_be_hidden(timeout=120000)
        expect(find("#stock-results")).to_contain_text("Original · Within")
        expect(find("#stock-status")).to_contain_text("Within checked")
        page.screenshot(path="/tmp/stage-stock-desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#stock-dialog").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.screenshot(path="/tmp/stage-stock-mobile.png")
        find("#stock-edit").click()
        builder = workspace_view(page, 1)
        expect(builder.locator("#stage-reference-heading")).to_have_text(
            "Editable stage approximation"
        )
        builder.locator("#show-reference").check()
        expect(builder.locator("#stage-underlay path")).to_have_attribute("d", geometry["path"])
        page.go_back()
        expect(find("#stock-dialog")).to_be_visible()
        find("#stock-close").click()
        expect(find("#stock-dialog")).to_be_hidden()
        assert not errors, errors
        print("Stock comparison, downloads, mobile and primitive handoff passed")
        browser.close()


if __name__ == "__main__":
    main()
