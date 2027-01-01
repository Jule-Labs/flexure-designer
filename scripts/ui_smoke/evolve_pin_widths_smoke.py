"""Exercise pinned blade-width comparison in the live Evolve workspace.

Run against the local desktop server with STUDIO_BASE set to its origin.
"""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible(timeout=20000)
        expect(page.locator("#ev-run")).to_be_enabled(timeout=60000)
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=10000)

        def widths():
            labels = page.locator("#ev-widths label").all_inner_texts()
            return dict(label.split() for label in labels)

        trials = page.locator("#ev-trials")
        trials.select_option("0")
        expect(page.locator("#ev-name")).to_have_text("Compound #0")
        pinned = widths()
        page.locator("#ev-pin").click()
        expect(page.locator("#ev-pin-widths")).to_be_hidden()

        trials.select_option("6")
        expect(page.locator("#ev-name")).to_have_text("Direct #6")
        selected = widths()
        details = page.locator("#ev-pin-widths")
        expect(details).to_be_visible()
        details.locator("summary").click()
        expect(details).to_have_attribute("open", "")

        headers = details.locator("thead")
        expect(headers).to_contain_text("Selected")
        expect(headers).to_contain_text("Pinned")
        rows = details.locator("tbody tr")
        assert pinned.keys() - selected.keys()
        expect(rows).to_have_count(len(pinned.keys() | selected.keys()))
        for row in rows.all():
            key = row.locator("th").inner_text()
            expect(row.locator("td")).to_have_text([selected.get(key, "—"), pinned.get(key, "—")])

        # Lock one selected blade width and confirm its comparison cell reflects it.
        key = next(key for key in selected if key in pinned)
        page.locator("#ev-widths input").nth(list(selected).index(key)).check()
        shared = rows.filter(has=page.get_by_role("rowheader", name=key, exact=True))
        expect(shared.locator("td")).to_have_text([selected[key] + " locked", pinned[key]])

        page.locator("#ev-pin").click()
        expect(details).to_be_hidden()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
