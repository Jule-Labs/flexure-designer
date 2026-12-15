"""Verify that a generated stage becomes editable, saveable Freeform geometry."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1480, "height": 990})
        context.set_default_timeout(30000)
        context.on("weberror", lambda error: errors.append(str(error.error)))
        stage = context.new_page()
        stage.goto(base + "/stage?example=railStiffness")
        with stage.expect_response("**/api/stage/search", timeout=120000) as search:
            stage.locator("#generate-button").click()
        assert search.value.ok, search.value.text()
        winner = search.value.json()["candidates"][0]
        expect(stage.locator("#quick-design")).to_have_value(winner["id"])

        stage.locator("#edit-stage").click()
        builder = workspace_view(stage, 1)
        assert len(context.pages) == 1
        find = builder.locator
        expect(find("#stage-reference-heading")).to_have_text("Editable stage approximation")
        expect(find("#stage-edit-hint")).to_contain_text("stroke along the X or Y axis")
        expect(find("#stage-edit-hint")).to_contain_text("independently")
        expect(find("#show-reference")).not_to_be_checked()
        expect(find("#stage-underlay")).to_have_count(0)
        expect(find("#empty-state-overlay")).to_be_hidden()
        expect(find("#connect-guide")).to_be_hidden()
        find("#show-reference").check()
        expect(find("#stage-underlay path")).to_have_attribute("d", winner["path"])
        expect(find("#stage-underlay polygon")).to_have_count(2)
        find("#show-reference").uncheck()
        expect(find("#stage-underlay")).to_have_count(0)

        def save():
            with stage.expect_download() as downloaded:
                find("#comp-save-btn").click()
            path = Path(downloaded.value.path())
            return path, json.loads(path.read_text())

        _, before = save()
        assert before["envelope"] == {"width_mm": 130, "height_mm": 60}
        blade = next(
            module for module in before["modules"] if module["module_id"] == "fixed_guided_blade"
        )
        instance = blade["instance_id"]
        row = find(f'[data-tree-id="{instance}"]')
        selector = f'[data-instance-id="{instance}"] .module-body'
        body = find(selector).first
        expect(body).to_be_visible(timeout=30000)
        initial_outline = body.get_attribute("points")
        row.press("Enter")
        dialog = find(f'[id="mod-dlg-{instance}"]')
        length = dialog.locator(f'[id="param-num-{instance}-length_mm"]')
        expect(length).to_be_visible()
        slider = dialog.locator(f'[id="param-range-{instance}-length_mm"]')
        original_length = blade["parameters"]["length_mm"]
        assert float(slider.get_attribute("min")) <= original_length
        assert float(slider.get_attribute("max")) >= original_length
        new_length = round(original_length + 0.4, 3)
        length.fill(str(new_length))
        expect(body).not_to_have_attribute("points", initial_outline, timeout=30000)
        expect(body).to_be_visible(timeout=30000)
        dialog.get_by_role("button", name="Close dialog").click()
        expect(find("#stat-status")).to_have_text("Piezo preview unavailable", timeout=30000)
        expect(find("#stat-output")).to_have_text("—")
        expect(find("#piezo-stacks")).to_have_count(0)
        composition_name = "Edited stage"
        find("#comp-name-input").fill(composition_name)
        path, after = save()
        edited = next(module for module in after["modules"] if module["instance_id"] == instance)
        assert edited["parameters"]["length_mm"] == new_length
        assert len(after["modules"]) == len(before["modules"])
        assert after["label"] == composition_name
        assert winner["path"] not in json.dumps(after)
        assert "project" not in after

        find("#reopen-stage").click()
        restored = workspace_view(stage, 2)
        expect(restored.locator("#quick-design")).to_have_value(winner["id"], timeout=30000)
        stage.go_back()
        expect(workspace_view(stage, 1).locator("#comp-name-input")).to_have_value(composition_name)
        stage.go_back()
        expect(stage.locator("#quick-design")).to_have_value(winner["id"])
        stage.go_forward()
        expect(workspace_view(stage, 1).locator("#comp-name-input")).to_have_value(composition_name)
        stage.reload()
        find = stage.locator
        find("#comp-load-input").set_input_files(path)
        expect(find("#comp-name-input")).to_have_value(composition_name)
        expect(find("#stage-reference-panel")).to_be_hidden()
        expect(find("#stage-underlay")).to_have_count(0)
        expect(find(selector).first).to_be_visible(timeout=30000)
        find(f'[data-tree-id="{instance}"]').press("Enter")
        expect(find(f'[id="param-num-{instance}-length_mm"]')).to_have_value(f"{new_length:.3f}")
        assert not errors, errors
        print(f"Edited and reloaded {len(after['modules'])} primitives from {winner['name']}")


if __name__ == "__main__":
    main()
