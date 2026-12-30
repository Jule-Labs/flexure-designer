"""The static build gives each page the desktop's Content-Security-Policy (#95, #109).

The policy is a ``<meta>`` tag in the page, except ``frame-ancestors``, which only works as
a header and comes from ``_headers``. The Python worker has a policy of its own there.
"""

from __future__ import annotations

import importlib.util
import json
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest

from flexure_designer.page_policy import page_policy

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_dist = _load("fd_build_dist", "web/tools/build_dist.py")
static_host = _load("fd_static_host", "web/check/static_host.py")


class Tags(HTMLParser):
    """The page's tags in order, read without the build's own string handling."""

    def __init__(self, page):
        super().__init__()
        self.tags = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def directives(policy):
    return {name: values for name, *values in (part.split() for part in policy.split(";"))}


@pytest.fixture(scope="module")
def dist(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    (out / "wheels").mkdir()
    build_dist.build(ROOT, out, "0.0.0")
    return out


@pytest.fixture(scope="module")
def rules(dist):
    return static_host.parse_headers((dist / "_headers").read_text("utf-8"))


def test_every_page_in_the_build_is_covered(dist):
    assert {p.relative_to(dist).as_posix() for p in dist.rglob("*.html")} == set(build_dist.PAGES)


@pytest.mark.parametrize("name", build_dist.PAGES)
def test_a_built_page_has_the_desktop_policy(dist, rules, name):
    raw = (dist / name).read_bytes()
    page = raw.decode("utf-8")
    tags = Tags(page).tags
    policies = [i for i, (tag, attrs) in enumerate(tags)
                if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
    assert len(policies) == 1
    assert policies[0] < min(i for i, (tag, _) in enumerate(tags) if tag == "script")
    assert b'<meta charset="utf-8">' in raw[:1024]  # else the browser may guess the encoding

    sent = directives(tags[policies[0]][1]["content"])
    assert "frame-ancestors" not in sent  # ignored there, with a console error
    header = static_host.headers_for(rules, "/" + name)["Content-Security-Policy"]
    assert {**sent, **directives(header)} == directives(page_policy(page))


def test_the_worker_may_load_only_the_build_and_its_pyodide(dist, rules):
    index_url = json.loads((dist / "static/fd-manifest.json").read_text())["indexURL"]
    page_part, worker_part = static_host.headers_for(
        rules, "/static/fd-worker.mjs")["Content-Security-Policy"].split(", ")
    assert page_part == "frame-ancestors 'self'"
    assert directives(worker_part) == {
        "default-src": ["'none'"],
        "script-src": ["'self'", "'wasm-unsafe-eval'", index_url],
        "connect-src": ["'self'", index_url],
    }


def test_the_check_server_sends_the_headers(dist):
    server = static_host.serve(dist)
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(base + "/static/fd-worker.mjs") as response:
            assert "'wasm-unsafe-eval'" in response.headers["Content-Security-Policy"]
            assert response.headers["X-Content-Type-Options"] == "nosniff"
        with urllib.request.urlopen(base + "/studio/") as response:
            assert response.headers["Content-Security-Policy"] == "frame-ancestors 'self'"
    finally:
        server.shutdown()
        server.server_close()
