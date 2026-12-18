"""Browser-only replacements, applied before the server module is imported.

A Web Worker has no threads, no child processes and no gmsh. Each patch below
keeps the replaced function's signature and result shape, so the routes and
solvers run unchanged:

* thread pools (``anyio.to_thread.run_sync``, ``asyncio.to_thread``) run inline;
* the indexer plate solve and the studio full check, which the desktop server
  runs in a child process, run in the worker itself;
* the two gmsh meshers use ``flexure_web.mesher`` instead.

The patches replace function objects at runtime and leave the package files
untouched. The indexer plate signature hashes ``plane_motion.py`` and
``realized_mesh.py``, so editing either file would invalidate the recorded
plate traces.
"""

from __future__ import annotations

import asyncio
import time

_applied = False

# Measured on the benchmark fixtures (web/README.md): stiffness, step and force agree
# within about 2 %, but the sampled peak stress at clamped corners is singular and
# reads differently on a different mesh.
BROWSER_MESH_NOTE = (
    "Browser mesh: stiffness and force match the desktop gmsh mesh within about 2 %, "
    "but local peak stress can differ by 40 %. Confirm with the desktop app before cutting."
)


def _inline_threads() -> None:
    import anyio.to_thread

    async def run_sync(func, *args, abandon_on_cancel=False, cancellable=None, limiter=None):
        return func(*args)

    async def to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    anyio.to_thread.run_sync = run_sync
    asyncio.to_thread = to_thread


def _meshers() -> None:
    from flexure_designer import analysis
    from flexure_designer_gen3.builder import realized_fea, realized_mesh

    from . import mesher

    analysis._mesh_polygon_with_gmsh = mesher.mesh_polygon
    realized_fea._mesh_polygon_with_gmsh = mesher.mesh_polygon
    realized_mesh._graded_mesh_once = mesher.graded_mesh_once


def _indexer_plate() -> None:
    from fastapi import HTTPException

    from flexure_designer_gen3 import indexer_routes
    from flexure_designer_gen3.builder import indexer_plate

    async def run_level(request, resolution):
        try:
            return indexer_plate.compute(request, resolution)
        except Exception as exc:  # noqa: BLE001  (desktop: the child exits non-zero)
            raise HTTPException(503, "The plate worker stopped without a usable result.") from exc

    indexer_routes._run_level = run_level

    assess = indexer_plate.assess

    def assess_in_browser(req, records, source):
        """Say on every fresh browser result that its mesh is not the desktop gmsh mesh."""
        result = assess(req, records, source)
        if source == "fresh" and result.get("reason"):
            result["reason"] += " " + BROWSER_MESH_NOTE
        return result

    indexer_plate.assess = assess_in_browser  # the routes call it through the module


def _stage_check() -> None:
    import json
    from dataclasses import asdict

    from flexure_designer_gen3.builder import stage_check

    def isolated_check(spec, pattern, *, timeout=120, stock=False, profile=None,
                       screen_only=False):
        """In-process ``isolated_check``: the same JSON round trip as the child's result."""
        try:
            result = stage_check.check(
                type(spec).model_validate(spec.model_dump()),
                type(pattern)(**asdict(pattern)),
                stock=stock,
                profile=type(profile).model_validate(profile.model_dump()) if profile else None,
                screen_only=screen_only,
            )
        except (ValueError, RuntimeError, ArithmeticError, TimeoutError) as exc:
            raise ValueError(str(exc)) from exc
        try:
            return json.loads(json.dumps(result, allow_nan=False))
        except (TypeError, ValueError) as exc:  # desktop: the child exits non-zero
            raise RuntimeError("The plate solver stopped before producing a result.") from exc

    stage_check.isolated_check = isolated_check


def _bounded_evaluate() -> None:
    import importlib

    from flexure_designer_gen3.builder import studio
    from flexure_designer_gen3.design_agent import bounded

    def bounded_evaluate(comp, requirements, *, tier="full", timeout_s=None,
                         target=bounded.DEFAULT_TARGET):
        """In-process ``bounded_evaluate``. No hard timeout: the page can stop the worker."""
        if tier not in ("fast", "full"):
            raise ValueError(f"unknown tier {tier!r}; expected 'fast' or 'full'")
        module, name = target.split(":")
        evaluate = getattr(importlib.import_module(module), name)
        t0 = time.perf_counter()
        try:
            return evaluate(comp, requirements, tier=tier)
        except Exception as exc:  # noqa: BLE001  (same fail-closed card as the child)
            return bounded._error_card(
                requirements, tier,
                f"evaluate raised {type(exc).__name__}: {exc} "
                f"after {time.perf_counter() - t0:.0f} s")

    bounded.bounded_evaluate = bounded_evaluate
    studio.bounded_evaluate = bounded_evaluate


def apply() -> None:
    global _applied
    if _applied:
        return
    _inline_threads()
    _meshers()
    _indexer_plate()
    _stage_check()
    _bounded_evaluate()
    _applied = True
