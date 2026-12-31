"""Check simulation ranking within an Evolve run in Chrome."""

import os

from playwright.sync_api import expect, sync_playwright


def _row(page, index):
    return page.locator("#ev-ranks table tbody tr").nth(index)


def _cell(row, index):
    return row.locator("th, td").nth(index)


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#ev-trials option")).to_have_count(12, timeout=120000)

        replies = [
            {
                "status": "verified",
                "checks": [
                    {
                        "key": "force",
                        "label": "Force",
                        "ok": True,
                        "value": 2.4,
                        "unit": "N",
                        "source": "Test",
                    }
                ],
                "notes": [],
            },
            {
                "status": "verified",
                "checks": [
                    {
                        "key": "force",
                        "label": "Force",
                        "ok": True,
                        "value": 1.2,
                        "unit": "N",
                        "source": "Test",
                    }
                ],
                "notes": [],
            },
            {
                "status": "failed",
                "checks": [
                    {
                        "key": "stress",
                        "label": "Stress",
                        "ok": False,
                        "value": 151.0,
                        "unit": "MPa",
                        "source": "Test",
                    }
                ],
                "notes": [],
            },
            {"status": "inconclusive", "checks": [], "notes": []},
            {"error": "Simulation unavailable"},
        ]
        call = {"index": 0}

        def verify(route):
            reply = replies[min(call["index"], len(replies) - 1)]
            call["index"] += 1
            route.fulfill(json=reply)

        page.route("**/builder/evolve/verify", verify)
        cards = page.locator("#ev-grid button")
        expect(cards).to_have_count(4)
        titles = [card.inner_text().splitlines()[0] for card in cards.all()]
        messages = [
            "Simulation verified",
            "Simulation verified",
            "Simulation failed",
            "Simulation inconclusive",
        ]
        for index, message in enumerate(messages):
            cards.nth(index).click()
            page.locator("#ev-verify").click()
            expect(page.locator("#ev-checks")).to_contain_text(message)
            if index == 0:
                page.locator("#ev-ranks summary").click()
                expect(page.locator("#ev-ranks")).to_be_visible()
                expect(page.locator("#ev-ranks summary")).to_contain_text("1 passed · 3 unchecked")
                expect(page.locator("#ev-ranks summary")).not_to_contain_text("leads among passes")
                for unchecked in range(1, 4):
                    assert _cell(_row(page, unchecked), 4).inner_text() == "Unchecked"

        rows = page.locator("#ev-ranks table tbody tr")
        expect(rows).to_have_count(4)
        for index, title in enumerate(titles):
            row = _row(page, index)
            expect(_cell(row, 0)).to_contain_text(title)
            expect(_cell(row, 1)).to_have_text(str(index + 1))
        assert _cell(_row(page, 0), 2).inner_text() == "2"
        assert _cell(_row(page, 0), 3).inner_text() == "2.400 N"
        assert _cell(_row(page, 0), 4).inner_text() == "Passed"
        assert _cell(_row(page, 1), 2).inner_text() == "1"
        assert _cell(_row(page, 1), 3).inner_text() == "1.200 N"
        assert _cell(_row(page, 1), 4).inner_text() == "Passed"
        expect(page.locator("#ev-ranks summary")).to_contain_text(
            "2 passed · 1 failed · 1 inconclusive"
        )
        expect(page.locator("#ev-ranks summary")).to_contain_text("leads among passes")
        for index, status in ((2, "Failed"), (3, "Inconclusive")):
            assert _cell(_row(page, index), 2).inner_text() == "—"
            assert _cell(_row(page, index), 3).inner_text() == "—"
            assert _cell(_row(page, index), 4).inner_text() == status

        if os.getenv("EVOLVE_SCREENSHOT"):
            page.locator("#ev-ranks").screenshot(path=os.environ["EVOLVE_SCREENSHOT"])
        cards.nth(1).click()
        page.locator("#ev-verify").click()
        expect(_cell(_row(page, 1), 4)).to_have_text("Passed · retry failed")
        expect(page.locator("#ev-ranks summary")).to_contain_text(
            "2 passed · 1 failed · 1 inconclusive · 1 request error"
        )
        expect(_cell(_row(page, 1), 2)).to_have_text("1")
        expect(_cell(_row(page, 1), 3)).to_have_text("1.200 N")

        page.locator("#ev-seed").fill("18")
        page.locator("#ev-run").click()
        expect(page.locator("#ev-back")).to_be_visible(timeout=120000)
        expect(page.locator("#ev-ranks")).to_be_hidden()
        expect(rows).to_have_count(0)
        page.locator("#ev-back").click()
        expect(page.locator("#ev-ranks")).to_contain_text("2.400 N")
        expect(page.locator("#ev-ranks")).to_contain_text("1.200 N")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
