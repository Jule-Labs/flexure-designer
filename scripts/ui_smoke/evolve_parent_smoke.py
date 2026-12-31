"""Check parent-to-child width changes in the Evolve workspace."""

import os

from playwright.sync_api import expect, sync_playwright


def _changes(page):
    details = page.locator("#ev-origin details")
    expect(details.locator("summary")).to_have_text("Changes from parent")
    details.locator("summary").click()
    return details


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=120000)

        page.locator("#ev-trials").select_option("11")
        details = _changes(page)
        expect(details).to_contain_text("Direct → Compound")
        expect(details).to_contain_text("bA 0.6000 → 0.6210 mm")
        expect(details).to_contain_text("Added in_cA 0.6000 mm")
        expect(details).to_contain_text("Added in_cB 0.6000 mm")
        expect(details).to_contain_text("bB length 32 → 44 mm")
        expect(details).to_contain_text("bA length 32 → 44 mm")

        page.locator("#ev-origin button").click()
        expect(page.locator("#ev-name")).to_have_text("Direct #6")
        details = _changes(page)
        expect(details).to_contain_text("bB 0.6000 → 0.6165 mm")

        page.locator("#ev-trials").select_option("2")
        expect(page.locator("#ev-origin details")).to_have_count(0)

        page.locator("#ev-mode").select_option("structural")
        page.locator("#ev-seed").fill("0")
        page.locator("#ev-run").click()
        expect(page.locator("#ev-run")).to_be_visible(timeout=30000)
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=120000)
        page.locator("#ev-trials").select_option("9")
        details = _changes(page)
        expect(details).to_contain_text("Compound → Direct")
        expect(details).to_contain_text("bB length 44 → 32 mm")
        expect(details).to_contain_text("Removed in_cA")
        expect(details).to_contain_text("Removed in_cB")

        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
