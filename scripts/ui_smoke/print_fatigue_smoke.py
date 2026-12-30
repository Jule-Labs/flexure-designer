"""Check the Freeform scorecard and printable report against the running server."""

import os
from dataclasses import replace

from playwright.sync_api import sync_playwright

from flexure_designer_gen3.builder.composition import composition_to_dict
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.materials import with_material


def main():
    guide = get_example("parallel_guide")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.goto(os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078") + "/builder")
        for material, stroke, verdict in (
            ("pla", 3, "DOES NOT MEET REQUIREMENTS"),
            ("petg", 5, "DOES NOT MEET REQUIREMENTS"),
            ("pla", 0.1, "INCOMPLETE"),
            ("petg", 0.1, "INCOMPLETE"),
            ("spring_steel", 0.1, "✓ MEETS REQUIREMENTS"),
        ):
            design = replace(
                guide,
                anchors=tuple(
                    replace(a, max_stroke_mm=stroke) if a.role == "input" else a
                    for a in guide.anchors
                ),
            )
            comp = composition_to_dict(with_material(design, material))
            # Run the large strokes with default targets. For the controls,
            # isolate the fatigue decision from resonance and process yield.
            if stroke == 0.1:
                page.evaluate("""() => {
                    document.querySelector("#rq-min-hz").value = 1;
                    document.querySelector("#rq-min-yield").value = 0;
                }""")
            page.evaluate(
                "async comp => { state.composition = comp; await runRequirements(); }", comp
            )
            card = page.locator("#rq-result").text_content()
            with page.expect_popup() as popup:
                page.evaluate("exportRequirementsReport()")
            report = popup.value
            for text in (card, report.locator("body").inner_text()):
                assert verdict in text, text
                if material == "spring_steel":
                    assert "placeholder" not in text and "∞ cycles" in text, text
                else:
                    assert "placeholder" in text, text
                    assert "unassessed" in text, text
                    assert "∞ cycles" not in text and "standard-steel" not in text, text
            report.close()
        browser.close()


if __name__ == "__main__":
    main()
