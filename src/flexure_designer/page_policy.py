"""Content-Security-Policy for the HTML pages that ship with the package (issue #95).

The pages hold inline scripts and fixed inline handlers such as ``onclick="undo()"``. The
policy lists the SHA-256 hash of each one, read from the page file itself, so an edit to a
page needs no second step. Anything else is blocked: a script or handler that arrives in a
design file, a stored run or a server message has no hash here.

Both local servers use this module. It has no dependency on either, so a static build can
call ``page_policy`` for its own headers.
"""
from __future__ import annotations

import base64
import hashlib
import html
import re
from functools import lru_cache
from pathlib import Path

from fastapi.responses import HTMLResponse

HEADER = "Content-Security-Policy"

# For every answer that is not one of our pages: data, downloads, errors. Nothing in them may
# run as script when a browser opens the address directly.
DATA_POLICY = ("default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
               "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")

_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*["']([^"']+)["']""", re.I)
# Also finds the fixed handlers inside script text that the page later writes as markup. A
# handler built from a value gets a hash that matches nothing, so the browser blocks it.
_HANDLER = re.compile(r'\son[a-z]+="([^"]*)"')


def _hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


@lru_cache(maxsize=32)
def page_policy(page: str) -> str:
    """The policy for one complete HTML page. Line endings must be ``\\n``."""
    sources = ["'self'"]
    for attributes, body in _SCRIPT.findall(page):
        src = _SRC.search(attributes)
        if src is None:
            sources.append(_hash(body))
        elif src[1].startswith("https://"):
            sources.append(src[1])  # this exact file; the tag carries its integrity hash
    handlers = {_hash(html.unescape(code)) for code in _HANDLER.findall(page)}
    if handlers:
        sources += ["'unsafe-hashes'", *sorted(handlers)]
    return "; ".join([
        "default-src 'none'",
        "script-src " + " ".join(dict.fromkeys(sources)),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "frame-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    ])


def page_response(path: Path, replace: dict[str, str] | None = None) -> HTMLResponse:
    """Serve a page file with its policy. ``replace`` fills fixed placeholders first."""
    # read_text turns the CRLF of a Windows checkout into "\n". A browser does the same before
    # it hashes a script, so the policy matches on every platform.
    page = path.read_text(encoding="utf-8")
    for key, value in (replace or {}).items():
        page = page.replace(key, value)
    return html_response(page)


def html_response(page: str) -> HTMLResponse:
    return HTMLResponse(page, headers={HEADER: page_policy(page)})


class DataPolicyMiddleware:
    """Add ``DATA_POLICY`` to each answer that has no policy of its own.

    A plain ASGI wrapper: it changes one header and never touches the body, so streamed
    answers and disconnect checks work as before.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_policy(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                if b"content-security-policy" not in present:
                    headers.append((b"content-security-policy", DATA_POLICY.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_policy)
