"""Scrub the PETG pivot through both stroke directions in Freeform."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE
from workspace_view import wait_until, workspace_view


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1500, "height": 1080})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(BASE + "/studio#library")
        page.locator('[data-key="printed-cross-pivot-petg"]').click()
        expect(page.locator("#mechanism-library h3")).to_have_text("Cross-spring pivot")
        page.locator(".lib-edit").click()
        frame = workspace_view(page, 1)
        find = frame.locator
        pivot = find('#svg-canvas g[data-instance-id="pivot"]')
        expect(pivot.locator(".module-hole")).to_have_count(2, timeout=30000)
        slider = find("#input-slider")

        def scrub(value):
            slider.fill(f"{value:g}")
            wait_until(frame, "v => state.inputStroke === v", arg=value, timeout=3000)
            frame.evaluate(
                "() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
            )
            if folder := os.getenv("WORKSPACE_SCREENS"):
                find("#svg-canvas").screenshot(path=Path(folder) / f"pivot{value}.png")
            return frame.evaluate("""() => {
              const svg = document.querySelector('#svg-canvas');
              const attr = (sel, key) => svg.querySelector(sel).getAttribute(key);
              return {
                drive: +attr('[data-anchor-id="drive"]', 'cx'),
                base: +attr('[data-anchor-id="base"]', 'cx'),
                body: +attr('[data-instance-id="pivot"] circle[data-port-role="output"]', 'cx'),
                slots: attr('[data-instance-id="pivot"] .module-hole', 'points'),
                leaf: attr('[data-instance-id="pivot"] .module-body', 'points')
              };
            }""")

        limit = float(slider.get_attribute("max"))
        rest = scrub(0)
        for stroke in [limit, 3, -3, -limit]:
            moved = scrub(stroke)
            assert moved["base"] == rest["base"] == 40
            assert (moved["body"] - 40) * stroke > 0
            assert abs(moved["drive"] - 40 - stroke) < 0.02
            assert moved["slots"] != rest["slots"] and moved["leaf"] != rest["leaf"]
        assert scrub(0) == rest
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
