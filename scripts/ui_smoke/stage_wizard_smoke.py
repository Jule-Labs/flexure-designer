"""Exercise the moving-stage setup wizard in Chrome."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/stage?example=reducer")
        wizard = page.get_by_role("dialog", name="New moving stage")
        sidebar = page.locator("#stage-form")
        next_step = wizard.get_by_role("button", name="Continue")
        expect(sidebar.locator("[name=width]")).to_have_value("130")
        page.get_by_role("button", name="New design").click()
        width = wizard.get_by_label("Plate width")
        width.fill("20")
        next_step.click()
        expect(width).to_be_focused()
        width.fill("35")
        wizard.get_by_label("Plate height").fill("35")
        next_step.click()
        next_step.click()
        expect(wizard.locator("#wizard-plan")).to_contain_text("72 mm")
        expect(next_step).to_be_disabled()
        wizard.get_by_role("button", name="Back").click()
        wizard.get_by_role("button", name="Back").click()
        wizard.get_by_label("Plate height").fill("60")
        width.fill("125")
        wizard.get_by_role("radio", name="Left").check()
        expect(wizard.locator("#wizard-edge-summary")).to_have_text("Left fixed · Right moving")
        next_step.click()
        wizard.get_by_role("radio", name="Two inclined piezo stacks").check()
        expect(wizard.get_by_label("Stack length")).to_have_value("30")
        expect(wizard.get_by_label("Stack width")).to_have_value("6")
        next_step.click()
        expect(wizard.get_by_label("Stack free stroke", exact=True)).to_have_value("20")
        expect(wizard.get_by_label("Wanted output travel", exact=True)).to_have_value("40")
        expect(wizard.locator("#wizard-ratio")).to_contain_text("2× amplification")
        expect(wizard.locator("#wizard-plan")).to_contain_text("paired piezo cranks")
        wizard.get_by_label("Stack free stroke unit").select_option("mm")
        expect(wizard.get_by_label("Stack free stroke", exact=True)).to_have_value("0.02")
        travel = wizard.get_by_label("Wanted output travel", exact=True)
        travel.fill("500")
        next_step.click()
        expect(travel).to_be_focused()
        travel.fill("50")
        wizard.get_by_role("button", name="Back").click()
        expect(wizard.get_by_role("radio", name="Two inclined piezo stacks")).to_be_checked()
        next_step.click()
        expect(wizard.get_by_label("Wanted output travel", exact=True)).to_have_value("50")
        expect(wizard.locator("#wizard-ratio")).to_contain_text("2.5× amplification")
        next_step.click()
        expect(wizard.locator("#wizard-review")).to_contain_text("20 µm in → 50 µm out · 2.5×")
        expect(wizard.locator("#wizard-review")).to_contain_text("Left fixed · Right moving")
        wizard.get_by_role("button", name="Cancel").click()
        expect(wizard).to_be_hidden()
        expect(sidebar.locator("[name=width]")).to_have_value("130")
        expect(sidebar.locator("[name=ratio]")).to_have_value("15")

        page.set_viewport_size({"width": 390, "height": 720})
        page.goto(base + "/stage?new=1")
        expect(wizard).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert wizard.evaluate("(dialog) => dialog.scrollWidth <= dialog.clientWidth")
        page.keyboard.press("Escape")
        expect(wizard).to_be_hidden()
        page.get_by_role("button", name="New design").click()
        expect(wizard.get_by_label("Plate width")).to_have_value("130")
        next_step.click()
        wizard.get_by_role("radio", name="Two inclined piezo stacks").check()
        next_step.click()
        next_step.click()
        wizard.get_by_role("button", name="Apply settings").click()
        expect(sidebar.locator("[name=stroke]")).to_have_value("0.02")
        expect(sidebar.locator("[name=ratio]")).to_have_value("2")
        expect(sidebar.locator("[name=family]")).to_have_value("inclined")
        expect(sidebar.locator("[name=pair_path]")).to_have_value("auto")
        expect(sidebar.locator("[name=max_stack_side]")).to_have_value("2")

        page.get_by_role("button", name="New design").click()
        expect(wizard).to_be_visible()
        next_step.click()
        wizard.get_by_role("radio", name="One piezo stack").check()
        expect(wizard.get_by_label("Stack length")).to_have_value("10")
        next_step.click()
        next_step.click()
        with page.expect_response("**/api/stage/search", timeout=120000) as search:
            wizard.get_by_role("button", name="Generate designs").click()
        response = search.value
        assert response.ok, response.text()
        assert response.json()["candidates"]
        spec = response.request.post_data_json
        assert spec["drive"] == "piezo" and spec["stroke"] == 0.02 and spec["ratio"] == 1
        assert spec["family"] == "auto" and spec["orientation"] == "standard"
        expect(wizard).to_be_hidden()
        expect(sidebar.locator("[name=motion_mode]")).to_have_value("direct")
        page.set_viewport_size({"width": 1440, "height": 920})
        page.get_by_role("button", name="New design").click()
        wizard.get_by_label("Plate height").fill("80")
        wizard.get_by_label("Thickness", exact=True).fill("12")
        next_step.click()
        next_step.click()
        wizard.get_by_label("Wanted output travel", exact=True).fill("50")
        next_step.click()
        expect(wizard.locator("#wizard-review")).to_contain_text("50 µm max. lateral motion")
        with page.expect_response("**/api/stage/search", timeout=120000) as search:
            wizard.get_by_role("button", name="Generate designs").click()
        result = search.value.json()["candidates"][0]
        assert not result["failed"] and result["beam"]["input_side_um"] < 50
        expect(page.locator("#stage-measurements")).to_contain_text("Drive point lateral motion")
        with page.expect_response("**/api/stage/stock", timeout=120000) as stock:
            page.locator("#stock-stage").click()
        assert stock.value.json()["drive"] == result["drive"]
        marker = page.locator("#stock-preview circle")
        assert float(marker.get_attribute("cx")) == result["drive"][0]
        assert float(marker.get_attribute("cy")) == -result["drive"][1]
        page.locator("#stock-check").click()
        expect(page.locator("#stock-results")).to_contain_text(
            "Drive point lateral motion", timeout=120000
        )
        page.goto(base + "/stage?example=inputSupport")
        expect(sidebar.locator("[name=ratio]")).to_have_value("20")
        expect(sidebar.locator("[name=depth]")).to_have_value("12")
        assert not errors, errors
        print("Verified stage setup, unit conversion, cancellation, mobile, apply, and generation")


if __name__ == "__main__":
    main()
