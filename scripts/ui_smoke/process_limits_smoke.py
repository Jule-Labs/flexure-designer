"""Process limits in Freeform (issue #40), headless.

Start the server, then run
    uv run --with playwright python scripts/ui_smoke/process_limits_smoke.py [SCREENSHOT_DIR]
STUDIO_BASE selects another server. It uses Playwright's own Chromium; set STUDIO_CHANNEL=chrome
to use an installed Chrome.
"""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from workspace_view import wait_until, workspace_view

BASE = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
EXAMPLE = Path(__file__).resolve().parents[2] / "examples/printed-parallel-guide-petg.flexure.json"


def blade_design(thickness_mm):
    comp = json.loads(EXAMPLE.read_text(encoding="utf-8"))["designs"][0]["data"]["composition"]
    for anchor in comp["anchors"]:
        if anchor["role"] == "input":
            anchor["max_stroke_mm"] = 1.0
    for module in comp["modules"]:
        if module["module_id"] == "fixed_guided_blade":
            module["parameters"]["thickness_mm"] = thickness_mm
    return comp


def main():
    errors = []
    expect.set_options(timeout=60_000)
    with TemporaryDirectory() as directory, sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel=os.environ.get("STUDIO_CHANNEL"))
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def shot(name):
            if SHOTS:
                page.locator("#validation-card").scroll_into_view_if_needed()
                page.screenshot(path=Path(SHOTS) / f"{name}.png")

        page.goto(BASE + "/builder")
        wait_until(page,
            "typeof state !== 'undefined' && typeof freeformProject !== 'undefined'"
        )
        expect(page.locator("#plim-min_slot_mm")).to_have_value("0.35")
        page.evaluate("comp => { _loadCompositionIntoState(comp); }", blade_design(0.5))
        page.evaluate("""() => {
          document.getElementById("fab-technique").value = "slot_plate_fdm";
          return onTechniqueChange();
        }""")

        # Below the built-in limit: the mechanical badge stays, manufacturability fails with both numbers.
        card = page.locator("#validation-card")
        field = page.locator("#plim-min_feature_mm")
        expect(card).to_contain_text("VERIFIED")
        expect(card).to_contain_text("✕ below the limits")
        expect(card).to_contain_text("flexure 0.5 mm, minimum 0.8 mm")
        expect(page.locator("#plim-process")).to_have_text("FDM")
        expect(page.locator("#plim-reset")).to_be_hidden()
        shot("below-limits")

        # Simulation continues on the shape as drawn, and export works with a warning.
        page.evaluate("runPlateRatio()")
        expect(card).to_contain_text("(solved as drawn)", timeout=120_000)
        shot("plate-as-drawn")
        with page.expect_download():
            page.evaluate("exportDxf()")
        toast = page.locator("#export-toast")
        expect(toast).to_contain_text("Exported with a warning")
        expect(toast).to_contain_text("0.5 mm")
        shot("export-warning")

        # The user's own limit.
        field.fill("0.45")
        field.press("Tab")
        expect(card).to_contain_text("✓ manufacturing-ready")
        expect(page.locator("#plim-reset")).to_be_visible()
        shot("own-limits")
        field.fill("0")
        field.press("Tab")
        expect(field).to_have_value("0.45")

        # The limits travel with the project file; reset returns this view to the built-in value.
        path = Path(directory) / "limits.flexure.json"
        page.locator("#project-open").click()
        with page.expect_download() as downloaded:
            page.locator("#project-save").click()
        downloaded.value.save_as(path)
        page.locator("#project-close").click()
        page.locator("#plim-reset").click()
        expect(field).to_have_value("0.8")
        expect(card).to_contain_text("✕ below the limits")
        page.locator("#project-file").set_input_files(path)
        reopened = workspace_view(page, 1)
        expect(reopened.locator("#plim-min_feature_mm")).to_have_value("0.45")
        expect(reopened.locator("#validation-card")).to_contain_text("✓ manufacturing-ready")
        assert not errors, errors
        browser.close()
    print("process limits smoke: passed")


if __name__ == "__main__":
    main()
