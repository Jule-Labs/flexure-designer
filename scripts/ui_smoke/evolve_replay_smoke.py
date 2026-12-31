"""Exercise saving, replaying and validating an Evolve run in Chrome."""

import copy
import json
import os

from playwright.sync_api import expect, sync_playwright


def _upload_json(page, payload, name="evolve-run.json"):
    page.locator("#ev-replay-file").set_input_files(
        {
            "name": name,
            "mimeType": "application/json",
            "buffer": json.dumps(payload).encode(),
        }
    )


def _save_run(page):
    with page.expect_download() as download:
        page.locator("#ev-save-run").click()
    return json.loads(download.value.path().read_text())


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(os.environ["STUDIO_BASE"] + "/builder#evolve")
        expect(page.locator("#evolve-workspace")).to_be_visible(timeout=20000)

        # Save the completed search even when viewing a different generation.
        expect(page.locator("#ev-save-run")).to_be_enabled(timeout=120000)
        page.locator("#ev-history button").first.click()
        page.locator("#ev-seed").fill("42")
        expect(page.locator("#ev-save-run")).to_be_enabled(timeout=120000)
        baseline = _save_run(page)
        assert set(baseline) >= {"params", "finalists"}
        assert isinstance(baseline.get("software_version"), str)
        assert len(baseline["finalists"]) >= 2
        assert baseline["params"]["seed"] == 17
        assert any(row["id"] >= 4 for row in baseline["finalists"])

        page.locator("#ev-grid button").first.click()
        locks = page.locator("#ev-widths input")
        locks.last.check()
        page.locator("#ev-branch").click()
        expect(page.locator("#ev-save-run")).to_be_enabled(timeout=120000)
        branch_run = _save_run(page)
        assert set(branch_run) >= {"params", "finalists"}
        assert branch_run["software_version"] == baseline["software_version"]
        assert len(branch_run["finalists"]) >= 2
        assert branch_run["params"]["locked"] == ["in_cB"]
        assert branch_run["params"]["seed"] == 42

        saved_seed = str(branch_run["params"]["seed"])
        page.locator("#ev-count").fill("1")
        page.locator("#ev-seed").fill("991")
        page.locator("#ev-mode").select_option("structural")
        with page.expect_file_chooser() as picker:
            page.locator("#ev-replay").click()
        picker.value.set_files(
            {
                "name": "branch.evolve.json",
                "mimeType": "application/json",
                "buffer": json.dumps(branch_run).encode(),
            }
        )
        expect(page.locator(".ev-message")).to_contain_text(
            "Finalists and order match",
            timeout=120000,
        )
        expect(page.locator("#ev-seed")).to_have_value(saved_seed)
        expect(page.locator("#ev-widths input").last).to_be_checked()

        legacy = copy.deepcopy(branch_run)
        legacy.pop("software_version")
        with page.expect_request("**/api/builder/evolve"):
            _upload_json(page, legacy, "legacy.evolve.json")
        expect(page.locator(".ev-message")).to_contain_text(
            "Finalists and order match",
            timeout=120000,
        )
        expect(page.locator(".ev-message")).not_to_contain_text("Saved software")

        mismatch = copy.deepcopy(baseline)
        mismatch["finalists"] = list(reversed(mismatch["finalists"]))
        mismatch["software_version"] = "99.98.97"
        _upload_json(page, mismatch, "changed-order.json")
        expect(page.locator(".ev-message")).to_contain_text(
            "Finalists or order changed",
            timeout=120000,
        )
        expect(page.locator(".ev-message")).to_contain_text("Saved software 99.98.97")
        expect(page.locator(".ev-message")).to_contain_text(
            "current software " + branch_run["software_version"],
        )

        cards = page.locator("#ev-grid button")
        count = cards.count()
        labels = cards.all_text_contents()
        page.locator("#ev-replay-file").set_input_files(
            {
                "name": "broken.json",
                "mimeType": "application/json",
                "buffer": b"{",
            }
        )
        expect(page.locator(".ev-message")).to_contain_text("Invalid Evolve run")
        expect(cards).to_have_count(count)
        assert cards.all_text_contents() == labels
        page.locator("#ev-back").click()
        expect(page.locator(".ev-message")).to_contain_text("Finalists and order match")
        labels = cards.all_text_contents()
        invalid_version = copy.deepcopy(baseline)
        invalid_version["software_version"] = "<invalid>"
        _upload_json(page, invalid_version, "invalid-version.evolve.json")
        expect(page.locator(".ev-message")).to_contain_text("Invalid Evolve run")
        expect(cards).to_have_count(count)
        assert cards.all_text_contents() == labels
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
