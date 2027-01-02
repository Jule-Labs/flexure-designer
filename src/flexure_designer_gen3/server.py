"""Gen 3 Flexure Designer — FastAPI server (UI MVP v1).

Day 94: viewer-only (read-only archive browser at GET /).
Day 95 Step 2: adds spec persistence + run-trigger endpoints.

New endpoints (Day 95):
    POST /api/specs/synthesize
    GET  /api/specs
    GET  /api/specs/{hash}
    POST /api/runs          (spawns driver subprocess)
    GET  /api/runs/{spec}/{timestamp}/progress
    DELETE /api/runs/{spec}/{timestamp}

Day 94 viewer endpoints unchanged.

Launch:
    PYTHONPATH=src .venv/bin/python -m uvicorn flexure_designer_gen3.server:app --reload --port 8000
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import errno
import hashlib
import io
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio.to_process
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse

from flexure_designer._json_strict import dumps_strict
from flexure_designer.page_policy import DataPolicyMiddleware, page_response
from flexure_designer_gen3 import __version__
from flexure_designer_gen3 import size_limits as _size_limits
from flexure_designer_gen3.evolve_routes import router as evolve_router
from flexure_designer_gen3.generation_status import NO_VERIFIED_CANDIDATE
from flexure_designer_gen3.studio_routes import router as studio_router

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_HERE = Path(__file__).parent
_STATIC_DIR = _HERE / "static"
# Keep installed users' designs outside site-packages. Only load executable
# helpers from this package or its source checkout, never from a data directory.
_CHECKOUT = _HERE.resolve().parents[1]
_BUNDLED = _HERE / "_helpers"
_SCRIPTS = _BUNDLED if _BUNDLED.is_dir() else _CHECKOUT / "scripts"
_PROJECT_ROOT = Path.home() / ".flexure-designer" if _BUNDLED.is_dir() else _CHECKOUT
_GEN3_BASE = _PROJECT_ROOT / "runs_gen3"
_SPECS_DIR = _GEN3_BASE / ".specs"
_DRIVER = _SCRIPTS / "run_gen3_wli_v0.py"
_COMPOSER_DIR = _GEN3_BASE / ".compositions"

# Generate-gallery root — where generative pipeline writes run artifacts.
# Resolved relative to the repo project root, same as _COMPOSER_DIR.
GENERATE_RUNS_ROOT: Path = _PROJECT_ROOT / "runs_gen3" / ".compositions"

# Sim-to-real measurement records root (builder/measurements.py). Repo-root `measurements/`
# by default; override with FLEXURE_MEASUREMENTS_DIR (tests monkeypatch this attribute
# directly rather than the env var, same pattern as GENERATE_RUNS_ROOT above).
MEASUREMENTS_BASE_DIR: Path = Path(
    os.environ.get("FLEXURE_MEASUREMENTS_DIR", str(_PROJECT_ROOT / "measurements")))

# /docs and /redoc stay off: FastAPI builds them around unpinned CDN scripts (issue #95).
# /openapi.json still describes the API.
app = FastAPI(title="Flexure Designer", version=__version__, docs_url=None, redoc_url=None)
app.add_middleware(DataPolicyMiddleware)
app.include_router(evolve_router)
app.include_router(studio_router)


class _RequestSizeLimit:
    """Refuse a request body larger than FLEXURE_MAX_REQUEST_BYTES with 413 (issue #96).

    A declared Content-Length is checked before the body is read. A body without one
    (chunked) is read up to the limit and then handed on, so the route never sees
    more than the limit either way."""

    def __init__(self, asgi_app):
        self.app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = _size_limits.current().max_request_bytes
        declared = dict(scope.get("headers") or ()).get(b"content-length")
        if declared is not None:
            try:
                size = int(declared)
            except ValueError:
                size = -1
            if size > limit:
                await self._refuse(send, f"{size} bytes", limit)
                return
            await self.app(scope, receive, send)
            return
        if scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            if size > limit:
                await self._refuse(send, f"more than {limit} bytes", limit)
                return
            if not message.get("more_body", False):
                break
        body, delivered = b"".join(chunks), False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(send, size: str, limit: int) -> None:
        detail = (f"request body of {size} is larger than the limit of {limit} bytes"
                  f" ({_size_limits.ENVIRONMENT['max_request_bytes']})")
        payload = json.dumps({"detail": detail}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(payload)).encode())]})
        await send({"type": "http.response.body", "body": payload})


app.add_middleware(_RequestSizeLimit)

# ---------------------------------------------------------------------------
# Server-version probe — captured once at import time so the value is stable
# for the lifetime of the process.  Used by GET /api/version and injected into
# index.html so the frontend can warn when the running server pre-dates the
# loaded HTML (the "stale uvicorn" bug that caused 404 on /api/wizard/recommend).
# ---------------------------------------------------------------------------

def _capture_git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(_PROJECT_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3,
        )
        sha = result.stdout.strip()
        return sha if sha else "unknown"
    except Exception:
        return "unknown"


_SERVER_GIT_SHA: str = _capture_git_sha()
_SERVER_STARTED_UTC: str = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# RunRegistry singleton — tracks active subprocesses for cancel + concurrency
# ---------------------------------------------------------------------------

class RunRegistry:
    """In-memory registry of active driver subprocesses.

    Keyed by (spec_name, timestamp) -> {popen, progress_path, started_at}.
    On server restart the dict empties (acceptable per spec — running
    subprocesses keep going, they just become uncancellable through the UI).
    """

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._active: dict[tuple[str, str], dict[str, Any]] = {}

    def register(
        self,
        spec_name: str,
        timestamp: str,
        popen: subprocess.Popen,
        progress_path: Path,
        driver_log: Any = None,
    ) -> None:
        key = (spec_name, timestamp)
        with self.lock:
            self._active[(spec_name, timestamp)] = {
                "popen": popen,
                "progress_path": progress_path,
                "driver_log": driver_log,
                "started_at": dt.datetime.now(dt.UTC),
            }

        def reap() -> None:
            popen.wait()
            if popen.poll() is None:
                return
            with self.lock:
                if self._active.get(key, {}).get("popen") is popen:
                    self.remove(*key)
            _trim_run_log(progress_path.parent / "driver.log")

        threading.Thread(target=reap, daemon=True).start()

    def get(self, spec_name: str, timestamp: str) -> dict[str, Any] | None:
        with self.lock:
            return self._active.get((spec_name, timestamp))

    def remove(self, spec_name: str, timestamp: str) -> None:
        # Close the driver.log file handle if registered. Idempotent: a
        # missing entry or already-closed file is a no-op.
        with self.lock:
            entry = self._active.pop((spec_name, timestamp), None)
        if entry is not None:
            log_handle = entry.get("driver_log")
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    logger.warning("Could not close driver log", exc_info=True)

    def has_any_active(self) -> bool:
        """Return True if any subprocess is still running."""
        return self.any_active_entry() is not None

    def any_active_entry(self) -> dict[str, Any] | None:
        with self.lock:
            for key, entry in list(self._active.items()):
                if entry["popen"].poll() is not None:
                    self.remove(*key)
            return next(iter(self._active.values()), None)


_run_registry = RunRegistry()


# ---------------------------------------------------------------------------
# Helpers — general
# ---------------------------------------------------------------------------

def _load_json(path: Path) -> Any:
    """Return parsed JSON or None on missing/parse error."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _path_inside(root: Path, *parts: str) -> Path | None:
    """Join request-supplied ``parts`` onto ``root``; None if the result leaves it.

    The joined path is fully resolved (``..``, absolute parts, symlinks) and
    must stay inside the resolved ``root``. The unresolved joined path is
    returned so callers keep their usual path strings.
    """
    joined = root.joinpath(*parts)
    try:
        inside = joined.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):  # e.g. embedded NUL byte
        return None
    return joined if inside else None


def _is_plain_name(name: object) -> bool:
    """True for a single, visible path component such as ``parallel_guide_1``."""
    return (
        isinstance(name, str)
        and bool(name)
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
    )


def _run_dir(spec: str, timestamp: str) -> Path:
    """Resolve the run directory and 404 if missing."""
    p = _path_inside(_GEN3_BASE, spec, timestamp)
    if p is None or not p.is_dir():
        raise HTTPException(status_code=404, detail=f"Run not found: {spec}/{timestamp}")
    return p


def _candidate_dir(run_path: Path, cand_id: str) -> Path:
    """Resolve candidate directory inside a run and 404 if missing."""
    # Candidates live in run_path/candidates/<cand_id>
    p = _path_inside(run_path / "candidates", cand_id)
    if p is None or not p.is_dir():
        raise HTTPException(
            status_code=404, detail=f"Candidate not found: {cand_id}"
        )
    return p


def _iter_run_entries() -> list[dict[str, Any]]:
    """Return all spec/timestamp pairs under runs_gen3/, sorted by timestamp desc."""
    entries: list[dict[str, Any]] = []
    if not _GEN3_BASE.is_dir():
        return entries
    for spec_dir in sorted(_GEN3_BASE.iterdir()):
        if not spec_dir.is_dir():
            continue
        # Skip the hidden .specs directory
        if spec_dir.name.startswith("."):
            continue
        for ts_dir in sorted(spec_dir.iterdir(), reverse=True):
            if not ts_dir.is_dir():
                continue
            # Only include directories that look like timestamps (start with a digit)
            # or have an archive.json. Some subdirs (track_b_*, cand_*_neighborhood)
            # should be skipped.
            has_archive = (ts_dir / "archive.json").exists()
            looks_like_ts = ts_dir.name[:4].isdigit()
            if not has_archive and not looks_like_ts:
                continue
            config = _load_json(ts_dir / "config.json") or {}
            try:
                run_dir_str = str(ts_dir.relative_to(_PROJECT_ROOT))
            except ValueError:
                run_dir_str = str(ts_dir)
            entries.append({
                "spec": spec_dir.name,
                "timestamp": ts_dir.name,
                "run_dir": run_dir_str,
                "config": config,
            })
    return entries


def _archive_entry_metrics(archive_data: dict, cand_id: str) -> dict[str, Any] | None:
    """Extract raw_metrics + composite_objectives for a candidate from archive data."""
    for entry in archive_data.get("entries", []):
        # candidate_dir is like "candidates/parallel_guide_cand_0001"
        cand_dir = entry.get("candidate_dir", "")
        entry_cand_id = Path(cand_dir).name if cand_dir else entry.get("candidate_id", "")
        if entry_cand_id == cand_id or entry.get("candidate_id") == cand_id:
            return {
                "candidate_id": entry.get("candidate_id"),
                "family_id": entry.get("family_id"),
                "verdict": entry.get("verdict"),
                "raw_metrics": entry.get("raw_metrics", {}),
                "composite_objectives": entry.get("composite_objectives", {}),
            }
    return None


# ---------------------------------------------------------------------------
# Helpers — spec persistence
# ---------------------------------------------------------------------------

def _ensure_specs_dir() -> Path:
    """Create runs_gen3/.specs/ if it doesn't exist. Return its path."""
    _SPECS_DIR.mkdir(parents=True, exist_ok=True)
    return _SPECS_DIR


def _spec_hash(spec_dict: dict) -> str:
    """Return 12-char blake2 hash over canonical (sorted-keys, no whitespace) JSON."""
    canonical = json.dumps(spec_dict, allow_nan=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.blake2b(canonical.encode("utf-8"), digest_size=6).hexdigest()
    return digest  # 12 hex chars


def _spec_path(spec_hash: object) -> Path:
    """Return ``.specs/<hash>.json``; 400 if the hash is not a plain file name."""
    path = (
        _path_inside(_SPECS_DIR, f"{spec_hash}.json")
        if _is_plain_name(spec_hash) else None
    )
    if path is None:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid spec_hash {spec_hash!r}: use the hash returned by "
                   f"POST /api/specs/synthesize (no '/', '\\' or leading '.').",
        )
    return path


def _load_index() -> dict:
    """Return the contents of .specs/index.json, or {} if missing/corrupt."""
    index_path = _SPECS_DIR / "index.json"
    if not index_path.exists():
        return {}
    try:
        return json.loads(index_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_index(index: dict) -> None:
    """Atomically write .specs/index.json."""
    specs_dir = _ensure_specs_dir()
    index_path = specs_dir / "index.json"
    tmp = index_path.with_suffix(".tmp")
    tmp.write_text(dumps_strict(index, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(index_path)


def _persist_spec(spec_dict: dict, spec_hash: str, label: str | None = None) -> None:
    """Write spec JSON + update index.json atomically."""
    specs_dir = _ensure_specs_dir()
    spec_path = specs_dir / f"{spec_hash}.json"
    # Idempotent: if the file already exists with the same content, skip write.
    if not spec_path.exists():
        spec_path.write_text(
            json.dumps(spec_dict, allow_nan=False, indent=2, sort_keys=True), encoding="utf-8"
        )
    # Update index (may already contain this hash — idempotent).
    index = _load_index()
    if spec_hash not in index:
        index[spec_hash] = {
            "label": label or spec_dict.get("name") or spec_hash,
            "created_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        _save_index(index)


# ---------------------------------------------------------------------------
# Helpers — canvas-state JSON → FlexureProblemSpec synthesis
# ---------------------------------------------------------------------------

def _synthesize_spec_from_canvas_state(canvas_state: dict) -> tuple[dict, list[str]]:
    """Synthesize a FlexureProblemSpec dict from a canvas-state JSON payload.

    Returns (spec_dict, warnings).  Raises HTTPException(422) on validation
    failure with a {detail, field} body.

    Canvas-state schema (Day 98 spec — adds ``ratio`` on motion_arrow):
      {
        "schema_version": 1,
        "domain": {"width_mm": 60.0, "height_mm": 40.0, "grid_mm": 1.0},
        "elements": [
          {"id": "mount_1", "type": "mount_region", "x": 0, "y": 0, "w": 10, "h": 40},
          {"id": "input_1", "type": "input_port", "x": 30, "y": 5, "dof": "y"},
          {"id": "output_1", "type": "output_port", "x": 30, "y": 35, "dof": "y"},
          {"id": "arrow_1", "type": "motion_arrow", "from_id": "input_1", "to_x": 30, "to_y": 6.0,
           "magnitude_mm": 1.0, "sign": "same", "ratio": 100.0},
          {"id": "para_1", "type": "parasitic_limit", "port_id": "output_1", "forbidden_dof": "x"},
          {"id": "tilt_1", "type": "tilt_limit", "port_id": "output_1", "max_rad": 0.001}
        ],
        "label": "wli-100x-canvas"
      }

    ``motion_arrow.ratio`` (new Day 98): the desired ratio_input_to_output for the
    motion transform.  Default 1.0 when omitted (backward-compatible with all
    pre-Day-98 canvas states).  Set to 100.0 for WLI 100:1, 50.0 for WLI 50:1,
    1.0 for Parallel Guide y/x.
    """
    warnings: list[str] = []

    # Validate schema_version
    sv = canvas_state.get("schema_version")
    if sv != 1:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"schema_version must be 1, got {sv!r}",
                "field": "schema_version",
            }),
        )

    domain = canvas_state.get("domain")
    if not domain:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({"detail": "Missing 'domain' field", "field": "domain"}),
        )

    try:
        domain_width = float(domain["width_mm"])
        domain_height = float(domain["height_mm"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"domain.width_mm / domain.height_mm must be numeric: {exc}",
                "field": "domain",
            }),
        )

    # Degenerate-domain guard.
    if domain_width < 10.0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"domain.width_mm must be ≥ 10 mm, got {domain_width}",
                "field": "domain.width_mm",
            }),
        )
    if domain_height < 10.0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"domain.height_mm must be ≥ 10 mm, got {domain_height}",
                "field": "domain.height_mm",
            }),
        )

    elements: list[dict] = canvas_state.get("elements", [])
    label: str | None = canvas_state.get("label")

    # Partition elements by type.
    mount_regions = [e for e in elements if e.get("type") == "mount_region"]
    input_ports = [e for e in elements if e.get("type") == "input_port"]
    output_ports = [e for e in elements if e.get("type") == "output_port"]
    motion_arrows = [e for e in elements if e.get("type") == "motion_arrow"]
    parasitic_limits = [e for e in elements if e.get("type") == "parasitic_limit"]

    # Validate required presence.
    if not mount_regions:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "At least one mount_region element is required",
                "field": "mount_regions",
            }),
        )
    if not input_ports:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "An input_port element is required",
                "field": "input_port",
            }),
        )
    if not output_ports:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "An output_port element is required",
                "field": "output_port",
            }),
        )
    if not motion_arrows:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "A motion_arrow element is required (defines the motion transform)",
                "field": "motion_arrow",
            }),
        )

    # Use first input/output port (single-DOF v1 guardrail).
    input_port = input_ports[0]
    output_port = output_ports[0]
    if len(input_ports) > 1:
        warnings.append(f"Multiple input_ports found; using first ({input_port.get('id')})")

    arrow = motion_arrows[0]
    if len(motion_arrows) > 1:
        warnings.append(f"Multiple motion_arrows found; using first ({arrow.get('id')})")

    # Extract motion transform fields.
    try:
        magnitude_mm = float(arrow["magnitude_mm"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"motion_arrow.magnitude_mm must be numeric: {exc}",
                "field": "motion_arrow.magnitude_mm",
            }),
        )
    if magnitude_mm <= 0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "motion_arrow.magnitude_mm must be > 0",
                "field": "motion_arrow.magnitude_mm",
            }),
        )

    sign = arrow.get("sign", "same")
    if sign not in ("same", "opposite"):
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"motion_arrow.sign must be 'same' or 'opposite', got {sign!r}",
                "field": "motion_arrow.sign",
            }),
        )

    # Day 98 P1-1: read ratio from motion_arrow (default 1.0 for backward compat
    # with pre-Day-98 canvas states that omit it).
    raw_ratio = arrow.get("ratio", 1.0)
    if raw_ratio is not None:
        try:
            ratio_input_to_output = float(raw_ratio)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": f"motion_arrow.ratio must be numeric: {exc}",
                    "field": "motion_arrow.ratio",
                }),
            )
        if ratio_input_to_output <= 0:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": "motion_arrow.ratio must be > 0",
                    "field": "motion_arrow.ratio",
                }),
            )
    else:
        ratio_input_to_output = 1.0

    input_dof = input_port.get("dof", "y")
    output_dof = output_port.get("dof", "y")

    # Build mounts list.
    mounts_list = []
    for m in mount_regions:
        try:
            x = float(m["x"])
            y = float(m["y"])
            w = float(m["w"])
            h = float(m["h"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": f"mount_region element missing x/y/w/h fields: {exc}",
                    "field": "mount_regions",
                }),
            )
        mounts_list.append({"x0": x, "y0": y, "x1": x + w, "y1": y + h})

    # ------------------------------------------------------------------
    # Geometry bounds validation — every element must lie inside
    # [0, domain_width] × [0, domain_height].
    # Catches out-of-bounds regions before they silently reject all
    # candidates at compile time (the failure mode reported Day 97).
    # ------------------------------------------------------------------
    def _check_in_domain(
        elem_id: str,
        elem_type: str,
        coord_name: str,
        value: float,
        lo: float,
        hi: float,
    ) -> None:
        if value < lo or value > hi:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": (
                        f"{elem_type} '{elem_id}': {coord_name}={value} is outside "
                        f"domain [{lo}, {hi}]"
                    ),
                    "field": f"{elem_type}.{coord_name}",
                }),
            )

    for m in mount_regions:
        mid = m.get("id", "?")
        mx, my = float(m.get("x", 0)), float(m.get("y", 0))
        mw, mh = float(m.get("w", 0)), float(m.get("h", 0))
        _check_in_domain(mid, "mount_region", "x", mx, 0.0, domain_width)
        _check_in_domain(mid, "mount_region", "y", my, 0.0, domain_height)
        _check_in_domain(mid, "mount_region", "x+w", mx + mw, 0.0, domain_width)
        _check_in_domain(mid, "mount_region", "y+h", my + mh, 0.0, domain_height)

    # Each port is expanded by the synthesizer into a 10×10 mm passive body
    # centred on the port (see pad_half=5.0 below). Validate the IMPLICIT
    # expanded region against the domain, not just the port point — a port
    # at (30, 37) in a 40-tall domain looks legal as a point but produces a
    # region extending to y=42 (outside). Day 98 Tier 1.5 follow-up: this
    # gap caused real user runs to be silently rejected by the compiler.
    _PORT_PAD_HALF_MM = 5.0
    for port in input_ports + output_ports:
        pid = port.get("id", "?")
        ptype = port.get("type", "port")
        px = float(port.get("x", 0))
        py = float(port.get("y", 0))
        # Each port is expanded by the synthesizer into a 10×10 mm passive
        # body centred on the port. Validate the body's bounding box.
        if (px - _PORT_PAD_HALF_MM < 0.0 or px + _PORT_PAD_HALF_MM > domain_width or
                py - _PORT_PAD_HALF_MM < 0.0 or py + _PORT_PAD_HALF_MM > domain_height):
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": (
                        f"{ptype} '{pid}' at ({px}, {py}) is too close to the domain "
                        f"edge. The port is expanded into a 10×10 mm body, so it must "
                        f"sit at least {_PORT_PAD_HALF_MM:g} mm from every edge "
                        f"(domain is {domain_width:g}×{domain_height:g} mm; valid "
                        f"port range is x ∈ [{_PORT_PAD_HALF_MM:g}, "
                        f"{domain_width - _PORT_PAD_HALF_MM:g}], y ∈ "
                        f"[{_PORT_PAD_HALF_MM:g}, {domain_height - _PORT_PAD_HALF_MM:g}])."
                    ),
                    "field": f"{ptype}.position",
                }),
            )

    for arr in motion_arrows:
        aid = arr.get("id", "?")
        if "to_x" in arr:
            _check_in_domain(aid, "motion_arrow", "to_x", float(arr["to_x"]), 0.0, domain_width)
        if "to_y" in arr:
            _check_in_domain(aid, "motion_arrow", "to_y", float(arr["to_y"]), 0.0, domain_height)

    # Build passive bodies — input + output pads from port positions.
    # A port at (px, py) gets a 10×10 mm body centred there.
    pad_half = 5.0
    input_px = float(input_port.get("x", 0))
    input_py = float(input_port.get("y", 0))
    output_px = float(output_port.get("x", 0))
    output_py = float(output_port.get("y", 0))

    passive_bodies = [
        {
            "name": "input",
            "region": {
                "x0": input_px - pad_half,
                "y0": input_py - pad_half,
                "x1": input_px + pad_half,
                "y1": input_py + pad_half,
            },
            "role": "input",
        },
        {
            "name": "output",
            "region": {
                "x0": output_px - pad_half,
                "y0": output_py - pad_half,
                "x1": output_px + pad_half,
                "y1": output_py + pad_half,
            },
            "role": "output",
        },
    ]

    # Build parasitic limits.
    para_list = []
    for pl in parasitic_limits:
        port_id = pl.get("port_id", "")
        if port_id == output_port.get("id"):
            port_name = "output"
        elif port_id == input_port.get("id"):
            port_name = "input"
        else:
            warnings.append(
                f"parasitic_limit {pl.get('id')} references unknown port_id {port_id!r}; skipping"
            )
            continue
        forbidden = pl.get("forbidden_dof", "x")
        intended = "y" if forbidden == "x" else "x"
        para_list.append({
            "port": port_name,
            "intended_dof": intended,
            "forbidden_dof": forbidden,
            "max_ratio": 0.01,
        })

    # Derive spec name from label.
    spec_name = (
        label.lower().replace(" ", "_").replace("-", "_")[:40]
        if label else "canvas_spec"
    )

    spec_dict: dict[str, Any] = {
        "name": spec_name,
        "domain_width_mm": domain_width,
        "domain_height_mm": domain_height,
        "plate_thickness_mm": 3.0,
        "material_name": "Al6061T6",
        "mounts": mounts_list,
        "passive_bodies": passive_bodies,
        "load_cases": [
            {"name": "prod", "forces": [["input", input_dof, canvas_state.get("input_force_n", 5.0)]]}
        ],
        "motion_targets": [
            {
                "port": "output",
                "dof": output_dof,
                "target_mm": magnitude_mm,
                "band_pct": 10.0,
            }
        ],
        "motion_transforms": [
            {
                "input_port": "input",
                "input_dof": input_dof,
                "output_port": "output",
                "output_dof": output_dof,
                # Day 98 P1-1: use ratio from motion_arrow (defaults to 1.0
                # for backward compat; WLI presets set 100.0 / 50.0).
                "ratio_input_to_output": ratio_input_to_output,
                "sign": sign,
                "tolerance_pct": 5.0,
            }
        ],
        "parasitic_limits": para_list,
        "rigid_body_limits": [
            {"port": "output", "max_tilt_to_stroke_rms": 0.5}
        ],
        "fabrication": {
            "min_feature_mm": 0.3,
            "min_gap_mm": 0.5,
            "process": "wire_edm",
        },
    }

    # Validate round-trip via spec_from_json to catch any malformed fields.
    from flexure_designer_gen3.spec import spec_from_json as _spec_from_json, spec_to_json as _spec_to_json
    try:
        _spec_from_json(json.dumps(spec_dict, allow_nan=False))
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"Spec validation failed: {exc}",
                "field": "spec",
            }),
        )

    return spec_dict, warnings


def _synthesize_spec_from_direct(direct: dict) -> tuple[dict, list[str]]:
    """Synthesize spec dict from a {"spec": <FlexureProblemSpec dict>} payload."""
    from flexure_designer_gen3.spec import spec_from_json as _spec_from_json
    inner = direct.get("spec")
    if not isinstance(inner, dict):
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "Payload with 'spec' key must have a dict value",
                "field": "spec",
            }),
        )
    try:
        _spec_from_json(json.dumps(inner, allow_nan=False))
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"Spec validation failed: {exc}",
                "field": "spec",
            }),
        )
    return inner, []


# ---------------------------------------------------------------------------
# Static
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def get_index() -> HTMLResponse:
    """The builder IS the application now (user decision 2026-06-12).

    The legacy Gen 3 research-run viewer lives on at /viewer.
    """
    html_path = _STATIC_DIR / "builder.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="builder.html not found")
    return page_response(html_path)


@app.get("/viewer", response_class=HTMLResponse)
def get_legacy_viewer() -> HTMLResponse:
    """Legacy Gen 3 run viewer (was /): archive browsing + verify-on-demand."""
    html_path = _STATIC_DIR / "index.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="index.html not found")
    # Substitute the SHA placeholder so the browser can compare against
    # /api/version and warn when the server process pre-dates the HTML.
    return page_response(html_path, {"__SERVER_GIT_SHA__": _SERVER_GIT_SHA})


@app.get("/static/{path:path}")
def get_static(path: str) -> Response:
    full = _path_inside(_STATIC_DIR, path)
    if full is None or not full.is_file():
        raise HTTPException(status_code=404, detail=f"Static file not found: {path}")
    if full.suffix == ".html":
        return page_response(full)
    return FileResponse(str(full))


# ---------------------------------------------------------------------------
# Health + version probe
# ---------------------------------------------------------------------------

@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/version")
def get_version() -> dict[str, str]:
    """Return the git SHA the server was launched at plus its start time.

    The frontend fetches this on boot and compares the SHA against the value
    injected into index.html at serve time. A mismatch means the user is
    running a stale uvicorn process and needs to restart it.
    """
    return {"git_sha": _SERVER_GIT_SHA, "started_utc": _SERVER_STARTED_UTC}


# ---------------------------------------------------------------------------
# Family catalog (workbench-reframe surface, 2026-05-15)
# ---------------------------------------------------------------------------
#
# The frontend's default landing view is a family catalog, partitioned by
# acceptance tier. The catalog is derived from FAMILY_GATE_POLICY (the
# canonical per-family status registry) and the canonical seed pools.
#
# The reframe (CLAUDE.md "Project mode: mechanism-family workbench") makes
# the family-tier choice a first-class user-facing decision rather than a
# hidden NSGA-II detail. This endpoint is the spine for that surface.

# Curated one-line family descriptions. Keep these short — they appear in a
# card grid. The status tier is read live from FAMILY_GATE_POLICY at call
# time so changes there propagate without a code edit here.
_FAMILY_DESCRIPTIONS: dict[str, dict[str, Any]] = {
    "lever_then_lever": {
        "headline": "Two-stage lever motion reducer",
        "intended_kinematic": "Same-axis amplification / reduction (WLI 100:1, 50:1).",
        "spec_modules": ["wli_v0", "wli_ratio_variants"],
        "canvas_preset": "wli100",
    },
    "parallel_guide": {
        "headline": "1:1 collinear translation guide",
        "intended_kinematic": "Same-sign single-axis translation; y- and x-stroke variants.",
        "spec_modules": ["parallel_guide_v0", "parallel_guide_v0_x"],
        "canvas_preset": "para_y",
    },
    "compound_parallelogram": {
        "headline": "Compound parallelogram carrier flexure",
        "intended_kinematic": "1:1 same-axis translation as a stiff carrier stage.",
        "spec_modules": ["compound_parallelogram_v0b"],
        "canvas_preset": None,
    },
    "bridge_compound": {
        "headline": "Angled-arm bridge amplifier (v0)",
        "intended_kinematic": "Intended 2:1 amplification; primitive library cannot encode the truss kinematic.",
        "spec_modules": ["bridge_compound_v0"],
        "canvas_preset": None,
    },
    "bridge_compound_v1": {
        "headline": "Two-stage toggle bridge (v1)",
        "intended_kinematic": "Intended 2:1 amplification; rigid_link primitive transmits moments — kinematic bypass.",
        "spec_modules": ["bridge_compound_v1"],
        "canvas_preset": None,
    },
    "bridge_amplifier": {
        "headline": "Symmetric V-arm bridge amplifier",
        "intended_kinematic": "Research scaffold; mirror-symmetry cancels apex output (Day 90 finding).",
        "spec_modules": ["bridge_amplifier_v0"],
        "canvas_preset": None,
    },
    "scott_russell": {
        "headline": "Scott-Russell asymmetric amplifier",
        "intended_kinematic": "Single-arm asymmetric linkage; first experiment realised amp ~2.13.",
        "spec_modules": ["scott_russell_v0"],
        "canvas_preset": None,
    },
    "compound_only": {
        "headline": "Single compound-parallelogram stage",
        "intended_kinematic": "Search-eligible WLI v0 stage-B sibling; no production seed.",
        "spec_modules": ["wli_v0"],
        "canvas_preset": None,
    },
    "lever_then_compound": {
        "headline": "Lever then compound carrier",
        "intended_kinematic": "Search-eligible WLI v0 stage-B sibling; no production seed.",
        "spec_modules": ["wli_v0"],
        "canvas_preset": None,
    },
    "compound_then_lever": {
        "headline": "Compound carrier then lever",
        "intended_kinematic": "Search-eligible WLI v0 stage-B sibling; no production seed.",
        "spec_modules": ["wli_v0"],
        "canvas_preset": None,
    },
    "stacked_compound": {
        "headline": "Stacked compound parallelograms",
        "intended_kinematic": "Search-eligible WLI v0 stage-B sibling; no production seed.",
        "spec_modules": ["wli_v0"],
        "canvas_preset": None,
    },
}


def _classify_family_status(
    family_id: str,
    has_policy: bool,
    has_production_seed: bool,
    acceptance_tier: str | None,
) -> str:
    """Return one of: production-credible, scaffold-tier, research-scaffold,
    unsupported, search-eligible.

    Mirrors docs/family-library.md "Status taxonomy".
    """
    if acceptance_tier == "unsupported":
        return "unsupported"
    if has_policy and has_production_seed:
        return "production-credible"
    if has_policy and acceptance_tier == "surrogate":
        return "scaffold-tier"
    if has_policy:
        # Has a policy but no production seed and not surrogate-tier:
        # falls into search-eligible bucket (e.g. could become production
        # with a future seed). No current example in the registry.
        return "search-eligible"
    # No FAMILY_GATE_POLICY entry — research scaffolds (bridge_amplifier,
    # scott_russell) or stage-B siblings (compound_only, ...).
    if family_id in {"bridge_amplifier", "scott_russell"}:
        return "research-scaffold"
    return "search-eligible"


@app.get("/api/families")
def list_families() -> dict[str, Any]:
    """Return the catalog of registered mechanism families partitioned by tier.

    The catalog is the workbench's mental model. The shape:

        {
          "schema_version": 1,
          "families": [
            {
              "family_id": "lever_then_lever",
              "status": "production-credible",
              "acceptance_tier": "refined",
              "headline": "Two-stage lever motion reducer",
              "intended_kinematic": "Same-axis amplification / reduction (WLI 100:1, 50:1).",
              "ratio_band": [70.0, 130.0],
              "expected_sign": 1,
              "authoritative_stress_field": "bending",
              "production_seed_count": 4,
              "canvas_preset": "wli100",
              "spec_modules": [...],
            },
            ...
          ]
        }

    Status values (per docs/family-library.md):
      - production-credible: refined-tier acceptance + ≥1 production seed
      - scaffold-tier: surrogate-tier acceptance contract
      - research-scaffold: factory exists, no FAMILY_GATE_POLICY yet
      - unsupported: registered but primitives cannot encode the kinematic
      - search-eligible: registered, no production seed yet
    """
    from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES
    from flexure_designer_gen3.canonical_seed_pool import (
        FAMILY_GATE_POLICY,
        load_canonical_seed_pool,
    )

    families = []
    for fid in sorted(COMPOSITE_FAMILIES):
        policy = FAMILY_GATE_POLICY.get(fid)
        has_policy = policy is not None
        acceptance_tier = policy.get("acceptance_tier") if policy else None
        ratio_band = policy.get("ratio_band") if policy else None
        expected_sign = policy.get("expected_sign") if policy else None
        auth_stress = policy.get("authoritative_stress_field") if policy else None

        try:
            seeds = load_canonical_seed_pool(fid)
            seed_count = len(seeds)
        except Exception:
            seed_count = 0

        status = _classify_family_status(
            fid, has_policy, seed_count > 0, acceptance_tier
        )

        desc = _FAMILY_DESCRIPTIONS.get(fid, {})

        families.append({
            "family_id": fid,
            "status": status,
            "acceptance_tier": acceptance_tier,
            "headline": desc.get("headline", fid),
            "intended_kinematic": desc.get("intended_kinematic", ""),
            "ratio_band": list(ratio_band) if ratio_band else None,
            "expected_sign": expected_sign,
            "authoritative_stress_field": auth_stress,
            "production_seed_count": seed_count,
            "canvas_preset": desc.get("canvas_preset"),
            "spec_modules": desc.get("spec_modules", []),
        })

    return {"schema_version": 1, "families": families}


# ---------------------------------------------------------------------------
# Runs listing (Day 94 viewer — unchanged)
# ---------------------------------------------------------------------------

@app.get("/api/runs")
def list_runs() -> list[dict[str, Any]]:
    """List all runs_gen3/<spec>/<timestamp>/ directories, newest first per spec."""
    return _iter_run_entries()


# ---------------------------------------------------------------------------
# Spec persistence endpoints (Day 95 Step 2)
# ---------------------------------------------------------------------------

@app.post("/api/specs/synthesize")
def synthesize_spec(payload: dict) -> dict[str, Any]:
    """Synthesize + persist a FlexureProblemSpec.

    Accepts either:
    - canvas-state JSON {"schema_version": 1, "domain": ..., "elements": [...]}
    - direct spec dict {"spec": <FlexureProblemSpec dict>}

    Returns 200 {"hash": "<12-char>", "spec": {...}, "warnings": [...]}.
    Returns 422 {"detail": "...", "field": "..."} on validation failure.
    """
    warnings: list[str] = []

    if "spec" in payload and "schema_version" not in payload:
        # Direct spec form.
        spec_dict, warnings = _synthesize_spec_from_direct(payload)
    elif "schema_version" in payload or "elements" in payload:
        # Canvas-state form.
        spec_dict, warnings = _synthesize_spec_from_canvas_state(payload)
    elif "spec" in payload:
        # {"spec": ..., "schema_version": ...} — treat as direct.
        spec_dict, warnings = _synthesize_spec_from_direct(payload)
    else:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": (
                    "Payload must be either a canvas-state JSON "
                    "(with 'schema_version' and 'elements') or a direct spec dict "
                    "(with 'spec' key)"
                ),
                "field": "payload",
            }),
        )

    h = _spec_hash(spec_dict)
    label = payload.get("label") or spec_dict.get("name")
    _persist_spec(spec_dict, h, label=label)

    return {"hash": h, "spec": spec_dict, "warnings": warnings}


@app.get("/api/specs")
def list_specs() -> dict[str, Any]:
    """Return index.json contents (mapping hash → {label, created_at})."""
    if not _SPECS_DIR.exists():
        return {}
    return _load_index()


@app.get("/api/specs/{hash}")
def get_spec(hash: str) -> dict[str, Any]:
    """Return the full spec dict for a given hash. 404 if missing."""
    spec_path = _spec_path(hash)
    if not spec_path.exists():
        raise HTTPException(status_code=404, detail=f"Spec not found: {hash}")
    data = _load_json(spec_path)
    if data is None:
        raise HTTPException(status_code=500, detail=f"Spec file unreadable: {hash}")
    return data


# ---------------------------------------------------------------------------
# Run-trigger endpoints (Day 95 Step 2)
# ---------------------------------------------------------------------------

_DEFAULT_TARGET_YIELD_MPA = 1200.0


def _build_driver_argv(
    *,
    spec_path: Any,
    pop_size: int,
    n_gen: int,
    seed: int,
    progress_path: Any,
    run_dir: Any,
    topology_observation: bool,
    family_filter: list[str] | None,
    target_yield_mpa: float | None,
) -> list[str]:
    """Build the subprocess argv list for the search driver.

    Extracted so the run-launch endpoint and unit tests can verify the argv
    without spawning a real subprocess.  target_yield_mpa comes from the spec
    dict's max_stress_mpa field (written by the wizard endpoint); falls back to
    _DEFAULT_TARGET_YIELD_MPA when absent.
    """
    cmd = [
        sys.executable, str(_DRIVER),
        "--spec-from-json", str(spec_path),
        "--pop-size", str(pop_size),
        "--n-gen", str(n_gen),
        "--seed", str(seed),
        "--progress-json", str(progress_path),
        "--run-dir", str(run_dir),
    ]
    if not topology_observation:
        cmd.append("--no-topology-observation")
    if family_filter:
        cmd += ["--families", ",".join(family_filter)]
    yield_mpa = target_yield_mpa if target_yield_mpa is not None else _DEFAULT_TARGET_YIELD_MPA
    cmd += ["--target-yield-mpa", str(yield_mpa)]
    return cmd


def _search_size(config: dict) -> tuple[int, int]:
    """``pop_size`` and ``n_gen`` of a run config, refused with 422 outside the limits (#96)."""
    limits = _size_limits.current()
    values = []
    for key, default, low, high in (
        ("pop_size", 12, _size_limits.MIN_POP_SIZE, limits.max_pop_size),
        ("n_gen", 8, _size_limits.MIN_N_GEN, limits.max_n_gen),
    ):
        value = config.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise HTTPException(
                status_code=422,
                detail=(f"{key} must be a whole number from {low} to {high}, not {value!r}"
                        f" ({_size_limits.ENVIRONMENT['max_' + key]} sets the upper limit)"),
            )
        values.append(value)
    return values[0], values[1]


@app.post("/api/runs")
def start_run(body: dict) -> dict[str, str]:
    """Spawn a driver subprocess for a given spec_hash.

    Body: {
      "spec_hash": "<12-char>",
      "config": {
        "pop_size": 12,      # optional, default 12
        "n_gen": 8,          # optional, default 8
        "seed": 42,          # optional, default 42
        "family_filter": [], # optional list[str]
        "max_wall_seconds":  # optional int (not yet wired to driver; reserved)
      }
    }

    Returns {"run_id": "<spec>/<timestamp>"} once the subprocess is alive
    and has written its first progress.json.

    Returns 409 if another run is currently active.
    Returns 404 if spec_hash is not found.
    """
    config = body.get("config") or {}
    pop_size, n_gen = _search_size(config)

    spec_hash = body.get("spec_hash")
    if not spec_hash:
        raise HTTPException(status_code=422, detail="spec_hash is required")

    spec_path = _spec_path(spec_hash)
    if not spec_path.exists():
        raise HTTPException(status_code=404, detail=f"Spec not found: {spec_hash}")

    # Load spec to get spec.name (needed for run dir path).
    spec_data = _load_json(spec_path)
    if spec_data is None:
        raise HTTPException(status_code=500, detail="Spec file unreadable")
    spec_name = spec_data.get("name", spec_hash)

    seed = int(config.get("seed", 42))
    family_filter: list[str] | None = config.get("family_filter") or None
    # max_wall_seconds is reserved for future use — the driver doesn't yet
    # honour a wall-time limit, so we record it but don't wire it.

    timestamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    # The spec name becomes a folder under runs_gen3/: it must be one visible
    # path component, and the run folder must resolve inside runs_gen3/.
    run_dir = (
        _path_inside(_GEN3_BASE, spec_name, timestamp)
        if _is_plain_name(spec_name) else None
    )
    if run_dir is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Spec name {spec_name!r} cannot be used as a run folder name: "
                f"use a single name without '/', '\\' or a leading '.', "
                f"e.g. 'parallel_guide_1'."
            ),
        )
    progress_path = run_dir / "progress.json"

    topology_observation = bool(config.get("topology_observation", False))
    # max_stress_mpa is not on FlexureProblemSpec; it is stored on the spec dict
    # at wizard time and consumed here to forward to the driver's stress gate.
    target_yield_mpa: float | None = spec_data.get("max_stress_mpa")
    cmd = _build_driver_argv(
        spec_path=spec_path,
        pop_size=pop_size,
        n_gen=n_gen,
        seed=seed,
        progress_path=progress_path,
        run_dir=run_dir,
        topology_observation=topology_observation,
        family_filter=family_filter,
        target_yield_mpa=target_yield_mpa,
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if not _BUNDLED.is_dir():
        env["PYTHONPATH"] = str(_CHECKOUT / "src")

    # Redirect driver stdout/stderr to a log file
    # in the run dir, NOT subprocess.PIPE. The driver prints chatty [driver]...
    # lines per generation; an 8-gen × 12-pop run easily fills the 64 KB POSIX
    # pipe buffer mid-run, deadlocking the driver on print() while the UI sees
    # progress.json stop updating. The log-file path preserves debuggability;
    # the user can `tail -f runs_gen3/<spec>/<ts>/driver.log` if a run hangs.
    driver_log_path = run_dir / "driver.log"
    # Admission and registration must be atomic, including the launch itself.
    with _run_registry.lock:
        if _run_registry.has_any_active():
            raise HTTPException(status_code=409, detail="Another run is already active.")
        try:
            run_dir.mkdir(parents=True)
        except FileExistsError as exc:
            raise HTTPException(409, "Run timestamp in use. Retry shortly.") from exc
        with driver_log_path.open("wb") as driver_log:
            popen = subprocess.Popen(
                cmd, cwd=str(_PROJECT_ROOT), env=env,
                stdout=driver_log, stderr=subprocess.STDOUT,
            )
        _run_registry.register(spec_name, timestamp, popen, progress_path)

    # Wait briefly for the first progress.json to appear (init phase).
    # The driver writes it synchronously at startup before the search begins.
    import time
    deadline = time.monotonic() + 10.0
    while not progress_path.exists() and time.monotonic() < deadline:
        if popen.poll() is not None:
            # Process died immediately — surface the error via the log file.
            log_tail = ""
            try:
                log_tail = _log_tail(driver_log_path, 500)
            except OSError:
                pass
            _run_registry.remove(spec_name, timestamp)
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Driver process exited immediately (rc={popen.returncode}). "
                    f"Log tail: {log_tail}"
                ),
            )
        time.sleep(0.05)

    return {"run_id": f"{spec_name}/{timestamp}"}


@app.get("/api/runs/{spec}/{timestamp}/progress")
def get_run_progress(spec: str, timestamp: str) -> Any:
    """Return the latest progress JSON written by the driver.

    Validates schema_version == 1; returns 500 on mismatch.
    Returns 404 if progress.json is not yet written.

    F2/F3 semantics (per Step 1 reviewer):
    - error payload writes generation=0 — surfaced as-is.
    - best_so_far is null during search phase — surfaced as-is.
    The server passes through whatever was written; the frontend handles display.
    """
    # First check the active run registry for progress path.
    entry = _run_registry.get(spec, timestamp)
    if entry is not None:
        progress_path = entry["progress_path"]
    else:
        # Fall back to the filesystem path (run may have completed before the
        # registry entry was cleaned, or server was restarted).
        run_path = _path_inside(_GEN3_BASE, spec, timestamp)
        if run_path is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {spec}/{timestamp}")
        progress_path = run_path / "progress.json"

    if not progress_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"progress.json not yet written for run {spec}/{timestamp}",
        )

    data = _load_json(progress_path)
    if data is None:
        raise HTTPException(status_code=500, detail="progress.json unreadable")

    schema_version = data.get("schema_version")
    if schema_version != 1:
        raise HTTPException(
            status_code=500,
            detail=(
                f"progress.json schema_version mismatch: expected 1, got "
                f"{schema_version!r}. This server build requires schema_version=1."
            ),
        )

    return data


@app.delete("/api/runs/{spec}/{timestamp}")
async def cancel_run(spec: str, timestamp: str) -> dict[str, str]:
    """Cancel a running subprocess (SIGTERM → 5s grace → SIGKILL).

    Marks progress.json with phase='cancelled' after termination.
    Preserves the partial archive.
    Returns 200 on success, 404 if no active run matches.
    """
    entry = _run_registry.get(spec, timestamp)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"No active run found for {spec}/{timestamp}",
        )

    popen: subprocess.Popen = entry["popen"]
    progress_path: Path = entry["progress_path"]

    # SIGTERM first.
    try:
        popen.terminate()
    except ProcessLookupError:
        pass  # already dead

    # Keep the run registered until the OS confirms exit. The reaper also
    # handles late exits after a timeout or a disconnected client.
    for grace in (5, 2):
        deadline = asyncio.get_running_loop().time() + grace
        while popen.poll() is None and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.1)
        if popen.poll() is not None:
            break
        if grace == 5:
            try:
                popen.kill()
            except ProcessLookupError:
                pass
    else:
        raise HTTPException(status_code=504, detail="Driver has not exited after cancellation.")

    _run_registry.remove(spec, timestamp)

    # Write cancelled phase marker to progress.json.
    # We write it directly from the server (the driver is gone).
    cancelled_payload: dict[str, Any] = {
        "schema_version": 1,
        "phase": "cancelled",
        "generation": 0,
        "n_gen_total": 0,
        "best_so_far": None,
        "started_at": entry["started_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_seconds": (
            dt.datetime.now(dt.UTC) - entry["started_at"]
        ).total_seconds(),
        "error": "Cancelled by user via DELETE /api/runs",
    }
    if progress_path.parent.exists():
        tmp = progress_path.with_suffix(".tmp")
        tmp.write_text(dumps_strict(cancelled_payload, indent=2), encoding="utf-8")
        tmp.replace(progress_path)

    return {"status": "cancelled", "run_id": f"{spec}/{timestamp}"}


# ---------------------------------------------------------------------------
# Per-run viewer endpoints (Day 94 — unchanged)
# ---------------------------------------------------------------------------

@app.get("/api/runs/{spec}/{timestamp}/archive")
def get_archive(spec: str, timestamp: str) -> Any:
    run_path = _run_dir(spec, timestamp)
    data = _load_json(run_path / "archive.json")
    if data is None:
        raise HTTPException(status_code=404, detail="archive.json not found or unreadable")
    return data


@app.get("/api/runs/{spec}/{timestamp}/summary")
def get_summary(spec: str, timestamp: str) -> dict[str, Any]:
    run_path = _run_dir(spec, timestamp)
    result: dict[str, Any] = {}

    # summary.md
    summary_md = run_path / "summary.md"
    result["summary_text"] = summary_md.read_text(encoding="utf-8") if summary_md.exists() else None

    # Audit JSON — look for any *audit*.json file in the run dir
    audit_data: dict[str, Any] = {}
    for audit_candidate in run_path.glob("*audit*.json"):
        loaded = _load_json(audit_candidate)
        if loaded is not None:
            audit_data[audit_candidate.name] = loaded
    result["audit_files"] = audit_data

    return result


@app.get("/api/runs/{spec}/{timestamp}/finite_stroke_rerank")
def get_finite_stroke_rerank(spec: str, timestamp: str) -> Any:
    run_path = _run_dir(spec, timestamp)
    path = run_path / "finite_stroke_rerank.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="finite_stroke_rerank.json not present for this run")
    data = _load_json(path)
    if data is None:
        raise HTTPException(status_code=500, detail="finite_stroke_rerank.json unreadable")
    return data


# ---------------------------------------------------------------------------
# Per-candidate endpoints (Day 94 — unchanged)
# ---------------------------------------------------------------------------

@app.get("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/architecture")
def get_candidate_architecture(spec: str, timestamp: str, cand_id: str) -> Any:
    run_path = _run_dir(spec, timestamp)
    cand_path = _candidate_dir(run_path, cand_id)
    data = _load_json(cand_path / "architecture.json")
    if data is None:
        raise HTTPException(status_code=404, detail="architecture.json not found")
    return data


@app.get("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/render")
def get_candidate_render(spec: str, timestamp: str, cand_id: str) -> Response:
    """Return architecture PNG. Cached to ui_arch_render.png on first request."""
    run_path = _run_dir(spec, timestamp)
    cand_path = _candidate_dir(run_path, cand_id)

    # Serve from cache if present
    cache_png = cand_path / "ui_arch_render.png"
    if cache_png.exists():
        return FileResponse(str(cache_png), media_type="image/png")

    # Try to use existing architecture.png if available
    existing_png = cand_path / "architecture.png"
    if existing_png.exists():
        cache_png.write_bytes(existing_png.read_bytes())
        return FileResponse(str(cache_png), media_type="image/png")

    # Render from architecture.json using render.py helpers
    arch_json_path = cand_path / "architecture.json"
    if not arch_json_path.exists():
        raise HTTPException(status_code=404, detail="architecture.json not found; cannot render")

    arch_data = _load_json(arch_json_path)
    if arch_data is None:
        raise HTTPException(status_code=500, detail="architecture.json unreadable")

    try:
        _render_architecture_to_file(arch_data, run_path, cache_png)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Render failed: {exc}") from exc

    return FileResponse(str(cache_png), media_type="image/png")


def _render_architecture_to_file(arch_data: dict, run_path: Path, out_path: Path) -> None:
    """Render architecture.json using PIL-based render helpers."""
    from flexure_designer_gen3.architecture import ArchitectureCandidate, FlexureEdge, RigidBodyNode
    from flexure_designer_gen3.render import render_architecture_png

    # Load spec from problem_spec.json in the run dir
    spec = _load_spec_from_run(run_path)

    bodies = []
    for b in arch_data.get("bodies", []):
        rh = b.get("region_hint")
        region = None
        if rh:
            from flexure_designer_gen3.spec import Region
            region = Region(**rh)
        bodies.append(RigidBodyNode(
            name=b["name"],
            role=b["role"],
            region_hint=region,
        ))

    flexures = []
    for f in arch_data.get("flexures", []):
        flexures.append(FlexureEdge(
            name=f["name"],
            source=f["source"],
            target=f["target"],
            family=f["family"],
            params=dict(f.get("params", {})),
        ))

    candidate = ArchitectureCandidate(
        family_id=arch_data.get("family_id", "unknown"),
        bodies=tuple(bodies),
        flexures=tuple(flexures),
        symmetry=arch_data.get("symmetry", "x"),
        global_params=dict(arch_data.get("global_params", {})),
    )

    render_architecture_png(candidate, spec, out_path)


def _load_spec_from_run(run_path: Path):
    """Load FlexureProblemSpec from problem_spec.json in run dir.

    Day 95 Step 2.7 fix: use `spec_from_json` (which handles nested
    dataclass deserialization: Region, PassiveBodySpec, MotionTarget,
    MotionTransform, ParasiticLimit, RigidBodyLimit, FabricationLimits,
    LoadCaseSpec). The previous `FlexureProblemSpec(**data)` left every
    nested field as a raw dict, which broke the architecture-render
    endpoint with `'dict' object has no attribute 'x0'` the first time
    a server-triggered run with `--no-topology-observation` (so no
    cached architecture.png) tried to render on-demand.
    """
    problem_spec_path = run_path / "problem_spec.json"
    if not problem_spec_path.exists():
        raise FileNotFoundError(f"problem_spec.json not found in {run_path}")
    from flexure_designer_gen3.spec import spec_from_json
    return spec_from_json(problem_spec_path.read_text(encoding="utf-8"))


@app.get("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/deformation")
def get_candidate_deformation(spec: str, timestamp: str, cand_id: str) -> Any:
    """Return deformation.json (per-step node positions + element stress).

    Emitted by the verification pipeline for verified candidates. Returns
    404 if the candidate predates this feature or skipped verification.
    """
    run_path = _run_dir(spec, timestamp)
    cand_path = _candidate_dir(run_path, cand_id)
    deformation_path = cand_path / "deformation.json"
    if not deformation_path.exists():
        raise HTTPException(
            status_code=404,
            detail="deformation.json not present for this candidate",
        )
    data = _load_json(deformation_path)
    if data is None:
        raise HTTPException(
            status_code=500, detail="deformation.json unreadable"
        )
    return data


@app.get("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/trajectory")
def get_candidate_trajectory(spec: str, timestamp: str, cand_id: str) -> Any:
    """Return nonlinear_trajectory.csv as JSON array, or 404 if not present."""
    run_path = _run_dir(spec, timestamp)
    cand_path = _candidate_dir(run_path, cand_id)
    csv_path = cand_path / "nonlinear_trajectory.csv"
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="nonlinear_trajectory.csv not present for this candidate")

    rows: list[dict[str, Any]] = []
    try:
        text = csv_path.read_text(encoding="utf-8")
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            parsed: dict[str, Any] = {}
            for k, v in row.items():
                try:
                    parsed[k] = float(v)
                except (ValueError, TypeError):
                    parsed[k] = v
            rows.append(parsed)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to parse trajectory CSV: {exc}") from exc

    return rows


@app.get("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/metrics")
def get_candidate_metrics(spec: str, timestamp: str, cand_id: str) -> Any:
    """Return raw_metrics + composite_objectives for one candidate from archive."""
    run_path = _run_dir(spec, timestamp)
    archive_data = _load_json(run_path / "archive.json")
    if archive_data is None:
        raise HTTPException(status_code=404, detail="archive.json not found")

    result = _archive_entry_metrics(archive_data, cand_id)
    if result is None:
        raise HTTPException(
            status_code=404, detail=f"Candidate {cand_id} not found in archive"
        )
    return result


# ---------------------------------------------------------------------------
# Problem spec endpoint (Day 95 Step 3) — exposes problem_spec.json so the
# frontend "New Run" panel can load an existing archive's spec for re-running.
# ---------------------------------------------------------------------------

@app.post("/api/specs/{hash}/family_applicability")
def spec_family_applicability(hash: str, body: dict | None = None) -> dict[str, Any]:
    """Return family-applicability oracle result for a persisted spec.

    Body (optional): {"include_reasoning": true}

    Returns 200 with the oracle dict + schema_version=1.
    Returns 404 if the hash is not in index.json or spec file is missing.
    Returns 422 if the spec JSON loads but FlexureProblemSpec reconstruction fails.
    Returns 500 on unexpected internal error.
    """
    if body is None:
        body = {}

    # Check index.json first.
    index = _load_index()
    spec_path = _spec_path(hash)
    if hash not in index and not spec_path.exists():
        raise HTTPException(status_code=404, detail=f"Spec not found: {hash}")

    # Load the spec file.
    if not spec_path.exists():
        raise HTTPException(status_code=404, detail=f"Spec file not found: {hash}")

    raw = _load_json(spec_path)
    if raw is None:
        raise HTTPException(status_code=500, detail=f"Spec file unreadable: {hash}")

    # Reconstruct the FlexureProblemSpec dataclass.
    try:
        from flexure_designer_gen3.spec import spec_from_json as _spec_from_json
        import json as _json
        spec_obj = _spec_from_json(_json.dumps(raw, allow_nan=False))
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"Spec reconstruction failed: {exc}",
                "actionable_hint": (
                    "Check that the spec JSON has all required fields "
                    "(motion_transforms, mounts, passive_bodies, fabrication, etc.) "
                    "and that values are within valid ranges."
                ),
            }),
        )

    # Call the oracle.
    try:
        from flexure_designer_gen3.oracle import family_applicability as _family_applicability
        include_reasoning = body.get("include_reasoning", True)
        result = _family_applicability(spec_obj, include_reasoning=include_reasoning)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Oracle error: {exc}")

    # Pin schema_version=1 per Step 1 reviewer recommendation #3.
    result["schema_version"] = 1
    return result


@app.get("/api/runs/{spec}/{timestamp}/problem_spec")
def get_problem_spec(spec: str, timestamp: str) -> Any:
    """Return the problem_spec.json from a run directory.

    Used by the New Run panel to load an existing archive's spec for
    re-running (the Day 95 MVP shortcut path).  Returns 404 if the file
    is absent (older archives written before problem_spec.json was
    emitted by the driver).
    """
    run_path = _run_dir(spec, timestamp)
    problem_spec_path = run_path / "problem_spec.json"
    if not problem_spec_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"problem_spec.json not found for run {spec}/{timestamp}",
        )
    data = _load_json(problem_spec_path)
    if data is None:
        raise HTTPException(status_code=500, detail="problem_spec.json unreadable")
    return data


# ---------------------------------------------------------------------------
# Verify-on-demand endpoint (Day 99)
# ---------------------------------------------------------------------------

_ON_WINDOWS = os.name == "nt"
# errno values that mean "another holder has the byte locked". msvcrt.locking(LK_LOCK) retries
# for about 10 s and then raises with EDEADLOCK (EDEADLK where Python has no EDEADLOCK name);
# a contended non-blocking attempt reports EACCES.
_LOCK_CONTENTION_ERRNOS = frozenset(
    {getattr(errno, "EDEADLOCK", errno.EDEADLK), errno.EDEADLK, errno.EACCES}
)


def _acquire_with_retry(acquire: Callable[[], None]) -> None:
    """Call ``acquire`` until it succeeds, retrying only on lock contention.

    Any other ``OSError`` (a bad descriptor, a full or read-only disk, a network share without
    locking) is permanent and propagates on the first attempt instead of spinning forever.
    """
    while True:
        try:
            acquire()
            return
        except OSError as exc:
            if exc.errno not in _LOCK_CONTENTION_ERRNOS:
                raise


@contextmanager
def _exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Hold an exclusive lock on ``lock_path`` (created if missing) on POSIX and Windows."""
    with open(lock_path, "a+b") as fh:
        if _ON_WINDOWS:
            import msvcrt

            fh.seek(0)
            _acquire_with_retry(lambda: msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1))
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@app.post("/api/runs/{spec}/{timestamp}/candidates/{cand_id}/verify")
def verify_candidate_on_demand(spec: str, timestamp: str, cand_id: str) -> dict[str, Any]:
    """Trigger H3 finite-stroke verification for a single LINEAR_EVALUATED candidate.

    Returns 200 with status "verified" or "failed" depending on solver outcome.
    Returns 404 if the candidate is not in the archive, has no candidate_dir, or
    architecture.json is absent.
    Returns 409 if the candidate already has nonlinear_artifact_dir set (already
    verified — caller should re-fetch the archive instead).
    Returns 422 if the candidate has no parametric architecture available
    (e.g. REJECTED_TRIAGE with blank candidate_dir).
    Returns 500 on unexpected exception.
    """
    from flexure_designer_gen3.archive import ArchiveEntry, Verdict
    from flexure_designer_gen3.nonlinear_verify import _verify_single

    run_path = _run_dir(spec, timestamp)
    archive_path = run_path / "archive.json"
    archive_data = _load_json(archive_path)
    if archive_data is None:
        raise HTTPException(status_code=404, detail="archive.json not found or unreadable")

    # Find the entry by candidate_id
    raw_entry: dict[str, Any] | None = None
    for entry in archive_data.get("entries", []):
        if entry.get("candidate_id") == cand_id:
            raw_entry = entry
            break
    if raw_entry is None:
        raise HTTPException(status_code=404, detail=f"Candidate {cand_id} not found in archive")

    # 409 if already verified
    if raw_entry.get("raw_metrics", {}).get("nonlinear_artifact_dir"):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Candidate {cand_id} already has nonlinear_artifact_dir set. "
                "Re-fetch the archive to see current state."
            ),
        )

    # 422 if no candidate_dir (e.g. REJECTED_TRIAGE)
    candidate_dir_rel = raw_entry.get("candidate_dir", "")
    if not candidate_dir_rel:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Candidate {cand_id} has no candidate_dir — "
                "it was rejected before geometry compile (no architecture available)."
            ),
        )

    # 404 if architecture.json is absent on disk
    cand_path = run_path / candidate_dir_rel
    arch_json = cand_path / "architecture.json"
    if not arch_json.exists():
        raise HTTPException(
            status_code=404,
            detail=f"architecture.json not found for candidate {cand_id}",
        )

    # Reconstruct ArchiveEntry dataclass
    try:
        archive_entry = ArchiveEntry(
            candidate_id=raw_entry["candidate_id"],
            family_id=raw_entry.get("family_id", ""),
            verdict=Verdict(raw_entry["verdict"]),
            composite_objectives=raw_entry.get("composite_objectives", {}),
            raw_metrics=raw_entry.get("raw_metrics", {}),
            reason=raw_entry.get("reason", "") or "",
            candidate_dir=candidate_dir_rel,
            # Preserve a persisted manufacturability gate result across
            # rehydration so it survives write -> read -> API (reviewer
            # Part-3a-backend F1, P1). NOTE: the Gen3 NSGA-II search/verify
            # pipeline compiles candidates from architecture.json (the Gen3
            # grammar/compiler), NOT a builder Composition, so it does not
            # currently *produce* this field. It is populated by the
            # builder/verify pipeline (already gated) or a future converter;
            # this reader simply must not drop it when present.
            manufacturability_gate=raw_entry.get("manufacturability_gate"),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to reconstruct ArchiveEntry: {exc}")

    # Load the problem spec
    try:
        spec_obj = _load_spec_from_run(run_path)
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"problem_spec.json not found in run {spec}/{timestamp}",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load problem spec: {exc}")

    # Run the single-candidate verifier (never raises; failure is encoded)
    try:
        result = _verify_single(archive_entry, spec_obj, run_dir=run_path, n_steps=None)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Verifier raised unexpectedly: {exc}")

    # Check whether deformation.json was written
    deformation_written = (cand_path / "deformation.json").exists()

    # Update archive.json atomically under an exclusive lock:
    # re-read fresh inside the lock so concurrent writers don't clobber each other.
    # The lock is held on a sidecar file because Windows cannot replace a file
    # that is still open.
    import uuid

    tmp_path_archive = archive_path.with_suffix(f".tmp.{uuid.uuid4().hex}")
    with _exclusive_lock(archive_path.with_name(archive_path.name + ".lock")):
        archive_data_fresh = json.loads(archive_path.read_text(encoding="utf-8"))
        updated_entries = []
        for entry in archive_data_fresh.get("entries", []):
            if entry.get("candidate_id") == cand_id:
                updated_raw = dict(entry.get("raw_metrics", {}))
                updated_raw.update(result.metrics)
                # Audit-trail backfill (mirrors apply_verification_to_archive)
                nl_reached = 1 if result.finite_stroke_result is not None else 0
                updated_raw.setdefault("nonlinear_reached", nl_reached)
                updated_raw.setdefault("nonlinear_source", result.nonlinear_source)
                updated_raw.setdefault("nonlinear_failure_reason", result.failure_reason)
                updated_raw.setdefault("nonlinear_compile_mode", result.compile_mode)
                updated_raw.setdefault("nonlinear_artifact_dir", None)
                updated_entry = dict(entry)
                updated_entry["raw_metrics"] = updated_raw
                updated_entry["verdict"] = result.new_verdict.value
                updated_entries.append(updated_entry)
            else:
                updated_entries.append(entry)
        updated_archive = dict(archive_data_fresh)
        updated_archive["entries"] = updated_entries
        tmp_path_archive.write_text(
            dumps_strict(updated_archive, indent=2, sort_keys=True), encoding="utf-8"
        )
        tmp_path_archive.replace(archive_path)

    # Build response
    overall_status = "verified" if result.finite_stroke_result is not None and (result.failure_reason is None) else "failed"

    return {
        "status": overall_status,
        "candidate_id": cand_id,
        "verdict": result.new_verdict.value,
        "has_deformation": deformation_written,
        "metrics": result.metrics,
    }


# ---------------------------------------------------------------------------
# Problem-first wizard (Phase 2, 2026-05-15)
# ---------------------------------------------------------------------------
#
# The wizard is the primary user-facing entry point. It collects problem-shaped
# inputs (domain, mounts, input/output ports, ratio) and returns a synthesized
# spec plus oracle-driven family recommendations with plain-language labels.
#
# The family catalog (workbench view) remains available; this endpoint exists
# to give the wizard a single-call "synthesize + recommend" round-trip so the
# step transition is fast and the client doesn't have to compose two endpoints.


def _wizard_label_for_family_entry(
    oracle_entry: dict[str, Any],
    catalog_entry: dict[str, Any] | None,
) -> tuple[str, str]:
    """Map oracle applicable[] + catalog status to a (ui_label, rationale).

    ui_label values:
      - "Family ready"   : refined-tier family with at least one production seed
                           covering the spec's ratio band. Does NOT imply the user's
                           exact domain/geometry is covered — only that the family
                           and ratio band have production evidence.
      - "Search-eligible": refined-tier family but no canonical seed yet.
      - "Experimental"   : surrogate-tier family (scaffold or research scaffold).
      - "Unsupported"    : would not normally appear in oracle.applicable[];
                           defensive fallback only.

    rationale: one-line plain-language explanation for the user.
    """
    if catalog_entry is None:
        return ("Search-eligible", "registered family; no extra evidence")

    status = catalog_entry.get("status", "search-eligible")
    seeds = int(catalog_entry.get("production_seed_count") or 0)
    headline = catalog_entry.get("headline", "")
    has_prod_seed = bool(oracle_entry.get("has_production_seed", False))

    if status == "production-credible" and has_prod_seed:
        s = "s" if seeds != 1 else ""
        rationale = f"Production-credible. {seeds} worked example{s}. {headline}"
        return ("Family ready", rationale.strip())
    if status == "production-credible":
        # Family is production-credible overall but no seed covers this exact ratio
        rationale = f"Production-credible family. No worked example at this ratio yet. {headline}"
        return ("Search-eligible", rationale.strip())
    if status == "scaffold-tier":
        rationale = f"Experimental. Surrogate-fidelity evidence only. {headline}"
        return ("Experimental", rationale.strip())
    if status == "research-scaffold":
        rationale = f"Experimental. Early bring-up; no proven seed. {headline}"
        return ("Experimental", rationale.strip())
    if status == "search-eligible":
        rationale = f"Search-eligible. No proven seed yet. {headline}"
        return ("Search-eligible", rationale.strip())
    if status == "unsupported":
        # Should not normally appear — oracle filters these out via sign/ratio.
        return ("Unsupported", f"Won't be recommended. {headline}".strip())
    return ("Search-eligible", headline or "registered family")


def _wizard_problem_to_canvas_state(body: dict[str, Any]) -> dict[str, Any]:
    """Translate the wizard's problem-shaped input into a canvas-state dict.

    Expected body fields (all required unless noted):
      - domain_width_mm, domain_height_mm (float)
      - mounts: list[{x0, y0, x1, y1}] (at least one)
      - input_point: {x, y, dof}
      - output_point: {x, y, dof}
      - magnitude_mm: float (output stroke amplitude)
      - sign: "same" | "opposite" (default "same")
      - ratio_input_to_output: float (default 1.0); ignored if maximize_stroke True
      - maximize_stroke: bool (default False) — when True ratio defaults to 1.0
        and a flag is added to warnings so downstream UI can hint to the user
      - label: optional str

    Returns a canvas-state dict compatible with _synthesize_spec_from_canvas_state.
    Raises HTTPException(422) on missing/invalid fields.
    """
    def _require(field: str, value: Any) -> Any:
        if value is None:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": f"Missing required field: {field}",
                    "field": field,
                }),
            )
        return value

    domain_w = float(_require("domain_width_mm", body.get("domain_width_mm")))
    domain_h = float(_require("domain_height_mm", body.get("domain_height_mm")))
    mounts = body.get("mounts") or []
    if not isinstance(mounts, list) or len(mounts) == 0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "At least one mount region is required",
                "field": "mounts",
            }),
        )
    inp = _require("input_point", body.get("input_point"))
    outp = _require("output_point", body.get("output_point"))

    magnitude_mm = float(body.get("magnitude_mm") or 1.0)
    if magnitude_mm <= 0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "magnitude_mm must be > 0",
                "field": "magnitude_mm",
            }),
        )
    sign = body.get("sign") or "same"
    if sign not in ("same", "opposite"):
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"sign must be 'same' or 'opposite', got {sign!r}",
                "field": "sign",
            }),
        )
    maximize_stroke = bool(body.get("maximize_stroke", False))
    ratio_raw = body.get("ratio_input_to_output")
    if maximize_stroke:
        # Maximize-stroke is a 1:1 default at synthesis-time — the search
        # surfaces stroke-optimised candidates downstream.
        ratio = 1.0
    else:
        ratio = float(ratio_raw if ratio_raw is not None else 1.0)
    if ratio <= 0:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": "ratio_input_to_output must be > 0",
                "field": "ratio_input_to_output",
            }),
        )

    label = body.get("label") or "wizard_spec"

    # Build canvas elements. The canvas synthesizer already validates domain
    # bounds + port pad clearance, so we trust its error paths.
    elements: list[dict[str, Any]] = []
    for i, m in enumerate(mounts, start=1):
        try:
            x0 = float(m["x0"])
            y0 = float(m["y0"])
            x1 = float(m["x1"])
            y1 = float(m["y1"])
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": f"mount[{i - 1}] needs numeric x0/y0/x1/y1: {exc}",
                    "field": f"mounts[{i - 1}]",
                }),
            )
        elements.append({
            "id": f"mount_{i}",
            "type": "mount_region",
            "x": x0, "y": y0,
            "w": x1 - x0, "h": y1 - y0,
        })

    in_dof = inp.get("dof") or "y"
    out_dof = outp.get("dof") or "y"
    elements.append({
        "id": "input_1",
        "type": "input_port",
        "x": float(inp["x"]), "y": float(inp["y"]),
        "dof": in_dof,
    })
    elements.append({
        "id": "output_1",
        "type": "output_port",
        "x": float(outp["x"]), "y": float(outp["y"]),
        "dof": out_dof,
    })
    # Synthetic motion arrow — to_x/to_y need only be in-domain. Pick the
    # output port with a small offset; the synthesizer reads magnitude_mm
    # and ratio directly, not the geometric vector.
    elements.append({
        "id": "arrow_1",
        "type": "motion_arrow",
        "from_id": "output_1",
        "to_x": float(outp["x"]),
        "to_y": max(0.0, min(domain_h, float(outp["y"]) + 0.5)),
        "magnitude_mm": magnitude_mm,
        "sign": sign,
        "ratio": ratio,
    })

    # Thread input_force_n from the wizard body into the canvas-state dict so
    # _synthesize_spec_from_canvas_state can write it into load_cases. Default
    # 5.0 N preserves backward-compat for calls that omit the field.
    raw_force = body.get("input_force_n")
    if raw_force is not None:
        try:
            input_force_n = float(raw_force)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail=json.dumps({
                    "detail": "input_force_n must be numeric",
                    "field": "input_force_n",
                }),
            )
    else:
        input_force_n = 5.0

    return {
        "schema_version": 1,
        "domain": {"width_mm": domain_w, "height_mm": domain_h, "grid_mm": 1.0},
        "elements": elements,
        "label": label,
        "input_force_n": input_force_n,
    }


@app.post("/api/wizard/recommend")
def wizard_recommend(body: dict) -> dict[str, Any]:
    """Problem-first wizard endpoint: synthesize a spec + return family recommendations.

    This is a one-shot helper for the wizard's Step 2 (Recommend). It performs:
      1. Translate the wizard's problem-shaped body into a canvas-state dict.
      2. Synthesize + persist the FlexureProblemSpec (same path as the canvas).
      3. Query the family-applicability oracle.
      4. Cross-reference each applicable family with the catalog and emit
         plain-language ui_labels + rationales for the wizard UI.

    Request body fields (see `_wizard_problem_to_canvas_state` for full schema):
      domain_width_mm, domain_height_mm, mounts[], input_point, output_point,
      magnitude_mm, sign, ratio_input_to_output | maximize_stroke, label?

    Returns 200 with:
      {
        "schema_version": 1,
        "spec_hash": "<12-char>",
        "spec": <full FlexureProblemSpec dict>,
        "warnings": [str, ...],
        "recommendations": [
          {
            "family_id": str,
            "ui_label": "Family ready"|"Search-eligible"|"Experimental",
            "status": str,                  # raw catalog status
            "rationale": str,
            "has_production_seed": bool,
            "canvas_preset": str | null,
            "details": {
              "acceptance_tier": str,
              "ratio_band": [lo, hi] | null,
              "production_seed_count": int,
              "oracle_reason": str,         # internal-jargon oracle output
            }
          },
          ...
        ],
        "no_recommendations": bool,           # True when oracle rejects everything
        "oracle_warning": str | null,
        "out_of_scope_summary": [             # capped to 5 entries for the UI hint
          {"family_id": str, "reason": str}, ...
        ]
      }

    Returns 422 on body validation or spec synthesis failure.
    Returns 500 on oracle internal error.
    """
    canvas_state = _wizard_problem_to_canvas_state(body)
    spec_dict, warnings = _synthesize_spec_from_canvas_state(canvas_state)

    # P1.2: apply manufacturing inputs from the wizard body, falling back to
    # the hardcoded synthesis defaults when fields are absent (older clients).
    # Field absent → keep default (backward compat).
    # Field present but malformed → 422 immediately (do not silently ignore).
    material = body.get("material")
    if material is not None:
        if not isinstance(material, str) or not material.strip():
            raise HTTPException(
                status_code=422,
                detail={"detail": "invalid manufacturing input", "field": "material", "value": material},
            )
        spec_dict["material_name"] = material
    min_feature_mm = body.get("min_feature_mm")
    if min_feature_mm is not None:
        try:
            spec_dict["fabrication"]["min_feature_mm"] = float(min_feature_mm)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail={"detail": "invalid manufacturing input", "field": "min_feature_mm", "value": min_feature_mm},
            )
    max_stress_mpa = body.get("max_stress_mpa")
    if max_stress_mpa is not None:
        try:
            val = float(max_stress_mpa)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail={"detail": "invalid manufacturing input", "field": "max_stress_mpa", "value": max_stress_mpa},
            )
        if val <= 0:
            raise HTTPException(
                status_code=422,
                detail={"detail": "invalid manufacturing input", "field": "max_stress_mpa", "value": max_stress_mpa},
            )
        # max_stress_mpa is stored on the spec dict (not on FlexureProblemSpec dataclass).
        # The run-launch path (/api/runs) reads it from the persisted spec JSON and
        # forwards it to the driver as --target-yield-mpa at invocation time.
        spec_dict["max_stress_mpa"] = val

    # Re-validate after mutation so malformed manufacturing inputs surface early.
    from flexure_designer_gen3.spec import spec_from_json as _sfj2
    try:
        _sfj2(json.dumps(spec_dict, allow_nan=False))
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "detail": f"Spec validation failed after manufacturing overrides: {exc}",
                "field": "spec",
            }),
        )

    h = _spec_hash(spec_dict)
    _persist_spec(spec_dict, h, label=body.get("label") or spec_dict.get("name"))

    # Build catalog lookup so we can map oracle entries to user-facing tiers.
    catalog_resp = list_families()
    catalog_by_id = {f["family_id"]: f for f in catalog_resp.get("families", [])}

    # Run the oracle.
    try:
        from flexure_designer_gen3.oracle import family_applicability as _family_applicability
        from flexure_designer_gen3.spec import spec_from_json as _spec_from_json
        spec_obj = _spec_from_json(json.dumps(spec_dict, allow_nan=False))
        oracle_result = _family_applicability(spec_obj, include_reasoning=True)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Oracle error: {exc}")

    applicable = oracle_result.get("applicable", [])
    out_of_scope = oracle_result.get("out_of_scope", [])
    oracle_warning = oracle_result.get("oracle_warning")

    # Build recommendations, ordered as the oracle already sorts (production-seed
    # first, then proximity, then alpha).
    from flexure_designer_gen3.family_envelopes import check_envelope_fit

    recommendations: list[dict[str, Any]] = []
    for entry in applicable:
        fid = entry.get("family")
        cat = catalog_by_id.get(fid)
        ui_label, rationale = _wizard_label_for_family_entry(entry, cat)

        # Supported-envelope check (2026-05-15 productization).
        # `Family ready` from the policy layer reflects ratio-band coverage;
        # the envelope layer is the supported-problem check (domain / mount
        # layout / port positions / scale / manufacturing). When the
        # underlying label is "Family ready" but the envelope mismatches,
        # we suffix " (out of envelope)" so the user sees the distinction
        # without losing the prefix that downstream code keys on.
        envelope_match: bool | None = None
        envelope_reasons: list[str] = []
        envelope_summary: str | None = None
        envelope_best_seed: str | None = None
        if ui_label == "Family ready":
            fit = check_envelope_fit(fid, body)
            envelope_match = bool(fit.get("match"))
            envelope_reasons = list(fit.get("reasons", []))
            envelope_summary = fit.get("match_summary")
            envelope_best_seed = fit.get("best_seed")
            if not envelope_match:
                ui_label = "Family ready (out of envelope)"
                if envelope_summary:
                    rationale = f"{rationale} {envelope_summary}".strip()
            elif fit.get("envelope", {}).get("manufacturing_caveat"):
                rationale = (
                    f"{rationale} Caveat: {fit['envelope']['manufacturing_caveat']}"
                ).strip()

        recommendations.append({
            "family_id": fid,
            "ui_label": ui_label,
            "status": cat.get("status") if cat else "search-eligible",
            "rationale": rationale,
            "has_production_seed": bool(entry.get("has_production_seed", False)),
            "canvas_preset": cat.get("canvas_preset") if cat else None,
            "envelope_match": envelope_match,
            "envelope_summary": envelope_summary,
            "envelope_best_seed": envelope_best_seed,
            "details": {
                "acceptance_tier": cat.get("acceptance_tier") if cat else None,
                "ratio_band": cat.get("ratio_band") if cat else None,
                "production_seed_count": int(cat.get("production_seed_count") or 0) if cat else 0,
                "oracle_reason": entry.get("reason", ""),
                "envelope_reasons": envelope_reasons,
                "envelope_best_seed": envelope_best_seed,
            },
        })

    # Sort: Family ready (any envelope status) > Search-eligible > Experimental
    # > Unsupported, then preserve oracle order. Envelope-match within the
    # "Family ready" prefix wins over envelope-mismatch.
    def _rank(r: dict[str, Any]) -> tuple[int, int]:
        label = r["ui_label"]
        if label.startswith("Family ready"):
            primary = 0
            secondary = 0 if r.get("envelope_match") else 1
            return (primary, secondary)
        if label == "Search-eligible":
            return (1, 0)
        if label == "Experimental":
            return (2, 0)
        if label == "Unsupported":
            return (3, 0)
        return (9, 0)
    recommendations.sort(key=_rank)

    # Cap the out-of-scope list — the UI uses it for a hint, not a full table.
    oos_summary = [
        {"family_id": e.get("family"), "reason": e.get("reason", "")}
        for e in out_of_scope[:5]
    ]

    return {
        "schema_version": 1,
        "spec_hash": h,
        "spec": spec_dict,
        "warnings": warnings,
        "recommendations": recommendations,
        "no_recommendations": len(recommendations) == 0,
        "oracle_warning": oracle_warning,
        "out_of_scope_summary": oos_summary,
    }


# ---------------------------------------------------------------------------
# Golden Flow productization (2026-05-15)
# ---------------------------------------------------------------------------
#
# These endpoints expose the supported-envelope check + canonical-seed
# manufacturability audit so the wizard can run end-to-end Golden Flows
# (WLI 100:1, WLI 50:1, parallel_guide) without reaching into physics code.


@app.get("/api/families/{family_id}/envelope")
def get_family_envelope(family_id: str) -> dict[str, Any]:
    """Return the supported-problem envelope for `family_id`.

    The envelope is derived from the family's production-tier canonical seeds.
    See `family_envelopes.compute_family_envelope` for the schema. Returns 200
    with an empty-range envelope (and seed_count=0) for families with no
    production seeds; that's the honest "not productized" state, not 404.
    """
    from flexure_designer_gen3.family_envelopes import compute_family_envelope
    return compute_family_envelope(family_id)


@app.post("/api/wizard/envelope-fit")
def wizard_envelope_fit(body: dict) -> dict[str, Any]:
    """Compare a wizard problem against one family's envelope.

    Body fields: `family_id` (str, required) + the same problem-shaped fields
    accepted by `/api/wizard/recommend`. Returns the
    `family_envelopes.check_envelope_fit` shape.
    """
    family_id = body.get("family_id")
    if not family_id or not isinstance(family_id, str):
        raise HTTPException(status_code=422, detail="family_id is required")
    from flexure_designer_gen3.family_envelopes import check_envelope_fit
    return check_envelope_fit(family_id, body)


@app.get("/api/canonical-seeds/{family_id}")
def list_canonical_seeds(family_id: str) -> dict[str, Any]:
    """List production-tier canonical seeds for `family_id`.

    Used by the wizard's review step to surface the strongest worked example
    when an NSGA-II run isn't producing anything better. Each entry mirrors
    the relevant `CanonicalSeedRef` fields without the on-disk paths.
    """
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool

    seeds = load_canonical_seed_pool(family_id)
    entries = []
    for ref in seeds:
        entries.append({
            "candidate_id": ref.candidate_id,
            "family_id": ref.family_id,
            "tier": ref.tier,
            "note": ref.note,
            "archive_relpath": str(ref.archive_path.relative_to(_PROJECT_ROOT))
                if ref.archive_path.is_relative_to(_PROJECT_ROOT) else str(ref.archive_path),
            "in_loop_signed_ratio": ref.finite_signed_ratio,
            "in_loop_stress_mpa": ref.in_plane_stress_mpa,
            "refined_n_seg": ref.refined_n_seg,
            "refined_signed_ratio": ref.refined_signed_ratio,
            "refined_max_bending_stress_proxy_in_plane_mpa":
                ref.refined_max_bending_stress_proxy_in_plane_mpa,
            "refined_vol_frac_above_1200": ref.refined_vol_frac_above_1200,
            "refined_max_axial_stress_proxy_mpa":
                ref.refined_max_axial_stress_proxy_mpa,
            "refined_max_combined_stress_proxy_mpa":
                ref.refined_max_combined_stress_proxy_mpa,
            "refined_sign_ok": ref.refined_sign_ok,
        })
    return {"schema_version": 1, "family_id": family_id, "seeds": entries}


@app.get("/api/canonical-seeds/{family_id}/{candidate_id}/manufacturability")
def canonical_seed_manufacturability(family_id: str, candidate_id: str) -> dict[str, Any]:
    """Run the geometric-crossing audit on a canonical seed's architecture.

    Returns a verdict dict:

        {
          "family_id": str,
          "candidate_id": str,
          "verdict": "OK" | "CROSSINGS" | "XFAIL_KNOWN_ISSUE",
          "n_crossings": int,
          "crossing_pairs": [[str, str], ...],
          "caveat": str | null,
        }

    `XFAIL_KNOWN_ISSUE` is reported when the family has a documented
    manufacturability caveat AND crossings are detected — this surfaces
    the parallel_guide M2-pending state honestly. For OK families the
    verdict is "OK" with no crossings.

    Returns 404 if the candidate_id is not in the family's pool, or if the
    on-disk architecture/spec files are missing.
    """
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool
    from flexure_designer_gen3.family_envelopes import _FAMILY_MANUFACTURING_CAVEATS

    seeds = load_canonical_seed_pool(family_id)
    ref = next((r for r in seeds if r.candidate_id == candidate_id), None)
    if ref is None:
        raise HTTPException(
            status_code=404,
            detail=f"Canonical seed not found: {family_id}/{candidate_id}",
        )

    arch_path = ref.candidate_dir / "architecture.json"
    spec_path = ref.archive_path / "problem_spec.json"
    if not arch_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"architecture.json not found for {candidate_id}",
        )
    if not spec_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"problem_spec.json not found for archive {ref.archive_path.name}",
        )

    # Reuse the audit-script helpers (no physics — pure geometry on the
    # persisted JSON). Loaded lazily so the test/server bootstrap doesn't
    # pay the import cost when this endpoint is unused.
    sys.path.insert(0, str(_SCRIPTS))
    try:
        from audit_geometric_crossings import (
            _audit_candidate_crossings,
            _load_arch_with_centroids,
        )
    finally:
        if str(_SCRIPTS) in sys.path:
            sys.path.remove(str(_SCRIPTS))

    arch, centroids = _load_arch_with_centroids(arch_path, spec_path)
    crossing_pairs = _audit_candidate_crossings(arch, centroids)

    caveat = _FAMILY_MANUFACTURING_CAVEATS.get(family_id)
    if crossing_pairs and caveat:
        verdict = "XFAIL_KNOWN_ISSUE"
    elif crossing_pairs:
        verdict = "CROSSINGS"
    else:
        verdict = "OK"

    return {
        "schema_version": 1,
        "family_id": family_id,
        "candidate_id": candidate_id,
        "verdict": verdict,
        "n_crossings": len(crossing_pairs),
        "crossing_pairs": [[a, b] for a, b in crossing_pairs],
        "caveat": caveat,
    }


# ---------------------------------------------------------------------------
# Composer (V0): module library + composition save/load + kinematics + export
# ---------------------------------------------------------------------------

from flexure_designer_gen3 import composer as _composer  # noqa: E402


@app.get("/api/composer/modules")
def composer_modules() -> dict[str, Any]:
    """Return the V0 composer module library."""
    return _composer.module_library_payload()


@app.post("/api/composer/save")
def composer_save(body: dict) -> dict[str, str]:
    """Persist a composition to disk and return its id."""
    try:
        comp = _composer.composition_from_dict(body)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid composition: {exc}")
    cid = _composer.save_composition(comp, _COMPOSER_DIR)
    return {"id": cid}


@app.get("/api/composer/{composition_id}")
def composer_load(composition_id: str) -> dict[str, Any]:
    try:
        comp = _composer.load_composition(composition_id, _COMPOSER_DIR)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="composition not found")
    return _composer.composition_to_dict(comp)


@app.post("/api/composer/kinematics")
def composer_kinematics(body: dict) -> dict[str, Any]:
    """Pure PRBM forward kinematics. Target <100 ms."""
    composition_payload = body.get("composition")
    driver_mm = float(body.get("driver_input_mm", 0.0))
    if composition_payload is None:
        raise HTTPException(status_code=400, detail="missing composition")
    try:
        comp = _composer.composition_from_dict(composition_payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid composition: {exc}")
    return _composer.composition_forward_kinematics(comp, driver_mm)


@app.post("/api/composer/export/dxf")
def composer_export_dxf(body: dict) -> Response:
    composition_payload = body.get("composition", body)
    try:
        comp = _composer.composition_from_dict(composition_payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid composition: {exc}")
    data = _composer.composition_to_dxf_bytes(comp)
    filename = _composer.export_filename(comp, "dxf")
    return Response(
        content=data,
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/composer/export/stl")
def composer_export_stl(body: dict) -> Response:
    composition_payload = body.get("composition", body)
    try:
        comp = _composer.composition_from_dict(composition_payload)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid composition: {exc}")
    data = _composer.composition_to_stl_bytes(comp)
    filename = _composer.export_filename(comp, "stl")
    return Response(
        content=data,
        media_type="application/sla",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Builder (V1 alpha) — see docs/superpowers/specs/2026-05-17-builder-design.md
# ---------------------------------------------------------------------------

from flexure_designer_gen3 import builder as _builder  # noqa: E402
from flexure_designer_gen3.builder.audit import audit_composition as _builder_audit  # noqa: E402
from flexure_designer_gen3.builder.audit import audit_to_dict as _builder_audit_to_dict  # noqa: E402
from flexure_designer_gen3.builder.process_limits import (  # noqa: E402
    MAX_LIMIT_MM as _MAX_LIMIT_MM,
    resolve_limits as _resolve_limits,
)
from flexure_designer_gen3.builder.composition import (  # noqa: E402
    composition_from_dict as _builder_comp_from_dict,
)
from flexure_designer_gen3.builder.connectivity import (  # noqa: E402
    build_connectivity_graph as _builder_build_graph,
    compute_biased_snap_position as _builder_compute_biased_snap,
    compute_snap_position as _builder_compute_snap,
    resolve_upstream_from_graph as _builder_upstream_from_graph,
)
from flexure_designer_gen3.builder.registry import (  # noqa: E402
    MODULE_REGISTRY as _BUILDER_MODULES,
    list_catalog as _builder_list_catalog,
    resolve_model as _builder_resolve_model,
)
from flexure_designer_gen3.builder.examples import (  # noqa: E402
    get_example as _builder_get_example,
    list_examples as _builder_list_examples,
)
from flexure_designer_gen3.builder.composition import (  # noqa: E402
    composition_to_dict as _builder_comp_to_dict,
)
from flexure_designer_gen3.builder.fabrication import (  # noqa: E402
    refine_for_fdm as _builder_refine_for_fdm,
    refine_for_wire_edm as _builder_refine_for_wire_edm,
    default_mounting_holes as _builder_default_holes,
)
from flexure_designer_gen3.builder.export import (  # noqa: E402
    geometry_to_dxf_bytes as _builder_geom_to_dxf,
    geometry_to_svg_bytes as _builder_geom_to_svg,
)


def _serialize_param_spec(p) -> dict:
    return {
        "name": p.name,
        "label": p.label,
        "units": p.units,
        "default": p.default,
        "min": p.min,
        "max": p.max,
        "validated_band": list(p.validated_band),
        "seed_ticks": list(p.seed_ticks),
    }


def _serialize_port_spec(p) -> dict:
    return {
        "id": p.id,
        "role": p.role,
        "display_name": p.display_name,
        "dof_axis_local": p.dof_axis_local,
        "allowed_connection_roles": list(p.allowed_connection_roles),
        "local_position_model": p.local_position_model,
        "sign_convention": p.sign_convention,
        "groundable": p.groundable,
    }


def _serialize_catalog_entry(e) -> dict:
    return {
        "id": e.id,
        "display_name": e.display_name,
        "family": e.family,
        "validation_tier": e.validation_tier,
        "manufacturing_tier": e.manufacturing_tier,
        "caveat_class": e.caveat_class,
        "caveat_message": e.caveat_message,
        "evidence_summary": e.evidence_summary,
        "is_connector": e.is_connector,
        "v1_export_blocked_reason": e.v1_export_blocked_reason,
        "parameters": [_serialize_param_spec(p) for p in e.parameters],
        "ports": [_serialize_port_spec(p) for p in e.ports],
        "attachable_regions": [
            {"id": r.id, "display_name": r.display_name} for r in e.attachable_regions
        ],
        "process_compat": list(e.process_compat),
    }


@app.get("/builder", response_class=HTMLResponse)
def get_builder_page() -> HTMLResponse:
    html_path = _STATIC_DIR / "builder.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="builder.html not found")
    return page_response(html_path)


@app.get("/api/builder/catalog")
def builder_catalog() -> dict:
    return {
        "schema_version": 1,
        "audit_tier_explanation": (
            "Per-module evidence is live module-local FE (verify_finite_stroke) for primitives. "
            "Whole-composition validation is a coupled-FE audit (lowered merged model: signed "
            "ratio, parasitic, stress, sign) producing the audit-valid / audit-failed badge; "
            "fabrication/export refiners (FDM frame, wire-EDM slots) are available. Some module "
            "families remain scaffold/caveat tier — see each module's caveat."
        ),
        "modules": [_serialize_catalog_entry(e) for e in _builder_list_catalog()],
    }


@app.get("/api/builder/materials")
def builder_materials() -> dict:
    """Materials a Freeform design can use, and the modules that take one (issue #45)."""
    from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, MATERIALS
    from flexure_designer_gen3.builder.plywood import stocks
    return {
        "materials": [
            {"id": m.name, "E_mpa": m.E_mpa, "nu": m.nu, "yield_mpa": m.yield_mpa,
             "density_kg_m3": m.density_kg_m3, "note": m.source}
            for m in MATERIALS.values()
        ],
        "compliant_module_ids": sorted(COMPLIANT_MODULE_IDS),
        # Experimental plywood stocks, as definitions to store in user_materials.
        "plywood_stocks": [m.definition() for m in stocks()],
    }


@app.post("/api/builder/materials")
def builder_user_material(body: dict) -> dict:
    """Check a user-supplied material and give it an id (issue #45).

    Body: a definition as described in ``builder/user_materials.py``. Returns the
    ``definition`` to store in the composition's ``user_materials`` and a ``report`` with
    the stress limit and the results it cannot support. Nothing is saved: the definition
    travels with the design. 422 for an invalid definition.
    """
    from flexure_designer_gen3.builder.user_materials import user_material
    try:
        material = user_material(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"definition": material.definition(), "report": material.report()}


@app.get("/api/builder/examples")
def builder_examples() -> dict:
    """Return summary list of all registered working example compositions.

    Response shape: {"examples": [{"id", "name", "description"}, ...]}

    Every listed example is audit-valid (coupled FE converges, stress within
    ceiling) at the coordinates and parameters stored in examples.py.
    """
    return {"examples": _builder_list_examples()}


@app.get("/api/builder/examples/{example_id}")
def builder_example_detail(example_id: str) -> dict:
    """Return the full serialised Composition for a given example_id.

    Follows the same shape as composition_to_dict() so the frontend can
    deserialise with composition_from_dict() or load it directly onto the
    canvas. Returns 404 for unknown example_id.
    """
    try:
        comp = _builder_get_example(example_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"example {example_id!r} not found",
        )
    return _builder_comp_to_dict(comp)


@app.get("/api/builder/architectures")
def builder_architectures() -> dict:
    """Catalog of composable, realized-FEA-validated flexure ARCHITECTURE classes the
    workbench generates (name, kind, dof, validator, validated metric, status). The
    generative 'many architectures' registry — includes the Option-A precision_xy."""
    from flexure_designer_gen3.builder.architectures import list_architectures
    return {"architectures": list_architectures()}


@app.post("/api/builder/build_architecture")
def builder_build_architecture(body: dict) -> dict:
    """Build a registered architecture by name (its validated default params) and return
    the composition, loadable onto the canvas. Body: {"name": str, "params": {...}?}.
    Registry builders take a params dict and fall back to internal defaults on `{}`."""
    from flexure_designer_gen3.builder.architectures import get_builder
    name = str(body.get("name", ""))
    params = body.get("params") or {}
    try:
        builder = get_builder(name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"unknown architecture {name!r}")
    try:
        comp = builder(params)
    except Exception as e:  # invalid params, etc.
        raise HTTPException(status_code=500, detail=f"build failed for {name!r}: {e}")
    return _builder_comp_to_dict(comp)


def _synth_fact(body: dict) -> dict:
    """FACT DOF→topology synthesis. Body: {"spec": {kind, ...}}. Runs the realized-FEA
    freedom/constraint verifier (verify_fact). Fail-closed: FACT-impossible specs raise
    ValueError, returned here as a graceful no-go (synthesized=False)."""
    from flexure_designer_gen3.builder.fact_synthesis import (
        synthesize_from_dof, verify_fact,
    )
    spec = body.get("spec") or {}
    try:
        comp = synthesize_from_dof(spec)
    except ValueError as e:
        return {"method": "fact", "synthesized": False, "verified": False,
                "composition": None, "tier": "FACT-impossible",
                "headline": "FACT-impossible spec — no single-blade topology realises it",
                "verdict": {"error": str(e)}, "notes": str(e)}
    v = verify_fact(comp, spec)
    gate_pass = bool(v.get("gate_pass"))
    ratio = v.get("ratio")
    fom = v.get("figure_of_merit", {}) or {}
    free_ax = fom.get("freedom_axis", "?")
    headline = (f"{v.get('spec_kind', spec.get('kind', '?'))}: freedom along {free_ax}, "
                f"compliance ratio {ratio:.0f}×" if isinstance(ratio, (int, float))
                else f"{v.get('spec_kind', '?')} synthesized")
    return {
        "method": "fact", "synthesized": True, "verified": gate_pass,
        "composition": _builder_comp_to_dict(comp),
        "tier": "FACT correct-by-construction (screw-reciprocity) + realized-FEA verified",
        "headline": headline, "verdict": v,
        "notes": ("Freedom/constraint topology from 2D screw theory; the compliance ratio "
                  "is the realized-FEA freedom-vs-constrained stiffness separation."),
    }


# Durable realized-FEA evidence for the single validated ground-structure inverter
# (artifact docs/experiments/artifacts/2026-06-18-mechanism-synthesis.json). The
# pinned build is deterministic, so the displayed geometry IS this validated one.
_SYNTH_INVERTER_DURABLE = {
    "realized_signed_advantage": 0.99486469227361,
    "n_blades": 8, "gate_passed": True, "realized_inverts": True,
}


def _synth_mechanism(body: dict) -> dict:
    """Ground-structure topology INVENTION. Only validated target: the displacement
    inverter. Serves the PINNED validated geometry (fast, deterministic) + its durable
    realized-FEA verdict; the standard validation card re-confirms manufacturability live
    on load. Unsupported targets fail closed (synthesized=False, composition=None)."""
    from flexure_designer_gen3.builder.mechanism_synthesis import (
        build_synth_inverter, synthesize_mechanism,
    )
    target = body.get("target") or {"kind": "inverter", "input_axis": "x", "output_axis": "x"}
    is_validated_inverter = (
        target.get("kind") == "inverter"
        and target.get("input_axis", "x") == "x" and target.get("output_axis", "x") == "x"
    )
    if not is_validated_inverter:
        # Honest fail-closed: only the x→x inverter is validated. Probe the real
        # fail-closed path so the no-go note is the synthesizer's own.
        r = synthesize_mechanism(target, verify=False)
        return {"method": "mechanism", "synthesized": False, "verified": False,
                "composition": None, "tier": "unsupported target (fails closed)",
                "headline": "no-go: only the x→x displacement inverter is validated",
                "verdict": {"converged": r.converged, "notes": r.notes}, "notes": r.notes}
    comp = build_synth_inverter(None)  # pinned validated geometry
    d = _SYNTH_INVERTER_DURABLE
    return {
        "method": "mechanism", "synthesized": True, "verified": True,
        "composition": _builder_comp_to_dict(comp),
        "tier": "ground-structure INVENTED (Sigmund MPE + adjoint + OC/SIMP); "
                "realized-FEA validated — novel-to-tool, not novel-to-field",
        "headline": (f"invented {d['n_blades']}-blade inverter — signed inversion "
                     f"advantage +{d['realized_signed_advantage']:.3f} (durable)"),
        "verdict": d,
        "notes": ("Topology invented from scratch in blade-space. The displayed geometry "
                  "is the pinned validated config; the validation card re-confirms the "
                  "manufacturability gate live."),
    }


def _synth_bistable(body: dict) -> dict:
    """Bistable over-center toggle. Body: {"params": {rise_mm, span_mm, ...}}. Runs the
    arc-length snap-through verifier. Beam-fidelity only — deliberately NOT a linear-oracle
    architecture (the linear realized-FEA oracle can't audit snap-through)."""
    from flexure_designer_gen3.builder.bistable_toggle import (
        build_bistable_toggle, verify_bistable,
    )
    params = body.get("params") or {}
    comp = build_bistable_toggle(params)
    v = verify_bistable(comp)
    snap = v.snap_through_force_n
    # A traced zero-load crossing can have a negative free tangent.
    complete = v.converged and v.has_snap_through and snap is not None and v.second_stable_u_mm is not None
    verified = complete and v.second_state_stability == "stable"
    if complete:
        status = {
            "stable": "locally stable",
            "unstable": "unstable",
            "unresolved": "stability unresolved",
        }[v.second_state_stability]
        headline = (f"Traced load peak {snap:.1f} N · second unloaded equilibrium "
                    f"{v.second_stable_u_mm:.2f} mm · {status}")
    elif not v.converged:
        headline = "Toggle analysis did not converge. Bistability is unresolved."
    elif v.has_snap_through and snap is not None:
        headline = f"Load peak {snap:.1f} N · no second unloaded equilibrium found in this trace"
    else:
        headline = "No snap-through found within the traced range"
    return {
        "method": "bistable", "synthesized": True, "verified": verified,
        "composition": _builder_comp_to_dict(comp),
        "tier": "Nonlinear beam estimate. The linear-oracle check covers only the rest state.",
        "headline": headline, "verdict": v.to_dict(),
        "notes": ("The equilibrium curve uses arc-length continuation. "
                  "Cyclic hysteresis and full-stroke clearance are unverified."),
    }


def _solver_result(
    solver: Callable[..., dict[str, Any]], args: tuple[Any, ...]
) -> tuple[int, Any, Mapping[str, str] | None]:
    # FastAPI HTTPException cannot round-trip through multiprocessing pickle.
    try:
        return 200, solver(*args), None
    except HTTPException as exc:
        return exc.status_code, exc.detail, exc.headers


async def _run_solver(
    solver: Callable[..., dict[str, Any]], *args: Any
) -> dict[str, Any]:
    """Let gmsh install signals in a worker's main thread, keeping HTTP responsive."""
    code, payload, headers = await anyio.to_process.run_sync(_solver_result, solver, args)
    if code != 200:
        raise HTTPException(status_code=code, detail=payload, headers=headers)
    if not isinstance(payload, dict):
        raise HTTPException(500, "Invalid solver response")
    return payload


@app.post("/api/builder/synthesize")
async def builder_synthesize(body: dict) -> dict:
    return await _run_solver(_solve_synthesize, body)


def _solve_synthesize(body: dict[str, Any]) -> dict[str, Any]:
    """Goal-driven flexure SYNTHESIS: dispatch on method to one of the three invent/design
    synthesizers, run its own verifier, and return the composition (loadable onto the
    canvas) + an honest tier + headline verdict. Body: {"method": "fact"|"mechanism"|
    "bistable", ...method-specific}. Each fails closed honestly (FACT-impossible specs,
    unsupported mechanism targets, monostable toggles are reported, never masked)."""
    method = str(body.get("method", "")).lower()
    dispatch = {"fact": _synth_fact, "mechanism": _synth_mechanism, "bistable": _synth_bistable}
    fn = dispatch.get(method)
    if fn is None:
        raise HTTPException(status_code=400,
                            detail=f"unknown synth method {method!r}; "
                                   "expected one of fact|mechanism|bistable")
    try:
        return fn(body)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"synthesis failed ({method}): {e}")


@app.post("/api/builder/dynamics_fatigue")
def builder_dynamics_fatigue(body: dict) -> dict:
    """Resonance + fatigue-life as first-class requirements for a composition.

    Body: {"composition": <Composition>, "payload_kg": float?, "cycle_ratio_R": float?,
    "spec": {"min_resonance_hz"?, "min_fatigue_cycles"?, ...}?}. Returns the first natural
    frequency, an estimated cycles-to-failure under the duty cycle, and per-requirement
    pass/fail. PLA and PETG placeholders leave the life check unassessed (HTTP 200)."""
    from flexure_designer_gen3.builder.dynamics_fatigue import dynamics_fatigue_report
    comp_dict = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_dict)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    return dynamics_fatigue_report(
        comp,
        payload_kg=float(body.get("payload_kg", 0.5)),
        cycle_ratio_R=float(body.get("cycle_ratio_R", 0.0)),
        spec=body.get("spec"),
    )


@app.post("/api/builder/tolerance")
def builder_tolerance(body: dict) -> dict:
    """Manufacturing-yield (tolerance/robustness) analysis for a composition.

    Body: {"composition": <Composition>, "process": "wire_edm"|"fdm"?, "n_samples": int?,
    "seed": int?, "spec": {...}?, "require_gate": bool?, "limits": {"min_feature_mm"?,
    "min_slot_mm"?}?}. Monte-Carlo perturbs the flexure
    blades' dimensional params within the process tolerance band, re-runs the fast linear
    metrics + gate + a min-feature printability check, and reports a yield fraction + per-metric
    distributions + a sensitivity ranking. Fail-closed: no input / failed nominal solve →
    ok=False + note (HTTP 200). LINEAR-regime estimate (labelled in the response)."""
    from flexure_designer_gen3.builder.tolerance import tolerance_analysis
    comp_dict = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_dict)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    process = str(body.get("process", "wire_edm"))
    return tolerance_analysis(
        comp,
        process,
        limits=_body_limits(body, process) if body.get("limits") is not None else None,
        n_samples=int(body.get("n_samples", 200)),
        seed=int(body.get("seed", 0)),
        spec=body.get("spec"),
        require_gate=bool(body.get("require_gate", True)),
    )


@app.post("/api/builder/drive_path")
def builder_drive_path(body: dict) -> dict:
    """Force-aware drive path for a single-input flexure (the 'force feel' slider).

    Body: a serialized Composition. Returns the drive path — per-step displacement, drive
    force, avg/max member bending stress, and deformed beam geometry — that the slider scrubs
    (warped by resisting work). Fail-closed: no input / multi-input / non-convergence return
    ``samples=[]`` with a note (HTTP 200), never a 500. BEAM/arc-length fidelity."""
    from flexure_designer_gen3.builder.drive_path import compute_drive_path
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    return compute_drive_path(comp)


@app.post("/api/builder/bistable_states")
def builder_bistable_states(
    body: dict, max_arc_steps: int = Query(240, ge=20, le=2000)
) -> dict:
    """Rest and the traced second unloaded configuration of an over-center toggle.

    Body: a serialized Composition. ``max_arc_steps`` sets how far the trace runs.
    Returns full-scale beam polylines, the
    force-displacement curve, and the local stability check. When unavailable,
    the second configuration is reported as ``has_snap=False`` with a diagnostic."""
    from flexure_designer_gen3.builder.bistable_toggle import compute_bistable_states
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    return compute_bistable_states(comp, max_arc_steps=max_arc_steps)


@app.post("/api/builder/drivetrain")
def builder_drivetrain(body: dict) -> dict:
    """Actuator/sensor co-design (drive-train compatibility) for a composition.

    Body: {"composition": <Composition>, "actuator": {...}|{"catalog": <key>}?,
    "sensor": {...}|{"catalog": <key>}?, "spec": {"req_output_resolution_mm"?,
    "min_bandwidth_hz"?, "force_safety_factor"?, "bandwidth_factor"?}?}. Returns the flexure's
    input/output port (ratio, peak drive force, strokes, stiffness, resonance), the inverted
    minimum actuator/sensor envelope the flexure demands, which catalog archetypes fit it, and —
    if an actuator/sensor is supplied — a per-check scorecard + verdict. REPRESENTATIVE catalog
    specs + mixed fidelity tiers (labelled). Fail-closed: no input/output → ok=False (HTTP 200)."""
    from flexure_designer_gen3.builder.drivetrain import drivetrain_report
    comp_dict = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_dict)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    return drivetrain_report(
        comp,
        actuator=body.get("actuator"),
        sensor=body.get("sensor"),
        spec=body.get("spec"),
    )


@app.post("/api/builder/measurements/capture")
def builder_measurements_capture(body: dict) -> dict:
    """Snapshot the tool's PREDICTED metrics for a composition into a sim-to-real measurement
    record (builder/measurements.py capture_prediction) and persist it under
    MEASUREMENTS_BASE_DIR. The `measured` half is left empty — a human fills it in later via
    /api/builder/measurements/submit after fabricating + measuring the real part.

    Body: {"composition": <Composition>, "process"?: str (default "fdm"), "label"?: str,
    "payload_kg"?: float (default 0.5), "force"?: bool}. Fail-closed: any error (bad
    composition, I/O failure) returns {"ok": False, "error": ...} at HTTP 200 — never a 500.

    A prediction record must not silently drift once captured (Codex H2): if a record for the
    same `<label>-<process>` already exists on disk, this route refuses to overwrite it unless
    `force=True` is passed — otherwise a routine re-capture (e.g. after a code change to the
    predictor) would quietly rewrite an already-preregistered prediction with no trace."""
    from flexure_designer_gen3.builder.measurements import (
        capture_prediction, record_path, save_record,
    )
    try:
        comp_dict = body.get("composition", body)
        comp = _builder_comp_from_dict(comp_dict)
        process = str(body.get("process") or "fdm")
        payload_kg = float(body.get("payload_kg", 0.5))
        label = body.get("label") or None
        force = bool(body.get("force", False))
        record = capture_prediction(comp, process, payload_kg=payload_kg, label=label)
        record["captured_at"] = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        target_path = record_path(record["label"], record["process"], MEASUREMENTS_BASE_DIR)
        if target_path.exists() and not force:
            return {"ok": False,
                    "error": f"record '{record['label']}-{record['process']}' already exists; "
                             f"pass force=true to recapture"}
        save_record(record, base=MEASUREMENTS_BASE_DIR, force=force)
    except Exception as e:  # noqa: BLE001 — fail-closed: never 500 the Sim-to-real panel
        return {"ok": False, "error": str(e)}

    def _finite(o):  # strict JSON: no NaN/Infinity literals — mirrors the established
        # convention at server.py:4118 / the summary route below (reviewer F5), applied
        # explicitly here rather than relying on incidental Pydantic serialization behavior.
        import math as _m
        if isinstance(o, float):
            return o if _m.isfinite(o) else None
        if isinstance(o, dict):
            return {k: _finite(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_finite(v) for v in o]
        return o

    return {"ok": True, "record": _finite(record)}


@app.post("/api/builder/measurements/submit")
def builder_measurements_submit(body: dict) -> dict:
    """Fill in the measured half of a previously captured sim-to-real record.

    Body: {"label": str, "process": str, "measured": {metric: value, ...}, "force"?: bool}.
    `measured` values are validated with the same finite-number check `calibration_summary`
    uses (`_is_real`) — NaN/inf/non-numeric values are rejected and nothing is written.

    Incremental submits: the realistic workflow measures one metric today and another next
    week, so the no-clobber check here is PER-KEY, not record-level — a submit that only adds
    metrics the record hasn't measured yet always succeeds. Unless `force=True`, a submit that
    would OVERWRITE a metric the record already holds a real measured value for is rejected with
    an error naming the conflicting key(s); nothing is written. The per-key check happens before
    `save_record` is ever called with `force=True` internally (bypassing its own record-level
    overwrite guard), so `save_record`'s no-clobber invariant is preserved by construction — this
    endpoint just checks it at finer grain. Fail-closed: always {"ok": False, "error": ...} at
    HTTP 200 on any problem, never a 500. The builder UI never sends force=True by default."""
    from flexure_designer_gen3.builder.measurements import (
        PREDICTED_METRICS, _is_real, load_records, save_record,
    )
    try:
        label = body.get("label")
        process = body.get("process")
        if not label or not process:
            return {"ok": False, "error": "label and process are required"}
        measured_in = body.get("measured") or {}
        valid_keys = {k for k, _ in PREDICTED_METRICS}
        for k, v in measured_in.items():
            if k not in valid_keys:
                return {"ok": False, "error": f"unknown metric {k!r}"}
            if not _is_real(v):
                return {"ok": False,
                        "error": f"measured value for {k!r} is not a finite number: {v!r}"}
        records = load_records(base=MEASUREMENTS_BASE_DIR)
        record = next((r for r in records
                       if r.get("label") == label and r.get("process") == process), None)
        if record is None:
            return {"ok": False,
                    "error": f"no captured prediction found for label={label!r} "
                             f"process={process!r} — capture one first"}
        force = bool(body.get("force", False))
        existing_measured = record.get("measured", {}) or {}
        if not force:
            conflicts = sorted(k for k in measured_in if _is_real(existing_measured.get(k)))
            if conflicts:
                return {"ok": False,
                        "error": f"metric(s) {conflicts} already have measured data; "
                                 f"pass force=true to overwrite"}
        record["measured"] = {**existing_measured,
                              **{k: float(v) for k, v in measured_in.items()}}
        # force=True bypasses save_record's own (record-level) overwrite guard — safe here
        # because the per-key conflict check above already enforced the no-clobber invariant
        # at the granularity this endpoint promises.
        save_record(record, base=MEASUREMENTS_BASE_DIR, force=True)
        return {"ok": True, "record": record}
    except Exception as e:  # noqa: BLE001 — fail-closed: never 500 the Sim-to-real panel
        return {"ok": False, "error": str(e)}


@app.get("/api/builder/measurements/summary")
def builder_measurements_summary() -> dict:
    """All sim-to-real records plus the predicted-vs-measured calibration summary
    (builder/measurements.py calibration_summary). Fail-soft: a missing/empty measurements dir
    returns ok=True with an empty list — this is the default, honest state until a real
    fabricated part has been measured.

    `predicted["fatigue_life_cycles"]` is `float("inf")` for a NORMAL below-endurance-limit
    design (capture_prediction), so the payload is explicitly sanitized to finite-or-null before
    returning — never rely on the `-> dict` annotation's incidental Pydantic inf->null behavior
    for this (regression-prone if the return path ever changes)."""
    from flexure_designer_gen3.builder.measurements import calibration_summary, load_records
    records = load_records(base=MEASUREMENTS_BASE_DIR)
    summary = calibration_summary(records)

    def _finite(o):  # strict JSON: no NaN/Infinity literals — mirrors the established
        # convention at server.py:4085-4095 (reviewer F5), applied explicitly here rather
        # than relying on incidental Pydantic serialization behavior.
        import math as _m
        if isinstance(o, float):
            return o if _m.isfinite(o) else None
        if isinstance(o, dict):
            return {k: _finite(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_finite(v) for v in o]
        return o

    return {"ok": True, "records": _finite(records), "summary": _finite(summary)}


@app.get("/api/builder/geometry")
def builder_geometry(module_id: str, x_mm: float = 0.0, y_mm: float = 0.0,
                     rotation_deg: float = 0.0,
                     params_json: str = "{}", mirror_x: bool = False) -> dict:
    """Return the polylines for a module at given world position + rotation + params."""
    if module_id not in _BUILDER_MODULES:
        raise HTTPException(status_code=404, detail=f"unknown module {module_id}")
    entry = _BUILDER_MODULES[module_id]
    try:
        import json as _json
        params = _json.loads(params_json) if params_json else {}
        gfn = _builder_resolve_model(entry.geometry_model)
        import inspect
        supported = inspect.signature(gfn).parameters
        placement = {"rotation_deg": rotation_deg, "mirror_x": mirror_x}
        polys = gfn(params, x_mm, y_mm, **{k: v for k, v in placement.items() if k in supported})
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"geometry fn failed: {e}")
    regions = []
    for _r in entry.attachable_regions:
        try:
            _poly = _builder_resolve_model(_r.region_geometry_model)(params)
            regions.append({"id": _r.id, "display_name": _r.display_name,
                            "polygon": [[float(x), float(y)] for (x, y) in _poly]})
        except Exception:
            pass
    return {
        "module_id": module_id,
        "outline": polys.get("outline", []),
        "holes": polys.get("holes", []),
        "regions": regions,
    }


def _rotate_translate_rings(rings: list, world_x: float, world_y: float,
                            rotation_deg: float) -> list:
    """Apply rotation around (0,0) then translation to (world_x, world_y)."""
    import math as _math
    theta = _math.radians(rotation_deg)
    c, s = _math.cos(theta), _math.sin(theta)
    out: list = []
    for ring in rings:
        out.append([
            (world_x + c * x - s * y, world_y + s * x + c * y)
            for (x, y) in ring
        ])
    return out


_ProcessName = Literal["wire_edm", "fdm", "laser"]
# One editable process limit in mm. Omitted = the built-in limit of the process.
_LimitMm = Annotated[float | None, Query(gt=0, le=_MAX_LIMIT_MM)]


def _body_limits(body: dict, process: str):
    """``ProcessLimits`` from a body's optional ``limits: {min_feature_mm?, min_slot_mm?}``."""
    given = body.get("limits")
    if given is None:
        given = {}
    if not isinstance(given, dict):
        raise HTTPException(status_code=422, detail="limits must be an object")
    try:
        return _resolve_limits(process, given.get("min_feature_mm"), given.get("min_slot_mm"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _limit_failures(comp, process: str, limits) -> list[dict]:
    from flexure_designer_gen3.builder.manufacturability_gate import process_limit_failures
    return [f.to_dict() for f in process_limit_failures(comp, process, limits)]


@app.post("/api/builder/validate")
def builder_validate(body: dict, process: _ProcessName = "wire_edm",
                     min_feature_mm: _LimitMm = None,
                     min_slot_mm: _LimitMm = None) -> dict:
    """Audit a composition. ``badge`` is the mechanical result. ``manufacturability_gate`` and
    ``manufacturing_ready`` say whether the part also meets the limits of ``process``."""
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    result = _builder_audit(comp, process=process,
                            limits=_resolve_limits(process, min_feature_mm, min_slot_mm))
    return _builder_audit_to_dict(result)


@app.post("/api/builder/manufacturability_overlay")
def builder_manufacturability_overlay(body: dict, process: _ProcessName = "wire_edm",
                                      min_feature_mm: _LimitMm = None,
                                      min_slot_mm: _LimitMm = None):
    """Annotated SVG of the manufacturability-gate failures for a composition,
    or HTTP 204 when the gate passes (no overlay)."""
    # ``Response`` is already imported at module scope (from fastapi.responses).
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    try:
        from flexure_designer_gen3.builder.manufacturability_gate import gate_manufacturability  # noqa: PLC0415
        res = gate_manufacturability(comp, process=process, make_overlay=True,
                                     limits=_resolve_limits(process, min_feature_mm, min_slot_mm))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"manufacturability gate failed: {e}")
    if res.overlay_svg is None:
        return Response(status_code=204)
    return Response(content=res.overlay_svg, media_type="image/svg+xml")


@app.post("/api/builder/precision")
def builder_precision(body: dict) -> dict:
    """Return linear-regime precision metrics for a composed flexure.

    Uses the robust linear solver (not the CR finite-stroke path) — the right
    tool for nm-scale reducers where finite-stroke convergence is not the
    relevant question.

    Body: the serialised Composition dict (same shape as /api/builder/validate).

    Returns:
        {ok, reduction_ratio, parasitic_frac, tilt_rad_per_mm,
         input_node, output_node, note}

    On any exception returns {ok: false, note: "<error>"} — never 500s the UI.
    """
    from dataclasses import asdict
    from flexure_designer_gen3.builder.precision import precision_report
    try:
        comp = _builder_comp_from_dict(body)
        report = precision_report(comp)
        return {
            "ok": report.ok,
            "reduction_ratio": report.reduction_ratio,
            "parasitic_frac": report.parasitic_frac,
            "tilt_rad_per_mm": report.tilt_rad_per_mm,
            "input_node": report.input_node,
            "output_node": report.output_node,
            "note": report.note,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "note": str(exc)}


@app.post("/api/builder/buckling")
def builder_buckling(body: dict) -> dict:
    """Return beam-fidelity buckling margin for a composed flexure.

    Uses the co-rotational geometric-stiffness eigenvalue path — fast (<1s,
    no FEA mesh).  NOT a realized-continuum result; see BucklingVerdict
    docstring for non-claims.

    Body: the serialised Composition dict (same shape as /api/builder/validate).

    Returns:
        {ok, load_factor, has_buckling_root, buckling_load_n, stable,
         safe_under_declared_load, n_nodes, notes}

    On any exception returns {ok: false, note: "<error>"} — never 500s the UI.
    """
    from flexure_designer_gen3.builder.buckling_check import verify_buckling
    try:
        comp = _builder_comp_from_dict(body)
        verdict = verify_buckling(comp)
        result = verdict.to_dict()
        result["ok"] = True
        return result
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "note": str(exc)}


@app.post("/api/builder/modal")
async def builder_modal(body: dict, process: _ProcessName = "wire_edm",
                        min_feature_mm: _LimitMm = None,
                        min_slot_mm: _LimitMm = None) -> dict:
    return await _run_solver(_solve_modal, body, process, min_feature_mm, min_slot_mm)


def _solve_modal(body: dict[str, Any], process: _ProcessName = "wire_edm",
                        min_feature_mm: _LimitMm = None,
                        min_slot_mm: _LimitMm = None) -> dict[str, Any]:
    """Realized-continuum modal analysis for a composed flexure carrying a payload.

    Solves K φ = ω² M φ on the realized ACQUIRED per-process slot-plate solid
    (the same mesh used by /api/builder/buckling's cousin, realized_fea —
    NOT the beam-skeleton modal). SLOW: gmsh mesh + eigensolve, ~10-60 s.

    gmsh runs on the main thread of a separate worker process.

    Body: the serialised Composition dict (same shape as /api/builder/validate)
    PLUS an optional ``payload_kg`` float (default 0.5 kg).

    IN-PLANE MODES ONLY — the 2D plane-stress model captures in-plane
    translations and in-plane rotation. Out-of-plane piston/rocking/torsion
    are ABSENT (often the lowest physical modes of a real mount).

    A width below the process limits does not stop the solve: the plate is solved as drawn and
    ``limit_failures`` lists each miss with its width and limit (issue #40).

    Returns:
        {ok, frequencies_hz, mode_dominant_axis, n_nodes, payload_kg,
         reason, notes, limit_failures}

    On any exception returns {ok: false, note: "<error>"} — never 500s the UI.
    """
    from flexure_designer_gen3.builder.materials import modal_density, user_plate_material
    from flexure_designer_gen3.builder.modal_realized import verify_modal
    try:
        payload_kg = float(body.pop("payload_kg", 0.5))
        comp = _builder_comp_from_dict(body)
        # Issue #45: a user-supplied material replaces the solver's steel default.
        density = modal_density(comp)
        if density is None:
            return {"ok": False, "note": "no density was given for the user-supplied material"}
        limits = _resolve_limits(process, min_feature_mm, min_slot_mm)
        verdict = verify_modal(comp, payload_kg, process=process, density_kg_m3=density,
                               material=user_plate_material(comp),
                               limits=limits, enforce_limits=False)
        result = verdict.to_dict()
        result["limit_failures"] = _limit_failures(comp, process, limits)
        return result
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "note": str(exc)}


@app.post("/api/builder/coupling")
async def builder_coupling(body: dict, process: _ProcessName = "wire_edm",
                           min_feature_mm: _LimitMm = None,
                           min_slot_mm: _LimitMm = None) -> dict:
    return await _run_solver(_solve_coupling, body, process, min_feature_mm, min_slot_mm)


def _solve_coupling(body: dict[str, Any], process: _ProcessName = "wire_edm",
                           min_feature_mm: _LimitMm = None,
                           min_slot_mm: _LimitMm = None) -> dict[str, Any]:
    """Open-loop compliance coupling matrix for a multi-DOF flexure composition.

    Requires ≥2 ``input``-role anchors in the composition. For each input
    anchor, applies a unit force along its declared ``force_axis`` (default
    "x") and reads the x + y displacement at the single ``output`` anchor.
    A decoupled stage has a diagonal-dominant matrix.

    gmsh runs on the main thread of a separate worker process.

    SCOPE: generic N-drive path via ``verify_coupling`` only. The XYθ-specific
    ``verify_coupling_3dof`` requires exact per-composition anchor IDs
    (drive_x_id, drive_y_id, drive_theta_rim_right_id, drive_theta_rim_left_id)
    and is NOT called here; that 3×3 variant is a future extension once
    XYθ compositions are loadable from the builder catalog.

    A width below the process limits does not stop the solve: the plate is solved as drawn and
    ``limit_failures`` lists each miss with its width and limit (issue #40).

    Returns {ok, n_drives, n_nodes, patch_nodes, matrix, drive_boundary_mode,
    notes} where ``matrix`` is a dict keyed by "<anchor_id>/<axis>", each value
    having "out_x" and "out_y" (mm per N).  Returns {ok: false, note: ...}
    on any error or when <2 input anchors exist.
    """
    from flexure_designer_gen3.builder.materials import user_plate_material
    from flexure_designer_gen3.builder.realized_fea import verify_coupling
    try:
        comp = _builder_comp_from_dict(body)
        input_anchors = [a for a in comp.anchors if a.role == "input"]
        if len(input_anchors) < 2:
            return {
                "ok": False,
                "note": "coupling requires ≥2 input anchors; this composition has "
                        f"{len(input_anchors)}. Add a second input anchor to see "
                        "cross-coupling.",
                "n_drives": len(input_anchors),
            }
        # Find the output anchor.
        output_anchors = [a for a in comp.anchors if a.role == "output"]
        if not output_anchors:
            return {"ok": False, "note": "no output anchor in composition"}
        output_id = output_anchors[0].id
        # Build drives list from input anchors.
        drives = [
            (a.id, a.force_axis if a.force_axis else "x")
            for a in input_anchors
        ]
        limits = _resolve_limits(process, min_feature_mm, min_slot_mm)
        result = verify_coupling(comp, drives=drives, output_id=output_id, process=process,
                                 material=user_plate_material(comp),
                                 limits=limits, enforce_limits=False)
        if "error" in result:
            return {"ok": False, "note": result["error"]}
        result["ok"] = True
        result["limit_failures"] = _limit_failures(comp, process, limits)
        result["n_drives"] = len(drives)
        result["notes"] = [
            "Open-loop compliance: only mount anchors clamped; all other "
            "patches left free. Units: mm displacement per 1 N applied force.",
            "SCOPE: generic 2-input N-drive path. "
            "The XYθ 3×3 variant (verify_coupling_3dof) with θ-output recovery "
            "is not wired here.",
        ]
        return result
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "note": str(exc)}


@app.post("/api/builder/snap")
def builder_snap(body: dict) -> dict:
    """Compute snap-on-drop rewrite for a newly placed module instance.

    Body: {
      composition: {...},
      new_instance: {...},
      snap_search_radius_mm: float (default 2.0),
      bias_to_anchor_id: str (optional)
    }
    The composition should NOT include new_instance yet (it hasn't been added).
    Returns: {snapped: bool, x_mm: float, y_mm: float}

    snap_search_radius_mm defaults to 2.0 mm (UX affordance). This is the only
    place proximity is used; the result is exact-coincident coordinates.

    If bias_to_anchor_id is provided, the module is repositioned so that its first
    groundable port (or first input-role port) lands on that anchor, ignoring distance.
    Then, the standard snap search is applied for refinement against peers.
    """
    comp_payload = body.get("composition", {})
    new_inst_payload = body.get("new_instance", {})
    search_radius = float(body.get("snap_search_radius_mm", 2.0))
    bias_anchor_id = body.get("bias_to_anchor_id")
    try:
        comp = _builder_comp_from_dict(comp_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")

    # If bias_to_anchor_id is specified, apply the biased snap first.
    if bias_anchor_id:
        biased_result = _builder_compute_biased_snap(comp, new_inst_payload, bias_anchor_id)
        if biased_result is not None:
            new_inst_payload = dict(new_inst_payload)
            new_inst_payload["x_mm"] = biased_result[0]
            new_inst_payload["y_mm"] = biased_result[1]
            # After biasing, try the standard snap for peer refinement.
            # (This will be a no-op or small adjustment if already coincident.)

    result = _builder_compute_snap(
        comp, new_inst_payload, snap_search_radius_mm=search_radius, snap_tol_mm=0.05
    )
    if result is None:
        return {"snapped": False, "x_mm": float(new_inst_payload.get("x_mm", 0.0)),
                "y_mm": float(new_inst_payload.get("y_mm", 0.0))}
    return {"snapped": True, "x_mm": result[0], "y_mm": result[1]}


@app.post("/api/builder/prbm")
def builder_prbm(body: dict) -> dict:
    """Run PRBM kinematics at a given input stroke through the composition.

    Body: {composition: {...}, input_stroke_mm: float}
    Returns: per-module output displacement and overall chain result.

    Physical canvas contract (P1-B 2026-05-17): this endpoint consumes the
    SAME connectivity graph as audit_composition — snap_tol_mm=0.05 mm, no
    proximity inflation. A module whose base port is not reachable from the
    input anchor in the graph gets world_offset=0 and input=0 (and a warning
    in the response).
    """
    import math as _math
    comp_payload = body.get("composition", body)
    input_stroke_mm = float(body.get("input_stroke_mm", 0.0))
    try:
        comp = _builder_comp_from_dict(comp_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")

    # ------------------------------------------------------------------
    # Build connectivity graph at exact-coincidence tolerance (no inflation).
    # ------------------------------------------------------------------
    graph = _builder_build_graph(comp, snap_tol_mm=0.05)

    # Resolve upstream from the graph (only graph edges, no proximity).
    upstream = _builder_upstream_from_graph(comp, graph)

    # Collect warnings for orphan modules (not reachable from input anchor).
    prbm_warnings: list[str] = list(graph.connection_warnings)
    for m in comp.modules:
        if m.module_id not in _BUILDER_MODULES:
            continue
        entry = _BUILDER_MODULES[m.module_id]
        inst_refs = [f"{m.instance_id}.{p.id}" for p in entry.ports]
        if not any(ref in graph.input_set for ref in inst_refs):
            prbm_warnings.append(
                f"Module {m.instance_id!r} ({m.module_id}): no port reachable "
                "from any input anchor — body translation = 0, input = 0."
            )

    # ------------------------------------------------------------------
    # Derive audit_badge for the UI status pill.
    # "preview-valid" requires: at least one module driven by an input
    # anchor AND at least one output anchor present in the composition.
    # Everything else is "placement-only".
    # ------------------------------------------------------------------
    has_output_anchor = any(a.role == "output" for a in comp.anchors)
    any_module_driven = any(
        ref in graph.input_set
        for m in comp.modules
        if m.module_id in _BUILDER_MODULES
        for ref in [f"{m.instance_id}.{p.id}" for p in _BUILDER_MODULES[m.module_id].ports]
    )
    if comp.modules and has_output_anchor and any_module_driven and not prbm_warnings:
        audit_badge = "preview-valid"
    else:
        audit_badge = "placement-only"
    # Surface the most actionable missing-connection warning if badge is not preview-valid.
    if audit_badge == "placement-only" and comp.modules:
        if not any_module_driven:
            prbm_warnings.insert(0,
                "No input anchor coincident with any module port — "
                "snap an input anchor to a module port to drive the chain."
            )
        if not has_output_anchor:
            prbm_warnings.append(
                "No output anchor placed — add an Output anchor and snap it to "
                "the terminal module's output port to read displacement."
            )

    # ------------------------------------------------------------------
    # Drive-mode classification (head vs upstream-driven vs suspension).
    #
    # A module with no module_output upstream is NOT automatically a "head"
    # driven by the full input stroke. It is a genuine head only if one of its
    # ports is coincident with an INPUT anchor (the lever's input arm, or a guide
    # blade whose guided_end sits on the input point). A grounded blade on the
    # OUTPUT side of a reducer (precision_reducer gA/gB) has no input anchor on
    # it — its guided_end is dragged by the moving stage — so it must FOLLOW that
    # stage (bend by the stage's small motion), not bend by the entire input
    # stroke. Without this such blades animate ~ratio× too large and swamp the view.
    # ------------------------------------------------------------------
    _ref_to_inst: dict[str, str] = {}
    _inst_out_refs: dict[str, list[str]] = {}
    _driven_ids: set[str] = set()
    for _m in comp.modules:
        if _m.module_id not in _BUILDER_MODULES:
            continue
        _entry = _BUILDER_MODULES[_m.module_id]
        _is_driven = False
        for _p in _entry.ports:
            _ref = f"{_m.instance_id}.{_p.id}"
            _ref_to_inst[_ref] = _m.instance_id
            _role = _p.role.value if hasattr(_p.role, "value") else _p.role
            if _role == "output":
                _inst_out_refs.setdefault(_m.instance_id, []).append(_ref)
            if _ref in graph.input_set:
                _is_driven = True
        if _is_driven:
            _driven_ids.add(_m.instance_id)

    _input_anchor_ids = {a.id for a in comp.anchors if a.role == "input"}
    _input_coincident_ids: set[str] = set()
    for _m in comp.modules:
        if _m.module_id not in _BUILDER_MODULES:
            continue
        _entry = _BUILDER_MODULES[_m.module_id]
        for _p in _entry.ports:
            _ref = f"{_m.instance_id}.{_p.id}"
            if any(_nb in _input_anchor_ids for _nb in graph.neighbors(_ref)):
                _input_coincident_ids.add(_m.instance_id)
                break

    # follow_of[A] = B: A is a grounded suspension element whose guided/output
    # port is coincident with a driven moving body B, where B is NOT itself driven
    # by A. The "B not driven by A" guard preserves the 1:1 blade<->stage relation
    # in parallel_guide / compound, where the resolver makes the stage follow the
    # blade — there the blade legitimately stays a head and the stage's motion
    # equals the full input anyway.
    follow_of: dict[str, str] = {}
    for _m in comp.modules:
        _aid = _m.instance_id
        if _aid in upstream:               # already driven by an upstream module
            continue
        if _aid in _input_coincident_ids:  # genuine head
            continue
        if _aid not in _driven_ids:        # orphan — stays zero
            continue
        for _ref in _inst_out_refs.get(_aid, []):
            _picked = None
            for _nb in graph.neighbors(_ref):
                _bid = _ref_to_inst.get(_nb)
                if _bid is None or _bid == _aid or _bid not in _driven_ids:
                    continue
                _b_up = upstream.get(_bid)
                if _b_up and _b_up.get("instance_id") == _aid:
                    continue               # B is driven BY A: would be a 2-cycle
                _picked = _bid
                break
            if _picked is not None:
                follow_of[_aid] = _picked
                break

    # ------------------------------------------------------------------
    # Topo-sort modules by upstream dependency (Kahn).
    # ------------------------------------------------------------------
    deps_in: dict[str, set[str]] = {m.instance_id: set() for m in comp.modules}
    for inst_id, src in upstream.items():
        if src["kind"] == "module_output":
            deps_in[inst_id].add(src["instance_id"])
    for _aid, _bid in follow_of.items():       # a follower computes after its body
        deps_in[_aid].add(_bid)
    ready = [m for m in comp.modules if not deps_in[m.instance_id]]
    order: list[object] = []
    deps_local = {k: set(v) for k, v in deps_in.items()}
    by_id = {m.instance_id: m for m in comp.modules}
    while ready:
        m = ready.pop(0)
        order.append(m)
        for other_id, deps in deps_local.items():
            if m.instance_id in deps:
                deps.remove(m.instance_id)
                if not deps and by_id[other_id] not in order and by_id[other_id] not in ready:
                    ready.append(by_id[other_id])
    # Any modules still missing (cyclic): append at the end.
    for m in comp.modules:
        if m not in order:
            order.append(m)

    # ------------------------------------------------------------------
    # Walk in order, computing each module's world_offset (motion at its
    # base port due to upstream) and kinematic result.
    # ------------------------------------------------------------------
    per_module_motion: dict[str, dict] = {}  # instance_id -> {out_world_dx, out_world_dy}
    parasitic_x = 0.0
    parasitic_y = 0.0
    per_module: list[dict] = []
    chain_terminal_output = 0.0

    def _upstream_world_motion(src):
        """Returns (world_dx, world_dy) from a module_output source."""
        if src is None or src.get("kind") != "module_output":
            return (0.0, 0.0)
        pm = per_module_motion.get(src["instance_id"])
        if pm is None:
            return (0.0, 0.0)
        return (pm["out_world_dx"], pm["out_world_dy"])

    for m in order:
        if m.module_id not in _BUILDER_MODULES:
            per_module.append({
                "instance_id": m.instance_id, "module_id": m.module_id,
                "error": "unknown module",
            })
            continue
        entry = _BUILDER_MODULES[m.module_id]

        # Determine if this module is reachable from an input anchor.
        inst_refs = [f"{m.instance_id}.{p.id}" for p in entry.ports]
        module_driven = any(ref in graph.input_set for ref in inst_refs)

        src = upstream.get(m.instance_id)
        wdx, wdy = _upstream_world_motion(src)

        theta = _math.radians(float(getattr(m, "rotation_deg", 0.0) or 0.0))
        c, s = _math.cos(theta), _math.sin(theta)
        # local +y direction in world frame: (-sin θ, cos θ).
        if not module_driven:
            # Orphan: not reachable from input anchor → zero motion.
            local_input = 0.0
            wdx, wdy = 0.0, 0.0
        elif src is not None:
            # Downstream — kinematic input = projection of upstream's world
            # motion onto this module's local +y. Body translates by upstream
            # world motion.
            local_input = -s * wdx + c * wdy
        elif m.instance_id in follow_of:
            # Suspension follower — grounded fixed_end stays put (body offset 0),
            # guided_end is dragged by the moving body it attaches to, so the
            # blade BENDS by that body's motion (projected onto local +y), NOT by
            # the full input stroke (a grounded guide blade on the output side of
            # a reducer, e.g. precision_reducer gA/gB).
            _fs = per_module_motion.get(follow_of[m.instance_id], {})
            fmx = _fs.get("body_dx", 0.0)
            fmy = _fs.get("body_dy", 0.0)
            wdx, wdy = 0.0, 0.0
            local_input = -s * fmx + c * fmy
        elif m.instance_id in _input_coincident_ids:
            # Genuine head — a port is coincident with an input anchor; the slider
            # drives this module's kinematic directly. Body offset = 0.
            local_input = float(input_stroke_mm)
        else:
            # Driven but no upstream / follow / input-anchor coincidence — e.g.
            # parallel_guide's second blade, whose stage the resolver makes follow
            # IT. Keep the head behaviour so the existing 1:1 animation is unchanged.
            local_input = float(input_stroke_mm)

        try:
            kfn = _builder_resolve_model(entry.kinematic_model)
            kres = kfn(local_input, m.parameters or {})
        except Exception as e:
            per_module.append({
                "instance_id": m.instance_id, "module_id": m.module_id,
                "error": str(e),
            })
            continue

        out_local = float(kres.get("output_displacement_mm", local_input))
        px = float(kres.get("parasitic_x_mm", 0.0))
        py = float(kres.get("parasitic_y_mm", 0.0))
        parasitic_x += px
        parasitic_y += py

        # World-frame deformed outline.
        deformed_local = kres.get("deformed_outline_local") or []
        deformed_world = _rotate_translate_rings(
            deformed_local,
            float(m.x_mm) + wdx,
            float(m.y_mm) + wdy,
            float(getattr(m, "rotation_deg", 0.0) or 0.0),
        )

        # Output port motion in world frame = body translation (wdx, wdy)
        # + module-local output displacement rotated to world.
        out_world_dx = wdx + (-s) * out_local
        out_world_dy = wdy + c * out_local

        per_module_motion[m.instance_id] = {
            "out_world_dx": out_world_dx,
            "out_world_dy": out_world_dy,
            "out_local_mag": out_local,
            "body_dx": wdx,
            "body_dy": wdy,
        }

        # Per-port world positions — used by the frontend to draw port dots
        # for any module, including rigid_island (P1-C 2026-05-17).
        # Each port's local position is resolved from its model at the instance's
        # actual parameters, then rotated + translated to world frame, then
        # shifted by the body's upstream-chain translation (wdx, wdy).
        port_positions: list[dict] = []
        m_x = float(m.x_mm) + wdx
        m_y = float(m.y_mm) + wdy
        for _port in entry.ports:
            try:
                _lpfn = _builder_resolve_model(_port.local_position_model)
                _lx, _ly = _lpfn(m.parameters or {})
                _wx = m_x + c * _lx - s * _ly
                _wy = m_y + s * _lx + c * _ly
                _role = _port.role.value if hasattr(_port.role, "value") else _port.role
                port_positions.append({
                    "port_id": _port.id,
                    "role": _role,
                    "world_x_mm": _wx,
                    "world_y_mm": _wy,
                    "is_extra": False,
                })
            except Exception:
                pass
        # Extra (user-defined) snap points — emitted as output-role ports so the
        # frontend can draw them alongside catalog ports.
        for _sp in getattr(m, "extra_snap_points", ()):
            try:
                _lx2 = float(_sp["local_x_mm"])
                _ly2 = float(_sp["local_y_mm"])
                _wx2 = m_x + c * _lx2 - s * _ly2
                _wy2 = m_y + s * _lx2 + c * _ly2
                port_positions.append({
                    "port_id": _sp["id"],
                    "role": "output",
                    "world_x_mm": _wx2,
                    "world_y_mm": _wy2,
                    "is_extra": True,
                })
            except Exception:
                pass

        per_module.append({
            "instance_id": m.instance_id,
            "module_id": m.module_id,
            "input_mm": local_input,
            "output_mm": out_local,
            "parasitic_x_mm": px,
            "parasitic_y_mm": py,
            "world_offset_x_mm": wdx,
            "world_offset_y_mm": wdy,
            "out_world_dx_mm": out_world_dx,
            "out_world_dy_mm": out_world_dy,
            "deformed_outline_world": deformed_world,
            "upstream": src,
            "module_driven": module_driven,
            "port_positions": port_positions,
        })

        if module_driven:
            chain_terminal_output = out_local

    gain = (chain_terminal_output / input_stroke_mm) if input_stroke_mm != 0.0 else None
    return {
        "input_stroke_mm": input_stroke_mm,
        "output_displacement_mm": chain_terminal_output if comp.modules else 0.0,
        "gain_output_over_input": gain,
        "parasitic_x_mm": parasitic_x,
        "parasitic_y_mm": parasitic_y,
        "per_module": per_module,
        "upstream_by_instance": upstream,
        "snap_tolerance_used_mm": 0.05,
        "warnings": prbm_warnings,
        "audit_badge": audit_badge,
    }


@app.post("/api/builder/fe_preview")
def builder_fe_preview(body: dict) -> dict:
    """Run FE-solve-driven preview at a given input stroke through the composition.

    Body: {composition: {...}, input_stroke_mm: float}
    Returns the same per_module[].deformed_outline_world shape as /api/builder/prbm
    plus gain_output_over_input, parasitic_x_mm, parasitic_y_mm and preview_model
    provenance tag ("linear_fe" / "prbm_fallback" / "placement-only").
    """
    from flexure_designer_gen3.builder.fe_preview import fe_preview as _fe
    comp_payload = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    return _fe(comp, float(body.get("input_stroke_mm", 0.0)))


@app.post("/api/builder/plate_ratio")
async def builder_plate_ratio(body: dict) -> dict:
    return await _run_solver(_solve_plate_ratio, body)


def _solve_plate_ratio(body: dict[str, Any]) -> dict[str, Any]:
    """Plate-FEA ("realized") transmission ratio next to the beam-model ratio.

    The beam ratio is not trustworthy for lever mechanisms (10 to 100 % off the plate FEA of
    the manufacturable geometry; docs/experiments/2026-11-11-beam-flexure-overlap-census.md), so
    the builder shows both and the disagreement.

    Body: {composition: {...}, process: "wire_edm"|"fdm"|"laser", limits?: {min_feature_mm?,
    min_slot_mm?}} (a bare composition dict also works).
    Returns {ok, process, limits, limit_failures, beam_ratio, plate_ratio, difference_pct, reason,
    gate_warning, notes, wall_seconds}.

    A width below the process limits does not stop the solve: the plate is solved as drawn and
    ``limit_failures`` lists each miss with its width and limit (issue #40).

    Ratios are SIGNED input/output (an inverting lever reads negative); ``difference_pct`` is
    100 * (|plate| - |beam|) / |beam|, or None when either ratio is missing. Fails closed: if the
    plate FEA cannot produce a ratio, ``ok`` is false, ``plate_ratio`` is None and ``reason``
    names the failing gate; the beam ratio is still reported when the audit has one. Always a
    200 for a valid composition, 400 for an invalid one.

    gmsh runs on the main thread of a separate worker process.
    """
    import time as _time
    from flexure_designer_gen3.builder.plywood import plywood_materials
    from flexure_designer_gen3.builder.realized_fea import verify_realized as _vr
    comp_payload = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    process = str(body.get("process", "wire_edm"))
    if process not in ("wire_edm", "fdm", "laser"):
        process = "wire_edm"
    limits = _body_limits(body, process)
    out: dict = {"ok": False, "process": process, "limits": limits.to_dict(),
                 "limit_failures": _limit_failures(comp, process, limits),
                 "beam_ratio": None, "plate_ratio": None,
                 "difference_pct": None, "reason": None, "gate_warning": None, "notes": [],
                 "wall_seconds": None}
    try:
        ad = _builder_audit_to_dict(_builder_audit(comp, process=process, limits=limits))
        if ad.get("coupled_converged") is True and ad.get("coupled_signed_ratio") is not None:
            out["beam_ratio"] = float(ad["coupled_signed_ratio"])
        else:
            out["notes"].append("beam ratio unavailable: the coupled beam audit did not converge")
    except Exception as e:  # noqa: BLE001
        out["notes"].append(f"beam audit raised {type(e).__name__}: {e}")
    if plywood_materials(comp):  # issue #45: the plate model is isotropic
        out["reason"] = "plywood: the plate model is isotropic and does not cover its shear stiffness"
        return out
    t0 = _time.monotonic()
    try:
        v = _vr(comp, process, limits=limits, enforce_limits=False)
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"plate_fea_raised: {type(e).__name__}: {e}"
        out["wall_seconds"] = round(_time.monotonic() - t0, 2)
        return out
    out["wall_seconds"] = round(_time.monotonic() - t0, 2)
    out["notes"].extend(str(n) for n in (v.notes or ()))
    ratio = v.realized_ratio_in_over_out_signed
    # The articulation / off-ratio gates are verdicts ABOUT a solved mechanism, not failures to
    # solve: the verdict still carries the measured ratio, and the articulation gate is known to be
    # the wrong test for screw-driven reducers (Q-REALIZED-ARTICULATION). Show the ratio with the
    # gate reason as a warning. Every other failure (geometry, patches, solve, mesh) has no
    # trustworthy ratio and fails closed.
    soft = v.reason in (None, "not_articulating", "off_ratio")
    if (not soft) or ratio is None or ratio != ratio or ratio in (float("inf"), float("-inf")):
        out["reason"] = v.reason or "plate_ratio_unavailable"
        return out
    out["ok"] = True
    out["gate_warning"] = None if v.ok else v.reason
    out["plate_ratio"] = float(ratio)
    b = out["beam_ratio"]
    if b is not None and abs(b) > 1e-12:
        out["difference_pct"] = 100.0 * (abs(ratio) - abs(b)) / abs(b)
    return out


@app.post("/api/builder/force_curve")
def builder_force_curve(body: dict) -> dict:
    """Force-displacement curve of a Freeform composition (issue #26).

    Body: {composition: {...}, direction?: 1|-1, stroke_mm?: float, n_points?: int, target?: ForceTarget}
    A supplied target sets the default direction and adds target_score to the trace.
    Returns the dict from ``builder.force_curve.force_displacement_curve``: the input
    force at each arc-length step up to the declared stroke, on the audit's beam model.
    A model that cannot be traced returns ``ok: false`` with a reason (200), like the
    plate ratio.
    """
    from flexure_designer_gen3.builder.force_curve import force_displacement_curve
    from flexure_designer_gen3.builder.force_target import ForceTarget, score_trace

    try:
        target = ForceTarget.model_validate(body["target"]) if "target" in body else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        comp = _builder_comp_from_dict(body.get("composition", body))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    try:
        direction = int(body.get("direction", target.direction if target else 1))
        stroke = body.get("stroke_mm")
        stroke = None if stroke is None else float(stroke)
        n_points = int(body.get("n_points", 40))
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f"invalid option: {e}")
    if not 2 <= n_points <= 400:
        raise HTTPException(status_code=422, detail="n_points must be between 2 and 400")
    trace = force_displacement_curve(comp, stroke_mm=stroke, direction=direction, n_points=n_points)
    if target is not None:
        trace["target_score"] = score_trace(target, trace)
    return trace


@app.post("/api/builder/paired-response")
def builder_paired_response(body: dict) -> dict:
    """Paired actuator response for one prescribed relative stroke or signed force."""
    from flexure_designer_gen3.builder.paired_actuator import paired_response

    if set(body) not in ({"composition", "stroke_mm"}, {"composition", "force_n"}):
        raise HTTPException(
            status_code=422,
            detail="Provide composition and exactly one of stroke_mm or force_n.",
        )
    try:
        comp = _builder_comp_from_dict(body["composition"])
        return paired_response(comp, stroke_mm=body.get("stroke_mm"), force_n=body.get("force_n"))
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/builder/realized_deformation")
async def builder_realized_deformation(body: dict) -> dict:
    return await _run_solver(_solve_realized_deformation, body)


def _solve_realized_deformation(body: dict[str, Any]) -> dict[str, Any]:
    """Realized-FEA deformation of the REALIZED per-process slot-plate solid, for the live viewer.

    Body: {composition: {...}, process: "wire_edm"|"fdm"|"laser", limits?: {min_feature_mm?,
    min_slot_mm?}}
    Returns the rest mesh (points/triangles) + a displacement field normalized to a
    1 mm input stroke (`displacement_per_mm`), so the UI scales it client-side per the
    slider (linear solve, one server round-trip). On geometry/patch/solve failure it
    returns {"error": <reason>} (fails closed, same reasons as verify_realized) — a
    200 with an error field, so the UI can show a labeled "not previewable" message
    rather than a hard HTTP error.

    A width below the process limits does not stop the solve: the plate is solved as drawn and
    ``limit_failures`` lists each miss with its width and limit (issue #40).

    gmsh runs on the main thread of a separate worker process.
    """
    from flexure_designer_gen3.builder.realized_fea import realized_deformation as _rd
    comp_payload = body.get("composition", body)
    try:
        comp = _builder_comp_from_dict(comp_payload)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    process = str(body.get("process", "wire_edm"))
    if process not in ("wire_edm", "fdm", "laser"):
        process = "wire_edm"
    limits = _body_limits(body, process)
    result = _rd(comp, process, limits=limits, enforce_limits=False)
    result["limit_failures"] = _limit_failures(comp, process, limits)
    return result


_TECHNIQUE_PROCESS = {"fdm": "fdm", "slot_plate_fdm": "fdm", "wire_edm": "wire_edm",
                      "slot_plate_edm": "wire_edm", "slot_plate_laser": "laser"}


def _export_limits(comp, technique: str, process: str | None,
                   min_feature_mm: float | None, min_slot_mm: float | None):
    """``(limits, headers)`` of an export. The technique sets the process. A raw outline has
    none, so there the caller's ``process`` counts, and without one nothing is checked.

    An export below the limits is allowed. The ``X-Flexure-Limit-Warning`` header then names
    each width and its limit, so the client can show it (issue #40).
    """
    headers = {}
    # Raw outlines and the wire-EDM skeleton omit saved frame holes as well as
    # holes drilled into bolted mount islands. FDM keeps frame holes, but still
    # omits the mount-island holes. Slot-plate techniques realize the latter.
    if technique in ("raw", "wire_edm", "fdm"):
        omitted_holes = sum(
            len(anchor.bolt_holes)
            for anchor in comp.anchors
            if anchor.role == "mount" and anchor.ground == "bolted"
        )
        if technique in ("raw", "wire_edm"):
            omitted_holes += len(comp.mounting_holes or ())
        if omitted_holes:
            headers["X-Flexure-Omitted-Holes"] = str(omitted_holes)
    process = _TECHNIQUE_PROCESS.get(technique, process)
    if process is None:
        return None, headers
    limits = _resolve_limits(process, min_feature_mm, min_slot_mm)
    misses = []
    for f in _limit_failures(comp, process, limits):
        ids = ", ".join(i for i in f["offending_ids"] if i)
        misses.append((f"{ids}: " if ids else "") + f["message"])
    if technique == "wire_edm":   # this skeleton sizes its slot from the motion alone
        from flexure_designer_gen3.builder.fabrication import wire_edm_clearance
        slot = wire_edm_clearance(comp)
        if slot < limits.min_slot_mm:
            misses.append(f"slot of {slot:.3g} mm is below the wire_edm minimum slot "
                          f"({limits.min_slot_mm:g} mm)")
    if not misses:
        return limits, headers
    text = "Not manufacturing-ready. " + " ".join(m.rstrip(".") + "." for m in misses)
    text = "".join(c if " " <= c <= "~" else "?" for c in text)   # header-safe
    headers["X-Flexure-Limit-Warning"] = text[:2000]
    return limits, headers


def _builder_fab_geometry(comp, technique: str, limits=None):
    """Resolve export geometry: 'raw' (outline), 'fdm' (frame+mounting),
    'wire_edm' (motion-sized slots around the flexure),
    'slot_plate_fdm' (dense slot-plate at FDM process floor),
    or 'slot_plate_edm' (dense slot-plate at wire-EDM process floor)."""
    from flexure_designer_gen3.builder.export import composition_outline as _outline
    if technique == "fdm":
        return _builder_refine_for_fdm(comp, min_slot_mm=limits.min_slot_mm if limits else None)
    if technique == "wire_edm":
        return _builder_refine_for_wire_edm(comp)
    if technique in ("slot_plate_fdm", "slot_plate_edm", "slot_plate_laser"):
        from flexure_designer_gen3.builder.fabrication import refine_slot_plate

        process = "wire_edm" if technique == "slot_plate_edm" else technique.removeprefix("slot_plate_")
        try:
            geom, report = refine_slot_plate(comp, process=process, limits=limits)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if report.get("fusing_gaps"):
            logger.warning("%s: slots too narrow for %s: %s", technique, process, report["fusing_gaps"])
        return geom
    return _outline(comp)


def _laser_review(geom, mounting_discs=()):
    """Describe nominal interior cuts in plate coordinates, before SVG reflection."""
    from shapely import Polygon, get_parts

    cuts = [
        Polygon(ring)
        for part in get_parts(geom)
        if part.geom_type == "Polygon"
        for ring in part.interiors
    ]
    noun = "contour" if len(cuts) == 1 else "contours"
    note = f"Laser export has {len(cuts)} internal {noun}. "

    def describe(label, cut):
        x0, y0, x1, y1 = cut.bounds
        return (
            f"{label} encloses {cut.area:.5g} mm^2. Cut bounds in plate XY (mm): "
            f"({x0:.5g}, {y0:.5g}) to ({x1:.5g}, {y1:.5g}). "
        )

    # Identical holes at different coordinates can differ by roundoff.
    ordered = sorted(cuts, key=lambda cut: (round(cut.area, 6), cut.bounds))
    for index, cut in enumerate(ordered):
        if not any(cut.equals(disc) for disc in mounting_discs):
            note += describe("Smallest other cut" if index else "Smallest", cut)
            break
        if index == 0:
            note += describe("Smallest (mounting hole)", cut)
    else:
        if cuts:
            note += "Only mounting holes. "
    return note + (
        "No kerf compensation. Review pierces, lead-ins, loose cutouts and heat near thin webs."
    )


def _outline_export(comp, technique, process, min_feature_mm, min_slot_mm):
    """Report laser setup separately from width failures, using the final cut outline."""
    limits, headers = _export_limits(comp, technique, process, min_feature_mm, min_slot_mm)
    geom = _builder_fab_geometry(comp, technique, limits)
    if technique == "slot_plate_laser":
        from dataclasses import replace

        from flexure_designer_gen3.builder.fabrication import (
            default_mounting_holes,
            mounting_hole_circles,
        )

        holes = comp.mounting_holes or default_mounting_holes(comp)
        discs = mounting_hole_circles(replace(comp, mounting_holes=holes))
        headers["X-Flexure-Laser-Review"] = _laser_review(geom, discs)
    return geom, headers


@app.post("/api/builder/export/dxf")
def builder_export_dxf(body: dict, technique: str = "raw", process: _ProcessName | None = None,
                       min_feature_mm: _LimitMm = None,
                       min_slot_mm: _LimitMm = None) -> Response:
    """Export the builder composition as a cuttable DXF outline file.

    Body: the serialised Composition dict (same shape as /api/builder/validate).
    Returns: DXF bytes as an attachment named 'flexure.dxf'.

    The exported outline is the boolean union of all registered module
    geometry_model outline polygons, minus any hole polygons, serialised as
    closed LWPOLYLINE entities on the 'CUT' layer.
    """
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    geom, headers = _outline_export(comp, technique, process, min_feature_mm, min_slot_mm)
    data = _builder_geom_to_dxf(geom)
    return Response(
        content=data,
        media_type="application/dxf",
        headers={"Content-Disposition": 'attachment; filename="flexure.dxf"', **headers},
    )


@app.post("/api/builder/export/svg")
def builder_export_svg(body: dict, technique: str = "raw", process: _ProcessName | None = None,
                       min_feature_mm: _LimitMm = None,
                       min_slot_mm: _LimitMm = None) -> Response:
    """Export the builder composition as an SVG outline file.

    Body: the serialised Composition dict (same shape as /api/builder/validate).
    Returns: SVG bytes as an attachment named 'flexure.svg'.

    Same monolithic outline as the DXF export (boolean union of all module
    geometry_model outline polygons, minus holes), rendered as compound <path>
    elements in real-scale millimetres. A 3D-printing slicer can import this and
    extrude it in Z; laser cutters and browsers read it directly.
    """
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    geom, headers = _outline_export(comp, technique, process, min_feature_mm, min_slot_mm)
    data = _builder_geom_to_svg(geom)
    return Response(
        content=data,
        media_type="image/svg+xml",
        headers={"Content-Disposition": 'attachment; filename="flexure.svg"', **headers},
    )


def _builder_solid_export(body: dict, technique: str, process: str | None = None,
                          min_feature_mm: float | None = None, min_slot_mm: float | None = None):
    """Shared input handling for the 3MF and STL routes.

    Returns (geometry, thickness_mm, material, warning_headers). Refuses (422) a composition
    whose modules disagree on sheet thickness or material, or whose outline is
    empty, instead of guessing.
    """
    from flexure_designer_gen3.builder.export_3mf import (
        composition_sheet_material,
        composition_sheet_thickness_mm,
    )

    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    try:
        thickness = composition_sheet_thickness_mm(comp)
        material = composition_sheet_material(comp)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    limits, warning = _export_limits(comp, technique, process, min_feature_mm, min_slot_mm)
    geom = _builder_fab_geometry(comp, technique, limits)
    if geom.is_empty:
        raise HTTPException(status_code=422, detail="the outline is empty; there is nothing to export")
    return geom, thickness, material, warning


@app.post("/api/builder/export/3mf")
def builder_export_3mf(body: dict, technique: str = "raw", process: _ProcessName | None = None,
                       min_feature_mm: _LimitMm = None,
                       min_slot_mm: _LimitMm = None) -> Response:
    """Export the builder composition as a 3MF mesh for 3D printing.

    The same outline as the DXF and SVG exports of ``technique``, extruded along
    +Z to the modules' common ``out_of_plane_thickness_mm``. Core-spec 3MF in
    millimetres, one object per connected part, the material name as a base
    material. No print settings. See ``builder/export_3mf.py``.
    """
    from flexure_designer_gen3.builder.export_3mf import geometry_to_3mf_bytes

    from flexure_designer_gen3.builder.user_materials import find_user_material

    geom, thickness, material, warning = _builder_solid_export(
        body, technique, process, min_feature_mm, min_slot_mm)
    user = find_user_material(material)
    if user:
        material = f"{user.name} ({'experimental' if user.is_plywood else 'user-supplied'})"
    data = geometry_to_3mf_bytes(geom, thickness, material, technique=technique)
    return Response(
        content=data,
        media_type="model/3mf",
        headers={"Content-Disposition": 'attachment; filename="flexure.3mf"', **warning},
    )


@app.post("/api/builder/export/print")
def builder_export_print(body: dict, technique: str = "raw", process: _ProcessName | None = None,
                         min_feature_mm: _LimitMm = None,
                         min_slot_mm: _LimitMm = None) -> Response:
    """Export a ZIP for 3D printing: the 3MF of ``/export/3mf`` plus ``PRINT.md``.

    PRINT.md gives the orientation, wall construction, material assumptions,
    suggested settings and warnings for this design. The 3MF inside is the
    standard one, without slicer settings. Same refusals, process limits and
    ``X-Flexure-Limit-Warning`` header as the 3MF route.
    See ``builder/print_package.py``.
    """
    from flexure_designer_gen3.builder.print_package import print_package_bytes

    geom, thickness, material, warning = _builder_solid_export(
        body, technique, process, min_feature_mm, min_slot_mm)
    data = print_package_bytes(_builder_comp_from_dict(body), geom, thickness, material, technique)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="flexure-print.zip"', **warning},
    )


@app.post("/api/builder/export/stl")
def builder_export_stl(body: dict, technique: str = "raw", process: _ProcessName | None = None,
                       min_feature_mm: _LimitMm = None,
                       min_slot_mm: _LimitMm = None) -> Response:
    """Export the builder composition as a binary STL (millimetres, no material).

    Same solid as the 3MF export. STL has no unit or material field, so the file
    name carries the thickness and the material.
    """
    from flexure_designer_gen3.builder.export_3mf import geometry_to_stl_bytes

    geom, thickness, material, warning = _builder_solid_export(
        body, technique, process, min_feature_mm, min_slot_mm)
    data = geometry_to_stl_bytes(geom, thickness)
    safe_material = "".join(c if c.isalnum() or c in "_-" else "-" for c in material)
    filename = f"flexure-{thickness:g}mm-{safe_material}.stl"
    return Response(
        content=data,
        media_type="model/stl",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', **warning},
    )


@app.post("/api/builder/frame/default_holes")
def builder_default_holes(body: dict) -> dict:
    """Return the default 4-corner mounting-hole pattern for a composition."""
    try:
        comp = _builder_comp_from_dict(body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    holes = _builder_default_holes(comp)
    return {"mounting_holes": [
        {"id": h.id, "x_mm": h.x_mm, "y_mm": h.y_mm, "diameter_mm": h.diameter_mm}
        for h in holes
    ]}


@app.post("/api/builder/bolted_island/suggest")
def builder_bolted_island_suggest(body: dict) -> dict:
    """Propose bolt holes that turn one mount into a bolted ground island (issue #28).

    Body: {"composition": <Composition>, "anchor_id": str, "process": "wire_edm"|"fdm"|"laser",
    "hole_diameter_mm": float?, "head_diameter_mm": float, "edge_mm": float?, "count": 1|2?}.
    Changes nothing: the builder shows the proposal and applies it only when the user
    approves it for that mount. Returns ``fabrication.suggest_bolt_holes``.
    """
    from flexure_designer_gen3.builder.fabrication import suggest_bolt_holes
    try:
        comp = _builder_comp_from_dict(body.get("composition") or {})
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}") from e
    process = str(body.get("process", "wire_edm"))
    if process not in ("wire_edm", "fdm", "laser"):
        raise HTTPException(status_code=400, detail=f"unknown process {process!r}")
    try:
        edge = body.get("edge_mm")
        return suggest_bolt_holes(
            comp, str(body.get("anchor_id", "")), process=process,
            hole_diameter_mm=float(body.get("hole_diameter_mm", 3.2)),
            head_diameter_mm=float(body.get("head_diameter_mm") or 0.0),
            edge_mm=None if edge is None else float(edge),
            count=int(body.get("count", 2)),
        )
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


# ---------------------------------------------------------------------------
# Generate gallery endpoints — backed by runs_gen3/.compositions/*/run_report.json
# ---------------------------------------------------------------------------

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")


def _load_run_report(run_id: str) -> dict[str, Any]:
    """Load and return the run_report.json for run_id.

    Validates run_id syntax and that the resolved path stays inside
    GENERATE_RUNS_ROOT.  Raises HTTPException(404) on any failure.
    """
    if not _RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=404, detail=f"invalid run_id: {run_id!r}")
    candidate_path = (GENERATE_RUNS_ROOT / run_id).resolve()
    # Path-traversal guard: must stay inside GENERATE_RUNS_ROOT.
    try:
        candidate_path.relative_to(GENERATE_RUNS_ROOT.resolve())
    except ValueError:
        raise HTTPException(status_code=404, detail=f"run_id not found: {run_id!r}")
    report_path = candidate_path / "run_report.json"
    if not report_path.exists():
        raise HTTPException(status_code=404, detail=f"run_report.json not found for run_id={run_id!r}")
    data = _load_json(report_path)
    if data is None:
        raise HTTPException(status_code=404, detail=f"run_report.json unreadable for run_id={run_id!r}")
    return data


@app.get("/api/generate/runs")
def generate_list_runs() -> dict:
    """Scan GENERATE_RUNS_ROOT for run_report.json files and return a summary list.

    Response shape:
        {"runs": [{"run_id", "goal", "n_candidates", "n_verified", "best_ratio", "mtime"}, ...]}

    Sorted by mtime descending (most-recent first).
    Unreadable or invalid run_report.json files are skipped silently.
    """
    runs: list[dict[str, Any]] = []
    if not GENERATE_RUNS_ROOT.exists():
        return {"runs": []}
    for report_path in GENERATE_RUNS_ROOT.glob("*/run_report.json"):
        try:
            data = _load_json(report_path)
            if data is None:
                continue
            run_id = report_path.parent.name
            goal_raw = data.get("goal", "")
            goal = (goal_raw[:200] + "…") if len(goal_raw) > 200 else goal_raw
            candidates = data.get("candidates", [])
            n_candidates = len(candidates)
            verified_cands = [c for c in candidates if c.get("tier") == "verified"]
            n_verified = len(verified_cands)
            best_ratio: float | None = None
            if verified_cands:
                vm = verified_cands[0].get("verify_metrics") or {}
                r = vm.get("verified_signed_ratio")
                if r is not None:
                    best_ratio = float(r)
            mtime = dt.datetime.fromtimestamp(
                report_path.stat().st_mtime, dt.UTC
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            runs.append({
                "run_id": run_id,
                "goal": goal,
                "n_candidates": n_candidates,
                "n_verified": n_verified,
                "best_ratio": best_ratio,
                "mtime": mtime,
                "state": _generation_state(report_path.parent)[0],
            })
        except Exception:
            continue
    # UI-started runs that have no run_report.json yet: in-flight or failed.
    # Identified by the ui_run.log the start endpoint writes; goal comes from
    # ui_run_meta.json. State: alive subprocess -> running; otherwise infer
    # from log freshness (a server restart orphans the Popen handle but the
    # subprocess keeps writing the log).
    for run_dir in GENERATE_RUNS_ROOT.iterdir() if GENERATE_RUNS_ROOT.exists() else []:
        if not run_dir.is_dir() or (run_dir / "run_report.json").exists():
            continue
        log_path = run_dir / "ui_run.log"
        if not log_path.exists():
            continue
        run_id = run_dir.name
        goal = ""
        meta_path = run_dir / "ui_run_meta.json"
        meta = _load_json(meta_path) if meta_path.exists() else None
        if meta:
            goal = (meta.get("goal") or "")[:200]
        state, _ = _generation_state(run_dir)
        if state == "unknown":
            log_age_s = dt.datetime.now(dt.UTC).timestamp() - log_path.stat().st_mtime
            state = "running" if log_age_s < 600 else "failed"
        runs.append({
            "run_id": run_id,
            "goal": goal,
            "n_candidates": None,
            "n_verified": None,
            "best_ratio": None,
            "mtime": dt.datetime.fromtimestamp(log_path.stat().st_mtime, dt.UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "state": state,
        })

    runs.sort(key=lambda r: r["mtime"], reverse=True)
    return {"runs": runs}


@app.get("/api/generate/runs/{run_id}")
def generate_run_detail(run_id: str) -> dict:
    """Return the full run_report.json for a given run_id.

    Validates run_id against ^[A-Za-z0-9_\\-]+$ and that the resolved path
    is inside GENERATE_RUNS_ROOT.  Returns 404 for unknown or invalid run_id.
    """
    return _load_run_report(run_id)


@app.post("/api/generate/expand")
def generate_expand(body: dict) -> dict:
    """Expand a versioned tree dict to a canvas-loadable composition + screen metrics.

    Body: {"tree": <versioned tree dict>}

    Returns:
        {
          "composition": <same serialized shape as /api/builder/examples/{id}>,
          "screen": {
            "ratio": float | null,
            "parasitic_frac": float | null,
            "tilt_rad_per_mm": float | null,
            "footprint_mm2": float | null,
            "material_mm2": float | null,
            "verdict": "pass" | "kill",
            "kill_reasons": [str, ...]
          }
        }

    Returns 400 if the tree is missing or cannot be parsed/expanded.
    """
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict
    from flexure_designer_gen3.builder.tree_screen import ScreenSpec, screen_tree

    tree_dict = body.get("tree")
    if tree_dict is None:
        raise HTTPException(status_code=400, detail="body must contain 'tree' key")
    try:
        tree = tree_from_dict(tree_dict)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"tree_from_dict failed: {exc}")
    try:
        comp = expand_tree(tree)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"expand_tree failed: {exc}")

    # Screen with default (no-gate) spec — just compute metrics.
    spec = ScreenSpec()
    rec = screen_tree(tree, spec)
    screen: dict[str, Any] = {
        "ratio": rec.ratio,
        "parasitic_frac": rec.parasitic_frac,
        "tilt_rad_per_mm": rec.tilt_rad_per_mm,
        "footprint_mm2": rec.footprint_mm2,
        "material_mm2": rec.material_mm2,
        "verdict": rec.verdict,
        "kill_reasons": rec.kill_reasons,
    }

    return {
        "composition": _builder_comp_to_dict(comp),
        "screen": screen,
    }


@app.get("/api/generate/runs/{run_id}/candidates/{idx}/preview.svg")
def generate_candidate_preview_svg(run_id: str, idx: int) -> Response:
    """Return an inline SVG preview for candidates[idx] from a run report.

    Loads the run report, takes candidates[idx], expands the stored tree to a
    Composition, renders the composition outline to SVG bytes.

    Returns:
        200 image/svg+xml (inline Content-Disposition)
        404 if run_id not found or idx out of range
        422 if tree expand fails
    """
    from flexure_designer_gen3.builder.export import (
        composition_outline as _outline,
        geometry_to_svg_bytes as _svg_bytes,
    )
    from flexure_designer_gen3.builder.tree import expand_tree, tree_from_dict

    report = _load_run_report(run_id)
    candidates = report.get("candidates", [])
    if idx < 0 or idx >= len(candidates):
        raise HTTPException(
            status_code=404,
            detail=f"candidate index {idx} out of range (0–{len(candidates) - 1})",
        )
    cand = candidates[idx]
    # Composition-native candidates (template engine) render directly; tree-based
    # candidates (proposer) expand first.
    comp_dict = cand.get("composition")
    tree_dict = cand.get("tree")
    if comp_dict is None and tree_dict is None:
        raise HTTPException(status_code=422, detail=f"candidate {idx} has no 'composition' or 'tree' field")
    try:
        if comp_dict is not None:
            from flexure_designer_gen3.builder.composition import composition_from_dict
            comp = composition_from_dict(comp_dict)
        else:
            tree = tree_from_dict(tree_dict)
            comp = expand_tree(tree)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"expand failed: {exc}")
    geom = _outline(comp)
    svg_bytes = _svg_bytes(geom)
    return Response(
        content=svg_bytes,
        media_type="image/svg+xml",
        headers={"Content-Disposition": "inline"},
    )


@app.post("/api/generate/compact")
def generate_compact_run(body: dict) -> dict:
    """Template-constrained compact generation (Q-COMPACT-GRAMMAR option E).

    Body: {"target_ratio": float (1.0 = guide, ≥2 = reducer), "budget": int,
           "max_aspect": float, "refine": int, "top": int,
           "envelope_width_mm": float|null, "envelope_height_mm": float|null}
    Runs the template engine SYNCHRONOUSLY (fast — no LLM, just param search +
    coupled-FE), writes a run_report.json of composition candidates into the
    Generate runs dir (so the gallery + runs list show it), returns {run_id, n}.
    The candidates carry `composition` (not `tree`) — preview.svg + load are
    composition-aware.
    """
    from flexure_designer_gen3.builder.template_generate import (  # noqa: PLC0415
        generate_compact, rebuild, list_templates,
    )
    from flexure_designer_gen3.builder.composition import composition_to_dict  # noqa: PLC0415

    try:
        target_ratio = float(body.get("target_ratio") or 1.0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="target_ratio must be a number")
    budget = int(body.get("budget") or 48)
    max_aspect = float(body.get("max_aspect") or 2.0)
    refine = int(body.get("refine") or 1)
    top = int(body.get("top") or 12)
    # Target process governs the printable-flexure floor (fdm 0.8, wire_edm 0.35)
    # AND the manufacturability gate. Default fdm (3D printing).
    process = (body.get("process") or "fdm").strip()
    if process not in ("fdm", "wire_edm"):
        raise HTTPException(status_code=422, detail="process must be 'fdm' or 'wire_edm'")
    env_w, env_h = body.get("envelope_width_mm"), body.get("envelope_height_mm")
    envelope_mm = None
    if env_w is not None or env_h is not None:
        # If the caller supplies an envelope it must be a valid positive pair —
        # fail closed rather than silently dropping a fixed-area request (reviewer F2).
        try:
            ew, eh = float(env_w), float(env_h)
            if ew <= 0 or eh <= 0:
                raise ValueError
            envelope_mm = (ew, eh)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail="envelope_width_mm and envelope_height_mm must both be positive numbers")

    cands = generate_compact(target_ratio=target_ratio, max_aspect=max_aspect,
                             process=process, budget=budget, refine=refine,
                             envelope_mm=envelope_mm)
    candidates = []
    for c in cands[:top]:
        try:
            comp = rebuild(c)
            comp_dict = composition_to_dict(comp)
        except Exception:
            continue
        warnings = []
        if c.max_stress_mpa is not None and c.max_stress_mpa > 300:
            warnings.append(f"hinge bending {c.max_stress_mpa:.0f} MPa — fatigue-check at the cyclic stroke")
        candidates.append({
            "template": c.template,
            "params": c.params,
            "badge": c.badge,
            "tier": "verified" if c.badge == "audit-valid" else "verify_failed",
            "composition": comp_dict,
            "verify_metrics": {
                "verified_signed_ratio": c.signed_ratio,
                # bending, not combined — the builder audit persists bending stress
                # here (reviewer F4). Axial/combined is not computed on this path.
                "verified_max_bending_stress_mpa": c.max_stress_mpa,
                "coupled_parasitic_mm": c.parasitic_mm,
            },
            "screen_metrics": {
                "screen_ratio": c.signed_ratio,
                "footprint_mm2": (c.bbox_w_mm * c.bbox_h_mm) if (c.bbox_w_mm and c.bbox_h_mm) else None,
            },
            "warnings": warnings,
        })

    kind = "guide" if abs(target_ratio - 1.0) <= 0.1 else f"{target_ratio:g}:1 reducer"
    run_id = "ui_compact_" + dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    out_dir = GENERATE_RUNS_ROOT / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    # Record the full process/area contract so gallery artifacts are auditable
    # (reviewer F4) and validation is per-CHOSEN-process (a wire-EDM design is not
    # judged against FDM, per the user's point).
    from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM  # noqa: PLC0415
    report = {
        "schema_version": 1,
        "goal": f"compact {kind} for {process} (template engine)",
        "generated_by": "template_generate.generate_compact",
        "screen_spec": {
            "target_ratio": target_ratio,
            "process": process,
            "process_floor_mm": _PROCESS_FLOOR_MM.get(process),
            "envelope_mm": list(envelope_mm) if envelope_mm else None,
            "max_aspect": max_aspect,
        },
        "rounds_summary": {"templates": list_templates(), "verified_pass": len(candidates)},
        "candidates": candidates,
    }
    # Helpful empty-result message: per-process, a compact high-ratio reducer is
    # currently wire-EDM-only (FDM's 0.8mm floor is too coarse for the flexures).
    message = None
    if not candidates:
        alt = "wire_edm" if process == "fdm" else "fdm"
        message = (f"No {process}-manufacturable compact candidate at ratio {target_ratio:g}. "
                   f"Compact high-ratio reducers currently need a finer process — try {alt}.")
    def _finite(o):  # strict JSON: no NaN/Infinity literals (reviewer F5)
        import math as _m
        if isinstance(o, float):
            return o if _m.isfinite(o) else None
        if isinstance(o, dict):
            return {k: _finite(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_finite(v) for v in o]
        return o
    (out_dir / "run_report.json").write_text(
        json.dumps(_finite(report), indent=1, allow_nan=False, default=str))
    return {"run_id": run_id, "n": len(candidates), "process": process, "message": message}


# ---------------------------------------------------------------------------
# Generate: start a new proposer run from the UI
# ---------------------------------------------------------------------------

# run_id -> Popen of in-flight UI-started proposer runs.
_GEN_ACTIVE_RUNS: dict[str, subprocess.Popen] = {}
_GEN_LOCK = threading.Lock()


def _log_tail(path: Path, chars: int) -> str:
    with path.open("rb") as stream:
        stream.seek(max(0, stream.seek(0, os.SEEK_END) - 4 * chars))
        return stream.read(4 * chars).decode("utf-8", errors="replace")[-chars:]


_LOG_LIMIT = 4 * 1024 * 1024


def _trim_run_log(path: Path) -> None:
    """Keep the last 4 MiB after exit. Never truncate a live child's output."""
    try:
        with path.open("r+b") as stream:
            if stream.seek(0, os.SEEK_END) > _LOG_LIMIT:
                stream.seek(-_LOG_LIMIT, os.SEEK_END)
                tail = stream.read(_LOG_LIMIT)
                stream.seek(0)
                stream.write(tail)
                stream.truncate()
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Could not trim %s", path, exc_info=True)


def _reap_generation(run_id: str, proc: subprocess.Popen[Any], directory: Path) -> None:
    rc = proc.wait()
    with _GEN_LOCK:
        try:
            (directory / "ui_exit_code").write_text(str(rc), encoding="ascii")
        except OSError:
            # Keep the process object (already reaped) so polling can still
            # recover its exit code if the run directory is temporarily unwritable.
            logger.exception("Could not save exit code for %s", run_id)
            return
        _GEN_ACTIVE_RUNS.pop(run_id, None)
    _trim_run_log(directory / "ui_run.log")


def _anthropic_key_env() -> dict[str, str]:
    """Only inherit credentials explicitly supplied to the server process."""
    return dict(os.environ)


@app.post("/api/generate/start")
def generate_start(body: dict) -> dict:
    """Start a new proposer run as a background subprocess.

    Body: {"goal": str (required), "target_ratio": float|null,
           "n": int (default 16), "rounds": int (default 1),
           "proposer": "claudecli"|"anthropic" (default "claudecli"),
           "envelope_width_mm": float|null, "envelope_height_mm": float|null}
    Returns {"run_id"} immediately; poll /api/generate/status/{run_id}.
    Default backend is the Claude Code CLI (subscription, no API credits); 409 if
    the chosen backend's prerequisite (the `claude` CLI, or ANTHROPIC_API_KEY) is
    missing — the proposer would die instantly otherwise.
    When BOTH envelope dimensions are given (and positive) the run carries a HARD
    area constraint: the cheap screen kills any candidate that overflows the box,
    and the goal text gains the envelope note. This is how the UI's "fit a fixed
    area" intent reaches the proposer — without it, a stated envelope only lives
    in prose the model may ignore.
    """
    import shutil  # noqa: PLC0415
    goal = (body.get("goal") or "").strip()
    if not goal:
        raise HTTPException(status_code=400, detail="goal is required")
    # Backend: 'claudecli' (DEFAULT) routes proposal generation through the local
    # Claude Code CLI / subscription — no Anthropic API credits. 'anthropic' uses
    # the paid API and needs ANTHROPIC_API_KEY.
    backend = (body.get("proposer") or "claudecli").strip()
    if backend not in ("claudecli", "anthropic"):
        raise HTTPException(status_code=400, detail="proposer must be 'claudecli' or 'anthropic'")
    if os.environ.get("FLEXURE_ENABLE_PROPOSER") != "1":
        raise HTTPException(
            status_code=409,
            detail="AI proposals are off. They send design information to an external "
                   "service. To opt in, set FLEXURE_ENABLE_PROPOSER=1 and restart the server.",
        )
    env = _anthropic_key_env()
    if backend == "anthropic" and not env.get("ANTHROPIC_API_KEY"):
        raise HTTPException(
            status_code=409,
            detail="Set ANTHROPIC_API_KEY in the server environment to use the Anthropic API.")
    if backend == "claudecli" and shutil.which("claude") is None:
        raise HTTPException(
            status_code=409,
            detail="proposer=claudecli needs the 'claude' CLI (Claude Code) on the server's "
                   "PATH. Install it, or use proposer=anthropic with an ANTHROPIC_API_KEY")

    run_id = "ui_" + dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S_%f")
    out_dir = GENERATE_RUNS_ROOT / run_id
    try:
        out_dir.mkdir(parents=True)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="Run ID in use. Retry shortly.") from exc

    cmd = [sys.executable, str(_SCRIPTS / "run_tree_proposer.py"),
           "--goal", goal,
           "--proposer", backend,
           "--n", str(int(body.get("n") or 16)),
           "--rounds", str(int(body.get("rounds") or 1)),
           "--artifacts-dir", str(out_dir)]
    tr = body.get("target_ratio")
    if tr is not None:
        cmd += ["--target-ratio", str(float(tr))]

    # Hard envelope: forward only when BOTH dims are present and positive (the CLI
    # gate activates on the pair). A partial/invalid envelope is silently ignored
    # rather than 400'd — it is an optional tightening, not a required field.
    env_w = body.get("envelope_width_mm")
    env_h = body.get("envelope_height_mm")
    envelope_active = False
    try:
        if env_w is not None and env_h is not None:
            env_w = float(env_w)
            env_h = float(env_h)
            if env_w > 0 and env_h > 0:
                cmd += ["--envelope-width-mm", str(env_w),
                        "--envelope-height-mm", str(env_h)]
                envelope_active = True
    except (TypeError, ValueError):
        envelope_active = False

    (out_dir / "ui_run_meta.json").write_text(dumps_strict({
        "goal": goal, "target_ratio": body.get("target_ratio"),
        "n": int(body.get("n") or 16), "rounds": int(body.get("rounds") or 1),
        "proposer": backend,
        "envelope_width_mm": env_w if envelope_active else None,
        "envelope_height_mm": env_h if envelope_active else None,
        "started_at": dt.datetime.now().isoformat(timespec="seconds")}))
    log_path = out_dir / "ui_run.log"
    with open(log_path, "w") as log_f:
        proc = subprocess.Popen(
            cmd, cwd=str(_PROJECT_ROOT), env=env,
            stdout=log_f, stderr=subprocess.STDOUT)
    with _GEN_LOCK:
        _GEN_ACTIVE_RUNS[run_id] = proc
    threading.Thread(target=_reap_generation, args=(run_id, proc, out_dir), daemon=True).start()
    logger.info("generate_start: run %s pid %d: %s", run_id, proc.pid, " ".join(cmd[:6]))
    return {"run_id": run_id}


def _generation_state(out_dir: Path) -> tuple[str, bool]:
    run_id = out_dir.name
    with _GEN_LOCK:
        proc = _GEN_ACTIVE_RUNS.get(run_id)
        if proc is not None:
            rc = proc.poll()
        else:
            try:
                rc = int((out_dir / "ui_exit_code").read_text(encoding="ascii"))
            except (OSError, ValueError):
                rc = None
    report_ready = (out_dir / "run_report.json").is_file()
    if rc is not None:
        state = "done" if rc in (0, NO_VERIFIED_CANDIDATE) and report_ready else "failed"
    elif proc is not None:
        state = "running"
    else:
        state = "done" if report_ready else "unknown"
    return state, report_ready


@app.get("/api/generate/status/{run_id}")
def generate_status(run_id: str) -> dict:
    """Status of a UI-started run.

    Returns {"state": "running"|"done"|"failed"|"unknown",
             "report_ready": bool, "log_tail": str}.
    A completed search with a report is `done`, even if nothing verified.
    Exit codes survive server restarts. Older runs without an exit
    code use the report alone: present -> done, absent -> unknown.
    """
    if not _RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=404, detail="invalid run_id")
    out_dir = GENERATE_RUNS_ROOT / run_id
    try:
        log_tail = _log_tail(out_dir / "ui_run.log", 2000)
    except OSError:
        log_tail = ""
    state, report_ready = _generation_state(out_dir)
    return {"state": state, "report_ready": report_ready, "log_tail": log_tail}


@app.get("/api/generate/runs/{run_id}/log")
def generate_run_log(run_id: str) -> dict:
    """Return the tail of a UI-started run's ui_run.log (for surfacing failures
    in the UI). Larger tail than /status so a full Python traceback is visible."""
    if not _RUN_ID_RE.match(run_id):
        raise HTTPException(status_code=404, detail="invalid run_id")
    log_path = GENERATE_RUNS_ROOT / run_id / "ui_run.log"
    if not log_path.exists():
        raise HTTPException(status_code=404, detail="no log for this run")
    try:
        text = _log_tail(log_path, 20001)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"could not read log: {e}")
    return {"run_id": run_id, "log": text[-20000:], "truncated": len(text) > 20000}


@app.post("/api/builder/repair")
def builder_repair(body: dict) -> dict:
    """Repair sub-mm attachment gaps in a hand-built composition.

    Body: the serialized Composition dict. Returns
    {"composition": <repaired dict>, "log": [str], "badge": str,
     "issues": [str]} — the repaired composition with two-point-fitted
    connectors and port-snapped anchors, plus the fresh audit verdict.
    Geometry change is bounded (capture 2.5 mm per element).
    """
    from flexure_designer_gen3.builder.repair import repair as _repair
    try:
        _builder_comp_from_dict(body)  # validate shape before mutating
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")
    log_lines: list[str] = []
    repaired = _repair(dict(body), log=lambda s: log_lines.append(s.strip()))
    try:
        comp = _builder_comp_from_dict(repaired)
        ad = _builder_audit_to_dict(_builder_audit(comp))
        badge = ad.get("badge", "unknown")
        issues = list(ad.get("composition_issues") or [])
    except Exception as e:
        badge, issues = "audit-error", [str(e)]
    return {"composition": repaired, "log": log_lines, "badge": badge, "issues": issues}


@app.post("/api/builder/refine")
def builder_refine(body: dict) -> dict:
    """Optimise a hand-built composition's geometry against a target ratio.

    Body::

        {
          "composition": <Composition dict>,
          "target_ratio": float | null,   // desired |u_in/u_out|; null = minimise parasitic/tilt only
          "budget_evals": int             // max Nelder-Mead evaluations (default 200, max 400)
        }

    Returns::

        {
          "composition": <optimised Composition dict>,
          "report": {
            "improved": bool,
            "evals": int,
            "initial": {"ratio": float, "parasitic": float, "tilt": float},
            "final":   {"ratio": float, "parasitic": float, "tilt": float},
            "objective_initial": float,
            "objective_final": float,
            "dropped_thickness_dims": bool,
          },
          "badge": str,
          "issues": [str],
          "log": [str],
        }

    The objective is linear-fidelity.  Caller should re-audit the returned
    composition at coupled fidelity for production use (Q-BLD-2 v1).
    """
    from flexure_designer_gen3.builder.refine import refine_composition as _refine

    comp_payload = body.get("composition")
    if comp_payload is None:
        raise HTTPException(status_code=400, detail="missing 'composition' key")
    try:
        _builder_comp_from_dict(comp_payload)  # validate shape
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"invalid composition: {e}")

    target_ratio = body.get("target_ratio")
    if target_ratio is not None:
        try:
            target_ratio = float(target_ratio)
            if target_ratio <= 0:
                raise ValueError("must be positive")
        except (TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail=f"invalid target_ratio: {e}")

    budget_evals = int(body.get("budget_evals", 200))
    budget_evals = max(1, min(budget_evals, 400))

    log_lines: list[str] = []

    result_comp, report = _refine(
        dict(comp_payload),
        target_ratio=target_ratio,
        budget_evals=budget_evals,
        log=lambda s: log_lines.append(s.strip()),
    )

    # Audit the result (same pattern as /api/builder/repair).
    try:
        comp_obj = _builder_comp_from_dict(result_comp)
        ad = _builder_audit_to_dict(_builder_audit(comp_obj))
        badge = ad.get("badge", "unknown")
        issues = list(ad.get("composition_issues") or [])
    except Exception as e:
        badge, issues = "audit-error", [str(e)]

    return {
        "composition": result_comp,
        "report": report,
        "badge": badge,
        "issues": issues,
        "log": log_lines,
    }
