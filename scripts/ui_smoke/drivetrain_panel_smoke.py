"""Replayable browser smoke for the 'Drive train' (actuator/sensor co-design) panel.

Real-browser (Playwright) verification of the drive-train panel: loads a real multi-module
design onto the canvas (the fast pinned ground-structure inverter via Generate), opens the
Drive train panel, and drives it two ways:

  1. NEEDS-ONLY (no actuator/sensor chosen) → the panel shows the flexure port + the inverted
     required-capability envelope + catalog fits, with NO pass/fail verdict it can't back up.
  2. WITH a chosen actuator + sensor + output-resolution target → a per-check pass/warn/fail
     scorecard + verdict.

Durable artifact behind the drive-train UI experiment-log claim. Needs a running server:

    PYTHONPATH=src .venv/bin/python -m uvicorn flexure_designer_gen3.server:app --port 8082 &
    DT_SMOKE_BASE=http://localhost:8082 .venv/bin/python scripts/ui_smoke/drivetrain_panel_smoke.py

Exits 0 with "ALL DRIVE-TRAIN ASSERTIONS PASSED" + screenshots under $DT_SMOKE_OUT
(default /tmp/dt_shots) on success; raises AssertionError otherwise.
"""
import os
import time

from playwright.sync_api import sync_playwright
from workspace_view import wait_until

BASE = os.environ.get("DT_SMOKE_BASE", "http://localhost:8082")
URL = f"{BASE}/builder"
OUT = os.environ.get("DT_SMOKE_OUT", "/tmp/dt_shots")
os.makedirs(OUT, exist_ok=True)


def open_generate(page):
    if page.evaluate("document.getElementById('panel-generate').hidden"):
        page.click("#tab-generate")
    page.wait_for_selector("#synth-method", state="visible", timeout=8000)


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.on("console", lambda m: print("  [console]", m.type, m.text) if m.type == "error" else None)
    print(f"opening {URL}")
    page.goto(URL, wait_until="networkidle", timeout=30000)
    time.sleep(1)

    # --- load a real design: the fast pinned inverter (single input/output, 8 modules) ------
    open_generate(page)
    page.select_option("#synth-method", "mechanism")
    page.click("#synth-btn")
    wait_until(page,
        "document.getElementById('example-description') && "
        "document.getElementById('example-description').textContent.includes('inverter')",
        timeout=30000)
    nmod = page.evaluate("state.composition.modules.length")
    print(f"[load] inverter modules on canvas={nmod}")
    assert nmod == 8, f"expected 8 modules, got {nmod}"

    # --- 1) NEEDS-ONLY: open the panel, run Check with no actuator/sensor -------------------
    page.click("#dt-choose-toggle")           # reveal the chooser
    page.wait_for_selector("#dt-actuator", state="visible", timeout=4000)
    # ensure no actuator/sensor selected (defaults are the "none" option)
    page.select_option("#dt-actuator", "")
    page.select_option("#dt-sensor", "")
    page.fill("#dt-out-res", "100")           # 100 nm output target
    page.click("#dt-check-btn")
    wait_until(page,
        "document.getElementById('dt-result') && "
        "document.getElementById('dt-result').textContent.includes('Flexure port')",
        timeout=30000)
    res1 = page.text_content("#dt-result")
    print(f"[needs-only] result snippet: {res1[:240]!r}")
    assert "Flexure port" in res1, "needs-only missing port summary"
    assert "Needs" in res1, "needs-only missing required envelope"
    assert "Catalog fit" in res1, "needs-only missing catalog fits"
    # no actuator chosen → no scorecard verdict claimed
    assert "DRIVE TRAIN OK" not in res1, "needs-only must not claim a pass verdict"
    page.screenshot(path=f"{OUT}/01_needs_only.png")

    # --- 2) WITH a chosen actuator + sensor → full scorecard + verdict ----------------------
    page.select_option("#dt-actuator", "stepper_leadscrew")
    page.select_option("#dt-sensor", "capacitive_probe")
    page.fill("#dt-min-bw", "5")              # also exercise the bandwidth rule-of-thumb check
    page.click("#dt-check-btn")
    # wait for a verdict line to appear (any of the four states)
    wait_until(page,
        "() => { const t = (document.getElementById('dt-result')||{}).textContent || '';"
        " return t.includes('DRIVE TRAIN') && t.includes('Actuator force'); }",
        timeout=30000)
    res2 = page.text_content("#dt-result")
    print(f"[scorecard] result snippet: {res2[:300]!r}")
    assert "Actuator force" in res2, "scorecard missing force check"
    assert "Bandwidth" in res2, "scorecard missing bandwidth check"
    assert "REPRESENTATIVE" in res2, "scorecard missing fidelity caveat"
    verdict_ok = any(v in res2 for v in ("DRIVE TRAIN OK", "see warnings", "MISMATCH"))
    assert verdict_ok, "scorecard missing a verdict"
    page.screenshot(path=f"{OUT}/02_scorecard.png")

    # --- 3) CUSTOM specs: choose "Custom…" and enter datasheet numbers ---------------------
    page.select_option("#dt-actuator", "__custom__")
    page.select_option("#dt-sensor", "__custom__")
    page.wait_for_selector("#dt-act-custom", state="visible", timeout=4000)
    page.fill("#dt-act-force", "200")
    page.fill("#dt-act-stroke", "20")
    page.fill("#dt-act-res", "500")            # 500 nm step
    page.fill("#dt-sen-range", "10")
    page.fill("#dt-sen-res", "20")             # 20 nm sensor resolution
    page.click("#dt-check-btn")
    wait_until(page,
        "() => { const t = (document.getElementById('dt-result')||{}).textContent || '';"
        " return t.includes('Actuator force') && t.includes('DRIVE TRAIN'); }",
        timeout=30000)
    res3 = page.text_content("#dt-result")
    print(f"[custom] result snippet: {res3[:220]!r}")
    assert "Actuator force" in res3, "custom scorecard missing force check"
    assert "200 N" in res3, "custom actuator force not reflected"
    page.screenshot(path=f"{OUT}/04_custom_specs.png")

    # --- 4) stale-result guard: editing the design clears the panel ------------------------
    page.evaluate("() => { const m = state.composition.modules[0]; if (m) removeModule(m.instance_id); }")
    time.sleep(0.3)
    hidden = page.evaluate("document.getElementById('dt-result').hidden")
    print(f"[reset] dt-result hidden after edit={hidden}")
    assert hidden, "drive-train result must clear when the design changes (stale guard)"
    page.screenshot(path=f"{OUT}/05_reset_on_edit.png")

    print("ALL DRIVE-TRAIN ASSERTIONS PASSED")
    browser.close()
