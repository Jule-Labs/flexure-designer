"""Studio endpoints. Export reuses the exact plate retained after a passing evaluation."""

from __future__ import annotations

import json
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError

from flexure_designer.page_policy import page_response
from flexure_designer_gen3.builder import studio
from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes, geometry_to_svg_bytes
from flexure_designer_gen3.builder.placement import PlacementRequest, placement
from flexure_designer_gen3.indexer_routes import router as indexer_router

router = APIRouter()
router.include_router(indexer_router)
# A single local solver at a time bounds memory during mesh refinement.
_solver = Lock()
_cache_lock = Lock()
_plates = OrderedDict()


@router.get("/studio")
def studio_page():
    return page_response(Path(__file__).parent / "static" / "studio.html")


def _parse[T: BaseModel](model: type[T], body: object) -> T:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        error = exc.errors()[0]
        field = ".".join(map(str, error["loc"]))
        message = error["msg"].removeprefix("Value error, ")
        raise HTTPException(422, f"{field}: {message}" if field else message) from exc


@router.post("/api/builder/force-design")
def force_design(body: dict):
    from .builder.force_design import DesignRequest, design

    request = _parse(DesignRequest, body)
    try:
        with _solver:
            return design(request)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/detent")
def detent_study(body: dict):
    from .builder.detent import DetentRequest, study

    request = _parse(DetentRequest, body)
    try:
        with _solver:
            return study(request)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/detent/plate")
def detent_plate_study(body: dict):
    from .builder.detent_plate import PlateRequest, screen

    request = _parse(PlateRequest, body)
    try:
        with _solver:
            report, profile = screen(request)
            if profile is not None:
                # Supply the exact unloaded profile with this successful response.
                # Edits invalidate the response and the download together.
                report["nominal_dxf"] = geometry_to_dxf_bytes(profile).decode("utf-8")
            return report
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/pivot-study")
def pivot_study(body: dict):
    from .builder.pivot_study import PivotRequest, study

    request = _parse(PivotRequest, body)
    try:
        with _solver:
            return study(request)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/force-cycle")
def force_cycle(body: dict):
    from .builder.force_cycle import CycleRequest, simulate_cycle

    request = _parse(CycleRequest, body)
    with _solver:
        return simulate_cycle(request)


@router.post("/api/builder/cycle-import")
def cycle_import(body: dict):
    from .builder.cycle_import import analyze_csv

    if "csv" not in body or set(body) - {"csv", "response_tolerance"}:
        raise HTTPException(422, "Provide one cycle as CSV text.")
    try:
        return analyze_csv(body["csv"], body.get("response_tolerance", 0))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/placement")
def placement_zones(body: dict):
    return placement(_parse(PlacementRequest, body))


@router.post("/api/studio/search")
def search(body: dict):
    spec = _parse(studio.Brief, body)
    try:
        return studio.search(spec)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/suggest")
def suggest(body: dict):
    request = _parse(studio.SupportRequest, body)
    try:
        return studio.suggest(request)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/design")
def design(body: dict):
    from flexure_designer_gen3.builder.port_search import design as solve

    targets = _parse(studio.Targets, body)
    try:
        return solve(targets)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/optimize")
def optimize(body: dict):
    from flexure_designer_gen3.builder.synthesis import MotionRequest
    from flexure_designer_gen3.builder.synthesis import optimize as solve

    request = _parse(MotionRequest, body)
    try:
        return solve(request)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/restore")
def restore(body: dict):
    design = _parse(studio.Selection, body)
    try:
        return studio.restore(design)
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/studio/verify")
def verify(body: dict):
    design = _parse(studio.Selection, body)
    with _solver:
        with _cache_lock:
            _plates.pop(design, None)
        try:
            candidate, plate = studio.verify(design)
        except (ValueError, ArithmeticError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if candidate["status"] == "pass":
            with _cache_lock:
                _plates[design] = plate
                if len(_plates) > 32:
                    _plates.popitem(last=False)
        return candidate


@router.post("/api/studio/export/{fmt}")
def export(fmt: Literal["svg", "dxf"], body: dict):
    design = _parse(studio.Selection, body)
    with _cache_lock:
        plate = _plates.get(design)
    if plate is None:
        raise HTTPException(409, "Verify this exact design before exporting it.")
    if fmt == "svg":
        data, mime = geometry_to_svg_bytes(plate, margin_mm=0.0), "image/svg+xml"
    else:
        data, mime = geometry_to_dxf_bytes(plate), "application/dxf"
    name = f"flexure-{design.spec.family}-{design.depth:g}mm.{fmt}"
    return Response(
        data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.get("/stage")
def stage_page():
    return page_response(Path(__file__).parent / "static" / "stage.html")


@router.get("/api/stage/defaults")
def stage_defaults():
    from flexure_designer_gen3.builder.stage_layout import StageSpec

    return StageSpec()


@router.post("/api/stage/plan")
def stage_plan(body: dict):
    """Report eligible mechanism families before running numerical search."""
    from flexure_designer_gen3.builder.stage_layout import StageSpec
    from flexure_designer_gen3.builder.stage_search import families

    spec = _parse(StageSpec, body)
    try:
        return {
            "families": families(spec),
            **({"interfaces": spec.interfaces} if spec.interfaces else {}),
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/stage/interfaces")
def stage_interfaces(body: dict):
    from flexure_designer_gen3.builder.stage_layout import StageSpec
    from flexure_designer_gen3.builder.stage_search import placement_options

    spec = _parse(StageSpec, body)
    try:
        return placement_options(spec)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/interfaces")
def point_interfaces(body: dict):
    from flexure_designer_gen3.builder.interface_points import PointBrief, search

    spec = _parse(PointBrief, body)
    with _solver:
        try:
            return search(spec)
        except (ArithmeticError, ValueError, RuntimeError, TimeoutError) as exc:
            raise HTTPException(422, str(exc)) from exc


_stage_patterns = OrderedDict()


@router.post("/api/stage/search")
def stage_search(body: dict):
    from flexure_designer_gen3.builder.stage_layout import StageSpec
    from flexure_designer_gen3.builder.stage_search import search as solve

    spec = _parse(StageSpec, body)
    with _solver:
        try:
            result, patterns = solve(spec)
        except (ArithmeticError, ValueError, TimeoutError) as exc:
            raise HTTPException(422, str(exc)) from exc
        # A saved competitor may come from any of this search's results.
        # Keep and evict complete shortlists so recipe lookup stays stable.
        for key in list(_stage_patterns):
            if key[0] == spec:
                del _stage_patterns[key]
        _stage_patterns.update({(spec, key): p for key, p in patterns.items()})
        while len(_stage_patterns) > 128:
            oldest = next(iter(_stage_patterns))[0]
            for key in list(_stage_patterns):
                if key[0] == oldest:
                    del _stage_patterns[key]
        return result


def _stage_selection(body):
    from flexure_designer_gen3.builder.stage_layout import StageSpec

    if set(body) != {"spec", "id"} or not isinstance(body["id"], str):
        raise HTTPException(422, "Provide the generated stage ID and its settings.")
    spec = _parse(StageSpec, body["spec"])
    with _solver:
        pattern = _stage_patterns.get((spec, body["id"]))
    if pattern is None:
        raise HTTPException(409, "Regenerate the stage before using this design.")
    return spec, pattern


@router.post("/api/stage/check")
def stage_check(body: dict):
    from flexure_designer_gen3.builder.stage_check import isolated_check

    spec, pattern = _stage_selection(body)
    with _solver:
        try:
            return isolated_check(spec, pattern)
        except (ValueError, RuntimeError, TimeoutError) as exc:
            raise HTTPException(422, str(exc)) from exc


def _stock_rivals(spec, source, *, expanded=False):
    from flexure_designer_gen3.builder.stage_competition import rivals

    with _solver:
        shortlist = [p for (s, _), p in _stage_patterns.items() if s == spec]
    if expanded:
        from flexure_designer_gen3.builder.stage_explore import explore_rivals

        return explore_rivals(spec, source, shortlist)
    return rivals(spec, source, shortlist)


def _stock_selection(body):
    from flexure_designer_gen3.builder.stage_optimize import StockVariant

    variant = _parse(StockVariant, body.pop("variant", {}))
    spec, source = _stage_selection(body)
    pattern = source
    if variant.layout:
        pattern = _stock_rivals(spec, source).get(variant.layout)
        if pattern is None:
            pattern = _stock_rivals(spec, source, expanded=True).get(variant.layout)
        if pattern is None:
            raise HTTPException(422, "This layout is unavailable. Regenerate and compare layouts.")
    try:
        return spec, variant.apply(spec, pattern), variant, source
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _kerf(body):
    kerf = body.pop("kerf", 0.25)
    if type(kerf) not in (int, float) or not 0 < kerf <= 5:
        raise HTTPException(422, "Enter a positive kerf up to 5 mm.")
    return kerf


@lru_cache(maxsize=64)
def _cached_plate(spec, pattern, profile, screen_only):
    from flexure_designer_gen3.builder.stage_check import isolated_check

    return isolated_check(
        spec,
        pattern,
        stock=True,
        profile=profile,
        screen_only=screen_only,
        timeout=90 if screen_only else 240,
    )


def _stock_solve(spec, pattern, profile, screen_only=False):
    # Hold the solver lock for one solve, never across streamed yields.
    with _solver:
        return _cached_plate(spec, pattern, profile, screen_only)


@router.post("/api/stage/stock/check")
def stage_stock_check(body: dict):
    _kerf(body)  # The nominal geometry is independent of wire compensation.
    spec, pattern, variant, _ = _stock_selection(body)
    try:
        return _stock_solve(spec, pattern, variant.profile)
    except (ValueError, RuntimeError, TimeoutError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/stage/stock/sensitivity")
def stage_stock_sensitivity(body: dict):
    """Rebuild the selected contour twice with a common neck-width error."""
    from flexure_designer_gen3.builder.stage_assessment import offset_webs

    tolerance = body.pop("width_um", None)
    if type(tolerance) not in (int, float) or not 0 < tolerance <= 100:
        raise HTTPException(422, "Enter a finished width error above 0 and up to 100 µm.")
    _kerf(body)
    spec, pattern, variant, _ = _stock_selection(body)
    cases = []
    for bias in (-tolerance, tolerance):
        try:
            changed, profile = offset_webs(spec, pattern, variant.profile, bias / 1000)
            checked = _stock_solve(spec, changed, profile)
            cases.append({"bias_um": bias, "check": checked})
        except (ValueError, RuntimeError, TimeoutError, ArithmeticError) as exc:
            cases.append({"bias_um": bias, "error": str(exc)})
    return {"cases": cases}


@router.post("/api/stage/stock/optimize")
def stage_stock_optimize(body: dict):
    from flexure_designer_gen3.builder.stage_competition import compete
    from flexure_designer_gen3.builder.stage_optimize import optimize

    scope = body.pop("scope", "profile")
    if scope not in ("profile", "layouts", "explore"):
        raise HTTPException(422, "Choose profile, layout comparison or broader search.")
    objective = body.pop("objective", "rotation")
    if objective not in ("rotation", "force", "spread"):
        raise HTTPException(422, "Choose rotational stiffness, force or loaded spread.")
    kerf = _kerf(body)
    spec, source = _stage_selection(body)

    if scope == "explore":
        from flexure_designer_gen3.builder.stage_explore import explore

        events = explore(
            spec,
            source,
            kerf,
            objective,
            _stock_rivals(spec, source, expanded=True),
            solve=_stock_solve,
        )
    elif scope == "layouts":
        events = compete(
            spec, source, kerf, objective, _stock_rivals(spec, source), solve=_stock_solve
        )
    else:
        events = optimize(spec, source, kerf, objective, solve=_stock_solve)

    def stream():
        try:
            for event in events:
                yield json.dumps(event, allow_nan=False) + "\n"
        except (ValueError, RuntimeError, ArithmeticError, TimeoutError) as exc:
            yield json.dumps({"error": str(exc)}) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@router.post("/api/stage/primitives")
def stage_primitives(body: dict):
    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.builder.freeform_tune import web_groups
    from flexure_designer_gen3.builder.stage_layout import build
    from flexure_designer_gen3.builder.stage_primitives import to_composition
    from flexure_designer_gen3.builder.stage_stock import slotted

    stock = body.pop("stock", False)
    if not isinstance(stock, bool):
        raise HTTPException(422, "Choose the original or slotted plate.")
    if stock:
        spec, pattern, variant, _ = _stock_selection(body)
    else:
        spec, pattern = _stage_selection(body)
    try:
        layout = build(spec, pattern)
        notes = [
            "Rectangular islands approximate angled corners along the load paths.",
            "The two mounts and output point approximate the clamped edge and moving rail.",
        ]
        if stock:
            layout = slotted(spec, layout, variant.profile)
            notes.append(
                "Short blades and rigid centers approximate the profiled links. "
                "Fillets and added frame stock appear only in the reference."
            )
        if layout.actuators:
            notes.append(
                "The two pairs of piezo seats are snap points. "
                "The linked slider drives both stacks. Add an input for independent validation."
            )
        elif layout.stack:
            notes.append(
                "A single input anchor omits the stack reaction and axial spring. "
                "The reaction seat remains a snap point."
            )
        composition = to_composition(spec, pattern, layout)
        _, groups = web_groups(spec, layout)
        return {
            "composition": composition_to_dict(composition),
            "notes": notes,
            "coupled": [g for g in groups if len(g) > 1],
        }
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/stage/stock")
def stage_stock(body: dict):
    return _stage_drawing(body, None)


def _stack_footprints_mm(spec, layout):
    footprints = [actuator.corners for actuator in layout.actuators]
    if layout.stack:
        x, y, right, top = layout.stack
        footprints.append(((x, y), (right, y), (right, top), (x, top)))
    return [[list(spec.world(*point)) for point in corners] for corners in footprints]


def _contour_mm(polygon):
    """Keep the original coordinates and ring boundaries, independent of SVG rounding."""
    return {
        "exterior": [list(xy) for xy in polygon.exterior.coords],
        "holes": [[list(xy) for xy in hole.coords] for hole in polygon.interiors],
    }


@router.post("/api/stage/stock/{fmt}")
def stage_drawing(fmt: Literal["dxf", "svg"], body: dict):
    return _stage_drawing(body, fmt)


def _stage_drawing(body, fmt):
    from flexure_designer_gen3.builder.stage_competition import layout_label
    from flexure_designer_gen3.builder.stage_drawing import drawing_bytes, drawing_info
    from flexure_designer_gen3.builder.stage_layout import build
    from flexure_designer_gen3.builder.stage_optimize import angle_of
    from flexure_designer_gen3.builder.stage_search import _outline
    from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon

    kerf = _kerf(body)
    spec, pattern, variant, source = _stock_selection(body)
    try:
        seed = build(spec, pattern)
        layout = slotted(spec, seed, variant.profile)
        polygon = world_polygon(spec, layout.polygon)
        if fmt:
            content = drawing_bytes(polygon, kerf, fmt)
            return Response(
                content,
                media_type="image/svg+xml" if fmt == "svg" else "application/dxf",
                headers={"Content-Disposition": f'attachment; filename="stage-nominal.{fmt}"'},
            )
        original = seed if source == pattern else build(spec, source)
        area = spec.width * spec.height
        return {
            "variant": variant.model_dump(),
            "contour_mm": _contour_mm(polygon),
            "angle": angle_of(pattern),
            "stacks": _stack_footprints_mm(spec, layout),
            "path": _outline(spec, layout.polygon),
            "drawing": drawing_info(polygon, kerf),
            "fraction": polygon.area / area,
            "original_fraction": original.polygon.area / area,
            "layout_label": layout_label(pattern),
            "drive": spec.world(*layout.position(layout.drive))
            if spec.drive == "external"
            else None,
            "min_web": layout.web,
            "profile_count": sum(profile[-1] > 0 for profile in layout.web_profiles),
            "link_count": len(layout.web_profiles),
        }
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _tuning_pattern(link):
    """Reconstruct saved recipes on cache miss, never substitute another winner."""
    if link is None:
        return None
    if not link.stock and link.variant is not None:
        raise ValueError("A slotted variant needs a slotted stage link.")
    payload = {"id": link.id, "spec": link.spec.model_dump()}
    with _solver:
        missing = (link.spec, link.id) not in _stage_patterns
    if missing:
        stage_search(payload["spec"])
    if link.stock:
        if link.variant:
            payload["variant"] = link.variant.model_dump()
        return _stock_selection(payload)[1]
    return _stage_selection(payload)[1]


@lru_cache(maxsize=12)
def _checked_open_stage(spec, pattern):
    from flexure_designer_gen3.builder.stage_check import isolated_check

    return isolated_check(spec, pattern, timeout=240)


def _tuned_plate(req, pattern):
    from flexure_designer_gen3.builder.freeform_tune import prepare
    from flexure_designer_gen3.builder.stage_drawing import drawing_info
    from flexure_designer_gen3.builder.stage_search import _outline
    from flexure_designer_gen3.builder.stage_stock import world_polygon

    if req.source is None:
        raise ValueError("Plate verification requires a linked stage.")
    _, model, values = prepare(req, pattern)
    sized, layout = model.sized(values)
    spec = req.source.spec
    polygon = world_polygon(spec, layout.polygon)
    drawing = drawing_info(polygon, req.source.kerf)
    if req.source.stock:
        report = _cached_plate(spec, sized, model.profile, False)
    else:
        report = _checked_open_stage(spec, sized)
    plate = report["plate"]
    keys = (
        "travel_mm",
        "ratio",
        "drift",
        "force",
        "input_side_um",
        "tilt",
        "rotation",
        "spread",
        "bow",
        "seat_skew",
        "cross",
    )
    metrics = {k: plate[k] for k in keys if k in plate}
    if plate.get("stacks"):
        metrics["stack_side"] = max(abs(t["face_side_um"]) for t in plate["stacks"])
    if "neck_stress" in plate:
        metrics["stress"] = plate["neck_stress"]
    if plate.get("motion"):
        metrics["gap_mm"] = plate["motion"].get("gap_mm")
    if plate.get("combined"):
        cases = [plate["combined"].get(end) or {} for end in ("extension", "contraction")]
        if all("compression_n" in case for case in cases):
            metrics["compression_n"] = min(case["compression_n"] for case in cases)
        if req.source.stock and spec.payload_n and all("travel_mm" in case for case in cases):
            metrics["loaded_forward_mm"], metrics["loaded_reverse_mm"] = (
                case["travel_mm"] for case in cases
            )
    # The open stage also has a finite-stroke check. On a slotted plate
    # use the profiled surrogate only for Z, absent from plane stress.
    beam, _ = model.evaluate(values, True)
    failed = list(report["failed"])
    failed.extend("unresolved " + name for name in report.get("unresolved", ()))
    for key in beam["failed"]:
        if key == "z" or not req.source.stock:
            failed.append(f"beam {key}")
    metrics.update(failed=failed, converged=report["converged"], drawing=drawing)
    notes = [*report["notes"], *drawing["errors"], *drawing["warnings"]]
    notes.append("The out-of-plane limit uses the beam estimate only.")
    return {
        "plate": metrics,
        "converged": report["converged"],
        "path": _outline(spec, layout.polygon),
        "notes": notes,
    }, polygon


def _tune_action(body, action):
    from shapely.errors import GEOSException

    from flexure_designer_gen3.builder.freeform_tune import TuneRequest, _cost, tune
    from flexure_designer_gen3.builder.stage_drawing import drawing_bytes

    baseline = body.pop("baseline", None) if action == "check" else None
    req = _parse(TuneRequest, body)
    try:
        pattern = _tuning_pattern(req.source)
        with _solver:
            if action == "plate-search":
                return tune(req, pattern, plate_solve=lambda r, p: _tuned_plate(r, p)[0])
            if action == "tune":
                return tune(req, pattern)
            report, polygon = _tuned_plate(req, pattern)
            current = report["plate"]
            if action == "dxf":
                if not report["converged"] or current["failed"]:
                    raise ValueError("A converged plate within its checked limits is required.")
                if req.source is None:
                    raise ValueError("A linked stage is required for DXF export.")
                content = drawing_bytes(polygon, req.source.kerf, "dxf")
                return Response(
                    content,
                    media_type="application/dxf",
                    headers={"Content-Disposition": 'attachment; filename="tuned-nominal.dxf"'},
                )
            if baseline is not None:
                original = _parse(TuneRequest, dict(body, composition=baseline))
                before = _tuned_plate(original, pattern)[0]["plate"]
                report["baseline"] = before
                report["improved"] = False
                if before["converged"] and report["converged"]:
                    if req.objective == "stress" and "stress" not in current:
                        report["notes"].insert(
                            0, "Open plate checks do not evaluate the beam stress objective."
                        )
                    elif _cost(req, current) >= _cost(req, before):
                        report["improved"] = False
                        report["notes"].insert(
                            0,
                            "The plate check found no gain in the chosen objective.",
                        )
                    else:
                        report["improved"] = True
            return report
    except (ValueError, ArithmeticError, RuntimeError, TimeoutError, GEOSException) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise HTTPException(422, "Check the Freeform parts, parameters and anchors.") from exc


@router.post("/api/builder/tune")
def tune_freeform(body: dict):
    return _tune_action(body, "tune")


@router.post("/api/builder/piezo-preview")
def preview_piezo_stage(body: dict):
    from shapely.errors import GEOSException

    from flexure_designer_gen3.builder.freeform_tune import TuneRequest
    from flexure_designer_gen3.builder.stage_preview import piezo_preview

    request = _parse(TuneRequest, body)
    try:
        pattern = _tuning_pattern(request.source)
        with _solver:
            return piezo_preview(request, pattern)
    except (ValueError, ArithmeticError, RuntimeError, TimeoutError, GEOSException) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration) as exc:
        raise HTTPException(422, "Check the linked stage parts and anchors.") from exc


@router.post("/api/builder/project-check")
def project_check(body: dict):
    """Evaluate the two actual designs without proposing or applying an edit."""
    from shapely.errors import GEOSException

    from flexure_designer_gen3.builder.composition import composition_to_dict
    from flexure_designer_gen3.builder.freeform_tune import TuneRequest, prepare
    from flexure_designer_gen3.builder.stage_layout import build
    from flexure_designer_gen3.builder.stage_primitives import to_composition
    from flexure_designer_gen3.builder.stage_stock import slotted, world_polygon

    contour = body.pop("contour_mm", None)
    stacks = body.pop("stacks_mm", None)
    baseline = body.pop("baseline", None)
    if body.get("brief") is not None and not body.get("source"):
        from .builder.beam_brief import BeamBrief
        from .builder.composition import composition_from_dict

        brief = _parse(BeamBrief, body["brief"])
        try:
            with _solver:
                after = brief.compare(composition_from_dict(body["composition"]))
                before = brief.compare(composition_from_dict(baseline)) if baseline else None
            return {
                "model": "Freeform beam", "before": before, "after": after,
                "brief": brief.model_dump(),
                "notes": ["Linear estimates at the requested input stroke. Recheck the plate, "
                          "process limits and clearance separately."],
            }
        except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError,
                AttributeError, IndexError, GEOSException) as exc:
            raise HTTPException(422, f"Unresolved comparison. {exc}") from exc
    req = _parse(TuneRequest, body)
    try:
        pattern = _tuning_pattern(req.source)
        with _solver:
            if req.source:
                # The project's baseline and saved checks are never the authority
                # for a generated stage. Rebuild the exact original for comparison.
                spec = req.source.spec
                layout = build(spec, pattern)
                if req.source.stock:
                    profile = req.source.variant.profile if req.source.variant else None
                    layout = slotted(spec, layout, profile)
                if contour is not None and contour != _contour_mm(
                    world_polygon(spec, layout.polygon)
                ):
                    raise ValueError(
                        "The saved contour differs from the regenerated stage. "
                        "Reopen the original and make a new linked copy."
                    )
                if stacks is not None and stacks != _stack_footprints_mm(spec, layout):
                    raise ValueError(
                        "The saved actuator pockets differ from the regenerated stage."
                    )
                baseline = composition_to_dict(to_composition(spec, pattern, layout))
                original = req.model_copy(update={"composition": baseline})
                current = _tuned_plate(req, pattern)[0]
                before = _tuned_plate(original, pattern)[0]
                return {
                    "model": "Slotted plate" if req.source.stock else "Open plate",
                    "before": before["plate"],
                    "after": current["plate"],
                    "notes": current["notes"],
                }

            def measure(request):
                _, model, values = prepare(request, None)
                return model.evaluate(values, True)[0]

            after = measure(req)
            before = None
            if baseline is not None:
                original = _parse(TuneRequest, dict(body, composition=baseline))
                before = measure(original)
            return {
                "model": "Freeform beam",
                "before": before,
                "after": after,
                "notes": [
                    "Single-input linear beam estimate. Original plate limits, face stiffness, "
                    "actuator contact, keep-outs and drawing checks are outside this comparison."
                ],
            }
    except (ValueError, ArithmeticError, RuntimeError, TimeoutError, GEOSException) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration) as exc:
        raise HTTPException(422, "Check the Freeform parts, parameters and anchors.") from exc


@router.post("/api/builder/tune/check")
def check_tuned_freeform(body: dict):
    return _tune_action(body, "check")


@router.post("/api/builder/tune/dxf")
def draw_tuned_freeform(body: dict):
    return _tune_action(body, "dxf")


@router.post("/api/builder/tune/plate-search")
def tune_with_plate(body: dict):
    return _tune_action(body, "plate-search")


@router.get("/api/library")
def library_catalogue():
    from .builder.library import catalogue

    return catalogue()


@router.get("/api/library/{key}")
def library_example(key: str):
    from .builder.library import example

    try:
        return example(key)
    except KeyError as exc:
        raise HTTPException(404, "Unknown library entry.") from exc


@router.post("/api/builder/brief-compare")
def compare_against_brief(body: dict[str, Any]) -> dict[str, Any]:
    """Evaluate saved Freeform designs against one brief, flagging differences before ranking."""
    from .builder.brief_comparison import BriefComparison, compare

    req = _parse(BriefComparison, body)
    try:
        with _solver:
            return compare(req)
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, AttributeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/builder/guide-search")
def compare_guides(body: dict):
    from shapely.errors import GEOSException

    from .builder.guide_search import GuideSearch, search

    req = _parse(GuideSearch, body)
    try:
        with _solver:
            return search(req)
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError,
            AttributeError, IndexError, GEOSException) as exc:
        raise HTTPException(422, str(exc)) from exc
