"""Drive a linked piezo stage in Freeform and verify signed motion and save/restore."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    expect.set_options(timeout=30000)
    with sync_playwright() as pw, TemporaryDirectory() as work:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 990})
        errors, solves = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "response", lambda r: solves.append(r) if r.url.endswith("/piezo-preview") else None
        )
        page.goto(BASE + "/stage?example=marginRail")
        page.locator("#stock-edit").click(timeout=120000)
        builder = workspace_view(page, 1)
        find = builder.locator
        expect(find("#preview-provenance")).to_have_text("Linear piezo beam")
        slider = find("#input-slider")
        expect(slider).to_have_attribute("max", "0.02")
        expect(slider).to_have_attribute("min", "-0.02")
        expect(find("#piezo-stacks polygon")).to_have_count(2)
        rail = find('[data-instance-id^="stage_rail_"] polygon.module-body').first
        rest = rail.get_attribute("points")
        a, b = [stack.get_attribute("points") for stack in find("#piezo-stacks polygon").all()]
        slider.press("End")
        expect(rail).not_to_have_attribute("points", rest)
        expect(find("#piezo-stacks polygon").first).not_to_have_attribute("points", a)
        expect(find("#piezo-stacks polygon").last).not_to_have_attribute("points", b)
        full = rail.get_attribute("points")
        output = find("#stat-output").inner_text()
        assert float(output.split()[0]) > 0
        print("At full stroke", output, find("#piezo-reading").inner_text())
        if os.environ.get("WORKSPACE_SCREENS"):
            page.screenshot(path=Path(os.environ["WORKSPACE_SCREENS"]) / "piezo.png")
        slider.press("Home")
        expect(find("#stat-output")).to_have_text("-" + output)
        expect(rail).not_to_have_attribute("points", full)
        find("#stroke-reset-btn").click()
        expect(rail).to_have_attribute("points", rest)
        expect(find("#stat-output")).to_have_text("0.000000 mm")
        slider.press("ArrowRight")
        expect(find("#stat-output")).not_to_have_text("0.000000 mm")
        assert len(solves) == 1
        find("#project-open").click()
        path = Path(work) / "piezo.json"
        saved = save(page, builder, path)
        assert (
            abs(saved["designs"][1]["data"]["settings"]["analysis"]["inputStroke"] - 0.0002) < 1e-10
        )
        page.goto(BASE + "/builder")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        find = workspace_view(page, 2).locator
        expect(find("#preview-provenance")).to_have_text("Linear piezo beam")
        expect(find("#slider-readout")).to_have_text("+0.00020")
        expect(find("#stat-output")).not_to_have_text("0.000000 mm")
        find("#stroke-drive").select_option("freeform")
        expect(find("#input-slider")).to_have_attribute("max", "5")
        expect(find("#piezo-stacks")).to_have_count(0)
        find("#stroke-drive").select_option("piezo")
        expect(find("#piezo-stacks polygon")).to_have_count(2)
        find("#input-slider").press("End")
        expect(find("#stat-output")).to_have_text(output)
        page.goto(BASE + "/stage?example=piezo")
        page.locator("#generate-button").click()
        page.locator("#edit-stage").click(timeout=120000)
        find = workspace_view(page, 1).locator
        expect(find("#preview-provenance")).to_have_text("Linear piezo beam")
        expect(find("#piezo-stacks polygon")).to_have_count(1)
        find("#input-slider").press("End")
        expect(find("#stat-output")).not_to_have_text("0.000000 mm")
        print(
            "Single stack", find("#stat-output").inner_text(), find("#piezo-reading").inner_text()
        )
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
