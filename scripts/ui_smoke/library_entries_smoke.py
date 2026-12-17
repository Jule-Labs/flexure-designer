"""Exercise every library preview and editor motion independently of background analyses."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE
from workspace_view import workspace_view


def check_motion(frame, comp, i):
    frame.wait_for_function("state.feRef?.data.preview_model === 'linear_fe'", timeout=15000)
    slider = frame.locator("#input-slider")

    def pose(value):
        slider.fill(f"{value:g}")
        frame.wait_for_function(
            "v => state.inputStroke === v && Math.abs(state.feRefFactor*state.feRef.stroke-v)<1e-6",
            arg=value,
            timeout=5000,
        )
        if (folder := os.getenv("WORKSPACE_SCREENS")) and value == limit:
            frame.locator("#svg-canvas").screenshot(path=Path(folder) / f"motion{i}.png")
        return frame.evaluate("""() => {
          const svg=document.querySelector('#svg-canvas');
          const xy = p => [p.cx.baseVal.value, p.cy.baseVal.value];
          return {
            anchors: Object.fromEntries([...svg.querySelectorAll('circle[data-anchor-id]')].map(
              p=>[p.dataset.anchorId,xy(p)])),
            ports:[...svg.querySelectorAll('circle.attachment-point')].map(xy),
            bodies:[...svg.querySelectorAll('.module-body,.module-hole')].map(p=>p.getAttribute('points')),
            travel: parseFloat(document.querySelector('#stat-output').textContent)
          };
        }""")

    limit = float(slider.get_attribute("max"))
    rest = pose(0)
    assert len(rest["bodies"]) >= len(comp["modules"])
    drive = next(a for a in comp["anchors"] if a["role"] == "input")
    nominal = min(limit, drive["max_stroke_mm"])
    for value in [limit, nominal, -nominal, -limit]:
        moved = pose(value)
        assert moved["bodies"] != rest["bodies"] and moved["ports"] != rest["ports"]
        assert all("NaN" not in p for p in moved["bodies"])
        for a in comp["anchors"]:
            point = moved["anchors"][a["id"]]
            start = rest["anchors"][a["id"]]
            assert point in moved["ports"]
            if a["role"] == "mount":
                assert point == start
                continue
            axis = a["force_axis"] if a["role"] == "input" else a["motion_axis"]
            j = int(axis == "y")
            expected = value if a["role"] == "input" else moved["travel"]
            assert expected * value > 0
            assert abs(point[j] - start[j] - expected) < 0.05, (a["id"], point, start, expected)
    assert pose(0) == rest
    assert frame.evaluate("flexureWorkspace.project.capture().composition") == comp


def check_indexer(frame):
    find = frame.locator
    find("#force-design-open").click()
    find("#fi-recheck").click()
    output = find("#fi-plate .fi-output").first
    expect(output).to_be_visible(timeout=60000)

    def pose(button):
        find("#fi-" + button).click()
        return output.get_attribute("transform"), find("#fi-plate .fi-leaf").first.get_attribute(
            "d"
        )

    centre = pose("centre")
    up, down = pose("up"), pose("down")
    assert len({centre[0], up[0], down[0]}) == 3
    assert up[1] != down[1]
    assert pose("centre") == centre
    find(".fd-close").click()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route(
            "**/api/builder/{modal,coupling,precision,buckling,validate*}",
            lambda route: route.abort(),
        )
        for i in range(9):
            page.goto(BASE + "/studio#library")
            panel = page.locator("#mechanism-library")
            button = panel.locator("nav button").nth(i)
            button.click()
            title = button.inner_text()
            expect(panel.locator("h3")).to_have_text(title)
            slider = panel.locator(".lib-travel input")
            paths = panel.locator("svg path")
            rest = paths.first.get_attribute("d")
            driven = paths.last.get_attribute("d")
            slider.fill("0")
            assert paths.last.get_attribute("d") == rest
            slider.fill("50")
            halfway = paths.last.get_attribute("d")
            assert len({rest, halfway, driven}) == 3
            assert not any("NaN" in d for d in (rest, halfway, driven))
            slider.fill("100")
            assert paths.last.get_attribute("d") == driven
            panel.locator(".lib-edit").click()
            frame = workspace_view(page, 1)
            frame.wait_for_function(
                "window.flexureWorkspace?.project?.current()?.adapter && "
                "!flexureWorkspace.project.current().restoring"
            )
            assert not frame.evaluate("flexureWorkspace.project.current().problem"), title
            data = frame.evaluate("flexureWorkspace.project.capture()")
            assert data["composition"]["modules"] or data["forceStudy"]["indexer"], title
            if data["composition"]["modules"]:
                check_motion(frame, data["composition"], i)
            else:
                check_indexer(frame)
                frame.locator("#project-open").click()
                frame.locator(".project-design:not(.selected)").get_by_role(
                    "button", name="Open", exact=True
                ).click()
                check_indexer(workspace_view(page, 2))
            print(title, flush=True)
        # Bring in just the geometry and attach the same limits by hand.
        guide = page.request.get(BASE + "/api/library/guide-6061-laser").json()
        comp = guide["data"]["composition"]
        page.goto(BASE + "/builder")
        page.locator("#comp-load-input").set_input_files(
            {
                "name": "guide.json",
                "mimeType": "application/json",
                "buffer": json.dumps(comp).encode(),
            }
        )
        expect(page.locator("#empty-state-overlay")).to_be_hidden()
        page.locator("#project-open").click()
        page.locator("#project-revise summary").first.click()
        form = page.locator("#project-spec")
        form.locator("summary").click()
        for key in [
            "stroke",
            "ratio",
            "tolerance",
            "max_force",
            "max_stress",
            "max_drift",
            "min_cross",
            "min_z",
        ]:
            form.locator(f"[name={key}]").fill(str(guide["brief"]["spec"][key]))
        form.locator("[name=direction]").select_option("same")
        form.locator("button").click()
        frame = workspace_view(page, 1)
        frame.locator("#project-open").click()
        with page.expect_response("**/api/builder/project-check") as response:
            frame.locator("#project-check").click()
        report = response.value.json()
        assert report["after"] == report["before"]
        assert abs(report["after"]["force"] - 1.02754) < 1e-4
        assert report["after"]["direction"] == "verified" and not report["after"]["failed"]
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
