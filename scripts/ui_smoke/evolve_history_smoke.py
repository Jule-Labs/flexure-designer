"""Inspect a discarded guide and its ancestors without leaving the generation."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=120000)
        menu = page.locator("#ev-trials")
        history = page.locator("#ev-lineage")
        path = history.locator("button")
        menu.select_option("11")
        history.locator("summary").click()
        expect(path).to_have_count(3)
        expect(path.first).to_contain_text("G0")
        expect(path.nth(1)).to_contain_text("G1 · Direct #6")
        expect(path.last).to_contain_text("G2 · Compound #11")
        expect(path.last).to_contain_text(" N")
        expect(path.last).to_contain_text("promising")
        expect(path.nth(1)).to_contain_text("missed stress, out-of-plane stiffness ratio")
        cards = page.locator("#ev-grid button")
        before = cards.all_text_contents()
        path.nth(1).click()
        expect(menu).to_have_value("6")
        expect(path.nth(1)).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#ev-name")).to_have_text("Direct #6")
        expect(page.locator("#ev-history button").last).to_have_attribute("aria-pressed", "true")
        path.first.click()
        path.last.click()
        expect(menu).to_have_value("11")
        assert cards.all_text_contents() == before
        if os.getenv("EVOLVE_SCREENSHOT"):
            history.screenshot(path=os.environ["EVOLVE_SCREENSHOT"])
        path.nth(1).click()
        page.locator("#ev-branch").click()
        expect(page.locator("#ev-back")).to_be_visible(timeout=60000)
        menu.select_option("0")
        expect(history).to_be_hidden()
        page.locator("#ev-back").click()
        expect(menu).to_have_value("6")
        expect(path.last).to_contain_text("Compound #11")
        path.last.click()
        expect(menu).to_have_value("11")
        menu.select_option("0")
        expect(history).to_be_hidden()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
