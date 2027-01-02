"""Check saving one selected Evolve trial as an editable project."""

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
        page.locator("#evolve-open").click()
        expect(page.locator("#evolve-workspace")).to_be_visible(timeout=20000)
        expect(page.locator("#ev-run")).to_be_visible(timeout=20000)
        # Pick an actual streamed trial outside the current survivor set. Three
        # generations contain 12 trials, while each generation retains four.
        survivors = {
            str(value)
            for value in page.locator("#ev-grid button").evaluate_all(
                "buttons => buttons.map(button => button.value)"
            )
        }
        options = page.locator("#ev-trials option").evaluate_all(
            "options => options.map(option => ({id: option.value, label: option.textContent}))"
        )
        candidate = next(
            (
                option
                for option in options
                if option["id"] not in survivors and "inconclusive" not in option["label"]
            ),
            None,
        )
        assert candidate is not None, (
            f"No editable non-survivor trial found: {options=} {survivors=}"
        )
        page.locator("#ev-trials").select_option(candidate["id"])
        expect(page.locator("#ev-copy")).to_be_enabled()
        expect(page.locator("#ev-save-selected")).to_be_enabled()

        locks = page.locator("#ev-widths input")
        expect(locks.first).to_be_visible()
        locks.first.check()
        locked_label = page.locator("#ev-widths label").first.inner_text().split()[0]
        before = page.evaluate("flexureWorkspace.project.inspect().active")
        with page.expect_download() as generation:
            page.locator("#ev-save").click()
        group = json.loads(generation.value.path().read_text())
        assert {str(d["id"]) for d in group["designs"]} == survivors
        with page.expect_download() as download:
            page.locator("#ev-save-selected").click()
        assert page.evaluate("flexureWorkspace.project.inspect().active") == before
        saved = json.loads(download.value.path().read_text())
        assert saved["format"] == "flexure-designer-project"
        assert len(saved["designs"]) == 1
        design = saved["designs"][0]
        assert design["id"] == int(candidate["id"])
        assert saved["active"] == design["id"]
        assert design["data"]["source"]["search"]["locked"] == [locked_label]
        assert design["data"]["settings"]["tuning"]["locked"] == [locked_label]
        assert design["data"]["composition"]

        page.locator("#ev-close").click()
        assert page.evaluate("p => flexureWorkspace.project.openFile(p)", saved)
        page.wait_for_function(
            """id => {
                const {active, designs} = flexureWorkspace.project.inspect();
                return designs.length === 1 && active === id &&
                    designs[0].id === id && designs[0].ready && !designs[0].problem;
            }""",
            arg=design["id"],
            timeout=10000,
        )
        reopened = page.evaluate("() => flexureWorkspace.project.save()")
        reopened_design = reopened["designs"][0]
        assert reopened_design["id"] == int(candidate["id"])
        assert reopened_design["data"]["settings"]["tuning"]["locked"] == [locked_label]
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
