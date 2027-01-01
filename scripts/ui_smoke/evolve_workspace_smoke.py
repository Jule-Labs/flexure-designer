"""Run against the local desktop server with STUDIO_BASE set to its origin."""

import json
import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder")
        # Reopen before the previous dialog close event is dispatched.
        page.evaluate("""() => {
            const open = document.getElementById("evolve-open");
            open.click();
            document.getElementById("ev-close").click();
            open.click();
        }""")
        cards = page.locator("#ev-grid button")
        expect(cards).to_have_count(4, timeout=20000)
        expect(page.locator("#ev-run")).to_be_visible(timeout=20000)
        expect(page.locator("#ev-history button")).to_have_count(3)
        page.locator("#ev-play").click()
        cards.first.click()
        page.locator("#ev-pin").click()
        cards.last.click()
        expect(page.locator(".ev-inspect table")).to_contain_text("Pinned")
        if os.getenv("EVOLVE_SCREENSHOT"):
            page.screenshot(path=os.environ["EVOLVE_SCREENSHOT"])
        cards.first.click()
        locks = page.locator("#ev-widths input")
        locks.last.check()
        locked = page.locator("#ev-widths label").last.inner_text()
        page.locator("#ev-branch").click()
        expect(page.locator("#ev-back")).to_be_visible(timeout=20000)
        expect(page.locator(".ev-message")).to_contain_text("9 screened")
        for card in cards.all():
            card.click()
            expect(page.locator("#ev-widths label").last).to_have_text(locked)
            expect(locks.last).to_be_checked()
        page.locator("#ev-back").click()
        expect(page.locator(".ev-message")).to_contain_text("12 screened")
        with page.expect_download() as download:
            page.locator("#ev-save").click()
        saved = json.loads(download.value.path().read_text())
        assert len(saved["designs"]) == 4
        assert all(d["data"]["source"]["search"]["budget"] == 12 for d in saved["designs"])
        assert saved["designs"][0]["data"]["settings"]["tuning"]["locked"] == ["in_cB"]
        page.route(
            "**/builder/evolve/verify",
            lambda route: route.fulfill(
                json={
                    "status": "failed",
                    "notes": ["Test result"],
                    "checks": [
                        {
                            "key": "force",
                            "label": "Force",
                            "ok": False,
                            "value": 2.4,
                            "unit": "N",
                            "limit": 2,
                            "op": "<=",
                            "source": "Test",
                        },
                        {
                            "label": "Long miss",
                            "ok": False,
                            "value": 123.456789,
                            "unit": "N",
                            "limit": 100,
                            "op": "<=",
                            "source": "Test",
                        },
                        {
                            "label": "Boundary miss",
                            "ok": False,
                            "value": 2.000004,
                            "unit": "N",
                            "limit": 2,
                            "op": "<=",
                            "source": "Test",
                        },
                        {
                            "label": "Stiffness",
                            "ok": None,
                            "value": None,
                            "unit": "N/mm",
                            "op": ">=",
                            "limit": 5,
                            "source": "Test",
                        },
                        {
                            "label": "Ratio",
                            "ok": False,
                            "value": 1.050001,
                            "unit": ":1",
                            "op": "±",
                            "limit": 1,
                            "tolerance_pct": 5,
                            "source": "Test",
                        }
                    ],
                }
            ),
        )
        page.locator("#ev-verify").click()
        expect(page.locator("#ev-checks")).to_contain_text("Simulation failed · 2.400 N")
        checks = page.locator("#ev-checks")
        expect(checks).to_contain_text("Force 2.4 N · limit ≤ 2 N")
        expect(checks).to_contain_text("Long miss 123.46 N · limit ≤ 100 N")
        expect(checks).to_contain_text("Boundary miss 2.000004 N · limit ≤ 2 N")
        expect(checks).to_contain_text("Unknown · Stiffness — · limit ≥ 5 N/mm")
        expect(checks).to_contain_text("Miss · Ratio 1.050001:1 · target 1:1 ± 5%")
        cards.last.click()
        expect(checks).to_be_empty()
        page.route(
            "**/builder/evolve/verify",
            lambda route: route.fulfill(
                json={"status": "verified", "checks": [], "notes": ["Previous result"]}
            ),
            times=1,
        )
        page.locator("#ev-verify").click()
        expect(checks).to_contain_text("Simulation verified")
        page.route("**/builder/evolve/verify", lambda route: route.fulfill(status=503), times=1)
        page.locator("#ev-verify").click()
        expect(checks).to_contain_text("(503)")
        expect(checks).to_contain_text("Simulation verified")
        expect(checks).to_contain_text("Previous result")
        cards.first.click()
        for count in (2, 7):
            page.locator("#ev-count").fill(str(count))
            page.locator("#ev-run").click()
            expect(page.locator("#ev-run")).to_be_visible(timeout=30000)
            expect(page.locator("#ev-history button")).to_have_count(count)
        expect(page.locator("#ev-pinned-checks")).to_contain_text("limit ≤ 2 N")
        expect(page.locator("#ev-pinned-checks")).to_contain_text("failed · 2.400 N")
        expect(page.locator("#ev-pinned-checks")).to_contain_text("Test result")
        page.locator("#ev-widths input").last.check()
        page.locator("#ev-copy").click()
        page.wait_for_function(
            """() => {
            const {active, designs} = flexureWorkspace.project.inspect();
            return designs.length === 2 && designs.some(d =>
                d.id === active && d.ready && !d.problem && d.label.includes("Evolve"));
        }""",
            timeout=10000,
        )
        assert page.evaluate("""() => {
            const project = flexureWorkspace.project.save();
            return project.designs.find(d => d.id === project.active).data.settings.tuning.locked;
        }""") == ["in_cB"]
        child = page.frame_locator("iframe[data-workspace-active]")
        child.locator("#project-open").click()
        child.locator("#project-guides summary").click()
        expect(child.locator("#project-search [name=budget]")).to_have_value("8")
        with page.expect_response("**/api/builder/guide-search") as response:
            child.locator("#project-search button").click()
        assert response.value.ok
        child.locator("#project-dialog").evaluate("d => d.close()")
        assert page.evaluate("p => flexureWorkspace.project.openFile(p)", saved)
        page.wait_for_function("""() => {
            const {active, designs} = flexureWorkspace.project.inspect();
            return designs.length === 4 &&
                designs.some(d => d.id === active && d.ready && !d.problem);
        }""")
        child.locator("#project-open").click()
        child.locator("#project-compare summary").click()
        with page.expect_response("**/api/builder/brief-compare") as comparison:
            child.locator("#project-against button").click()
        assert comparison.value.ok
        payload = comparison.value.request.post_data_json
        assert len(payload["designs"]) == 4
        assert all(d["brief"] == payload["brief"] for d in payload["designs"])
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        active = page.frame_locator("iframe[data-workspace-active]")
        expect(active.locator("#evolve-workspace")).to_be_visible()
        page.go_back()
        expect(active.locator("#evolve-workspace")).to_be_hidden()
        page.go_forward()
        expect(active.locator("#evolve-workspace")).to_be_visible()
        active.locator("#ev-close").click()
        expect(page).to_have_url(os.environ["STUDIO_BASE"] + "/builder")
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(active.locator("#evolve-workspace")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page).to_have_url(os.environ["STUDIO_BASE"] + "/builder")
        page.goto("about:blank")
        page.goto(os.environ["STUDIO_BASE"] + "/builder")
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible()
        page.go_back()
        expect(page.locator("#evolve-workspace")).to_be_hidden()
        page.goto("about:blank")
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible()
        page.locator("#ev-close").click()
        expect(page.locator("#evolve-workspace")).to_be_hidden()
        expect(page).to_have_url(os.environ["STUDIO_BASE"] + "/builder")
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible()
        failed = {
            "generation": 0,
            "survivors": [],
            "trials": [
                {
                    "id": i,
                    "generation": 0,
                    "family": "direct",
                    "widths": {"bA": 0.6, "bB": 0.8},
                    "status": "inconclusive",
                    "reason": f"Test failure {i}",
                }
                for i in range(4)
            ],
        }
        page.route(
            "**/builder/evolve",
            lambda route: route.fulfill(
                content_type="application/x-ndjson", body=json.dumps(failed) + "\n"
            ),
        )
        expect(page.locator("#ev-run")).to_be_visible(timeout=20000)
        page.locator("#ev-run").click()
        expect(page.locator(".ev-message")).to_contain_text("No survivors")
        expect(page.locator("#ev-trials option")).to_have_count(4)
        expect(page.locator("#ev-result")).to_have_text("Test failure 0")
        page.locator("#ev-trials").select_option("3")
        expect(page.locator("#ev-result")).to_have_text("Test failure 3")
        for action in ["save", "branch", "copy", "verify"]:
            expect(page.locator("#ev-" + action)).to_be_disabled()
        page.locator("#ev-back").click()
        expect(page.locator("#ev-save")).to_be_enabled()
        page.locator("#ev-back").click()
        expect(page.locator("#ev-result")).to_have_text("Test failure 3")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
