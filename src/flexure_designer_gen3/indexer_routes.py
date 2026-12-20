"""One-piece indexer studies. Only the server's own solves supply export evidence."""

from __future__ import annotations

import asyncio
import json
import sys
from collections import OrderedDict
from functools import lru_cache
from threading import Lock

from fastapi import APIRouter, HTTPException, Response

from .builder import indexer, indexer_plate
from .builder.plate_limits import PlateLimits

router = APIRouter(prefix="/api/builder/indexer")
_beam_lock = Lock()
_plate_lock = asyncio.Lock()
_history_lock = Lock()
_history = OrderedDict()
_superseded = set()


@lru_cache(maxsize=12)
def _beam(request):
    return indexer.evaluate(request)


@lru_cache(maxsize=24)
def _variation(request, error_mm):
    from .builder.indexer_sensitivity import sensitivity

    return sensitivity(request, error_mm)


def _nominal(request):
    brief = request.brief.model_copy(update={"width_error_mm": 0.0})
    try:
        geometry = indexer.size(request)
    except ValueError:
        geometry = request.geometry  # evaluate will explain the infeasible dimensions
    return request.model_copy(update={"brief": brief, "geometry": geometry})


def _cached(request):
    nominal = _nominal(request)
    error = request.brief.width_error_mm
    with _beam_lock:
        report = _beam(nominal)
        if not error:
            return report
        result = {**report, "brief": request.brief.model_dump()}
        if report["passed"]:
            check = _variation(nominal, error)
            result.update(width_check=check, passed=check["passed"])
            result["issues"] = [
                f"Leaf width {row['delta_mm']:+.5g} mm. {row['reason']}"
                for row in check["rows"]
                if not row["passed"]
            ]
        return result


def _single_plate(request):
    signature = indexer_plate.inputs(request)[2]
    with _history_lock:
        if signature in _history:
            return indexer_plate.assess(request, _history[signature], "fresh")
        if signature in _superseded:
            return None
    return indexer_plate.recorded(request)


def _cases(request, report):
    yield 0.0, request
    if report.get("width_check", {}).get("passed"):
        for row in report["width_check"]["rows"]:
            delta = row["delta_mm"]
            yield delta, indexer_plate.width_case(request, delta)


def _plate(request, report):
    plate = _single_plate(request)
    if not plate or not plate["passed"] or not report.get("width_check", {}).get("passed"):
        return plate
    cases = []
    issues = []
    for delta, case in _cases(request, report):
        if not delta:
            continue
        proof = _single_plate(case)
        cases.append({"delta_mm": delta, "plate": proof})
        if not proof:
            issues.append(f"Width {delta:+.5g} mm awaits a plate check.")
        elif not proof["passed"]:
            issues.append(f"Width {delta:+.5g} mm. " + proof["reason"])
    return {
        **plate,
        "width_cases": cases,
        "pending": any(item["plate"] is None for item in cases),
        "passed": not issues,
        "reason": " ".join(issues)
        or "Both meshes meet the brief at nominal width and both width limits.",
    }


@router.post("")
def compare(request: indexer.Request):
    report = _cached(request)
    return {**report, "plate": _plate(request, report) if report["resolved"] else None}


async def _run_level(request, resolution):
    # Gmsh requires a main thread and global state. An isolated child keeps
    # the other workspaces interactive and leaves no worker after cancellation.
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "flexure_designer_gen3.builder.indexer_plate",
        str(resolution),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    # The worker reads the same limits. Allow for start-up, meshing and the last step.
    timeout = PlateLimits.from_env().max_seconds + 35
    try:
        try:
            stdout, _ = await asyncio.wait_for(
                proc.communicate(request.model_dump_json().encode()), timeout=timeout
            )
        except TimeoutError as exc:
            raise HTTPException(
                504, "The plate solve timed out. Its result is unresolved."
            ) from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    try:
        if proc.returncode:
            raise ValueError
        return json.loads(stdout)
    except ValueError as exc:
        raise HTTPException(503, "The plate worker stopped without a usable result.") from exc


@router.post("/plate")
async def verify_plate(request: indexer.Request):
    report = await asyncio.to_thread(_cached, request)
    if not report["resolved"]:
        raise HTTPException(409, "Resolve the beam path before checking the plate.")

    async def stream():
        yield json.dumps({"status": "Waiting for the local plate solver…"}) + "\n"
        async with _plate_lock:
            try:
                for delta, case in _cases(request, report):
                    label = f"Width {delta:+.5g} mm" if delta else "Nominal"
                    records = []
                    for i in (1, 2):
                        msg = f"{label} · mesh {i} of 2 · checking both directions…"
                        yield json.dumps({"status": msg}) + "\n"
                        raw = await _run_level(case, i)
                        records.append(raw)
                        if not raw["resolved"]:
                            break
                    proof = indexer_plate.assess(case, records, "fresh")
                    with _history_lock:
                        # Keep a local miss authoritative even after LRU eviction.
                        if indexer_plate.recorded(case) is not None:
                            _superseded.add(proof["signature"])
                        _history[proof["signature"]] = records
                        _history.move_to_end(proof["signature"])
                        if len(_history) > 12:
                            _history.popitem(last=False)
                    if not delta and not proof["passed"]:
                        break
                plate = _plate(request, report)
                yield json.dumps({"plate": plate}, allow_nan=False) + "\n"
            except (HTTPException, ValueError) as exc:
                yield (
                    json.dumps(
                        {"error": exc.detail if isinstance(exc, HTTPException) else str(exc)}
                    )
                    + "\n"
                )

    from fastapi.responses import StreamingResponse

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@router.post("/pack")
def workshop(request: indexer.Request):
    from .builder.indexer_pack import pack

    report = _cached(request)
    if not report["passed"]:
        raise HTTPException(409, "The beam checks do not support this design.")
    plate = _plate(request, report)
    if not plate or not plate["passed"]:
        raise HTTPException(409, "Check this exact plate on both meshes before downloading.")
    return Response(
        pack(report, plate),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="indexer-review.zip"'},
    )


def plate_missed(plate) -> bool:
    """True when a plate case ran to the end on both meshes and missed the brief."""
    if not plate:
        return False
    if "width_cases" in plate:  # the nominal case passed, see _plate
        return any(
            case["plate"] and case["plate"]["finished"] and not case["plate"]["passed"]
            for case in plate["width_cases"]
        )
    return plate["finished"] and not plate["passed"]


@router.post("/unverified")
def unverified_outline(request: indexer.Request):
    """Nominal DXF when the plate check was skipped or could not finish."""
    from .builder.indexer_pack import unverified

    report = _cached(request)
    if not report["passed"]:
        raise HTTPException(409, "The beam checks do not support this design.")
    plate = _plate(request, report)
    if plate and plate["passed"]:
        raise HTTPException(409, "The plate check passed. Download the workshop ZIP instead.")
    if plate_missed(plate):
        miss = "The plate check finished and missed the brief. "
        raise HTTPException(409, miss + plate["reason"])
    return Response(
        unverified(report, plate),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="indexer-unverified.zip"'},
    )


@router.post("/sensitivity")
def cut_variation(request: indexer.Request, error_mm: float):
    try:
        with _beam_lock:
            return _variation(_nominal(request), error_mm)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
