"""Open designs whose ids hold markup in a headless browser (issue #94).

Needs a running server, see CONTRIBUTING.md. BROWSER_CHANNEL="" uses Playwright's own Chromium.
"""

import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
CHANNEL = os.environ.get("BROWSER_CHANNEL", "chrome") or None
MARKUP = "<img src=x onerror=window.pwned=1>"
QUOTES = "a'); window.pwned=1; ('\"><img src=x onerror=window.pwned=1>"

ISSUE_FILE = {"modules": [], "anchors": [{"id": MARKUP, "role": "mount", "x_mm": 0, "y_mm": 0}]}
PLAIN = {
    "envelope": {"width_mm": 120, "height_mm": 100},
    "modules": [{
        "instance_id": "body", "module_id": "rigid_island", "x_mm": 60, "y_mm": 50,
        "parameters": {"width_mm": 30, "height_mm": 12},
        "extra_snap_points": [{"id": "user_1", "local_x_mm": 2, "local_y_mm": 6}],
    }],
    "anchors": [{"id": "in_1", "role": "input", "x_mm": 60, "y_mm": 50, "max_stroke_mm": 1},
                {"id": "mount_1", "role": "mount", "x_mm": 45, "y_mm": 50}],
    "groups": [],
}


def main():
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=CHANNEL, headless=True)
        page = browser.new_page(viewport={"width": 1360, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/builder")
        expect(page.locator("#toolbar-prim-group button")).not_to_have_count(0)
        path = Path(directory) / "design.json"

        def load(design):
            path.write_text(json.dumps(design))
            page.locator("#comp-load-input").set_input_files(path)

        def clean():
            page.wait_for_timeout(300)
            assert page.evaluate("window.pwned === undefined"), "a script from the design ran"
            assert page.locator("img[src=x]").count() == 0, "markup from the design is in the page"

        # 1. The file from the issue, and markup in the other ids: refused, nothing is drawn.
        load(ISSUE_FILE)
        expect(page.locator("#export-toast")).to_contain_text("anchor id")
        clean()
        for target in ("instance_id", "snap"):
            bad = deepcopy(PLAIN)
            if target == "snap":
                bad["modules"][0]["extra_snap_points"][0]["id"] = QUOTES
            else:
                bad["modules"][0][target] = QUOTES
            load(bad)
            expect(page.locator("#export-toast")).to_contain_text("is not allowed")
            clean()
        assert page.evaluate("state.composition.modules.length") == 0

        # 2. The same markup past the import check: the page still shows it as text.
        bad = deepcopy(PLAIN)
        bad["modules"][0]["instance_id"] = QUOTES
        bad["modules"][0]["extra_snap_points"][0]["id"] = QUOTES
        for anchor in bad["anchors"]:
            anchor["id"] = anchor["role"] + QUOTES
        page.evaluate("comp => _loadCompositionIntoState(comp, {deferChecks: true})", bad)
        page.evaluate("id => openModuleDialog(id)", QUOTES)
        expect(page.locator(".mod-dialog-header .mdh-title").last).to_have_text(QUOTES)
        clean()

        # 3. The controls of a design with plain ids still work after leaving inline handlers.
        page.evaluate("id => closeModuleDialog(id)", QUOTES)
        load(PLAIN)
        expect(page.locator("#export-toast")).to_contain_text("Loaded design.json")
        page.evaluate("openModuleDialog('body')")
        dialog = page.locator(".mod-dialog-body")

        def module(expression):
            return page.evaluate(f"state.composition.modules[0]?.{expression}")

        dialog.locator("[data-rotate='90']").click()
        assert module("rotation_deg") == 90
        dialog.locator("#rot-num-body").fill("30")
        assert module("rotation_deg") == 30
        dialog.locator("#rot-range-body").fill("45")
        assert module("rotation_deg") == 45
        dialog.locator("#param-num-body-width_mm").fill("25")
        assert module("parameters.width_mm") == 25
        dialog.locator("#param-range-body-height_mm").focus()
        page.keyboard.press("ArrowRight")
        assert module("parameters.height_mm") != 12
        dialog.locator(".label-row input").fill("Moving body")
        expect(page.locator(".mod-dialog-header .mdh-title").last).to_have_text("Moving body")
        dialog.locator("[data-axis=local_x_mm]").fill("4")
        dialog.locator("[data-axis=local_x_mm]").blur()
        assert module("extra_snap_points[0].local_x_mm") == 4
        page.locator(".mod-dialog-body .remove-sp").click()
        assert module("extra_snap_points.length") == 0
        assert not errors, errors
        browser.close()
    print("Markup in design ids stays inert, and the module controls work.")


if __name__ == "__main__":
    main()
