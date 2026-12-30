"""Round-trip linked stage edits across two separate Chrome launches."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view

BASE = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")


def save(page, editor, path):
    with page.expect_download() as downloaded:
        editor.locator("#project-save").click(timeout=10000)
    downloaded.value.save_as(path)
    return json.loads(path.read_text())


def main():
    errors = []
    expect.set_options(timeout=60000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "rail.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1480, "height": 990})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        browser, page = launch("/stage?example=marginRail")
        expect(page.locator("#stock-fill")).to_contain_text("0.21 mm")
        page.locator("#stock-project").click()
        page.locator("#project-name").fill("Rail study")
        page.locator("#project-close").click()
        page.locator("#stock-edit").click()
        editor = workspace_view(page, 1)
        find = editor.locator
        expect(find("#stage-reference-heading")).to_have_text("Editable stage approximation")
        find("#project-open").click()
        expect(find("#project-name")).to_have_value("Rail study")
        original = save(page, editor, path)
        stage, builder = [d["data"] for d in original["designs"]]
        geometry = next(
            a["stock"]["geometry"] for a in stage["analyses"] if a["id"] == stage["selected"]
        )
        reference = builder["reference"]
        assert geometry["contour_mm"]["holes"] and len(geometry["stacks"]) == 2
        for key in ("contour_mm", "path", "stacks"):
            assert reference[key] == geometry[key]
        group = next(group for group in reference["coupled"] if len(group) > 1)
        find("#project-map .ft-hit").nth(2).click()
        find("#project-gauge").select_option(group[0])
        expect(find("#project-map .project-highlight")).to_have_count(len(group))
        if os.environ.get("WORKSPACE_SCREENS"):
            page.screenshot(path=Path(os.environ["WORKSPACE_SCREENS"]) / "project.png")
        width = float(find("#project-width").input_value())
        new_width = round(width + 0.005, 6)
        find("#project-width").fill(str(new_width))
        find("#project-apply-width").click()
        edited = save(page, editor, path)["designs"][1]["data"]
        assert edited["source"]["composition"] == builder["composition"]
        assert edited["composition"]["anchors"] == builder["composition"]["anchors"]
        for module in edited["composition"]["modules"]:
            if module["instance_id"] in group:
                assert module["parameters"]["thickness_mm"] == new_width
        print("Checking", group, width, new_width)
        with page.expect_response("**/api/builder/project-check", timeout=300000) as solve:
            find("#project-check").click()
        assert solve.value.ok, solve.value.text()
        result = solve.value.json()
        assert result["model"] == "Slotted plate"
        assert result["before"]["rotation"] != result["after"]["rotation"]
        print("Stiffness", result["before"]["rotation"], result["after"]["rotation"])
        expect(find("#project-report table")).to_be_visible()
        find("#project-width").fill(str(round(new_width + 0.002, 6)))
        find("#project-apply-width").click()
        expect(find("#project-report")).to_contain_text("Historical")
        expect(find("#project-report table")).to_have_count(0)
        find("#project-close").click()
        find(".workspace-nav [href='/studio']").click()
        points = workspace_view(page, 2)
        points.locator("#constraints [name=ratio]").fill("17")
        points.locator(".workspace-nav [href='/builder']").click()
        find("#project-open").click()
        saved = save(page, editor, path)
        assert saved["active"] == 1 and len(saved["designs"]) == 3
        assert saved["designs"][1]["comparison"]["after"] == result["after"]
        assert saved["designs"][1]["comparison"]["composition"] == edited["composition"]
        browser.close()
        print("Restarting Chrome")
        browser, page = launch("/studio")
        page.locator("#constraints [name=ratio]").fill("13")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        editor = workspace_view(page, 2)
        find = editor.locator
        expect(find("#stage-reference-heading")).to_have_text("Editable stage approximation")
        find("#project-open").click()
        expect(find("#project-report")).to_contain_text("Historical")
        expect(find("#project-report table")).to_have_count(0)
        reopened = save(page, editor, path)
        current = reopened["designs"][1]["data"]
        for key in ("composition", "source", "settings", "reference"):
            assert current[key] == saved["designs"][1]["data"][key], key
        with page.expect_response("**/api/builder/project-check", timeout=300000) as solve:
            find("#project-check").click()
        assert solve.value.ok, solve.value.text()
        second = solve.value.json()
        assert second["before"] == result["before"]
        assert second["after"]["rotation"] != result["after"]["rotation"]
        expect(find("#project-report table")).to_be_visible()
        find("#project-close").click()
        find(".workspace-nav [href='/stage']").click()
        stage_view = workspace_view(page, 1)
        expect(stage_view.locator("#quick-design")).to_have_value(stage["selected"])
        expect(stage_view.locator("#stock-fill")).to_contain_text("0.21 mm")
        stage_view.locator("#stock-project").click()
        rebuilt = save(page, stage_view, path)["designs"][0]["data"]
        assert rebuilt["evaluated"] == stage["evaluated"]
        assert rebuilt["draft"] == stage["draft"]
        assert any(a["stock"] and a["stock"]["geometry"] == geometry for a in rebuilt["analyses"])
        stage_view.locator("#project-close").click()
        stage_view.locator("#stock-close").click()
        stage_view.locator(".workspace-nav [href='/studio']").click()
        points = workspace_view(page, 3)
        expect(points.locator("#constraints [name=ratio]")).to_have_value("17")
        points.locator("#project-open").click()
        points.locator("#project-switch").select_option(value="0")
        expect(page.locator("#constraints [name=ratio]")).to_have_value("13")
        assert not errors, errors
        print(
            "Restored geometry, actuator seats, settings, original and edits across three editors."
        )
        browser.close()


if __name__ == "__main__":
    main()
