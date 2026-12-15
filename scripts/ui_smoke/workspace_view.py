"""Find an active workspace while retaining the browser page for browser events."""

from playwright.sync_api import Frame, Page


def workspace_view(page: Page, number: int) -> Frame:
    name = f"flexure-view-{number}"
    view = page.locator(f'iframe[name="{name}"][data-workspace-active]')
    view.wait_for()
    frame = view.element_handle().content_frame()
    assert frame is not None, f"Missing workspace frame {name}"
    return frame
