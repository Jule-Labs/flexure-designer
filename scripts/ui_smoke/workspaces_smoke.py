"""Check workspace navigation and layout with a running local app and Chrome.

STUDIO_BASE=http://127.0.0.1:8789 .venv/bin/python scripts/ui_smoke/workspaces_smoke.py
"""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from workspace_view import workspace_view

WORKSPACES = {
    "/studio": "Point design",
    "/stage": "Moving stage",
    "/builder": "Freeform builder",
}


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
    screenshot_dir = os.environ.get("WORKSPACE_SCREENS")
    errors = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.on("weberror", lambda error: errors.append(str(error.error)))
        builder = context.new_page()
        builder.goto(base + "/")
        expect(builder.locator("nav[aria-label=Workspaces] [aria-current=page]")).to_have_text(
            WORKSPACES["/builder"]
        )
        expect(builder.locator("#svg-canvas")).to_be_visible()
        project_name = builder.get_by_role("textbox", name="Composition name")
        project_name.fill("Workspace switch smoke")

        def switch(source, destination, number):
            nav = source.get_by_role("navigation", name="Workspaces")
            link = nav.get_by_role("link", name=WORKSPACES[destination], exact=True)
            assert not link.get_attribute("target")
            link.click()
            assert len(context.pages) == 1
            view = workspace_view(builder, number) if number else builder
            expect(builder).to_have_url(base + (destination if number else "/"))
            nav = view.get_by_role("navigation", name="Workspaces")
            expect(nav.get_by_role("link")).to_have_count(3)
            expect(nav.locator("[aria-current=page]")).to_have_text(WORKSPACES[destination])
            return view

        studio = switch(builder, "/studio", 1)
        studio.locator("#constraints [name=ratio]").fill("17")
        stage = switch(studio, "/stage", 2)
        expect(stage.locator("#stage-fields")).to_have_js_property("inert", False)
        stage.locator("#stage-form [name=width]").fill("146")
        opened_builder = switch(stage, "/builder", 0)
        expect(project_name).to_have_value("Workspace switch smoke")
        builder.go_back()
        expect(workspace_view(builder, 2).locator("#stage-form [name=width]")).to_have_value("146")
        builder.go_forward()
        expect(project_name).to_have_value("Workspace switch smoke")

        sizes = (
            (1500, 900), (1440, 900), (1280, 720), (1111, 720),
            (1024, 768), (390, 844), (320, 740),
        )
        for width, height in sizes:
            builder.set_viewport_size({"width": width, "height": height})
            for route, number in zip(WORKSPACES, (1, 2, 0), strict=True):
                opened_builder = switch(opened_builder, route, number)
                assert opened_builder.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                ), (
                    route,
                    width,
                )
                nav = opened_builder.get_by_role("navigation", name="Workspaces")
                for label in WORKSPACES.values():
                    link = nav.get_by_role("link", name=label)
                    expect(link).to_be_in_viewport(ratio=1)
                if number == 0:
                    expect(builder.locator(".theme-seg")).to_be_in_viewport(ratio=1)
                    if width == 1500:
                        tools = builder.locator(".freeform-project-tools")
                        expect(tools).to_have_js_property("offsetHeight", 44)
                    builder.locator("#export-menu-btn").click()
                    expect(builder.locator("#export-menu")).to_be_in_viewport(ratio=1)
                    builder.keyboard.press("Escape")
                if number == 1:
                    expect(studio.locator("#constraints [name=ratio]")).to_have_value("17")
                if number == 2:
                    expect(stage.locator("#stage-form [name=width]")).to_have_value("146")
                if screenshot_dir and width in (1440, 390):
                    builder.screenshot(path=Path(screenshot_dir) / f"{route[1:]}-{width}.png")

        opened_builder.locator("#prims-dd-btn").click()
        expect(opened_builder.locator("#prims-dd-panel")).to_be_in_viewport(ratio=1)
        opened_builder.keyboard.press("Escape")
        builder.set_viewport_size({"width": 1440, "height": 900})
        builder.locator("[data-workspace-example='Slotted stage']").click()
        example = workspace_view(builder, 3)
        expect(example.locator("#freeform-tune-dialog")).to_be_visible(timeout=20000)
        builder.keyboard.press("Escape")
        example.locator(".workspace-copies select").select_option("0")
        expect(project_name).to_have_value("Workspace switch smoke")
        builder.locator(".workspace-copies select").select_option("3")
        builder.once("dialog", lambda dialog: dialog.accept())
        example.locator(".workspace-copies button").click()
        expect(builder.locator("iframe[data-workspace-active]")).to_have_count(0)
        expect(project_name).to_have_value("Workspace switch smoke")
        expect(builder.locator(".workspace-copies")).to_have_count(0)
        builder.locator("[data-workspace-example='Bistable toggle']").click()
        toggle = workspace_view(builder, 4)
        expect(toggle.locator("#bistable-fd-panel")).to_be_visible(timeout=30000)
        expect(toggle.locator("#bistable-deform-path")).to_be_visible()
        expect(toggle.locator("#bfd-metrics")).to_contain_text("6.12 mm")
        expect(toggle.locator("#bfd-metrics")).to_contain_text("unstable")
        expect(toggle.locator(".bfd-note")).to_contain_text("Hysteresis")
        assert len(context.pages) == 1
        builder.screenshot(path="/tmp/workspace-toggle.png")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
