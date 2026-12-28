"""Generate around constraints, transfer a design and restore saved positions."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from workspace_view import wait_until, workspace_view


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    with sync_playwright() as pw, TemporaryDirectory() as work:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/studio?example=folded10")
        page.locator("#absolute-details summary").click()
        page.locator("#constraints [name=max_rotation_deg]").fill("1")
        page.locator("#point-interfaces").click()
        sketch = workspace_view(page, 1)
        expect(sketch.locator("#interface-editor-ratio")).to_have_value("10")
        expect(sketch.locator("#interface-editor-point-mode")).to_have_value("fixed")
        assert sketch.evaluate("interfaceEditor.save().holes.length") == 4
        expect(sketch.locator("#interface-editor-max-rotation-deg")).to_have_value("1")
        sketch.locator("#interface-editor-run").click()
        expect(sketch.locator("#interface-editor-results")).to_contain_text(
            "Output rotation", timeout=20000
        )
        page.go_back()
        expect(page.locator("#constraints [name=max_rotation_deg]")).to_have_value("1")
        page.goto(base + "/builder#interfaces")
        editor = page.locator("#interface-editor-dialog")
        expect(editor).to_be_visible()
        page.locator("#interface-editor-select-a").click()
        page.locator("#interface-editor-point-mode").select_option("bounded")
        page.locator("#interface-editor-point-dx").fill("3")
        page.locator("#interface-editor-add-keepout").click()
        for key, value in zip(("x", "y", "width", "height"), ("2", "2", "4", "4"), strict=True):
            page.locator("#interface-editor-keepout-" + key).fill(value)
        page.locator("#interface-editor-run").click()
        expect(page.locator("#interface-editor-open-result")).to_be_visible(timeout=20000)
        page.screenshot(path="/tmp/interfaces.png")
        page.locator("#interface-editor-open-result").click()
        design = workspace_view(page, 1)
        wait_until(design,
            "location.hash === '' && typeof state !== 'undefined' && "
            "state.composition.modules.length > 0"
        )
        design.locator("#comp-tune-btn").click()
        expect(design.locator("#freeform-tune-ratio")).to_have_value("15")
        expect(design.locator("#freeform-tune-stroke")).to_have_value("1")
        assert design.evaluate("freeformTune.save().keepouts.length") == 1
        page.keyboard.press("Escape")
        with page.expect_download() as save:
            design.locator("#comp-save-btn").click()
        doc = Path(work) / "design.json"
        save.value.save_as(doc)
        page.go_back()
        expect(editor).to_be_visible()
        page.go_forward()
        expect(workspace_view(page, 1).locator("#comp-tune-btn")).to_be_visible()
        page.reload()
        design = page
        expect(design.locator("#interface-new")).to_be_visible()
        design.locator("#comp-load-input").set_input_files(doc)
        wait_until(design, "state.composition.modules.length > 0")
        design.locator("#interface-current").click()
        design.locator("#interface-editor-select-a").click()
        expect(design.locator("#interface-editor-point-mode")).to_have_value("bounded")
        expect(design.locator("#interface-editor-point-dx")).to_have_value("3")
        expect(design.locator("#interface-editor-select-keepout-0")).to_be_visible()
        print("Point generation, transfer and restore passed", errors)
        page.goto(base + "/stage?example=reducer")
        stage = page.locator("#stage-interface-dialog")
        expect(page.locator("#stage-interface-summary")).to_contain_text("Free")
        page.locator("#stage-interfaces").click()
        stage.locator('[value="fixed"]').check()
        expect(stage.locator("[name=stage-interface-placement]")).to_be_visible(timeout=20000)
        stage.locator("[name=stage-interface-x]").fill("54")
        stage.locator("[name=stage-interface-y]").fill("9")
        stage.get_by_role("button", name="Add by coordinates").click()
        rect = stage.locator(".stage-interface-keepout-fields")
        for key, value in zip(("x", "y", "width", "height"), ("7", "6", "1", "1"), strict=True):
            rect.locator("[name=stage-interface-" + key + "]").fill(value)
        page.screenshot(path="/tmp/interface-stage.png")
        stage.get_by_role("button", name="Apply and generate").click()
        wait_until(page,
            "candidate()?.contacts[0].x === 54 && candidate().contacts[0].y === 9"
        )
        with page.expect_download() as save:
            page.locator("#save-button").click()
        project = Path(work) / "stage.json"
        save.value.save_as(project)
        page.reload()
        expect(page.locator("#stage-interface-summary")).to_contain_text("Free")
        page.locator("#load-file").set_input_files(project)
        wait_until(page, "candidate()?.contacts[0].x === 54")
        expect(page.locator("#stage-interface-summary")).to_contain_text("1 keep-out")
        expect(page.locator(".stage-interface-overlay .stage-interface-keepout")).to_be_visible()
        print("External placement and restore passed", errors)
        page.goto(base + "/stage?example=railStiffness")
        expect(page.locator("#stage-interface-summary")).to_contain_text("Free")
        page.locator("#stage-interfaces").click()
        stage.locator('[value="bounded"]').check()
        option = stage.locator("[name=stage-interface-placement]")
        expect(option).to_contain_text("Outward", timeout=12000)
        option.select_option(label=option.locator("option", has_text="Outward").first.inner_text())
        for name, value in (("angle", "1"), ("dx", "1"), ("dy", "1")):
            stage.locator("[name=stage-interface-" + name + "]").fill(value)
        page.screenshot(path="/tmp/interface-pair.png")
        stage.get_by_role("button", name="Apply and generate").click()
        wait_until(page, "candidate()?.contacts.length === 2", timeout=60000)
        assert page.evaluate("state.result.candidates.every(c => c.name.includes('Outward'))")
        print("Outward pair passed")
        page.goto(base + "/stage?example=boundedInput")
        summary = page.locator("#stage-interface-summary")
        expect(summary).to_contain_text("Target X 69")
        page.locator("#generate-button").click()
        expect(summary).to_contain_text("Placed at X 61", timeout=60000)
        assert not errors, errors
        print("Bounded input cleared the keep-out")
        browser.close()


if __name__ == "__main__":
    main()
