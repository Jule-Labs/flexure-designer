"""Check the aluminum example, saved brief, verification and export invalidation."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE
from workspace_view import workspace_view


def main():
    errors = []
    example = Path(__file__).resolve().parents[2] / "examples/guide-6061-laser.flexure.json"
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 940})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(BASE + "/studio?example=aluminum")
        expect(page.locator("#verify-button")).to_be_enabled(timeout=60000)
        expect(page.locator('[name="material_id"]')).to_have_value("Al6061T6")
        expect(page.locator('[name="process"]')).to_have_value("laser")
        expect(page.locator('[name="stock_depth_mm"]')).to_have_value("3")
        with page.expect_download() as download:
            page.locator("#save-button").click()
        saved = Path(directory) / "guide.json"
        download.value.save_as(saved)
        expected = json.loads(example.read_text())["spec"]
        expected.setdefault("coupler_mm", None)
        assert json.loads(saved.read_text())["spec"] == expected
        with page.expect_response("**/api/studio/restore") as restored:
            page.locator("#load-file").set_input_files(example)
        assert restored.value.ok
        expect(page.locator("#verify-button")).to_be_enabled(timeout=30000)
        page.locator("#verify-button").click()
        export = page.locator('[data-export="dxf"]')
        expect(export).to_be_enabled(timeout=270000)
        with page.expect_download() as drawing:
            export.click()
        assert drawing.value.suggested_filename.endswith(".dxf")
        page.locator('[name="process"]').select_option("wire_edm")
        assert not export.count() or not export.is_enabled()
        page.locator('[name="process"]').select_option("laser")
        with page.expect_response(
            re.compile(r"/api/builder/validate\?process=laser(?:&|$)"), timeout=60000
        ) as checked:
            page.get_by_role("button", name="Edit in Builder").click()
        builder = workspace_view(page, 1)
        expect(builder.locator("#fab-technique")).to_have_value("slot_plate_laser")
        assert checked.value.json()["manufacturability_gate"]["process"] == "laser"
        page.goto(BASE + "/studio?example=aluminum")
        page.locator("#point-interfaces").click()
        interface = workspace_view(page, 1)
        expect(interface.locator("dialog[open]")).to_contain_text(
            "6061-T6 aluminum · Laser cutting · 3 mm sheet"
        )
        page.goto(BASE + "/studio?example=aluminum")
        expect(page.locator("#verify-button")).to_be_enabled(timeout=60000)
        form = page.locator("#constraints")
        form.locator('[name="material_id"]').select_option("petg")
        form.locator('[name="process"]').select_option("fdm")
        stress = form.locator('[name="max_stress"]')
        expect(stress).to_have_value("138")
        expect(stress).to_have_attribute("max", "47")
        stress.fill("23")
        form.locator('[name="stroke"]').fill("0.1")
        with page.expect_response("**/api/studio/search", timeout=60000) as generated:
            page.locator("#optimize-button").click()
        stock = generated.value.json()["candidates"][0]["stock"]
        assert stock["material_id"] == "petg" and stock["floor_mm"] == 0.8
        page.get_by_role("button", name="Edit in Builder").click()
        builder = workspace_view(page, 1)
        expect(builder.locator("#fab-technique")).to_have_value("slot_plate_fdm")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
