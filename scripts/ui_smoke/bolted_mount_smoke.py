"""Bolted ground island for an interior mount in Freeform (issue #28).

Loads a central-post mechanism whose two blade-root mounts no frame tab can reach, validates
it on a laser slot plate and checks that:

1. the gate fails (dropped_piece) and the result card offers each interior mount the
   bolted-island conversion;
2. the offer opens that mount's row, the suggestion fills in two holes but changes nothing
   until the user applies it for that mount;
3. after applying, validation passes with a bolted_ground note, the holes are drawn, they move
   with the mount and undo restores the frame mount;
4. "Bolted mount" in the toolbar places a mount that is bolted from the start.

Needs a running server and Chrome; headless only:

    STUDIO_BASE=http://127.0.0.1:8078 uv run --with playwright \
        python scripts/ui_smoke/bolted_mount_smoke.py

or pass the base URL as the first argument.
"""

import json
import sys

from playwright.sync_api import expect, sync_playwright
from project_smoke import BASE

SHEET = {"out_of_plane_thickness_mm": 3.0}
BLADE = {"length_mm": 30.0, "thickness_mm": 0.8, **SHEET}
BAR = {"width_mm": 10.0, "height_mm": 40.0, **SHEET}
LINK = {"length_mm": 76.0, "link_width_mm": 4.0, **SHEET}


def _anchor(id_, role, x, y, **kw):
    return {"id": id_, "role": role, "x_mm": x, "y_mm": y, "force_n": 0.0, "force_axis": "y",
            "max_stroke_mm": 0.0, "motion_axis": "y", "parasitic_budget_mm": 0.0,
            "pin_dofs": ["x", "y", "rz"], **kw}


def _module(id_, kind, x, y, rot, params):
    return {"instance_id": id_, "module_id": kind, "x_mm": x, "y_mm": y, "rotation_deg": rot,
            "parameters": params, "sign_flip": False, "mirror_x": False, "label": None,
            "extra_snap_points": []}


COMPOSITION = {
    "schema_version": 1, "kind": "builder_composition",
    "envelope": {"width_mm": 130.0, "height_mm": 120.0},
    "anchors": [
        _anchor("mount_1", "mount", 63.0, 60.0),
        _anchor("mount_2", "mount", 57.0, 60.0),
        _anchor("input_1", "input", 103.0, 60.0, force_n=1.0, max_stroke_mm=0.5),
        _anchor("output_1", "output", 17.0, 60.0),
    ],
    "modules": [
        _module("b_e", "fixed_guided_blade", 63.0, 60.0, 0.0, BLADE),
        _module("b_w", "fixed_guided_blade", 57.0, 60.0, 180.0, BLADE),
        _module("st_e", "rigid_island", 98.0, 60.0, 0.0, BAR),
        _module("st_w", "rigid_island", 22.0, 60.0, 0.0, BAR),
        _module("top", "rigid_link_straight", 22.0, 80.0, 0.0, LINK),
        _module("bot", "rigid_link_straight", 22.0, 40.0, 0.0, LINK),
    ],
    "connections": [], "groups": [], "mounting_holes": [], "label": "central post",
}


def mount(find, id_):
    return find.evaluate(
        f"JSON.stringify(state.composition.anchors.find(a => a.id === {json.dumps(id_)}))")


def main(base=BASE):
    expect.set_options(timeout=60000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1480, "height": 990})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(base + "/builder")
        find = page.main_frame  # /builder opened directly is the builder itself
        find.locator("#svg-canvas").wait_for(state="attached")
        find.evaluate(
            """comp => { pushHistory(); state.composition = comp; state.realizedProcess = "laser";
                         redraw(); renderRightPane(); }""",
            COMPOSITION,
        )
        card = find.locator(".vcard-mfg")

        # 1. The failure and the offer.
        find.evaluate("runValidate()")
        expect(card).to_contain_text("not manufacturable")
        expect(card).to_contain_text("dropped_piece")
        offers = card.locator("text=bolt it as an island?")
        expect(offers).to_have_count(2)

        # 2. The offer opens mount_1's row; the suggestion changes nothing by itself.
        card.locator(".vcard-mfg-note", has_text="mount_1 is interior").locator("button").click()
        panel = find.locator('.tree-mount-wrap[data-mount-id="mount_1"] .tree-mount-panel')
        expect(panel).to_be_visible()
        panel.locator(".mp-head").fill("6")
        panel.locator(".mp-suggest").click()
        expect(panel).to_contain_text("Fits:")
        expect(panel.locator(".mp-head")).to_have_value("6")  # the typed size survives
        assert "bolted" not in mount(find, "mount_1"), mount(find, "mount_1")

        # 3. Apply, validate, draw, drag, undo.
        panel.locator(".mp-apply").click()
        m1 = json.loads(mount(find, "mount_1"))
        assert m1["ground"] == "bolted" and len(m1["bolt_holes"]) == 2, m1
        assert m1["bolt_head_diameter_mm"] == 6
        expect(find.locator('#svg-canvas .bolt-hole[data-bolt-of="mount_1"]')).to_have_count(2)
        find.evaluate("runValidate()")
        expect(card).to_contain_text("✓ manufacturing-ready")
        expect(card).to_contain_text("grounded on a bolted island")
        before = m1["bolt_holes"][0]
        find.evaluate("""() => { const a = state.composition.anchors.find(x => x.id === "mount_1");
                                 _shiftBoltHoles(a, 1, 0); }""")
        after = json.loads(mount(find, "mount_1"))["bolt_holes"][0]
        assert abs(after["x_mm"] - before["x_mm"] - 1) < 1e-9
        find.evaluate("undo()")
        assert "bolted" not in mount(find, "mount_1"), "undo should restore the frame mount"

        # 4. Toolbar "Bolted mount".
        find.locator("#add-bolted-mount").click()
        new = json.loads(find.evaluate(
            "JSON.stringify(state.composition.anchors[state.composition.anchors.length - 1])"))
        assert new["role"] == "mount" and new["ground"] == "bolted" and new["bolt_holes"] == []
        row = f'.tree-mount-wrap[data-mount-id="{new["id"]}"] .tree-mount-panel'
        expect(find.locator(row)).to_be_visible()

        assert not errors, errors
        browser.close()
    print("bolted mount smoke passed")


if __name__ == "__main__":
    main(*sys.argv[1:2])
