"""Streaming HTTP routes for the bundled guide evolution control (#88)."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Body
from fastapi.responses import StreamingResponse

from . import __version__
from .builder import guide_evolution, guide_finalists, guide_search, studio
from .builder.guide_generation import generation_project

router = APIRouter()

_LIMIT_KEYS = {"seed", "generations", "mode", "locked", "start"}


def _widths(family: str, values: Any) -> dict[str, float]:
    if not isinstance(family, str) or family not in guide_search.FAMILIES:
        raise ValueError("family must be direct or compound.")
    req = guide_evolution.control(17)
    base = guide_search.build(req.selection, family)
    expected = guide_search.widths(base)
    if not isinstance(values, dict) or set(values) != set(expected):
        ids = ", ".join(expected)
        raise ValueError(f"{family} widths must have exactly these blade IDs: {ids}.")
    result = {}
    for key in expected:
        value = values[key]
        if type(value) not in (int, float) or not 0.6 <= value <= 2:
            raise ValueError(f"{key} width must be finite and between 0.6 and 2 mm.")
        result[key] = float(value)
    return result


def _request(body: Any):
    if not isinstance(body, dict) or set(body) != _LIMIT_KEYS:
        raise ValueError("Expected exactly seed, generations, mode, locked, and start.")
    seed, generations, mode, locked, start = (
        body["seed"],
        body["generations"],
        body["mode"],
        body["locked"],
        body["start"],
    )
    if type(seed) is not int or not 0 <= seed <= 2_147_483_647:
        raise ValueError("seed must be an integer from 0 to 2147483647.")
    if type(generations) is not int or not 1 <= generations <= 12:
        raise ValueError("generations must be an integer from 1 to 12.")
    if mode not in guide_evolution.MODES:
        raise ValueError("mode must be dimensions, structural, or protected.")
    if not isinstance(locked, list) or any(not isinstance(key, str) for key in locked):
        raise ValueError("locked must be a list of blade IDs.")
    if len(set(locked)) != len(locked):
        raise ValueError("locked blade IDs must be unique.")
    if start is None:
        if not set(locked) <= {"bA"}:
            raise ValueError("The bundled start can optionally lock bA only.")
        return guide_evolution.control(seed, bool(locked)), generations, mode, None
    if not isinstance(start, dict) or set(start) != {"family", "widths"}:
        raise ValueError("start must contain exactly family and widths, or be null.")
    family = start["family"]
    sizes = _widths(family, start["widths"])
    if not set(locked) <= set(sizes):
        raise ValueError("Every locked blade must exist in the selected start family.")
    if len(locked) >= len(sizes):
        raise ValueError("The start must have at least one unlocked blade.")
    req = guide_evolution.control(seed).model_copy(update={"locked": locked})
    return req, generations, mode, {"family": family, "widths": sizes}


def _line(value: dict) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n"


def _decorate(req, row: dict, mode: str, generation: int, budget: int) -> dict:
    out = dict(row)
    if row["status"] != "inconclusive":
        comp = guide_search.resized(guide_search.build(req.selection, row["family"]), row["widths"])
        out["preview"] = studio._motion(comp, 1)
        out["data"] = generation_project(req, [row], mode=mode, generation=generation)["designs"][
            0
        ]["data"]
        out["data"]["source"]["search"].update(budget=budget, budget_scope="run")
    return out


def _stream(body: Any):
    try:
        req, generations, mode, start = _request(body)
        # G0 is a single parent for a branch and a full population otherwise.
        first = 1 if start else guide_evolution.POPULATION
        budget = first + (generations - 1) * guide_evolution.POPULATION
        steps = guide_evolution.iter_generations(req, mode, generations, start)
        for i, (rows, ids) in enumerate(steps):
            yield _line(
                {
                    "generation": i,
                    "software_version": __version__,
                    "trials": [_decorate(req, row, mode, i, budget) for row in rows],
                    "survivors": ids,
                }
            )
    except (ValueError, ArithmeticError, RuntimeError) as exc:
        yield _line({"error": str(exc)})


@router.post("/api/builder/evolve")
def evolve(body: Annotated[Any, Body()]) -> StreamingResponse:
    return StreamingResponse(_stream(body), media_type="application/x-ndjson")


@router.post("/api/builder/evolve/verify")
def verify(body: Annotated[Any, Body()]) -> dict:
    if not isinstance(body, dict) or set(body) != {"family", "widths"}:
        return {"error": "Expected exactly family and widths."}
    try:
        sizes = _widths(body["family"], body["widths"])
        req = guide_evolution.control(17)
        comp = guide_search.resized(guide_search.build(req.selection, body["family"]), sizes)
        return guide_finalists._verify(req.selection, comp)
    except (ValueError, ArithmeticError, RuntimeError) as exc:
        return {"error": str(exc)}
