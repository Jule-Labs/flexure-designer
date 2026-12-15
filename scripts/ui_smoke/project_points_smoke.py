"""Reopen a Point shortlist and its Freeform transfer without importing verdicts."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE, save
from workspace_view import workspace_view


def main():
    errors = []
    expect.set_options(timeout=60000)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory) / "point.flexure.json"
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 940})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(BASE + "/studio?example=folded15")
        expect(page.locator("#verify-button")).to_be_enabled(timeout=180000)
        page.locator("#pick-alternative").select_option(index=1)
        page.get_by_role("button", name="Edit in Builder").click()
        builder = workspace_view(page, 1)
        expect(builder.locator("#empty-state-overlay")).to_be_hidden()
        builder.locator("#project-open").click()
        expect(builder.locator("#project-designs")).to_contain_text("Source checks")
        expect(builder.locator("#project-stroke")).to_have_value("1")
        with page.expect_response("**/api/builder/project-check", timeout=60000) as checked:
            builder.locator("#project-check").click()
        assert checked.value.ok, checked.value.text()
        assert checked.value.json()["model"] == "Freeform beam"
        expect(builder.locator("#project-report")).to_contain_text("Beam estimate")
        saved = save(page, builder, path)
        session = saved["designs"][0]["data"]["sessions"]["auto"]
        selected = session["candidates"][1]
        assert session["selected"] == 1
        assert saved["designs"][1]["data"]["source"]["pointSource"]["path"] == selected["path"]
        selected.update(verified=True, status="pass")
        saved["active"] = 0
        path.write_text(json.dumps(saved))
        page.goto(BASE + "/stage")
        page.locator("#load-file").set_input_files(path)
        points = workspace_view(page, 1)
        expect(points.locator("#verify-button")).to_be_enabled()
        expect(points.locator("#verify-button")).to_contain_text("Run verification")
        points.locator("#project-open").click()
        reopened = save(page, points, path)
        current = reopened["designs"][0]["data"]["sessions"]["auto"]
        assert current["selected"] == 1
        assert len(current["candidates"]) == len(session["candidates"])
        for candidate, source in zip(current["candidates"], session["candidates"], strict=True):
            assert candidate["path"] == source["path"] and not candidate["verified"]
        assert current["candidates"][1]["savedRecord"]["verified"]
        points.locator("#project-close").click()
        points.locator(".workspace-nav [href='/builder']").click()
        builder = workspace_view(page, 2)
        expect(builder.locator("#empty-state-overlay")).to_be_hidden()
        builder.locator("#project-open").click()
        expect(builder.locator("#project-designs")).to_contain_text("Source checks")
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 920})
            expect(builder.locator("#project-close")).to_be_in_viewport()
            assert builder.locator("#project-dialog").evaluate(
                "d => d.scrollWidth <= d.clientWidth"
            )
        builder.locator("#project-close").click()
        expect(builder.locator("#project-open")).to_be_in_viewport()
        assert not errors, errors
        print(
            "Point designs restored",
            len(current["candidates"]),
            "variants with historical verification.",
        )
        browser.close()


if __name__ == "__main__":
    main()
