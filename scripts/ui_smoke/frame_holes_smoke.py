"""Check automatic corner holes and recovery of a stale frame pattern in Freeform."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.goto(os.environ["STUDIO_BASE"] + "/builder")
        page.evaluate("""async () => {
            const response = await fetch("/api/builder/examples/parallel_guide");
            state.composition = await response.json();
            toggleExportMenu();
        }""")
        page.select_option("#fab-technique", "fdm")
        assert not page.evaluate("state.composition.mounting_holes")
        with page.expect_download(), page.expect_request("**/export/dxf?*") as original:
            page.evaluate("exportDxf()")
        holes = original.value.post_data_json["mounting_holes"]
        assert holes[2]["y_mm"] == 37
        page.evaluate("""() => {
            const stage = state.composition.modules.find(m => m.instance_id === 'moving_stage');
            stage.parameters.height_mm = 5;
        }""")
        with page.expect_download(), page.expect_request("**/export/dxf?*") as resized:
            page.evaluate("exportDxf()")
        assert resized.value.post_data_json["mounting_holes"][2]["y_mm"] == 34.5
        assert not page.evaluate("state.composition.mounting_holes")

        # A project saved by an earlier release may contain the old explicit pattern.
        page.evaluate(
            "holes => {state.composition.mounting_holes = holes; refreshFrameNote()}", holes
        )
        page.evaluate("exportDxf()")
        expect(page.locator("#export-toast")).to_contain_text("mh_2")
        expect(page.locator("#export-toast")).to_contain_text("Reset frame holes")
        if not page.locator("#export-menu").is_visible():
            page.locator("#export-menu-btn").click()
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#reset-frame-holes").click()
        with page.expect_download():
            page.evaluate("exportDxf()")
        page.evaluate("undo()")
        assert page.evaluate("state.composition.mounting_holes") == holes
        browser.close()


if __name__ == "__main__":
    main()
