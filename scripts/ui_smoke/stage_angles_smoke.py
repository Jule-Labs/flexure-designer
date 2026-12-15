"""Generate and inspect an angled pair and compare folded-arm controls."""

import json
import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 1060})
        page.set_default_timeout(150000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(
            os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/stage?example=inclinedPair"
        )
        find = page.locator
        expect(find("#generate-button")).to_be_enabled()
        preset = find("select[name=preset]")
        expect(preset).to_have_value("inclinedPair")
        path = os.environ.get("STAGE_SCREEN")

        def generate():
            with page.expect_response("**/api/stage/search") as response:
                find("#generate-button").click()
            assert response.value.ok, response.value.text()
            candidates = response.value.json()["candidates"]
            find(".stage-solid").wait_for()
            print([(d["name"], d["failed"]) for d in candidates], flush=True)
            page.evaluate("window.scrollTo(0,0)")
            if path:
                page.screenshot(path=path + preset.input_value() + ".png")
            return candidates

        preset.select_option("guidedPair")
        expect(find("select[name=pair_seats]")).to_have_value("auto")
        choices = generate()
        guided = choices[0]
        direct = next(c for c in choices if c["id"] == guided["compare_id"])
        assert guided["architecture"]["guided_seats"] and not guided["failed"]
        assert direct["angles"] == guided["angles"] and "stack_side" in direct["failed"]
        expect(find(".stage-slider")).to_have_count(2)
        find(".stage-seat-compare").click()
        expect(find("#quick-design")).to_have_value(direct["id"])
        expect(find(".stage-slider")).to_have_count(0)
        find(".stage-seat-compare").click()
        expect(find("#quick-design")).to_have_value(guided["id"])
        with page.expect_response("**/api/stage/check") as response:
            find("#crosscheck-button").click()
        assert response.value.ok, response.value.text()
        result = response.value.json()
        assert result["converged"] and not result["failed"]
        expect(find("#crosscheck-result")).to_contain_text("Unequal stroke sensitivity")
        assert result["stroke_comparison"]["mismatch_pct"] == 5
        preset.select_option("inclinedPair")
        pair = generate()[0]
        assert not pair["failed"] and 57 < pair["angles"]["Stack angle"] < 63
        expect(find(".stage-stack")).to_have_count(2)
        expect(find(".stage-input-arrow")).to_have_count(2)
        expect(find(".stage-drive-seat")).to_have_count(2)
        expect(find(".stage-reaction-seat")).to_have_count(2)
        with page.expect_response("**/api/stage/check") as response:
            find("#crosscheck-button").click()
        assert response.value.ok, response.value.text()
        checked = response.value.json()
        print(checked["converged"], checked["failed"], checked["plate"]["stacks"], flush=True)
        assert checked["converged"] and not checked["failed"]
        expect(find("#crosscheck-result")).to_contain_text("Transverse motion")
        with page.expect_download() as downloaded:
            find("#download-results").click()
        data = json.loads(downloaded.value.path().read_text())
        selected = next(c for c in data["candidates"] if c["id"] == data["selected"])
        assert selected["angles"] == pair["angles"] and selected["stacks"] == pair["stacks"]
        find("select[name=orientation]").select_option("standard")
        find("input[name=stack_angle]").fill("45")
        find("input[name=mismatch_pct]").fill("5")
        find("input[name=max_stack_side]").fill("10")
        test = generate()[0]
        assert test["angles"]["Stack angle"] == 45 and "stack_side" in test["failed"]
        assert test["beam"]["stacks"][1]["force"] < 0
        preset.select_option("angledArms")
        expect(find("#pair-settings")).to_be_hidden()
        choices = generate()
        assert any(c["angles"]["Input arm"] for c in choices)
        assert any(not any(c["angles"].values()) for c in choices)
        find("select[name=orientation]").select_option("fixed")
        find("input[name=input_angle]").fill("3")
        find("input[name=return_angle]").fill("-1")
        assert all(c["angles"] == {"Input arm": 3, "Return arm": -1} for c in generate())
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        page.context.close()
        browser.close()


if __name__ == "__main__":
    main()
