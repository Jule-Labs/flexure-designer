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
        index = page.locator("#generations")
        last = index.locator("tbody tr").last
        expect(last.locator("td")).to_have_text([
            "0 direct · 4 compound · 4 promising",
            "0 direct · 4 compound · 4 promising",
            "2 direct · 2 compound · 2 promising",
        ])
        last.get_by_role("link").click()
        expect(page.locator("#generation-2")).to_be_in_viewport()
        page.get_by_role("link", name="Back to generation index").last.click()
        expect(index).to_be_in_viewport()
        expect(first).to_have_text("Unpin")
        # Trial 6 was born in G1 and retained in G2. Its parent was selected in G0.
        child = page.locator("#survivor-protected-2-6")
        child.get_by_role("link", name="from #2 · G0").click()
        parent = page.locator("#survivor-protected-0-2")
        expect(parent).to_be_in_viewport()
        expect(parent).to_be_focused()
        expect(first).to_have_text("Unpin")
        page.go_back()
        expect(child).to_be_visible()
        other = page.locator('[title="Protected · G2 · #2 · direct"]')
        expect(other).to_have_text("Compare")
        other.click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        rows = dialog.locator("tr")
        expect(rows.nth(1).locator("td")).to_have_text(["promising", "failed", "—"])
        expect(rows.nth(2).locator("td")).to_have_text(["None", "stress", "—"])
        expect(rows.nth(3).locator("td")).to_have_text(["1.028", "4.070", "3.043"])
        for label, values in [
            ("Absolute travel error (µm)", ["0.115", "0.988", "0.872"]),
            ("Output rotation (µrad)", ["2.095", "17.957", "15.862"]),
            ("Cross-axis stiffness ratio", ["4210.64", "2120.08", "-2090.56"]),
            ("Z stiffness ratio", ["1.207", "1.024", "-0.182"]),
        ]:
            expect(rows.filter(has_text=label).locator("td")).to_have_text(values)
        expect(rows.filter(has_text="in_cA").locator("td")).to_have_text(["0.600", "—", "—"])
        page.keyboard.press("Escape")
        expect(first).to_have_text("Unpin")
        page.locator("#reference button").click()
        expect(other).to_have_text("Pin")
        other.click()
        page.reload()
        expect(page.locator("#reference")).to_be_hidden()
        expect(page.locator("a[download]")).to_have_count(9)

        dimension_four = page.locator('[title^="Dimensions · G1 · #4 ·"]')
        dimension_eight = page.locator('[title^="Dimensions · G2 · #8 ·"]')
        dimension_four.click()
        dimension_eight.click()
        stress = page.get_by_role("dialog").locator("tr").filter(has_text="Stress (MPa)")
        expect(stress.locator("td")).to_have_text(["63.3", "63.3", "0.0"])
        browser.close()


if __name__ == "__main__":
    main()
