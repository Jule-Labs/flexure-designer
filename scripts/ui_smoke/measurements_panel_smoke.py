"""Replayable browser smoke for the 'Sim-to-real' (measurement calibration) builder panel.

Real-browser (Playwright) verification of the Sim-to-real panel (Task 6): loads a real example
design onto the canvas, opens the panel (it lives directly in the inspector — no toggle needed),
captures a prediction, types a MEASURED value for one metric, submits it, and asserts the
predicted-vs-measured % error cell renders. This is the durable artifact behind the Sim-to-real
UI experiment-log claim.

Needs a running server pointed at a scratch measurements dir (never the repo-root one):

    FLEXURE_MEASUREMENTS_DIR=/tmp/s2r_measurements \\
      PYTHONPATH=src .venv/bin/python -m uvicorn flexure_designer_gen3.server:app --port 8083 &
    S2R_SMOKE_BASE=http://localhost:8083 .venv/bin/python scripts/ui_smoke/measurements_panel_smoke.py

Exits 0 with "ALL SIM-TO-REAL ASSERTIONS PASSED" + a screenshot under $S2R_SMOKE_OUT (default
/tmp/s2r_shots) on success; raises AssertionError otherwise.
"""
import os
import time

from playwright.sync_api import sync_playwright
from workspace_view import wait_until

BASE = os.environ.get("S2R_SMOKE_BASE", "http://localhost:8083")
URL = f"{BASE}/builder"
OUT = os.environ.get("S2R_SMOKE_OUT", "/tmp/s2r_shots")
os.makedirs(OUT, exist_ok=True)

LABEL = "smoke_part_pw"
METRIC = "input_stiffness_n_per_mm"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.on("console", lambda m: print("  [console]", m.type, m.text) if m.type == "error" else None)
    print(f"opening {URL}")
    page.goto(URL, wait_until="networkidle", timeout=30000)
    time.sleep(1)

    # --- load a real example design onto the canvas -----------------------------------------
    wait_until(page,
        "document.getElementById('example-select') && "
        "document.getElementById('example-select').options.length > 1",
        timeout=15000)
    page.select_option("#example-select", "single_blade_cantilever")
    wait_until(page, "state.composition.modules.length > 0", timeout=15000)
    nmod = page.evaluate("state.composition.modules.length")
    print(f"[load] single_blade_cantilever modules on canvas={nmod}")
    assert nmod >= 1, f"expected >=1 module, got {nmod}"
    page.screenshot(path=f"{OUT}/01_example_loaded.png")

    # --- Sim-to-real panel is directly visible in the inspector (no toggle) -----------------
    page.wait_for_selector("#s2r-panel", state="visible", timeout=8000)

    # --- capture a prediction -----------------------------------------------------------------
    page.fill("#s2r-label", LABEL)
    page.select_option("#s2r-process", "fdm")
    page.click("#s2r-capture-btn")
    wait_until(page,
        "label => typeof _s2rRecords !== 'undefined' && _s2rRecords.some(r => r.label === label)",
        arg=LABEL, timeout=15000)
    idx = page.evaluate(f"_s2rRecords.findIndex(r => r.label === '{LABEL}')")
    print(f"[capture] record idx={idx}")
    assert idx >= 0, "captured record not found in _s2rRecords"
    predicted = page.evaluate(f"_s2rRecords[{idx}].predicted['{METRIC}']")
    print(f"[capture] predicted {METRIC}={predicted}")
    assert predicted is not None and predicted > 0, "predicted input stiffness missing/zero"
    page.screenshot(path=f"{OUT}/02_captured.png")

    # --- type a measured stiffness + submit ---------------------------------------------------
    measured_val = round(predicted * 1.08, 6)   # deliberately off by +8% so the % error is nonzero
    in_sel = f"#s2r-in-{idx}-{METRIC}"
    page.fill(in_sel, str(measured_val))
    page.click(f"#s2r-records .s2r-rec:nth-child({idx + 1}) button.rq-mini")
    pct_sel = f"#s2r-pct-{idx}-{METRIC}"
    wait_until(page,
        "sel => { const el = document.querySelector(sel); "
        "return el && el.textContent.trim() !== '—' && el.textContent.includes('%'); }",
        arg=pct_sel, timeout=15000)
    pct_text = page.text_content(pct_sel)
    print(f"[submit] % error cell text={pct_text!r}")
    assert "%" in pct_text and pct_text.strip() != "—", "% error cell did not render"
    assert "8.0%" in pct_text or "+8" in pct_text, f"unexpected % error value: {pct_text!r}"
    page.screenshot(path=f"{OUT}/03_pct_error.png")

    # --- sanity: the note area shows no leftover error after a successful submit ------------
    note_hidden = page.evaluate(f"document.getElementById('s2r-note-{idx}').hidden")
    assert note_hidden, "submit note should be hidden after a successful submit"

    print("ALL SIM-TO-REAL ASSERTIONS PASSED")
    browser.close()
