"""Check the Freeform scorecard and printable report against the running server."""

import os
from dataclasses import replace

from playwright.sync_api import sync_playwright

from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import with_material


def main():
    guide = get_example("parallel_guide")
    guide = replace(
        guide,
        anchors=tuple(
            replace(a, max_stroke_mm=0.1) if a.role == "input" else a for a in guide.anchors
        ),
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.goto(os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/builder")
        for material in ("pla", "petg", "spring_steel"):
            comp = composition_to_dict(with_material(guide, material))
            page.evaluate(
                "async comp => { state.composition = comp; await runRequirements(); }", comp
            )
            card = page.locator("#rq-result").text_content()
            with page.expect_popup() as popup:
                page.evaluate("exportRequirementsReport()")
            report = popup.value
            for text in (card, report.locator("body").inner_text()):
                if material == "spring_steel":
                    assert "placeholder" not in text and "∞ cycles" in text, text
                else:
                    assert "INCOMPLETE" in text and "placeholder" in text, text
                    assert "unassessed" in text, text
                    assert "∞ cycles" not in text and "standard-steel" not in text, text
            report.close()
        browser.close()


if __name__ == "__main__":
    main()
