"""Scripts from other sites carry a hash, and every page has a working policy (issue #95)."""

import base64
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import flexure_designer
import flexure_designer_gen3
from flexure_designer import server as first_server
from flexure_designer_gen3 import server

PAGES = sorted(page for package in (flexure_designer, flexure_designer_gen3)
               for page in (Path(package.__file__).parent / "static").glob("*.html"))
ROUTES = [(server.app, route) for route in (
    "/", "/builder", "/studio", "/stage", "/viewer", "/static/builder.html", "/static/index.html",
)] + [(first_server.app, route) for route in (
    "/", "/gen2/", "/v2a/", "/gen3/", "/gen3/about", "/static/index.html",
    "/static/spec-editor-v2.html", "/static/result-viewer.html",
)]


class Scripts(HTMLParser):
    """A second, independent reading of a page: its script tags and inline handlers."""

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.external, self.inline, self.handlers = [], [], []
        self._body = None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.handlers += [v for k, v in attrs.items() if k.startswith("on")]
        if tag == "script":
            if "src" in attrs:
                self.external.append(attrs)
            else:
                self._body = ""

    def handle_data(self, data):
        if self._body is not None:
            self._body += data

    def handle_endtag(self, tag):
        if tag == "script" and self._body is not None:
            self.inline.append(self._body)
            self._body = None


def sha256(text):
    return f"'sha256-{base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()}'"


def directives(response):
    parts = response.headers["content-security-policy"].split(";")
    return {name: values for name, *values in (part.split() for part in parts)}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: f"{p.parent.parent.name}/{p.name}")
def test_a_script_from_another_site_is_pinned_and_hashed(page):
    for tag in Scripts(page.read_text(encoding="utf-8")).external:
        if tag["src"].startswith("/static/"):
            continue
        assert re.match(r"https://\S+[@-]\d+\.\d+\.\d+[/.]", tag["src"]), tag["src"]
        assert re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", tag.get("integrity", "")), tag["src"]
        assert tag.get("crossorigin") == "anonymous"


@pytest.mark.parametrize("page", PAGES, ids=lambda p: f"{p.parent.parent.name}/{p.name}")
def test_no_inline_handler_is_built_from_a_value(page):
    # The policy can only allow handlers whose full text is in the file.
    built = [code for code in re.findall(r'\son[a-z]+="([^"]*)"', page.read_text(encoding="utf-8"))
             if "${" in code or re.search(r"'\s*\+|\+\s*'", code)]
    assert built == []


@pytest.mark.parametrize(("app", "route"), ROUTES,
                         ids=lambda v: v if isinstance(v, str) else v.version)
def test_each_page_sends_a_policy_that_fits_it(app, route):
    response = TestClient(app).get(route)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    policy = directives(response)
    allowed = policy["script-src"]
    assert policy["default-src"] == ["'none'"]
    assert policy["base-uri"] == ["'none'"]
    assert not {"'unsafe-inline'", "'unsafe-eval'", "*", "https:", "data:", "blob:"} & set(allowed)
    page = Scripts(response.text)
    for body in page.inline:
        assert sha256(body) in allowed
    for code in page.handlers:
        assert sha256(code) in allowed, code
    for tag in page.external:
        assert tag["src"].startswith("/static/") or tag["src"] in allowed
    assert sha256("alert(1)") not in allowed


def test_handlers_that_the_builder_script_writes_are_allowed():
    allowed = directives(TestClient(server.app).get("/builder"))["script-src"]
    for code in ("runPlateRatio()", "runForceCurve()", "exportRequirementsReport()",
                 "_fcurve.direction = Number(this.value)"):
        assert sha256(code) in allowed, code


@pytest.mark.parametrize(("app", "route", "status"), [
    (server.app, "/healthz", 200),
    (server.app, "/static/studio.js", 200),
    (server.app, "/api/builder/catalog", 200),
    (server.app, "/api/no-such-route", 404),
    (first_server.app, "/api/gen3/archives", 200),
])
def test_other_answers_allow_no_script(app, route, status):
    response = TestClient(app).get(route)
    assert response.status_code == status
    policy = directives(response)
    assert policy["default-src"] == ["'none'"]
    assert "script-src" not in policy


@pytest.mark.parametrize("app", [server.app, first_server.app], ids=["gen3", "gen1"])
def test_the_api_docs_pages_that_load_unpinned_scripts_are_off(app):
    client = TestClient(app)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 200
