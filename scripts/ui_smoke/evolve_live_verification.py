"""Opt-in desktop integration check using the full solver. Set STUDIO_BASE."""

import math
import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(os.environ["STUDIO_BASE"].rstrip("/") + "/builder#evolve")
        trials = page.locator("#ev-trials")
        expect(trials.locator("option")).to_have_count(12, timeout=60000)
        trials.select_option("0")
        expect(page.locator("#ev-name")).to_have_text("Compound #0")
        page.locator("#ev-pin").click()

        selected = page.locator("#ev-checks")
        pinned = page.locator("#ev-pinned-checks")
        verify = page.locator("#ev-verify")
        # Observe the actual request. The solver has its own 240-second budget.
        with page.expect_response("**/builder/evolve/verify", timeout=300000) as pending:
            verify.click()
            trials.select_option("6")
            expect(page.locator("#ev-name")).to_have_text("Direct #6")
            expect(selected).to_be_empty()
            expect(pinned).to_have_text("Pinned Simulation in progress")
            expect(verify).to_be_disabled()
        response = pending.value
        assert response.ok, response.status
        assert response.request.post_data_json == {
            "family": "compound",
            "widths": dict.fromkeys(("bA", "bB", "in_cA", "in_cB"), 0.6),
        }
        result = response.json()
        assert result.get("status") == "verified", result.get("error") or result.get("notes")
        card = result["scorecard"]
        assert card["tier"] == "full" and card["verdict"] == "pass"
        checks = {check["key"]: check for check in result["checks"]}
        for mesh in ("n8", "n16"):
            ratio = card["gate_inputs"][f"G2.realized_ratio_in_over_out_{mesh}"]["value"]
            assert math.isfinite(ratio) and ratio > 0
        assert checks["ratio"]["source"] == "Plate (linear)"
        assert (
            checks["ratio"]["value"]
            == card["gate_inputs"]["G2.realized_ratio_in_over_out"]["value"]
        )
        force = checks["force"]["value"]
        assert math.isfinite(force) and force > 0

        summary = f"Simulation verified · {force:.3f} N"
        expect(verify).to_be_enabled()
        expect(pinned.locator("summary")).to_have_text("Pinned " + summary)
        expect(selected).to_be_empty()
        trials.select_option("0")
        expect(selected.locator("summary")).to_have_text(summary)
        expect(pinned).to_be_empty()
        selected.locator("summary").click()
        expect(selected).to_contain_text("Plate (linear)")
        assert not errors, errors
        print(f"Compound #0 verified in simulation at {force:.3f} N")
        browser.close()


if __name__ == "__main__":
    main()
