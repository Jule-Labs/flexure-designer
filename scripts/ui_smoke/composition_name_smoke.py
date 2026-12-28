"""Check visible and downloaded names after switching Freeform designs."""

import json
import os
import re

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.goto(os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/builder")
        name = page.locator("#comp-name-input")

        def check_saved(label):
            expect(name).to_have_value(label)
            with page.expect_download() as save:
                page.locator("#comp-save-btn").click()
            file = save.value
            assert json.loads(file.path().read_text())["label"] == label
            assert (
                file.suggested_filename
                == re.sub(r"[^A-Za-z0-9_-]+", "_", label) + "_composition.json"
            )

        name.fill("Old design")
        card = page.locator(".example-gallery-card").filter(has_text="Flexure pivot").first
        title = card.locator(".egc-name").inner_text()
        card.click()
        check_saved(title)
        select = page.locator("#example-select")
        for _ in range(2):
            name.fill("Manual edit")
            check_saved("Manual edit")
            select.select_option(label=title)
            check_saved(title)
            expect(select).to_have_value("")
        # The gallery title should win over an internal recipe label.
        title = "Serpentine folded-beam spring"
        select.select_option(label=title)
        check_saved(title)
        page.locator("#tab-generate").click()
        architecture = page.locator(".arch-card").first
        with page.expect_response("**/api/builder/build_architecture") as response:
            fallback = architecture.locator(".arch-name").inner_text()
            architecture.click()
        check_saved(response.value.json().get("label") or fallback)
        browser.close()


if __name__ == "__main__":
    main()
