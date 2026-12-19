"""Exercise the shared design guide in Chrome against a running app.

STUDIO_BASE=http://127.0.0.1:8790 .venv/bin/python scripts/ui_smoke/start_guide_smoke.py
Set START_GUIDE_SCREENS to a directory to save light, dark and mobile views.
"""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

JOURNEYS = (
    ("Open Moving stage", "/stage", "#new-design"),
    ("Open Freeform builder", "/builder", "#prims-dd-btn"),
    ("Open latch study", "/builder#force-design", "#fd-tab-latch[aria-selected=true]"),
    ("Open clamp study", "/builder#clamp", "#fd-tab-clamp[aria-selected=true]"),
    ("Set preload", "/builder#preload", "#fd-clamp-application"),
    ("Open gravity study", "/builder#gravity", "#fd-clamp-application"),
    ("Open pivot study", "/builder#pivot", "#fp-run"),
    ("Open indexer study", "/builder#indexer", "#fi-run"),
    ("Guided pair", "/builder#detent", "#det-guided[aria-pressed=true]"),
    ("Self-guiding plate", "/builder#detent-plate", "#det-plate[aria-pressed=true]"),
    ("Open switching & hysteresis", "/builder#cycles", "#fc-run"),
)
FIRST_PART = "https://github.com/Jule-Labs/flexure-designer/blob/main/docs/quickstart/first-part.md"


def main():
    base = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8790")
    screenshots = os.environ.get("START_GUIDE_SCREENS")
    errors = []

    def screenshot(page, name):
        if screenshots:
            page.screenshot(path=Path(screenshots) / f"{name}.png")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.on("weberror", lambda error: errors.append(str(error.error)))
        page = context.new_page()
        page.goto(base + "/")
        first_part = page.get_by_role("link", name="Your first part")
        expect(first_part).to_be_visible()
        expect(first_part).to_have_attribute("href", FIRST_PART)
        screenshot(page, "first-part-link")
        page.get_by_role("button", name="Dismiss the quick start link").click()
        expect(first_part).to_have_count(0)
        page.goto(base + "/studio")
        expect(page.get_by_role("link", name="Your first part")).to_have_count(0)
        expect(page.get_by_role("dialog", name="What are you trying to make?")).to_be_hidden()
        page.goto(base + "/studio#start")
        guide = page.get_by_role("dialog", name="What are you trying to make?")
        start = page.get_by_role("button", name="Start here")
        expect(guide).to_be_visible()
        page.reload()
        expect(guide).to_be_visible()
        expect(guide.get_by_role("heading", level=4)).to_have_count(10)
        expect(guide.locator(".start-diagram svg")).to_have_count(10)
        screenshot(page, "guide-light")

        guide.get_by_role("button", name="Read the results").click()
        expect(guide.get_by_role("heading", name="Read the results")).to_be_focused()
        expect(guide.get_by_text("1 mm = 1,000 µm", exact=False)).to_be_in_viewport()
        page.keyboard.press("Escape")
        expect(guide).to_be_hidden()
        expect(page).to_have_url(base + "/studio")
        start.click()
        expect(guide.get_by_role("heading", level=2)).to_be_in_viewport()
        card = guide.get_by_role("article").filter(has_text="Guide a face with piezos")
        card.get_by_text("What to check", exact=True).click()
        expect(
            card.get_by_text("Free stroke is the unloaded stack extension.", exact=False)
        ).to_be_visible()
        guide.get_by_role("button", name="Close design guide").click()
        expect(start).to_be_focused()
        ratio = page.locator("#constraints [name=ratio]")
        ratio.fill("17")
        page.evaluate("flexureWorkspace.project.rename('Guide smoke')")

        for label, route, control in JOURNEYS:
            start.click()
            guide.get_by_role("link", name=label, exact=True).click()
            active = page.frame_locator("iframe[data-workspace-active]")
            expect(page).to_have_url(base + route)
            expect(active.locator(control)).to_be_visible(timeout=20000)
            if route.endswith(("#preload", "#gravity")):
                expect(active.locator(control)).to_have_value(route.split("#")[1])
            assert page.evaluate("flexureWorkspace.project.inspect().name") == "Guide smoke"
            assert len(context.pages) == 1
            page.go_back()
            expect(page).to_have_url(base + "/studio")
            expect(ratio).to_have_value("17")
            expect(guide).to_be_hidden()

        start.click()
        guide.get_by_role("link", name="Open Moving stage").click()
        stage = page.frame_locator("iframe[data-workspace-active]")
        stage.locator("#stage-form [name=width]").fill("146")
        stage.get_by_role("button", name="Start here").click()
        stage.get_by_role("link", name="Open Point design", exact=True).click()
        expect(page).to_have_url(base + "/studio")
        expect(ratio).to_have_value("17")
        page.go_back()
        expect(stage.locator("#stage-form [name=width]")).to_have_value("146")

        page.goto(base + "/builder")
        expect(guide).to_be_hidden()
        page.get_by_role("button", name="Switch to dark theme").click()
        start.click()
        expect(guide).to_be_visible()
        expect(guide).to_have_css("background-color", "rgb(21, 24, 30)")
        expect(guide.locator(".start-guide-header")).to_have_css("flex-direction", "row")
        screenshot(page, "guide-dark")
        page.keyboard.press("Escape")

        for width in (390, 320):
            page.set_viewport_size({"width": width, "height": 844})
            expect(start).to_be_in_viewport(ratio=1)
            start.click()
            expect(guide).to_be_in_viewport(ratio=1)
            assert guide.locator(".start-guide-body").evaluate(
                "(body) => body.scrollWidth <= body.clientWidth"
            )
            guide.get_by_role("button", name="Holding & switching").click()
            heading = guide.get_by_role("heading", name="Hold and switch positions")
            expect(heading).to_be_in_viewport()
            nav_box = guide.get_by_role("navigation", name="Guide sections").bounding_box()
            heading_box = heading.bounding_box()
            assert heading_box["y"] >= nav_box["y"] + nav_box["height"]
            if width == 390:
                screenshot(page, "guide-mobile")
            guide.get_by_role("button", name="Close design guide").click()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
