"""Run against local Studio with Playwright and Chrome installed.

STUDIO_BASE=http://127.0.0.1:8789 .venv/bin/python scripts/ui_smoke/studio_placement_smoke.py
"""

import os

from playwright.sync_api import sync_playwright


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 975})
        page.set_default_timeout(45000)
        url = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/studio"
        errors = []
        page.on("pageerror", lambda error: errors.append(error))

        def screen(x, y):
            return page.locator("#geometry").evaluate(
                """(canvas, p) => {
                    const pt = new DOMPoint(p[0], 52 - p[1]).matrixTransform(canvas.getScreenCTM());
                    return [pt.x, pt.y];
                }""",
                [x, y],
            )

        def coord(name):
            return page.locator(f'[name="points.{name}"]').input_value()

        def wait_for_zones():
            page.wait_for_selector(".placement-zones rect")

        page.goto(url)
        wait_for_zones()
        page.mouse.click(*screen(39, 12))
        assert not coord("input.y")
        assert "up 3 mm" in page.locator("#placement-message").inner_text()
        assert page.locator(".placement-target circle").count() == 1
        page.mouse.click(*screen(39, 16))
        wait_for_zones()
        assert coord("input.y") == "16"
        page.mouse.click(*screen(13, 20))
        assert not coord("output.x")
        assert "up 1.01 mm" in page.locator("#placement-message").inner_text()
        with page.expect_response("**/studio/optimize") as response:
            page.mouse.click(*screen(13, 34))
        assert response.value.ok
        page.wait_for_selector("#verify-button:enabled")
        assert "Folded" in page.locator("#active-layout").inner_text()
        for start, end in [(16, 18), (18, 10)]:
            page.mouse.move(*screen(39, start))
            page.mouse.down()
            page.mouse.move(*screen(39, end))
            page.mouse.up()
            page.locator("#placement-guidance").wait_for(state="hidden")
            assert coord("input.y") == "18"

        page.goto(url)
        page.locator('[name="ratio"]').fill("1")
        page.locator('[data-tool="output"]').click()
        wait_for_zones()
        page.mouse.click(*screen(80, 26))
        page.wait_for_selector(".placement-line", state="attached")
        with page.expect_response("**/studio/optimize") as response:
            page.mouse.click(*screen(48, 40))
        assert response.value.ok
        assert coord("input.y") == coord("output.y") == "26"
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
