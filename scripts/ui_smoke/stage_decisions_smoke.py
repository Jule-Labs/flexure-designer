"""Reopen the saved 3× finalist, check contact margins and perturb finished widths."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    expect.set_options(timeout=300_000)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 990})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_default_timeout(300_000)
        find = page.locator
        page.goto(base + "/stage?example=marginRail")
        expect(find("#stock-scope")).to_have_value("explore")
        expect(find("#stock-fill")).to_contain_text("0.21 mm")
        expect(find("#stock-layout-name")).to_contain_text("one guide row")
        with page.expect_response("**/api/stage/stock/check") as solve:
            find("#stock-check").click()
        result = solve.value.json()
        assert result["converged"] and not result["failed"] and not result["unresolved"]
        assert 6750 < result["plate"]["rotation"] < 6900
        expect(find("#stock-clearance")).to_contain_text("33 linear positions")
        expect(find("#stock-results")).to_contain_text("Standard slotted")
        find("#stock-preload").fill("10")
        expect(find("#stock-compression")).to_contain_text("Contact may be lost")
        find("#stock-preload").fill("20")
        expect(find("#stock-compression")).not_to_contain_text("Contact may be lost")
        find("#stock-sensitivity summary").click()
        with page.expect_response("**/api/stage/stock/sensitivity") as tolerance:
            find("#stock-test-width").click()
        for case in tolerance.value.json()["cases"]:
            checked = case["check"]
            assert checked["converged"] and not checked["failed"] and not checked["unresolved"]
        expect(find("#stock-width-results")).to_contain_text("travel")
        for top, below in (
            ("#stock-preview", "#stock-original"),
            ("#stock-results", "#stock-sensitivity"),
        ):
            bounds = find(top).bounding_box()
            assert bounds["y"] + bounds["height"] <= find(below).bounding_box()["y"] + 1
        find("#stock-width-results").scroll_into_view_if_needed()
        page.screenshot(path="/tmp/stage-allowance.png")
        find("#stock-close").click()
        find("#stage-form [name=preset]").select_option("loadedPair")
        expect(find("#stage-form [name=payload_n]")).to_have_value("0.1")
        expect(find("#stage-form [name=max_seat_rotation]")).to_have_value("0.1")
        assert not errors, errors
        print("Saved plate, preload preview, width study and load preset passed")
        browser.close()


if __name__ == "__main__":
    main()
