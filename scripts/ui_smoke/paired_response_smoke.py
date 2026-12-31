"""Load a paired actuator in Freeform and exercise both linear drive modes."""

import math
import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder")
        entry = page.locator("#paired-open")
        expect(entry).to_be_hidden()
        page.locator("#comp-load-input").set_input_files("examples/paired-actuator.json")
        expect(entry).to_be_visible()
        original = page.evaluate("JSON.stringify(state.composition)")
        entry.click()
        panel = page.locator("#paired-response")
        calculate = panel.get_by_role("button", name="Calculate")
        calculate.click()
        expect(panel.locator("tbody td")).to_have_text(
            ["low", "-0.142222", "-0.05", "high", "0.142222", "0.05"]
        )
        expect(panel.locator("dd").last).to_have_text("0.5×")
        if os.getenv("PAIR_SCREENSHOT"):
            panel.screenshot(path=os.environ["PAIR_SCREENSHOT"])
        panel.locator("select").select_option("force_n")
        expect(panel.locator("table")).to_be_hidden()
        panel.locator("input").fill("-0.1")
        calculate.click()
        expect(panel.locator("table")).to_be_visible()
        cells = panel.locator("tbody td").all_text_contents()
        assert cells[0::3] == ["low", "high"]
        assert cells[1::3] == ["0.1", "-0.1"]
        assert math.isclose(float(cells[2]), 0.03515625, abs_tol=1e-7)
        assert math.isclose(float(cells[5]), -0.03515625, abs_tol=1e-7)
        panel.locator("input").fill("0")
        calculate.click()
        expect(panel.locator("[role=status]")).to_contain_text("nonzero")
        expect(panel.locator("table")).to_be_hidden()
        page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
        assert page.evaluate("JSON.stringify(state.composition)") == original
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
