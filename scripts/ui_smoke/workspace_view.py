"""Find an active workspace while retaining the browser page for browser events."""

import time

from playwright.sync_api import Error, Frame, Page


def workspace_view(page: Page, number: int) -> Frame:
    name = f"flexure-view-{number}"
    view = page.locator(f'iframe[name="{name}"][data-workspace-active]')
    view.wait_for()
    frame = view.element_handle().content_frame()
    assert frame is not None, f"Missing workspace frame {name}"
    return frame


def wait_until(view: Page | Frame, expression: str, arg=None, timeout: float = 30000) -> None:
    """Wait until a script expression is true. ``timeout`` is in milliseconds.

    Playwright's ``wait_for_function`` calls ``eval`` in the page, which the page's
    Content-Security-Policy blocks. ``evaluate`` does not.
    """
    end = time.monotonic() + timeout / 1000
    while True:
        try:
            if view.evaluate(expression, arg):
                return
        except Error as e:
            if "context was destroyed" not in str(e):  # the page is still navigating
                raise
        assert time.monotonic() < end, f"Timed out after {timeout:.0f} ms: {expression}"
        view.wait_for_timeout(50)
