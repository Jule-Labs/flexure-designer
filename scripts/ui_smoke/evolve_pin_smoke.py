"""Check an offline seed 17 gallery generated with --generations 3 --lock-ba."""

import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.goto(Path(sys.argv[1]).resolve().as_uri())
        first = page.locator('[title="Dimensions · G0 · #0 · compound"]')
        first.click()
        expect(page.locator("#reference")).to_contain_text("Dimensions · G0 · #0")
        other = page.locator('[title="Protected · G2 · #2 · direct"]')
        expect(other).to_have_text("Compare")
        other.click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        rows = dialog.locator("tr")
        expect(rows.nth(1).locator("td")).to_have_text(["promising", "failed", "—"])
        expect(rows.nth(2).locator("td")).to_have_text(["None", "stress", "—"])
        expect(rows.nth(3).locator("td")).to_have_text(["1.028", "4.070", "3.043"])
        expect(rows.filter(has_text="in_cA").locator("td")).to_have_text(["0.600", "—", "—"])
        page.keyboard.press("Escape")
        expect(first).to_have_text("Unpin")
        page.locator("#reference button").click()
        expect(other).to_have_text("Pin")
        other.click()
        page.reload()
        expect(page.locator("#reference")).to_be_hidden()
        expect(page.locator("a[download]")).to_have_count(9)
        browser.close()


if __name__ == "__main__":
    main()
