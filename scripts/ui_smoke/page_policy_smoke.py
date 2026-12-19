"""Open every page under its Content-Security-Policy in a headless browser (issue #95).

Needs a running server, see CONTRIBUTING.md. The older server is checked too if OLD_BASE is set.
The viewer needs the network for Plotly. BROWSER_CHANNEL="" uses Playwright's own Chromium.
"""

import os

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("STUDIO_BASE", "http://127.0.0.1:8078")
OLD_BASE = os.environ.get("OLD_BASE")
CHANNEL = os.environ.get("BROWSER_CHANNEL", "chrome") or None
OLD_PAGES = ("/", "/gen2/", "/v2a/", "/gen3/", "/gen3/about", "/static/spec-editor-v2.html")


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=CHANNEL, headless=True)
        context = browser.new_context(viewport={"width": 1360, "height": 860})
        blocked, errors = [], []
        context.on("console", lambda m: blocked.append(m.text)
                   if "Content Security Policy" in m.text or "integrity" in m.text else None)
        context.on("weberror", lambda e: errors.append(str(e.error)))

        def visit(url):
            page = context.new_page()
            page.goto(url)
            page.wait_for_timeout(1500)
            assert not blocked, (url, blocked)
            assert not errors, (url, errors)
            return page

        # 1. Every page loads with nothing blocked, also inside the workspace frames.
        for path in ("/", "/studio", "/stage"):
            visit(BASE + path).close()

        # 2. The viewer gets Plotly from the CDN: address and integrity hash both fit.
        page = visit(BASE + "/viewer")
        assert page.evaluate("Plotly.version") == "2.27.0"
        page.close()

        # 3. Fixed inline handlers still run, and the report window opens with its styles.
        page = visit(BASE + "/builder")
        expect(page.locator("#toolbar-prim-group button")).not_to_have_count(0)
        page.evaluate("""() => {
            window.calls = 0;
            window.exportRequirementsReport = () => { window.calls += 1; };
            const box = document.createElement("div");
            box.id = "probe";
            box.innerHTML = '<button onclick="exportRequirementsReport()">Report</button>';
            document.body.append(box);
            box.querySelector("button").click();
        }""")
        assert page.evaluate("window.calls") == 1, "a fixed handler was blocked"
        assert not blocked, blocked

        # 4. Script that is not in the page file does not run.
        page.evaluate("""() => {
            document.getElementById("probe").innerHTML = "<img src=x onerror='window.pwned=1'>";
            const script = document.createElement("script");
            script.textContent = "window.pwned=1";
            document.body.append(script);
        }""")
        page.wait_for_timeout(500)
        assert page.evaluate("window.pwned === undefined"), "foreign script ran"
        assert len(blocked) >= 2, blocked
        blocked.clear()
        page.close()

        # 5. The older server.
        for path in OLD_PAGES if OLD_BASE else ():
            page = visit(OLD_BASE + path)
            if path in ("/", "/static/spec-editor-v2.html"):
                assert page.evaluate("typeof jsyaml.load") == "function"
            page.close()
        browser.close()
    print("Every page works under its policy, and foreign script stays blocked.")


if __name__ == "__main__":
    main()
