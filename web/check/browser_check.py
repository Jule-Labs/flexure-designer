"""Headless browser check of web/dist: open the indexer example and run its plate check.

    uv run --no-project --with playwright python web/check/browser_check.py web/dist

Serves web/dist on a local port with its ``_headers`` applied, opens /builder in headless
Chromium (Playwright's bundled browser, else an installed Chrome in headless mode), loads
examples/indexer-2-3mm-6061.flexure.json through the project dialog, waits for the beam
check that runs in the Python worker, downloads the unverified outline and then runs the
plate check. The default indexer, /studio and /stage follow. ``--part example``, ``indexer``
or ``workspaces`` runs one part, so that the parts can run side by side.
Exit status 0 means that all of it completed without a page error and that no
Content-Security-Policy blocked anything. At the end the check makes one forbidden request
from the page and one from the worker, to show that both policies are in force.
"""

from __future__ import annotations

import argparse
import sys
import time
import zipfile
from pathlib import Path

from playwright.sync_api import Error, sync_playwright
from static_host import serve

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ui_smoke"))
from workspace_view import wait_until  # noqa: E402

EXAMPLE = ROOT / "examples" / "indexer-2-3mm-6061.flexure.json"
BOOT_TIMEOUT_S = 300  # first visit downloads Pyodide and the packages
PLATE_TIMEOUT_S = 900
PARTS = ("example", "indexer", "workspaces")

# The status bar appears with the first boot message and hides when Python is ready.
READY = "document.getElementById('fd-web-status')?.hidden === true"
# A worker's policy errors do not reach the page's console, so record them there.
WATCH_WORKER = """() => {
    self.fdBlocked = [];
    self.addEventListener("securitypolicyviolation",
        (e) => self.fdBlocked.push(e.violatedDirective + " " + e.blockedURI));
}"""
# Resolves to the directive that blocked a request to another site, else to null.
FORBIDDEN_REQUEST = """() => new Promise((resolve) => {
    self.addEventListener("securitypolicyviolation", (e) => resolve(e.violatedDirective),
        {once: true});
    fetch("https://blocked.invalid/").catch(() => setTimeout(() => resolve(null), 2000));
})"""
SYNTHESIZE = """async () => {
    const answer = await fetch("/api/builder/synthesize", {method: "POST",
        headers: {"content-type": "application/json"},
        body: JSON.stringify({method: "fact", spec: {kind: "bad"}})});
    return [answer.status, (await answer.json()).synthesized];
}"""


def launch(playwright):
    try:
        return playwright.chromium.launch(headless=True)
    except Error:
        return playwright.chromium.launch(channel="chrome", headless=True)


def find(page, selector, timeout_s):
    """The first frame (top page or a workspace frame) that shows ``selector``."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for frame in page.frames:
            try:
                if frame.locator(selector).first.is_visible():
                    return frame
            except Error:
                continue
        page.wait_for_timeout(500)
    raise TimeoutError(f"{selector} did not appear within {timeout_s} s")


def wait_text(locator, done, timeout_s):
    deadline = time.monotonic() + timeout_s
    text = ""
    while time.monotonic() < deadline:
        text = locator.text_content() or ""
        if done(text):
            return text
        locator.page.wait_for_timeout(1000)
    raise TimeoutError(f"timed out; last text: {text!r}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dist", type=Path, nargs="?", default=ROOT / "web" / "dist")
    ap.add_argument("--part", choices=PARTS, action="append")
    args = ap.parse_args()
    dist, parts = args.dist.resolve(), args.part or PARTS
    server = serve(dist)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    errors, logs, blocked, verified = [], [], [], []
    with sync_playwright() as playwright:
        browser = launch(playwright)

        def visit(route):
            page = browser.new_page(viewport={"width": 1480, "height": 1100})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda msg: logs.append(f"{msg.type}: {msg.text}"))
            page.goto(base + route)
            deadline = time.monotonic() + 30
            while not page.workers and time.monotonic() < deadline:
                page.wait_for_timeout(50)
            page.workers[0].evaluate(WATCH_WORKER)
            return page

        def leave(page):
            seen = page.workers[0].evaluate("self.fdBlocked")
            assert seen is not None, "the worker restarted, so Python lost the session"
            blocked.extend(f"worker: {item}" for item in seen)
            page.close()

        if "example" in parts:
            t0 = time.monotonic()
            page = visit("/builder")
            assert page.locator(".fd-web-footer a[href*='github.com']").count() == 1, "source link"
            page.locator("#project-open").click()
            page.locator("#project-file").set_input_files(str(EXAMPLE))
            # The project opens in a workspace frame; its saved force study is the indexer.
            active = "iframe[data-workspace-active]"
            top = find(page, active, 60)
            editor = top.locator(active).element_handle().content_frame()
            wait_until(editor, "document.readyState === 'complete' "
                               "&& typeof forceDesign !== 'undefined'", timeout=60000)
            # The saved study is restored after the page loads; reopen until it shows.
            frame = None
            for _ in range(12):
                try:
                    editor.locator("#force-design-open").click(timeout=3000)
                    frame = find(page, "#fi-status", 5)
                    break
                except (TimeoutError, Error):
                    continue
            if frame is None:
                raise TimeoutError("the indexer study did not open")
            status = frame.locator("#fi-status")
            # A loaded project asks for a recheck before it shows results.
            if frame.locator("#fi-recheck").is_visible():
                frame.locator("#fi-recheck").click()
            text = wait_text(
                status, lambda t: status.get_attribute("data-state") in ("pass", "miss")
                or "beam check" in t.lower(), BOOT_TIMEOUT_S)
            print(f"beam check in the worker: {status.get_attribute('data-state')} "
                  f"after {time.monotonic() - t0:.0f} s: {text}")
            download_outline(page, frame, dist.parent / "check-outline.zip")
            verified.append(plate_check(frame, "example"))
            page.screenshot(path=str(dist.parent / "check-indexer.png"), full_page=False)
            leave(page)

        if "indexer" in parts:
            # The default indexer, opened without a project.
            page = visit("/builder#indexer")
            frame = find(page, "#fi-status", 60)
            wait_text(frame.locator("#fi-status"),
                      lambda t: "beam check" in t.lower() or "plate" in t.lower(), BOOT_TIMEOUT_S)
            verified.append(plate_check(frame, "default indexer"))
            page.screenshot(path=str(dist.parent / "check-indexer-default.png"), full_page=False)
            leave(page)

        if "workspaces" in parts:
            # The other workspaces load and their start-up requests run without a traceback.
            for route in ("/studio", "/stage"):
                page = visit(route)
                wait_until(page, READY, timeout=BOOT_TIMEOUT_S * 1000)
                page.wait_for_timeout(5000)
                assert page.evaluate("location.pathname") == route, "slash-free workspace path"
                print(f"{route}: loaded, title {page.title()!r}")
                # On the desktop this route solves in a child process.
                solved = page.evaluate(SYNTHESIZE)
                assert solved == [200, False], f"synthesize answered {solved}"
                leave(page)

        blocked += [line for line in logs if "Content Security Policy" in line
                    or "Content-Security-Policy" in line or "integrity" in line]
        # Last, because it logs a policy message on purpose.
        page = visit("/studio")
        in_force = [page.evaluate(FORBIDDEN_REQUEST), page.workers[0].evaluate(FORBIDDEN_REQUEST)]
        print(f"request to another site blocked by: page {in_force[0]}, worker {in_force[1]}")
        browser.close()
    server.shutdown()
    for line in logs:
        if line.startswith("error") or "[python]" in line:
            print(line[:2000])
    if errors:
        print("page errors:", *errors, sep="\n  ")
    print("blocked by a policy:", *(blocked or ["nothing"]), sep="\n  ")
    tracebacks = [line for line in logs if "[python]" in line and "Traceback" in line]
    passed = (all(verified) and not errors and not tracebacks and not blocked
              and in_force == ["connect-src", "connect-src"])
    return 0 if passed else 1


def download_outline(page, frame, target: Path) -> None:
    """Before a plate check the page offers the outline, labelled unverified (#8, #86)."""
    with page.expect_download(timeout=BOOT_TIMEOUT_S * 1000) as info:
        frame.locator("#fi-unverified").click()
    info.value.save_as(target)
    with zipfile.ZipFile(target) as files:
        assert files.testzip() is None
        names = files.namelist()
    assert any(name.endswith(".dxf") for name in names), names
    print(f"download {info.value.suggested_filename}: {', '.join(names)}")


def plate_check(frame, label: str) -> bool:
    """Run the plate check; True when the worker returned a fresh plate result."""
    t0 = time.monotonic()
    frame.locator("#fi-verify").click()
    basis = frame.locator("#fi-basis")
    job = frame.locator("#fi-job")
    wait_text(job, lambda t: "complete" in t or "stopped" in t or "error" in t.lower(),
              PLATE_TIMEOUT_S)
    text = basis.text_content() or ""
    print(f"{label} plate check ({time.monotonic() - t0:.0f} s): {job.text_content()}")
    print(f"  basis: {text}")
    return text.startswith("Fresh browser solve")


if __name__ == "__main__":
    sys.exit(main())
