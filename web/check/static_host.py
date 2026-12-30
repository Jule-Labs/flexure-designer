"""Serve web/dist on a local port with its ``_headers`` file applied, as Cloudflare Pages does."""

from __future__ import annotations

import functools
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

Rules = list[tuple[str, list[tuple[str, str]]]]


def parse_headers(text: str) -> Rules:
    """``[(path pattern, [(name, value), ...]), ...]`` in file order."""
    rules: Rules = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            rules.append((line.strip(), []))
        else:
            name, value = line.split(":", 1)
            rules[-1][1].append((name.strip(), value.strip()))
    return rules


def headers_for(rules: Rules, path: str) -> dict[str, str]:
    """Headers of every rule that matches ``path``. A repeated name joins with a comma,
    which for a Content-Security-Policy means that both policies apply."""
    found: dict[str, str] = {}
    for pattern, headers in rules:
        if re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), path):
            for name, value in headers:
                found[name] = f"{found[name]}, {value}" if name in found else value
    return found


class Handler(SimpleHTTPRequestHandler):
    """Static files plus the ``_headers`` rules. Logs only failed requests."""

    rules: Rules = []

    def end_headers(self):
        for name, value in headers_for(self.rules, urlsplit(self.path).path).items():
            self.send_header(name, value)
        super().end_headers()

    def log_request(self, code="-", size="-"):
        if str(code).startswith(("4", "5")):
            print(f"HTTP {code} {self.path}")

    def log_message(self, *args):
        pass


def serve(dist: Path) -> ThreadingHTTPServer:
    rules = parse_headers((dist / "_headers").read_text("utf-8"))
    handler = type("DistHandler", (Handler,), {"rules": rules})
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=dist))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
