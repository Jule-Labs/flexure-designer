"""Screen preload and gravity targets, then reopen and recheck the project."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=30000)
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        path = Path(directory) / "force-applications.flexure.json"

        def launch(url):
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 980})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(BASE + url)
            return browser, page

        def check(button, state="pass"):
            with page.expect_response("**/api/builder/force-design") as response:
                find(button).click()
            assert response.value.ok, response.value.text()
            expect(find("#fd-status")).to_have_attribute("data-state", state)
            return response.value.json()

        def select(application):
            find("#fd-clamp-application").select_option(application)

        def display(force):
            return f"{force:.3f}".rstrip("0").rstrip(".")

        browser, page = launch("/builder#force-design")
        find = page.locator
        find("#fd-tab-clamp").click()
        expect(find("#fd-clamp-application")).to_have_value("clamp")
        clamp = check("#fd-search")
        assert clamp["goal"] == {
            "kind": "clamp",
            "start_mm": 1,
            "end_mm": 2,
            "force_n": 100,
            "tolerance_n": 5,
        }

        select("preload")
        expect(find("#fd-recheck")).to_be_disabled()
        find("#fd-installed_mm").fill("0.9")
        find("#fd-stroke_mm").fill("1.1")
        preload = check("#fd-search")
        assert preload["goal"] == {**clamp["goal"], "start_mm": 0.9}
        expect(find("#fd-result table")).to_contain_text("Preload force")
        find("#fd-force_n").fill("125")
        expect(find("#fd-open-toggle")).to_be_disabled()
        expect(find("#fd-result table")).to_have_count(0)
        check("#fd-recheck", "miss")
        find("#fd-force_n").fill("100")
        assert check("#fd-recheck")["curve"] == preload["curve"]

        select("gravity")
        expect(find("#fd-recheck")).to_be_disabled()
        find("#fd-installed_mm").fill("1.25")
        find("#fd-lift_mm").fill("2")
        find("#fd-search").click()
        expect(find("#fd-status")).to_have_text(
            "Keep the full working interval within 0–20 mm of downward travel."
        )
        find("#fd-lift_mm").fill("0.25")
        find("#fd-lower_mm").fill("0.75")
        gravity = check("#fd-search")
        weight = 10.2 * 9.80665
        assert gravity["goal"] == {**clamp["goal"], "force_n": weight}
        expect(find("#fd-result")).to_contain_text(f"Weight is {display(weight)} N downward")
        metrics = gravity["metrics"]
        row = find("#fd-result tr").filter(has_text="Net force")
        expect(row).to_contain_text(
            f"{display(metrics['min_n'] - weight)} to {display(metrics['max_n'] - weight)} N"
        )
        expect(row).to_contain_text(
            f"{display(metrics['worst_n'])} N at {display(metrics['worst_mm'])} mm"
        )
        expect(find("#fd-result")).to_contain_text(
            "The residual changes direction across the interval."
        )
        expect(find("#fd-description")).to_contain_text("free-load stability unverified")
        find("#fd-tolerance_n").fill("0.0001")
        expect(find("#fd-result table")).to_have_count(0)
        check("#fd-recheck", "miss")
        find("#fd-tolerance_n").fill("5")
        assert check("#fd-recheck")["curve"] == gravity["curve"]

        find("#fd-tab-latch").click()
        find("#fd-tab-clamp").click()
        expect(find("#fd-clamp-application")).to_have_value("gravity")
        expect(find("#fd-status")).to_have_attribute("data-state", "pass")
        select("clamp")
        expect(find("#fd-status")).to_have_attribute("data-state", "pass")
        select("gravity")
        find("#fd-open-toggle").click()
        editor = workspace_view(page, 1)
        editor.locator("#project-open").click()
        data = save(page, editor, path)["designs"][1]["data"]["forceStudy"]
        assert data["clampApplication"] == "gravity"
        assert data["studies"]["clamp"]["goal"] == clamp["goal"]
        for application, study in (("preload", preload), ("gravity", gravity)):
            saved_study = data["studies"][application]
            assert saved_study["geometry"] == study["geometry"]
            assert saved_study["result"]["goal"] == study["goal"]
            assert "composition" not in saved_study["result"]
        browser.close()

        browser, page = launch("/studio")
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(path)
        find = workspace_view(page, 2).locator
        find("#force-design-open").click()
        expect(find("#fd-clamp-application")).to_have_value("gravity")
        expect(find("#fd-mass_kg")).to_have_value("10.2")
        expect(find("#fd-installed_mm")).to_have_value("1.25")
        expect(find("#fd-lift_mm")).to_have_value("0.25")
        expect(find("#fd-lower_mm")).to_have_value("0.75")
        for application, original in (("gravity", gravity), ("preload", preload), ("clamp", clamp)):
            if application != "gravity":
                select(application)
            expect(find("#fd-status")).to_have_attribute("data-state", "history")
            expect(find("#fd-open-toggle")).to_be_disabled()
            replay = check("#fd-recheck")
            assert replay["evaluated"] == 1
            assert replay["curve"] == original["curve"]
        browser.close()
        assert not errors, errors
        print("PASS", preload["metrics"], gravity["metrics"])


if __name__ == "__main__":
    main()
