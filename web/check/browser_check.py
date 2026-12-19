"""Headless browser check of web/dist: open the indexer example and run its plate check.

    uv run --no-project --with playwright python web/check/browser_check.py web/dist

Serves web/dist on a local port, opens /builder in headless Chromium (Playwright's
bundled browser, else an installed Chrome in headless mode), loads
examples/indexer-2-3mm-6061.flexure.json through the project dialog, waits for
the beam check that runs in the Python worker and then runs the plate check.
Exit status 0 means both completed without a page error.
"""

from __future__ import annotations

import functools
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "indexer-2-3mm-6061.flexure.json"
BOOT_TIMEOUT_S = 300  # first visit downloads Pyodide and the packages
PLATE_TIMEOUT_S = 900


class Quiet(SimpleHTTPRequestHandler):
    """Log only failed requests."""

    def log_request(self, code="-", size="-"):
        if str(code).startswith(("4", "5")):
            print(f"HTTP {code} {self.path}")

    def log_message(self, *args):
        pass


def serve(dist: Path) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=dist))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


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
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "web" / "dist").resolve()
    server = serve(dist)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    errors, logs = [], []
    with sync_playwright() as playwright:
        browser = launch(playwright)
        page = browser.new_page(viewport={"width": 1480, "height": 1100})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: logs.append(f"{msg.type}: {msg.text}"))
        t0 = time.monotonic()
        page.goto(base + "/builder")
        assert page.locator(".fd-web-footer a[href*='github.com']").count() == 1, "source link"
        page.locator("#project-open").click()
        page.locator("#project-file").set_input_files(str(EXAMPLE))
        # The project opens in a workspace frame; its saved force study is the indexer.
        editor = find(page, "iframe[data-workspace-active]", 60)
        editor = editor.locator("iframe[data-workspace-active]").element_handle().content_frame()
        editor.wait_for_function(
            "() => document.readyState === 'complete' && typeof forceDesign !== 'undefined'",
            timeout=60000)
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
        text = wait_text(status, lambda t: status.get_attribute("data-state") in ("pass", "miss")
                         or "beam check" in t.lower(), BOOT_TIMEOUT_S)
        print(f"beam check in the worker: {status.get_attribute('data-state')} "
              f"after {time.monotonic() - t0:.0f} s: {text}")
        verified = [plate_check(frame, "example")]
        page.screenshot(path=str(dist.parent / "check-indexer.png"), full_page=False)

        if "--example-only" not in sys.argv:
            # The default indexer fits the plate limits, so this check meshes and solves.
            page.close()
            page = browser.new_page(viewport={"width": 1480, "height": 1100})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda msg: logs.append(f"{msg.type}: {msg.text}"))
            page.goto(base + "/builder#indexer")
            frame = find(page, "#fi-status", 60)
            wait_text(frame.locator("#fi-status"),
                      lambda t: "beam check" in t.lower() or "plate" in t.lower(), BOOT_TIMEOUT_S)
            verified.append(plate_check(frame, "default indexer"))
            page.screenshot(path=str(dist.parent / "check-indexer-default.png"), full_page=False)

        # The other workspaces load and their start-up requests run without a traceback.
        for route in ("/studio", "/stage"):
            page.close()
            page = browser.new_page(viewport={"width": 1480, "height": 1100})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda msg: logs.append(f"{msg.type}: {msg.text}"))
            page.goto(base + route)
            page.wait_for_function(
                "() => !document.getElementById('fd-web-status') "
                "|| document.getElementById('fd-web-status').hidden", timeout=BOOT_TIMEOUT_S * 1000)
            page.wait_for_timeout(5000)
            assert page.evaluate("location.pathname") == route, "slash-free workspace path"
            print(f"{route}: loaded, title {page.title()!r}")
        browser.close()
    server.shutdown()
    for line in logs:
        if line.startswith("error") or "[python]" in line:
            print(line[:2000])
    if errors:
        print("page errors:", *errors, sep="\n  ")
    tracebacks = [line for line in logs if "[python]" in line and "Traceback" in line]
    return 0 if all(verified) and not errors and not tracebacks else 1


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
