"""Browser-only replacements, applied before the server module is imported.

A Web Worker has no threads, no child processes and no gmsh. Each patch below
keeps the replaced function's signature and result shape, so the routes and
solvers run unchanged:

* thread pools (``anyio.to_thread.run_sync``, ``asyncio.to_thread``) and the
  Freeform solver process (``anyio.to_process.run_sync``) run inline;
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
import contextlib
import hashlib
import json
import time

_applied = False

# Measured on the benchmark fixtures (web/README.md): stiffness, step and force agree
# within about 2 %, but the sampled peak stress at clamped corners is singular and
# reads differently on a different mesh.
BROWSER_MESH_NOTE = (
    "Browser mesh: stiffness and force match the desktop gmsh mesh within about 2 %, "
    "but local peak stress can differ by 40 %. Confirm with the desktop app before cutting."
)

# Proof metadata. A plate result names the mesher behind it; only a desktop (gmsh)
# result can release workshop files. Browser results stay provisional until the
# mesher differences in web/README.md are resolved.
BROWSER_MESHER = "flexure_web.mesher"
DESKTOP_MESHER = "gmsh"
BROWSER_LABEL = "Fresh browser solve (browser mesher), provisional"
DESKTOP_LABEL = "Recorded desktop result (gmsh mesh)"
PACK_REFUSAL = (
    "Workshop files need a plate check from the desktop app (gmsh mesh). This plate "
    "result comes from the browser mesher and is provisional."
)

# The unverified outline is for a check that was skipped or did not finish (#8, #86).
# A provisional pass is neither, and the desktop refusal would point to the workshop ZIP.
OUTLINE_REFUSAL = (
    "This plate check passed on the browser mesher, so it is provisional. Verify the design "
    "in the desktop app to get workshop files. The unverified outline is only for a plate "
    "check that was not run or did not finish."
)

# For the other plate checks (Point design, stage, Freeform). The mesher comparison in
# web/README.md does not cover those designs, so this note gives no error figure.
PROVISIONAL_NOTE = (
    "Provisional: solved on the browser mesher, not desktop gmsh. Verify this design "
    "in the desktop app before cutting. Only the desktop app releases verified plate files."
)


def browser_signature(desktop_signature: str) -> str:
    """Plate signature of a browser solve: the desktop signature plus the mesher.

    The desktop signature hashes the gmsh mesher's source file, which the browser
    replaces in memory only, so on its own it cannot tell the two meshes apart.
    """
    from pathlib import Path

    from . import mesher

    key = hashlib.sha256()
    key.update(f"{BROWSER_MESHER}\0".encode())
    key.update(Path(mesher.__file__).read_bytes())
    key.update(desktop_signature.encode())
    return key.hexdigest()


def _label(result, *, browser: bool):
    if result is None:
        return None
    result.update(
        mesher=BROWSER_MESHER if browser else DESKTOP_MESHER,
        evidence="browser" if browser else "desktop",
        provisional=browser,
        label=BROWSER_LABEL if browser else DESKTOP_LABEL,
    )
    return result


def _inline_threads() -> None:
    import anyio.to_process
    import anyio.to_thread

    async def run_sync(func, *args, abandon_on_cancel=False, cancellable=None, limiter=None):
        return func(*args)

    async def to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    anyio.to_thread.run_sync = run_sync
    # server._run_solver. A child process would also start without these patches.
    anyio.to_process.run_sync = run_sync
    asyncio.to_thread = to_thread


def _meshers() -> None:
    from flexure_designer import analysis
    from flexure_designer_gen3.builder import realized_fea, realized_mesh

    from . import mesher

    analysis._mesh_polygon_with_gmsh = mesher.mesh_polygon
    realized_fea._mesh_polygon_with_gmsh = mesher.mesh_polygon
    realized_mesh._graded_mesh_once = mesher.graded_mesh_once


def _indexer_plate() -> None:
    """Keep browser plate solves apart from the recorded desktop (gmsh) proofs.

    * Signature, and so every cache key in ``indexer_routes``: a fresh browser
      solve is keyed by ``browser_signature``; a recorded desktop proof is found
      and checked by the desktop signature. One never answers for the other.
    * Metadata: every plate result says which mesher produced it (``mesher``,
      ``evidence``, ``label``) and whether it is ``provisional``.
    * Workshop files: ``indexer_pack.pack`` refuses a provisional plate result.
    * Unverified outline: the desktop rule, and a provisional pass is refused with
      its own reason (``OUTLINE_REFUSAL``).
    """
    from fastapi import HTTPException

    from flexure_designer_gen3 import indexer_routes
    from flexure_designer_gen3.builder import indexer, indexer_pack, indexer_plate

    desktop_inputs = indexer_plate.inputs
    compute = indexer_plate.compute
    assess = indexer_plate.assess
    plate = indexer_routes._plate
    pack = indexer_pack.pack
    outline = indexer_routes.unverified_outline

    def inputs_in_browser(req):
        plate_, options, signature = desktop_inputs(req)
        return plate_, options, browser_signature(signature)

    @contextlib.contextmanager
    def desktop_signature():
        # assess() looks the signature up through the module; the worker is serial.
        indexer_plate.inputs = desktop_inputs
        try:
            yield
        finally:
            indexer_plate.inputs = inputs_in_browser

    def compute_in_browser(req, level):
        return {**compute(req, level), "mesher": BROWSER_MESHER}

    def assess_in_browser(req, records, source):
        """A fresh result here always comes from the browser mesher."""
        if source != "fresh":
            raise ValueError("Recorded desktop proofs are checked by recorded_in_browser.")
        if any(raw.get("mesher") != BROWSER_MESHER for raw in records):
            raise ValueError("The simulation does not match this outline and load.")
        result = assess(req, records, source)
        result["desktop_signature"] = desktop_inputs(req)[2]
        if result.get("reason"):
            result["reason"] += " " + BROWSER_MESH_NOTE
        return _label(result, browser=True)

    def recorded_in_browser(req):
        """The recorded desktop proof for this exact cut, checked by its own signature."""
        with desktop_signature():
            signature = desktop_inputs(req)[2]
            for path in sorted(indexer_plate.EXAMPLES.glob("*.json")):
                data = json.loads(path.read_text())
                if data[0]["signature"] == signature:
                    return _label(assess(req, data, "recorded"), browser=False)
        return None

    def plate_in_browser(request, report):
        result = plate(request, report)
        if result is not None:
            parts = [result, *(c["plate"] for c in result.get("width_cases", ()) if c["plate"])]
            result["provisional"] = any(p.get("provisional") for p in parts)
        return result

    def pack_in_browser(report, plate_check=None):
        parts = [plate_check or {}]
        parts += [c["plate"] or {} for c in (plate_check or {}).get("width_cases", ())]
        if any(p.get("provisional") or p.get("mesher") != DESKTOP_MESHER for p in parts):
            raise HTTPException(409, PACK_REFUSAL)
        return pack(report, plate_check)

    def outline_in_browser(request):
        report = indexer_routes._cached(request)
        check = indexer_routes._plate(request, report) if report["passed"] else None
        if check and check["passed"] and check["provisional"]:
            raise HTTPException(409, OUTLINE_REFUSAL)
        return outline(request)

    # FastAPI reads the request model from here; a string annotation would not resolve.
    outline_in_browser.__annotations__["request"] = indexer.Request

    async def run_level(request, resolution):
        try:
            return indexer_plate.compute(request, resolution)
        except Exception as exc:  # noqa: BLE001  (desktop: the child exits non-zero)
            raise HTTPException(503, "The plate worker stopped without a usable result.") from exc

    # The routes call all of these through their modules.
    indexer_plate.inputs = inputs_in_browser
    indexer_plate.compute = compute_in_browser
    indexer_plate.assess = assess_in_browser
    indexer_plate.recorded = recorded_in_browser
    indexer_routes._plate = plate_in_browser
    indexer_routes._run_level = run_level
    indexer_pack.pack = pack_in_browser
    # The router holds the endpoint function itself, so replace the route. The server
    # module is imported after the patches and then includes this one.
    router = indexer_routes.router
    path = router.prefix + "/unverified"
    router.routes[:] = [route for route in router.routes if route.path != path]
    router.add_api_route("/unverified", outline_in_browser, methods=["POST"])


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
            result = json.loads(json.dumps(result, allow_nan=False))
        except (TypeError, ValueError) as exc:  # desktop: the child exits non-zero
            raise RuntimeError("The plate solver stopped before producing a result.") from exc
        return _provisional(result)

    stage_check.isolated_check = isolated_check


def _provisional(result: dict) -> dict:
    """Label a plate result from the browser mesher, with the note first."""
    result["notes"] = [PROVISIONAL_NOTE, *(result.get("notes") or ())]
    return _label(result, browser=True)


def _point_design() -> None:
    """A Point design that passes in the browser is ``provisional``, never ``pass``.

    The verify route keeps a plate for export only when the status is ``pass``, so a
    browser result cannot release one. ``bridge.DESKTOP_PROOF`` also refuses the export
    routes, with the reason.
    """
    from flexure_designer_gen3.builder import studio

    verify = studio.verify

    def verify_in_browser(selection):
        candidate, plate = verify(selection)
        if candidate["status"] == "pass":
            candidate["status"] = "provisional"
        if candidate.get("scorecard"):
            _label(candidate["scorecard"], browser=True)
        return _provisional(candidate), plate

    studio.verify = verify_in_browser


def _freeform_plates() -> None:
    """Label Freeform's plate results: the tuned stage plate, the plate ratio and the
    deformation view. The routes look all three up at call time."""
    from dataclasses import replace

    from flexure_designer_gen3 import studio_routes
    from flexure_designer_gen3.builder import realized_fea

    tuned_plate = studio_routes._tuned_plate
    verify_realized = realized_fea.verify_realized
    realized_deformation = realized_fea.realized_deformation

    def tuned_plate_in_browser(req, pattern):
        report, polygon = tuned_plate(req, pattern)
        # The note is already there: the report carries the stage check's notes.
        return _label(report, browser=True), polygon

    def verify_realized_in_browser(*args, **kwargs):
        verdict = verify_realized(*args, **kwargs)
        return replace(verdict, notes=(PROVISIONAL_NOTE, *(verdict.notes or ())))

    def realized_deformation_in_browser(*args, **kwargs):
        return _label(realized_deformation(*args, **kwargs), browser=True)

    studio_routes._tuned_plate = tuned_plate_in_browser
    realized_fea.verify_realized = verify_realized_in_browser
    realized_fea.realized_deformation = realized_deformation_in_browser


def label_synthesis(server) -> None:
    """FACT synthesis runs the plate FEA, so its verdict is not a verification here.
    The other methods use the beam model or a recorded desktop result."""
    synth_fact = server._synth_fact

    def synth_fact_in_browser(body):
        result = synth_fact(body)
        if result.get("synthesized"):
            result["verified"] = False
            result["tier"] = ("FACT correct-by-construction (screw-reciprocity); "
                              "plate FEA on the browser mesher, provisional")
            result["notes"] = f"{PROVISIONAL_NOTE} {result.get('notes', '')}".strip()
            _label(result, browser=True)
        return result

    server._synth_fact = synth_fact_in_browser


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
    _point_design()
    _freeform_plates()
    _applied = True
