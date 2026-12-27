"""Replayable browser smoke for the 'Synthesize from a goal' builder panel.

Real-browser (Playwright) verification of the Generate UI synthesis panel: drives the
panel with actual clicks/selects and asserts the result loads onto the canvas. Exercises
mechanism (fast pinned build), FACT y-guide (LIVE realized FEA ~20s), and a fail-closed
no-go (FACT-impossible XY). This is the durable artifact behind the Generate-UI experiment
log's browser-verification claim (committed per Codex Low, 2026-06-18).

Usage — needs a running server (the live ASGI path, NOT TestClient, exercises the gmsh
main-thread async behavior):

    PYTHONPATH=src .venv/bin/python -m uvicorn flexure_designer_gen3.server:app --port 8081 &
    SYNTH_SMOKE_BASE=http://localhost:8081 .venv/bin/python scripts/ui_smoke/synthesize_panel_smoke.py

Exits 0 with "ALL UI ASSERTIONS PASSED" + screenshots under $SYNTH_SMOKE_OUT (default
/tmp/synth_shots) on success; raises AssertionError otherwise.
"""
import os
import time
from playwright.sync_api import sync_playwright
from workspace_view import wait_until

BASE = os.environ.get("SYNTH_SMOKE_BASE", "http://localhost:8081")
URL = f"{BASE}/builder"
OUT = os.environ.get("SYNTH_SMOKE_OUT", "/tmp/synth_shots")
os.makedirs(OUT, exist_ok=True)

def open_generate(page):
    # Open the Generate modal. Idempotent: if it's already open (e.g. after a no-go that
    # keeps the modal up), the toolbar button is behind the backdrop, so don't re-click.
    if page.evaluate("document.getElementById('panel-generate').hidden"):
        page.click("#tab-generate")
    page.wait_for_selector("#synth-method", state="visible", timeout=8000)

def synth(page, method, fact_kind=None):
    page.select_option("#synth-method", method)
    if fact_kind:
        page.select_option("#synth-fact-kind", fact_kind)
    page.click("#synth-btn")

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.environ.get("SYNTH_SMOKE_CHANNEL"), headless=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.on("console", lambda m: print("  [console]", m.type, m.text) if m.type == "error" else None)
    print(f"opening {URL}")
    page.goto(URL, wait_until="networkidle", timeout=30000)
    time.sleep(1)

    # --- 1) MECHANISM (fast pinned + durable verdict) ------------------------
    open_generate(page)
    # show the panel itself before running
    page.screenshot(path=f"{OUT}/01_panel_open.png")
    synth(page, "mechanism")
    # mechanism is fast; wait for the description to populate
    wait_until(page,
        "document.getElementById('example-description') && "
        "document.getElementById('example-description').textContent.includes('inverter')",
        timeout=30000)
    desc = page.text_content("#example-description")
    nmod = page.evaluate("state.composition.modules.length")
    print(f"[mechanism] desc={desc!r}")
    print(f"[mechanism] canvas modules={nmod}")
    assert "inverter" in desc and "verified" in desc, "mechanism desc missing verdict"
    assert nmod == 8, f"expected 8 modules on canvas, got {nmod}"
    time.sleep(0.6)
    page.screenshot(path=f"{OUT}/02_mechanism_loaded.png")

    # --- 2) FACT y-guide (LIVE realized verify ~20s) -------------------------
    open_generate(page)
    with page.expect_response("**/api/builder/synthesize", timeout=90000) as verify:
        synth(page, "fact", "y_guide")
    measured = verify.value.json()["verdict"]["ratio"]
    wait_until(page,
        "document.getElementById('example-description') && "
        "document.getElementById('example-description').textContent.includes('ratio')",
        timeout=90000)
    desc = page.text_content("#example-description")
    nmod = page.evaluate("state.composition.modules.length")
    print(f"[fact y-guide] desc={desc!r}")
    print(f"[fact y-guide] canvas modules={nmod}")
    assert measured > 50 and f"{measured:.0f}×" in desc and "✓ verified" in desc, desc
    time.sleep(0.6)
    page.screenshot(path=f"{OUT}/03_fact_yguide_loaded.png")

    # --- 3) FAIL-CLOSED no-go (FACT-impossible XY) ---------------------------
    # Inject the impossible spec directly to exercise the no-go UI branch
    # (the UI offers no XY option by design; this drives runSynthesize with it).
    open_generate(page)
    page.evaluate("""
      () => { window.__origBody = _synthRequestBody;
              _synthRequestBody = () => ({method:'fact', spec:{kind:'xy_translation'}}); }
    """)
    page.click("#synth-btn")
    wait_until(page,
        "document.getElementById('synth-status') && "
        "document.getElementById('synth-status').textContent.includes('No-go')",
        timeout=30000)
    status = page.text_content("#synth-status")
    print(f"[fail-closed] status={status!r}")
    assert "No-go" in status, "expected a No-go message"
    page.evaluate("() => { _synthRequestBody = window.__origBody; }")
    page.screenshot(path=f"{OUT}/04_failclosed_nogo.png")

    # --- 5) TOGGLE second-equilibrium viewer ------------------------------
    open_generate(page)
    synth(page, "bistable")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('second unloaded equilibrium')",
        timeout=60000)
    page.check("#bistable-mode-cb")
    wait_until(page,
        "document.getElementById('bistable-deform-path') && "
        "document.getElementById('bistable-deform-path').getAttribute('d') && "
        "document.getElementById('bistable-deform-path').getAttribute('d').length > 50",
        timeout=60000)
    binfo = page.text_content("#bistable-info")
    print(f"[bistable viewer] info={binfo!r}")
    assert "Path peak" in binfo and "unstable" in binfo, "bistable viewer metrics missing"
    # the force-displacement sparkline panel renders (curve + 3 markers: peak + 2 equilibria)
    wait_until(page,
        "document.getElementById('bistable-fd-panel') && "
        "!document.getElementById('bistable-fd-panel').hidden", timeout=60000)
    n_markers = page.evaluate("document.querySelectorAll('#bistable-fd-svg circle').length")
    has_curve = page.evaluate("!!document.querySelector('#bistable-fd-svg polyline')")
    print(f"[fd sparkline] curve={has_curve} markers={n_markers}")
    assert has_curve and n_markers == 3, "fd sparkline missing curve or peak+2-well markers"
    page.screenshot(path=f"{OUT}/06_bistable_second_state.png")
    page.uncheck("#bistable-mode-cb")
    assert page.evaluate("document.getElementById('bistable-fd-panel').hidden"), \
        "fd panel must hide on uncheck"

    # --- 6) RACE GUARD: a delayed bistable response must NOT repaint a stale
    #        overlay after a different (non-bistable) design is loaded (reviewer P1).
    def _delay(route):
        time.sleep(1.5)
        route.continue_()
    page.route("**/api/builder/bistable_states", _delay)
    open_generate(page)
    synth(page, "bistable")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('second unloaded equilibrium')",
        timeout=60000)
    page.check("#bistable-mode-cb")          # fires the DELAYED request
    time.sleep(0.2)
    open_generate(page)
    synth(page, "mechanism")                 # load a non-bistable mid-flight
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('inverter')",
        timeout=30000)
    time.sleep(2.0)                          # let the stale response resolve
    leaked = page.evaluate("document.getElementById('bistable-deform-layer') !== null")
    print(f"[race guard] stale overlay leaked={leaked} (must be False)")
    assert not leaked, "stale bistable overlay leaked onto a non-bistable design (P1)"
    page.unroute("**/api/builder/bistable_states")

    # --- 7) DIRECT-LOAD LEAK GUARD: loading an architecture (a path that does NOT
    #        go through _loadCompositionIntoState) while the bistable viewer is active
    #        must clear the overlay + sparkline + checkbox (reviewer P1, sparkline pass).
    open_generate(page)
    synth(page, "bistable")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('second unloaded equilibrium')",
        timeout=60000)
    page.check("#bistable-mode-cb")
    wait_until(page,
        "document.getElementById('bistable-fd-panel') && "
        "!document.getElementById('bistable-fd-panel').hidden", timeout=60000)
    # load an architecture via the catalog path (loadArchitecture, not the synth panel)
    page.evaluate("loadArchitecture('xy_stage')")
    wait_until(page, "state.composition.label.length >= 0", timeout=10000)
    time.sleep(0.4)
    leaked_panel = page.evaluate("!document.getElementById('bistable-fd-panel').hidden")
    leaked_layer = page.evaluate("document.getElementById('bistable-deform-layer') !== null")
    still_checked = page.evaluate("document.getElementById('bistable-mode-cb').checked")
    print(f"[direct-load guard] panel_leaked={leaked_panel} overlay_leaked={leaked_layer} still_checked={still_checked}")
    assert not leaked_panel and not leaked_layer and not still_checked, \
        "bistable viewer leaked across a direct architecture load (P1)"

    # --- 8) FORCE-AWARE DRIVE ("force feel"): drag the slider to reach the toggle's 2nd
    #        unloaded position, with a live drive-force + bending-stress readout.
    def _drag(frac):
        page.evaluate(
            "(f) => { const s=document.getElementById('input-slider');"
            " s.value=String(parseFloat(s.max)*f);"
            " s.dispatchEvent(new Event('input',{bubbles:true})); }", frac)

    open_generate(page)
    synth(page, "bistable")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('second unloaded equilibrium')",
        timeout=60000)
    # Force feel is OPT-IN (default OFF, so the normal bidirectional+synced slider is the
    # default for every flexure). Turn it on to exercise the force-aware drive.
    assert not page.evaluate("document.getElementById('forcefeel-mode-cb').checked"), \
        "force feel should be default-OFF (the normal slider is the default)"
    page.check("#forcefeel-mode-cb")             # checking it fetches the path + activates
    wait_until(page, "state.forceFeel===true && !!state.driveRef", timeout=60000)
    assert page.evaluate("state.driveRef.has_snap") is True
    # the effort warp must be strictly monotonic and map exactly [0,1] (reviewer P3)
    eff_ok = page.evaluate(
        "() => { const e=state.driveRef.effort; if(Math.abs(e[0])>1e-9||Math.abs(e[e.length-1]-1)>1e-9) return false;"
        " for(let i=1;i<e.length;i++) if(e[i]<=e[i-1]) return false; return true; }")
    assert eff_ok, "effort warp must be strictly increasing from 0 to 1"
    _drag(1.0)                                   # full push → reaches the 2nd equilibrium
    page.wait_for_timeout(250)
    u_full = float(page.text_content("#slider-readout"))
    ff_info = page.text_content("#forcefeel-info")
    print(f"[force feel] full push u={u_full} mm  info={ff_info!r}")
    second = page.evaluate("state.driveRef.second_state_u_mm")
    assert abs(u_full - second) < 0.5, f"slider max must reach the 2nd state ({second}), got {u_full}"
    assert "drive" in ff_info and "bend" in ff_info, "force-feel readout missing force/stress"
    page.screenshot(path=f"{OUT}/12_force_feel.png")
    # geometry edit invalidates the cached drive path so the next scrub re-fetches (reviewer P1)
    page.evaluate("invalidatePreview()")
    assert page.evaluate("state.driveRef===null && state.forceFeel===false"), \
        "a geometry edit (invalidatePreview) must clear the force-feel drive cache"
    print("[force feel] geometry edit invalidates the drive cache")
    # re-activate for the toggle-off check
    _drag(0.3)
    wait_until(page, "state.forceFeel===true && !!state.driveRef", timeout=60000)
    # toggle off → overlay gone, linear slider restored
    page.uncheck("#forcefeel-mode-cb")
    page.wait_for_timeout(200)
    assert page.evaluate("state.forceFeel") is False
    assert page.evaluate("document.getElementById('forcefeel-deform-layer')===null"), \
        "force-feel overlay must clear on toggle off"

    # multi-input flexure: force feel is unavailable (single-input only), reported honestly.
    # The toggle auto-unchecks itself, so invoke it directly and verify the bounce + note.
    page.evaluate("loadArchitecture('precision_xy')")
    page.wait_for_timeout(400)
    page.evaluate(
        "() => { const cb=document.getElementById('forcefeel-mode-cb');"
        " cb.checked=true; setForceFeelMode(true); }")
    wait_until(page,
        "document.getElementById('forcefeel-info') && "
        "document.getElementById('forcefeel-info').textContent.includes('single-input')",
        timeout=15000)
    assert page.evaluate("document.getElementById('forcefeel-mode-cb').checked") is False, \
        "force feel must auto-uncheck on a multi-input design"
    print("[force feel] multi-input correctly reports single-input-only")

    # --- 9) GENERATE MODAL + persistent synth-results gallery (redesign) ----
    # The modal is centered with a backdrop; earlier synthesized results persist as
    # reloadable cards (the synth-results-not-listed gap the user reported).
    page.click("#tab-generate")
    page.wait_for_selector("#synth-results", state="visible", timeout=8000)
    backdrop = page.evaluate("!document.getElementById('gen-backdrop').hidden")
    centered = page.evaluate(
        "(()=>{const r=document.getElementById('panel-generate').getBoundingClientRect();"
        " return Math.abs((r.left+r.width/2) - window.innerWidth/2) < 30 && r.width > 600;})()")
    cards = page.evaluate("document.querySelectorAll('#synth-results .synth-result-card').length")
    print(f"[generate modal] backdrop={backdrop} centered={centered} gallery_cards={cards}")
    assert backdrop and centered, "Generate panel should be a centered modal with a backdrop"
    assert cards >= 1, "synthesized results must persist in the gallery"
    # clicking a result card reloads it + closes the modal
    page.evaluate("document.querySelector('#synth-results .synth-result-card').click()")
    page.wait_for_timeout(300)
    assert page.evaluate("document.getElementById('panel-generate').hidden"), \
        "clicking a result card should close the modal"
    print("[generate modal] result card reloads + closes")

    # --- 10) gallery cap / newest-first / honesty / exact-reload (reviewer Low) ----
    # Inject 25 synthetic results with distinct labels + compositions; assert the cap (24),
    # newest-first order, the badge matches `verified`, and clicking an OLD card loads that
    # exact stored composition (not the current canvas).
    page.evaluate("""() => {
      _synthResults.length = 0;
      for (let i = 0; i < 25; i++) {
        _addSynthResult({
          method: 'mechanism', headline: 'synthetic ' + i,
          tier: 'tier ' + i, verified: (i % 2 === 0),
          composition: { schema_version: 1, kind: 'builder_composition',
            envelope: { width_mm: 50, height_mm: 50 }, anchors: [], modules: [],
            connections: [], groups: [], mounting_holes: [], label: 'SYN-' + i,
            snap_tolerance_mm: 0.5, input_stroke_tolerance_frac: 0.05 },
        });
      }
    }""")
    page.click("#tab-generate") if page.evaluate("document.getElementById('panel-generate').hidden") else None
    page.wait_for_selector("#synth-results", state="visible", timeout=8000)
    gstate = page.evaluate("""() => {
      const cards = [...document.querySelectorAll('#synth-results .synth-result-card')];
      return {
        n: cards.length,
        firstTier: cards[0].querySelector('.src-tier').textContent,
        firstBadgeOk: cards[0].querySelector('.src-badge').classList.contains('ok'),
        lastTier: cards[cards.length-1].querySelector('.src-tier').textContent,
      };
    }""")
    print(f"[gallery] cap/order: {gstate}")
    assert gstate["n"] == 24, "gallery must cap at 24"
    # newest-first: i=24 (verified even→ok badge) is first; oldest KEPT is i=1 (i=0 dropped by cap)
    assert gstate["firstTier"] == "tier 24" and gstate["firstBadgeOk"], "newest-first + verified badge honesty"
    assert gstate["lastTier"] == "tier 1", "cap drops the oldest (i=0), keeps i=1 last"
    # click an older card → loads its EXACT stored composition
    page.evaluate("document.querySelectorAll('#synth-results .synth-result-card')[10].click()")
    page.wait_for_timeout(250)
    loaded_label = page.evaluate("state.composition.label")
    print(f"[gallery] old-card reload → composition.label={loaded_label!r}")
    assert loaded_label.startswith("SYN-"), "clicking an old card must load its exact stored composition"

    # --- 11) ROBUSTNESS / manufacturing-yield panel -------------------------
    # Synthesize a single-input flexure, run the on-demand yield analysis, assert it reports a
    # batch-yield % + the linear-regime fidelity label.
    open_generate(page)
    synth(page, "fact", "y_guide")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('compliance ratio')", timeout=90000)
    page.wait_for_timeout(300)
    page.click("#rb-run-btn")
    wait_until(page, "document.querySelector('#rb-result .rb-pct') !== null", timeout=30000)
    rb_pct = page.text_content("#rb-result .rb-pct")
    rb_note = page.text_content("#rb-result .rb-note")
    rb_rows = page.text_content("#rb-result .rb-rows")
    print(f"[robustness] yield={rb_pct}  note={rb_note!r}")
    assert "%" in rb_pct and "linear-regime" in rb_note, "robustness panel missing yield/fidelity"
    assert "binding" in rb_rows and "driver" in rb_rows, "robustness rows (binding/driver) missing"
    # stale-result guard: loading a different design clears the yield (reviewer High)
    page.evaluate("loadArchitecture('xy_stage')")
    page.wait_for_timeout(400)
    assert page.evaluate("document.getElementById('rb-result').hidden"), \
        "robustness result must clear when a different design is loaded"
    print("[robustness] result clears on design load")

    # --- 12) REQUIREMENTS scorecard + one-click report (#4) -----------------
    open_generate(page)
    synth(page, "bistable")
    wait_until(page,
        "document.getElementById('example-description').textContent.includes('second unloaded equilibrium')", timeout=60000)
    page.wait_for_timeout(300)
    page.click("#rq-check-btn")
    wait_until(page, "document.querySelector('#rq-result .rq-verdict') !== null", timeout=40000)
    rq_rows = " ".join(page.eval_on_selector_all(
        "#rq-result .rq-row", "els => els.map(e => e.textContent)"))
    print(f"[requirements] verdict={page.text_content('#rq-result .rq-verdict')!r}")
    assert "Batch yield" in rq_rows and "Resonance" in rq_rows and "Fatigue" in rq_rows, \
        "requirements scorecard missing rows"
    assert "unavailable" not in rq_rows, "yield/dynamics should compute (partial-spec merge)"
    scope = page.text_content("#rq-result .rq-scope")
    assert "excludes out-of-plane payload modes" in scope
    assert "of 200 simulated samples passed" in scope
    # export report opens a printable window with the scorecard + fidelity caveat
    with ctx.expect_page() as pop:
        page.click("#rq-result .rq-export button")
    rep = pop.value
    rep.wait_for_load_state("domcontentloaded")
    rep.wait_for_timeout(400)
    rep_content = rep.content()
    assert "Scorecard" in rep_content and "Fidelity" in rep_content, "report missing scorecard/fidelity"
    assert scope in rep_content
    mixed = page.evaluate("""requirementsScope({ok: true, n_samples: 200, yield_frac: 0.315,
        fail_breakdown: {min_feature: 62, stress: 96}})""")
    assert "63 of 200" in mixed and "stress 96, minimum feature size 62" in mixed
    assert "more than one check" in mixed
    stock = page.evaluate("""requirementsScope({ok: true, n_samples: 200, yield_frac: 0.9,
        fail_breakdown: {stock: 20}})""")
    assert "outside the plywood stock range 20" in stock
    print("[requirements] report exports with scorecard + fidelity caveat")
    rep.close()
    base_verdict = page.text_content("#rq-result .rq-verdict")
    assert "MEETS" in base_verdict and "DOES NOT" not in base_verdict, "bistable should MEET at defaults"
    # verdict honesty: an unmeetable target → NOT "MEETS" (reviewer High)
    page.evaluate("() => { document.getElementById('rq-targets').hidden=false; "
                  "document.getElementById('rq-min-hz').value='99999'; }")
    page.click("#rq-check-btn")
    wait_until(page, "document.querySelector('#rq-result .rq-verdict') && "
        "!document.querySelector('#rq-result .rq-verdict').textContent.includes('MEETS REQUIREMENTS')", timeout=40000)
    print(f"[requirements] failing target → {page.text_content('#rq-result .rq-verdict')!r}")
    # edit-clears: removing a module (a path that bypasses invalidatePreview) clears the scorecard
    page.click("#rq-check-btn")
    wait_until(page, "document.querySelector('#rq-result .rq-verdict') !== null", timeout=40000)
    page.evaluate("() => { const m = state.composition.modules[0]; if (m) removeModule(m.instance_id); }")
    page.wait_for_timeout(300)
    assert page.evaluate("document.getElementById('rq-result').hidden"), \
        "requirements result must clear when a module is removed (reviewer High)"
    print("[requirements] result clears on module removal")
    # stale-guard: loading a different design clears the requirements result
    page.evaluate("loadArchitecture('xy_stage')")
    page.wait_for_timeout(400)
    assert page.evaluate("document.getElementById('rq-result').hidden"), \
        "requirements result must clear on design load"

    print("\nALL UI ASSERTIONS PASSED")
    browser.close()
