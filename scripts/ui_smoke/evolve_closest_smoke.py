"""Exercise the no-pass comparison with a real search and controlled simulation outcomes."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=120000)
        cards = page.locator("#ev-grid button")
        box = page.locator("#ev-closest")
        links = box.locator("button")

        def verify(index, status, notes=None, **outcomes):
            checks = [
                {"key": k, "label": k, "ok": ok, "value": None, "source": "Fixture"}
                for k, ok in outcomes.items()
            ]
            response = {"status": status, "checks": checks, "notes": notes or []}
            page.route(
                "**/builder/evolve/verify", lambda route: route.fulfill(json=response), times=1
            )
            cards.nth(index).click()
            page.locator("#ev-verify").click()
            expect(page.locator("#ev-checks")).to_contain_text("Simulation " + status)

        verify(0, "failed", stress=False, drift=False)
        verify(1, "failed", stress=False)
        verify(2, "failed", drift=False, stress=None)
        expect(box).to_be_hidden()
        verify(3, "failed", drift=False)
        expect(links).to_have_text(["Compound #8", "Direct #6"])
        expect(box).to_contain_text("stress")
        expect(box).to_contain_text("drift")
        expect(box).to_contain_text("Only listed misses count")
        expect(box).to_contain_text("Check simulation notes for other failures")
        links.first.click()
        expect(page.locator("#ev-name")).to_have_text("Compound #8")
        page.locator("#ev-history button").first.click()
        expect(box).to_be_hidden()
        page.locator("#ev-history button").last.click()
        expect(links).to_have_count(2)
        verify(1, "inconclusive")
        expect(links).to_have_text(["Direct #6"])
        verify(3, "inconclusive")
        expect(links).to_have_text(["Compound #0"])
        verify(0, "inconclusive")
        expect(box).to_contain_text("No survivor in this generation passes simulation")
        expect(links).to_have_count(0)
        verify(
            0,
            "failed",
            notes=["Solver stopped after completing listed checks."],
            stress=True,
            drift=True,
        )
        expect(box).to_contain_text("No complete set of checks lists a miss")
        expect(box).to_contain_text("Check simulation notes for other failures")
        expect(links).to_have_count(0)
        verify(0, "verified", force=True)
        expect(box).to_be_hidden()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
