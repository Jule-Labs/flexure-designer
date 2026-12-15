"""Run finite-stiffness sweeps and round-trip the drive CSV in a saved project."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=30000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        project = Path(directory) / "cycle.flexure.json"
        trace = Path(directory) / "simulated-drive-cycle.csv"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1030})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def simulate(find):
            with page.expect_response("**/api/builder/force-cycle") as response:
                find("#fc-run").click()
            assert response.value.ok, response.value.text()
            expect(find("#fc-model-result .fc-outcome")).to_be_visible()
            return response.value.json()

        browser, page = launch("/builder#cycles")
        find = page.locator
        expect(find("#fd-tab-cycles")).to_have_attribute("aria-selected", "true")
        first = simulate(find)
        assert first["resolved"] and first["metrics"]["work_mj"] > 0
        expect(find("#fc-model-result .fc-metrics")).to_contain_text("49.74 mJ")
        with page.expect_download() as downloaded:
            find("#fc-download").click()
        downloaded.value.save_as(trace)
        with page.expect_response("**/api/builder/cycle-import") as response:
            find("#fc-file").set_input_files(trace)
        assert response.value.ok, response.value.text()
        recorded = response.value.json()["metrics"]
        for key, value in first["metrics"].items():
            assert abs(recorded[key] - value) < 1e-8
        expect(find("#fc-import-result")).to_contain_text("49.74 mJ")
        page.screenshot(path="/tmp/cycles-compare.png")
        find("#fc-axis").select_option("apex")
        expect(find("#fc-model-result svg")).to_contain_text("Apex travel")
        find("#fc-example-mechanical").click()
        expect(find("#fc-import-result")).to_contain_text("6 mJ")
        sample = {
            "name": "noisy.csv",
            "mimeType": "text/csv",
            "buffer": b"direction,displacement_mm,force_n\nloading,0,0\nloading,1,3\n"
            b"loading,2,2\nunloading,2,2\nunloading,1,1\nunloading,0,0.02",
        }
        find("#fc-file").set_input_files(sample)
        expect(find("#fc-import-status")).to_contain_text("closure mismatch")
        find(".fc-format summary").click()
        find("#fc-tolerance").fill("0.02")
        find("#fc-file").set_input_files(sample)
        expect(find("#fc-import-result")).to_contain_text("closure mismatch 0.02 N")
        expect(find("#fc-tolerance")).to_have_value("0")
        find(".fc-format summary").click()
        find("#fc-example-piezo").click()
        expect(find("#fc-import-result")).to_contain_text("1 µm")
        expect(find("#fc-import-result")).not_to_contain_text("mJ")
        find("#fc-file").set_input_files(
            {
                "name": "incomplete.csv",
                "mimeType": "text/csv",
                "buffer": b"direction,displacement_mm,force_n\nloading,0,0",
            }
        )
        expect(find("#fc-import-status")).to_contain_text("three samples")
        expect(find("#fc-import-status")).to_contain_text("previous")
        find("#fc-geometry").select_option("stiff")
        expect(find("#fc-model-result svg")).to_have_count(0)
        control = simulate(find)
        assert control["loading"] == control["unloading"][::-1]
        expect(find("#fc-model-result")).to_contain_text("0 mJ")
        find("#fc-maximum_mm").fill("60")
        find("#fc-drive_n_mm").fill("5000")
        assert not simulate(find)["resolved"]
        expect(find("#fc-download")).to_have_count(0)
        find("#fd-tab-latch").click()
        find("#fd-search").click()
        expect(find("#fd-status")).to_have_attribute("data-state", "pass")
        find("#fd-tab-cycles").click()
        find("#fc-geometry").select_option("latch")
        assert simulate(find)["internal_gap"]
        expect(find("#fc-model-result")).to_contain_text("internal mode")
        page.screenshot(path="/tmp/cycles-latch.png")
        find(".fd-close").click()
        find("#project-open").click()
        data = save(page, page, project)
        study = data["designs"][0]["data"]["forceStudy"]
        assert study["active"] == "cycles" and study["cycles"]["settings"]["source"] == "latch"
        browser.close()

        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(project)
        editor = workspace_view(page, 1)
        find = editor.locator
        find('[data-set-theme="dark"]').click()
        find("#force-design-open").click()
        expect(find("#fc-geometry")).to_have_value("latch")
        expect(find("#fc-axis")).to_have_value("apex")
        expect(find("#fc-model-result svg")).to_have_count(0)
        expect(find("#fc-import-result")).to_contain_text("20 V")
        find("#fc-clear-import").click()
        expect(find("#fc-import-result svg")).to_have_count(0)
        page.set_viewport_size({"width": 390, "height": 844})
        assert find("#force-design-dialog").evaluate("el => el.scrollWidth <= el.clientWidth+1")
        page.screenshot(path="/tmp/cycles-mobile.png")
        assert not errors, errors
        browser.close()
        print("PASS", first["metrics"], recorded)


if __name__ == "__main__":
    main()
