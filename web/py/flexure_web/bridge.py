"""Dispatch one HTTP-shaped request to the ASGI app inside the worker.

The page-side shim sends ``(method, path, headers, body)`` and receives the
status, headers and body chunks through ``emit``. Streaming responses (NDJSON
progress) are forwarded chunk by chunk, so a page reading ``response.body``
sees progress as it would from the local server.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

Emit = Callable[[str, object], None]

# Imported on first use only. The first matching request installs the package
# and is then retried once.
LAZY_PACKAGES = {
    "matplotlib": "matplotlib",
    "PIL": "pillow",
    "sklearn": "scikit-learn",
    "skimage": "scikit-image",
    "ezdxf": "ezdxf",
    "trimesh": "trimesh",
    "meshio": "meshio",
    "cma": "cma",
}

# Routes that start a separate program (the research-run driver, the AI proposer).
# The bridge answers them with 501. build_dist.py also writes this table into the pages,
# and fd-shim.js disables the matching controls (CSS selectors), with the label as text
# and the reason as tooltip. Label: Jule-Labs/flexure-designer#59 (comment 7840160700).
DESKTOP_ONLY = {
    ("POST", "/api/runs"): {
        "feature": "Research runs",
        "controls": "#nr-run-btn, #wiz-run, #cv-run-btn",
        "label": "Available in the desktop app",
        "reason": "Desktop app only: research runs start a separate program",
    },
    ("POST", "/api/generate/start"): {
        "feature": "The AI proposer",
        "controls": "#gnr-start-btn",
        "label": "Available in the desktop app",
        "reason": "Desktop app only: AI proposals call an external service",
    },
}

# Routes that release a drawing because a plate check passed. Browser plate checks are
# provisional, so these answer 409 here whatever the session holds. The indexer's
# /pack has its own rule (patches.py): a recorded desktop proof can release it.
# Nominal outline exports never claimed a check and stay available.
_PROOF_DETAIL = (
    "Verified plate files need the desktop app (gmsh mesh). Browser plate results are "
    "provisional. Save the project and verify it there."
)
DESKTOP_PROOF = {
    ("POST", "/api/studio/export/svg"): _PROOF_DETAIL,
    ("POST", "/api/studio/export/dxf"): _PROOF_DETAIL,
    ("POST", "/api/builder/tune/dxf"): _PROOF_DETAIL,
}

_app = None


def app():
    global _app
    if _app is None:
        from . import patches

        patches.apply()
        server = importlib.import_module("flexure_designer_gen3.server")
        patches.label_synthesis(server)
        _app = server.app
    return _app


def _scope(method: str, path: str, headers: list[tuple[str, str]], body: bytes) -> dict:
    parts = urlsplit(path)
    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers]
    if not any(k == b"content-length" for k, _ in raw):
        raw.append((b"content-length", str(len(body)).encode()))
    return {
        "type": "http",
        # spec_version 2.4 lets StreamingResponse skip its disconnect listener.
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": parts.path,
        "raw_path": parts.path.encode(),
        "query_string": parts.query.encode(),
        "root_path": "",
        "headers": raw,
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
        "state": {},
    }


def _emit_message(message: dict, emit: Emit) -> None:
    if message["type"] == "http.response.start":
        headers = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message["headers"]]
        emit("start", {"status": message["status"], "headers": headers})
    elif message["type"] == "http.response.body" and message.get("body"):
        emit("chunk", message["body"])


async def _call(scope: dict, body: bytes, emit: Emit) -> None:
    """Run the app. A 500 is held back until the call ends, so an import miss can retry."""
    sent = False
    held: list[dict] | None = None

    async def receive() -> dict:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict) -> None:
        nonlocal held
        if message["type"] == "http.response.start" and message["status"] >= 500:
            held = []
        if held is None:
            _emit_message(message, emit)
        else:
            held.append(message)

    error = None
    try:
        await app()(scope, receive, send)
    except Exception as exc:  # noqa: BLE001  (Starlette has already answered with a 500)
        error = exc
    if isinstance(error, ModuleNotFoundError):
        raise error
    if error is not None:
        import traceback

        emit("log", "".join(traceback.format_exception(error)))
    for message in held or ():
        _emit_message(message, emit)


async def handle(
    method: str,
    path: str,
    headers_json: str,
    body,
    emit: Emit,
    install: Callable[[str], Awaitable[None]],
) -> None:
    """Run one request. ``install`` loads a missing package and the request reruns once.

    ``headers_json`` is a JSON list of ``[name, value]`` pairs; ``body`` is bytes or
    a JavaScript ``Uint8Array``.
    """
    headers = [(str(k), str(v)) for k, v in json.loads(headers_json)]
    body = body.to_bytes() if hasattr(body, "to_bytes") else bytes(body)
    scope = _scope(method, path, headers, body)
    route = (scope["method"], scope["path"])
    feature = DESKTOP_ONLY.get(route, {}).get("feature")
    proof = DESKTOP_PROOF.get(route)
    if feature or proof:
        status = 501 if feature else 409
        emit("start", {"status": status, "headers": [["content-type", "application/json"]]})
        detail = f"{feature}: desktop app only. See the project README." if feature else proof
        emit("chunk", json.dumps({"detail": detail}).encode())
        emit("end", None)
        return
    started = False

    def tracked(kind: str, value: object) -> None:
        nonlocal started
        started = started or kind == "start"
        emit(kind, value)

    for attempt in (0, 1):
        try:
            await _call(scope, bytes(body), tracked)
            break
        except ModuleNotFoundError as exc:
            package = LAZY_PACKAGES.get((exc.name or "").split(".")[0])
            if attempt or started or package is None:
                import traceback

                emit("log", "".join(traceback.format_exception(exc)))
                if not started:
                    headers = [("content-type", "application/json")]
                    emit("start", {"status": 501, "headers": headers})
                    detail = f"{exc.name} is not available in the browser build."
                    emit("chunk", json.dumps({"detail": detail}).encode())
                break
            emit("status", f"Installing {package}…")
            await install(package)
            importlib.invalidate_caches()
    emit("end", None)
