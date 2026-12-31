"""Model Context Protocol (MCP) server for AI assistants: `flexure-designer mcp`.

The tools are a thin layer over the local server's JSON routes. Each call goes
through the same FastAPI app in this process (ASGI, no network socket), so the
results, the strict 422 messages and the rule that export needs a passing
verification of the exact same body all come from the routes themselves.
This module adds no mechanics. It removes bulky drawing data from results
and labels each result with its validation tier, using the workspaces' wording.

Requires the optional `mcp` extra: `uv sync --extra mcp`.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import time
import typing
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
import pydantic
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.prompts import Prompt
from mcp.server.mcpserver.prompts.base import PromptArgument as ServerPromptArgument
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, ToolAnnotations
from pydantic import Field

from flexure_designer_gen3 import __version__
from flexure_designer_gen3.builder.beam_brief import BeamBrief
from flexure_designer_gen3.builder.force_target import ForceTarget
from flexure_designer_gen3.proposal_plan import explore_parallel_guide

logger = logging.getLogger(__name__)

# The app's own wording: the Model limits section of the user guide and the
# workspace start page (static/workspaces.js).
CAVEAT = (
    "Results are uncalibrated against physical parts. Before cutting, check material "
    "limits, tool radius and clearance through the stroke. Measure travel and force on "
    "the first part."
)

# Point design labels and descriptions from static/studio.js.
_STUDIO_LABELS = {
    "candidate": "Beam estimate",
    "fails": "Outside target limits",
    "incomplete": "Assessment incomplete",
    "pass": "Simulation passed",
}
_STUDIO_DETAILS = {
    ("candidate", False): "Preliminary estimates at the requested stroke.",
    ("fails", False): "One or more preliminary estimates missed the target.",
    ("fails", True): "One or more simulation checks missed the target.",
    ("incomplete", False): "Some preliminary estimates are unavailable.",
    ("incomplete", True): "Some simulation results are unavailable.",
    ("pass", True): "Plate and beam checks passed. Z stiffness is a 3D beam estimate.",
}
# Force & travel indexer family names from static/force-indexer.js.
_INDEXER_NAMES = {
    "wave": "S-curve",
    "soft": "Gentle bend",
    "arch": "High shoulder",
    "wide": "Wider leaves",
    "open": "Open frame",
}
# Drawing data for the workspaces, not needed to read the checks.
_STUDIO_BULK = ("path", "composition", "motion")
_INDEXER_BULK = ("frames", "curve")

# Units of the Point design brief. The guide states the coordinates and the
# stiffness and drift conventions. A test keeps this table complete.
POINT_UNITS = {
    "kind": "guide, reducer, or auto for four interface points",
    "axis": "travel axis",
    "material_id": "stock material",
    "process": "cutting process",
    "stock_depth_mm": "mm, fixed sheet thickness (null searches depths)",
    "coupler_mm": "mm, locked reducer coupler width (null searches widths)",
    "width": "mm, plate width",
    "height": "mm, plate height",
    "stroke": "mm, input stroke",
    "ratio": ":1, input travel / output travel (1 for a guide)",
    "tolerance": "% of the ratio",
    "max_force": "N, input force at stroke",
    "min_cross": "× travel-axis output stiffness (cross-axis floor)",
    "min_z": "× travel-axis output stiffness (Z floor)",
    "max_drift": "% of output travel (lateral drift)",
    "max_stress": "MPa, at most the material yield strength",
    "min_cross_n_mm": "N/mm, optional absolute cross-axis stiffness floor",
    "min_z_n_mm": "N/mm, optional absolute Z stiffness floor",
    "max_travel_n_mm": "N/mm, optional travel-axis stiffness ceiling",
    "max_rotation_deg": "°, optional output rotation limit",
    "holes": "mm, mounting holes {x, y, diameter} from the lower-left corner",
    "points": "mm from the lower-left corner: a, b (supports), input, output",
    "x": "mm, mounting reference x (layout-dimension mode)",
    "y": "mm, mounting reference y (layout-dimension mode)",
    "span": "mm (layout-dimension mode)",
    "reach": "mm (layout-dimension mode)",
    "length": "mm (layout-dimension mode)",
}
SIZE_UNITS = {
    "thickness": "mm, blade or hinge thickness",
    "depth": "mm, plate depth (sheet thickness)",
    "arm": "mm, first output arm (reducers only, null for guides)",
    "coupler": "mm, coupler width (reducers only, null for guides)",
}
_SUFFIX_UNITS = {"_mm": "mm", "_n": "N", "_mpa": "MPa", "_gpa": "GPa"}
_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")

# Units of the Moving stage settings, from the field labels in static/stage.js.
# A test keeps this table complete.
STAGE_UNITS = {
    "width": "mm, plate width",
    "height": "mm, plate height",
    "fixed": "fixed (clamped) edge of the plate; the opposite face moves",
    "family": "transmission",
    "orientation": "arm orientation: standard, explore angles or set angles",
    "input_angle": "°, input arm angle (orientation fixed)",
    "return_angle": "°, return arm angle (orientation fixed)",
    "pair_path": "rail transmission of paired piezos",
    "crank_direction": "pivoted drive direction of paired piezos",
    "pair_seats": "paired stack seats",
    "stack_angle": "°, stack angle from output travel (paired piezos)",
    "max_stack_side": "µm, max. transverse seat motion (0 disables)",
    "mismatch_pct": "%, stroke loss of stack B (paired piezos)",
    "guidance": "rail guidance",
    "drive": "drive type: external or piezo stack",
    "depth": "mm, plate thickness",
    "stroke": "mm, drive stroke",
    "ratio": ":1, drive travel / face travel (below 1 amplifies)",
    "tolerance": "% of the ratio",
    "min_web": "mm, min. flexure thickness",
    "max_force": "N, max. drive force",
    "max_drift": "% of face travel, max. rail drift",
    "max_input_drift": "% of external drive stroke, max. drive point lateral motion (0 skips)",
    "max_stress": "MPa, at most the spring steel yield strength",
    "min_cross": "× travel stiffness, min. cross stiffness ratio",
    "min_rotation": "N·m/rad, min. rotational stiffness (0 disables)",
    "min_z": "× travel stiffness, min. Z stiffness ratio",
    "max_tilt": "µrad, max. face tilt",
    "max_bow": "µm, max. face bow",
    "max_spread": "µm/N, max. loaded spread (0 disables)",
    "payload_n": "N, centre load toward the fixed face",
    "max_seat_rotation": "mrad, max. relative seat tilt (0 disables)",
    "max_seat_skew": "µm, max. seat gap variation (0 disables)",
    "stack_length": "mm, piezo stack length",
    "stack_width": "mm, piezo stack width",
    "stack_k": "N/mm, piezo stack stiffness",
    "preload": "N, piezo stack preload",
    "interfaces": "mm, optional drive contacts and keep-outs (see json_schema)",
}
# Stage result metric labels and units from static/stage.js.
_STAGE_METRICS = {
    "ratio": "Motion ratio (:1)",
    "stack_side": "Transverse seat motion (µm)",
    "seat_skew": "Seat gap variation (µm)",
    "input_mm": "Input displacement (mm)",
    "force": "Drive force (N)",
    "input_side_um": "Drive point lateral motion (µm)",
    "rotation": "Rotational stiffness (N·m/rad)",
    "cross": "Cross-axis stiffness ratio (×)",
    "z": "Out-of-plane stiffness ratio (×)",
    "drift": "Worst lateral drift (%)",
    "tilt": "Face tilt (µrad)",
    "bow": "Face bow (µm)",
    "spread": "Loaded travel spread (µm/N)",
    "stress": "Peak stress (MPa)",
    "travel_mm": "Mean face travel (mm)",
}
# Transmission names from static/stage.js.
_STAGE_FAMILIES = {
    "auto": "Automatic",
    "guide": "Direct guide",
    "single": "Single folded branch",
    "mirror": "Mirrored folded branches",
    "inclined": "Paired piezos",
    "transverse": "Transverse piezo",
    "cascade": "Cascaded levers",
    "double": "Four serial levers",
}
# Processes of POST /api/builder/validate; the builder starts on wire_edm.
_FREEFORM_PROCESSES = ("wire_edm", "fdm", "laser")
# Drawing data for the Moving stage workspace, not needed to read the checks.
_STAGE_BULK = ("path", "lines", "crank_paths", "seat_paths")
_STAGE_MESH_BULK = ("coarse", "fine_mesh", "combined")
# Freeform status words from _resolveValidationStatus() in static/builder.html.
_FREEFORM_WORDS = {
    "verified": ("pass", "Verified"),
    # Shown as info, never as a pass: the coupled audit did not clear.
    "precision": ("info", "Precision"),
    "placement-only": ("incomplete", "Placement only"),
    "invalid": ("fails", "Invalid"),
    "unchecked": ("incomplete", "Unchecked"),
}

BriefArg = Annotated[
    dict[str, Any],
    Field(description="Point design brief, the body of /api/studio/search. See describe_brief."),
]
SizeArg = Annotated[
    dict[str, Any],
    Field(
        description=(
            "A candidate size from search_point_design: thickness, depth, arm and coupler (mm)."
        )
    ),
]
StageArg = Annotated[
    dict[str, Any],
    Field(
        description=(
            "Moving stage settings, the body of /api/stage/search. Every key is optional. "
            "See describe_brief."
        )
    ),
]


def _checkout_or_bundled(name: str) -> Path:
    here = Path(__file__).resolve().parent
    bundled = here / "_docs" / name
    return bundled if bundled.is_file() else here.parents[1] / "docs" / name


def guide_text() -> str:
    return _checkout_or_bundled("guide.md").read_text(encoding="utf-8")


def model_limits_text() -> str:
    """The guide's Model limits section, verbatim."""
    match = re.search(r"^## Model limits\n.*?(?=^## |\Z)", guide_text(), re.M | re.S)
    if not match:
        raise ToolError("The user guide has no Model limits section.")
    return match.group(0).strip() + "\n"


def _envelope(tier: str, status: str, label: str, detail: str, **payload: Any) -> dict[str, Any]:
    return {
        "validation": {"tier": tier, "status": status, "label": label, "detail": detail},
        "caveat": CAVEAT,
        **payload,
    }


def _reference(**payload: Any) -> dict[str, Any]:
    return _envelope(
        "Reference",
        "info",
        "Reference information",
        "No design was evaluated.",
        **payload,
    )


def _studio_validation(candidate: dict[str, Any]) -> dict[str, str]:
    verified = bool(candidate.get("verified"))
    status = candidate.get("status", "incomplete")
    return {
        "tier": "Simulation" if verified else "Beam estimate",
        "status": status,
        "label": _STUDIO_LABELS.get(status, status),
        "detail": _STUDIO_DETAILS.get((status, verified), ""),
    }


def _studio_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in candidate.items() if k not in _STUDIO_BULK}
    out["size"] = {k: candidate.get(k) for k in ("thickness", "depth", "arm")}
    if candidate.get("coupler") is not None:
        out["size"]["coupler"] = candidate["coupler"]
    out["validation"] = _studio_validation(candidate)
    return out


def _indexer_verdict(report: dict[str, Any]) -> tuple[str, str]:
    """Mirror verdict() in static/force-indexer.js."""
    plate = report.get("plate")
    if not report.get("resolved"):
        return "incomplete", "Unresolved"
    if not report.get("passed"):
        return "fails", "Width miss" if report.get("width_check") else "Beam miss"
    if not plate:
        return "pass", "Beam only"
    if plate.get("pending"):
        return "incomplete", "Check widths"
    if plate.get("passed"):
        return "pass", "Meets both"
    return ("fails", "Plate miss") if plate.get("resolved") else ("incomplete", "No plate verdict")


def _failed_labels(failed: list[str]) -> list[str]:
    return [_STAGE_METRICS.get(key, key) for key in failed]


def _stage_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """Mirror statusBadge() in static/stage.js for one beam result."""
    out = {k: v for k, v in candidate.items() if k not in _STAGE_BULK}
    failed = candidate.get("failed", [])
    out["failed_labels"] = _failed_labels(failed)
    out["validation"] = {
        "tier": "Beam estimate",
        "status": "fails" if failed else "candidate",
        "label": "Outside limits" if failed else "Within beam limits",
        "detail": (
            "Limits exceeded for " + ", ".join(out["failed_labels"]).lower() + "."
            if failed
            else "Beam estimate from nine locations along the rail centerline."
        ),
    }
    return out


def _stage_plate(checked: dict[str, Any]) -> tuple[str, str, str]:
    """Mirror renderCrosscheck() and plateStatus() in static/stage.js."""
    failed = checked.get("failed", [])
    if not checked.get("converged"):
        return (
            "incomplete",
            "Plate cross-check incomplete",
            "The two meshes disagree beyond the refinement limits. "
            "Treat these values as provisional.",
        )
    if failed:
        return (
            "fails",
            "Plate estimate outside limits",
            "Limits exceeded for " + ", ".join(_failed_labels(failed)).lower() + ".",
        )
    return "pass", "Within available plate limits", ""


def _freeform_status(audit: dict[str, Any], precision: dict[str, Any] | None) -> tuple[str, str]:
    """Mirror _resolveValidationStatus() in static/builder.html: (status key, detail)."""
    badge = audit.get("badge")
    issues = audit.get("composition_issues") or []
    if badge == "placement-only":
        first = (" — " + issues[0]) if issues else ""
        return "placement-only", "Connect all anchors before validating." + first
    if precision and precision.get("ok") and badge in ("audit-failed", "failed"):
        ratio = precision.get("reduction_ratio")
        shown = (
            "—"
            if ratio is None
            else f"{ratio:.2f}:1 reduction"
            if ratio >= 1
            else f"{1 / ratio:.2f}× amplify"
        )
        if badge == "failed":
            caveats = (
                " Caveats (parameters outside validated bands): " + "; ".join(issues)
                if issues
                else ""
            )
            return "precision", (
                f"linear regime · {shown}. The composed mechanism is verified by the linear "
                "solve; some primitives are used outside their standalone validated bands — "
                "treat these as caveats, not a failure." + caveats
            )
        # The card's note does not name the audit's issues. A manufacturability gate
        # failure lands here too, so the issues are appended to keep it visible.
        unresolved = " Audit issues: " + "; ".join(issues) if issues else ""
        return "precision", (
            f"linear regime · nonlinear N/A at this stroke · {shown}. Coupled FE cannot "
            "converge at nm-scale strokes — this is expected for precision reducers. The "
            "linear solve confirmed the kinematic function." + unresolved
        )
    if badge == "failed":
        return "invalid", issues[0] if issues else "Check parameters and topology."
    if badge == "audit-valid":
        return "verified", audit.get("audit_tier") or "coupled FE"
    if badge == "audit-failed":
        stress = audit.get("max_sum_stress_mpa")
        if stress is None:
            stress = audit.get("max_combined_stress_mpa")
        ceiling = audit.get("stress_ceiling_mpa")
        reason = audit.get("coupled_failure_reason") or (
            f"stress {round(stress)} MPa exceeds yield ceiling {round(ceiling)} MPa"
            if stress is not None and ceiling is not None and stress > ceiling
            else "coupled FE solve did not converge or a gate failed"
        )
        return "invalid", reason
    return "unchecked", badge or "not yet validated"


async def _with_progress(ctx: Context, request: Any, waiting: str, running: str) -> Any:
    """Await a local request, reporting progress every 5 s until it returns."""
    task = asyncio.ensure_future(request)
    start = time.monotonic()
    try:
        await ctx.report_progress(0, None, waiting)
        while True:
            done, _ = await asyncio.wait({task}, timeout=5)
            if done:
                break
            elapsed = round(time.monotonic() - start)
            await ctx.report_progress(elapsed, None, running.format(elapsed=elapsed))
    finally:
        if not task.done():
            task.cancel()
    return task.result()


class Studio:
    """Calls the local routes in process."""

    def __init__(self, app: Any = None) -> None:
        if app is None:
            from flexure_designer_gen3.server import app
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://flexure-designer.local",
            timeout=None,
        )

    async def get(self, path: str) -> httpx.Response:
        return await self.post(path, None, method="GET")

    async def post(
        self, path: str, body: Any, *, rename: str | None = None, method: str = "POST"
    ) -> httpx.Response:
        try:
            if method == "GET":
                response = await self.client.get(path)
            else:
                response = await self.client.post(path, json=body)
        except Exception as exc:
            logger.exception("Local route %s failed", path)
            raise ToolError(
                f"The local server failed on {path} ({type(exc).__name__}). "
                "Details are in the server log on stderr."
            ) from exc
        if response.status_code >= 400:
            raise ToolError(_detail(response, rename))
        return response


def _detail(response: httpx.Response, rename: str | None) -> str:
    """Return the route's own message, naming fields as the tool arguments do."""
    try:
        detail = response.json().get("detail", response.text)
    except (ValueError, AttributeError):
        detail = response.text
    if isinstance(detail, list):  # FastAPI's body validation
        parts = []
        for error in detail:
            loc = [str(p) for p in error.get("loc", ()) if p != "body"]
            parts.append(f"{'.'.join(loc)}: {error.get('msg', '')}" if loc else error.get("msg"))
        detail = "; ".join(parts)
    detail = str(detail)
    if rename:
        detail = re.sub(r"^spec\b", rename, detail)
    return f"{detail} (HTTP {response.status_code})"


def _kinds() -> list[str]:
    from flexure_designer_gen3.builder.studio import Brief

    return list(typing.get_args(Brief.model_fields["kind"].annotation))


def _schema_fields(model: Any, units: dict[str, str] | None) -> list[dict[str, Any]]:
    schema = model.model_json_schema()
    required = set(schema.get("required", ()))
    fields = []
    for name, prop in schema["properties"].items():
        if units is not None:
            unit = units[name]
        else:
            unit = next((u for s, u in _SUFFIX_UNITS.items() if name.endswith(s)), "")
        entry = {"name": name, "unit": unit, "required": name in required}
        if "default" in prop:
            entry["default"] = prop["default"]
        # An optional number keeps its bounds in the numeric branch of anyOf.
        for branch in (prop, *prop.get("anyOf", ())):
            for key in _BOUNDS:
                if key in branch:
                    entry.setdefault(key, branch[key])
        options = prop.get("enum") or [c["const"] for c in prop.get("anyOf", ()) if "const" in c]
        if options:
            entry["options"] = options
        fields.append(entry)
    return fields


DesignIdArg = Annotated[str, Field(description="Design id from freeform_new.")]
RevisionArg = Annotated[
    int | None,
    Field(
        description=(
            "Optional. Refuse the edit unless the design is still at this revision "
            "(from the last result)."
        )
    ),
]
# Builder wording for the state of the last validation (describe() in freeform-project.js).
_VALIDATION_STATES = {
    "current": "Current geometry",
    "historical": "Historical · rerun validation",
    "none": "Awaiting validation",
}


class ComparisonDesign(pydantic.BaseModel):
    """A session revision and the intended process for this comparison."""

    model_config = pydantic.ConfigDict(extra="forbid", strict=True)
    design_id: DesignIdArg
    revision: int = Field(ge=1)
    process: Literal["wire_edm", "fdm", "laser"]


class FreeformDesigns:
    """Freeform designs created over MCP in this session, with their validation.

    A validation belongs to the geometry it checked, as in the builder: it stays
    current while geometry_key() is unchanged (a new name or group keeps it) and
    becomes historical with any edit of the geometry."""

    def __init__(self) -> None:
        self._designs: dict[str, dict[str, Any]] = {}
        self._serial = itertools.count(1)

    def new(self, composition: dict[str, Any], source: str) -> dict[str, Any]:
        design_id = f"freeform-{next(self._serial)}"
        design = {
            "id": design_id,
            "source": source,
            "revision": 1,
            "composition": composition,
            "validation": None,
        }
        self._designs[design_id] = design
        return design

    def get(self, design_id: str, revision: int | None = None) -> dict[str, Any]:
        design = self._designs.get(design_id)
        if design is None:
            known = ", ".join(self._designs) or "none yet"
            raise ToolError(f"No design {design_id!r} in this session. Designs: {known}.")
        if revision is not None and revision != design["revision"]:
            raise ToolError(
                f"{design_id} is at revision {design['revision']}, not {revision}. "
                "Read it again with freeform_get before editing."
            )
        return design

    def commit(self, design: dict[str, Any], composition: dict[str, Any]) -> None:
        if composition == design["composition"]:
            raise ToolError("The edit changes nothing.")
        design["composition"] = composition
        design["revision"] += 1

    def summary(self) -> list[dict[str, Any]]:
        return [
            {
                "design_id": d["id"],
                "revision": d["revision"],
                "label": d["composition"]["label"],
                "modules": len(d["composition"]["modules"]),
                "builder_validation": _validation_state(d)["state"],
            }
            for d in self._designs.values()
        ]


def _validation_state(design: dict[str, Any]) -> dict[str, Any]:
    from flexure_designer_gen3.freeform_edit import geometry_key

    record = design["validation"]
    if record is None:
        return {
            "state": _VALIDATION_STATES["none"],
            "current": False,
            "verified": False,
            "last": None,
        }
    current = record["geometry_key"] == geometry_key(design["composition"])
    return {
        "state": _VALIDATION_STATES["current" if current else "historical"],
        "current": current,
        # Only a Verified result of the current geometry counts. Precision is never
        # a pass, and an edit of the geometry withdraws it.
        "verified": current and record["status"] == "pass",
        # The last result, which may describe an earlier geometry.
        "last": {k: record[k] for k in ("revision", "process", "label", "status")},
    }


def _design_result(design: dict[str, Any], **payload: Any) -> dict[str, Any]:
    """A design with its current Validation card, as the builder would show it."""
    state = _validation_state(design)
    record = design["validation"]
    if state["current"]:
        tier, status, label, detail = (
            record["tier"],
            record["status"],
            record["label"],
            record["detail"],
        )
    else:
        status, label = _FREEFORM_WORDS["unchecked"]
        tier = "Coupled beam audit"
        detail = (
            f"{state['state']}. Run validate_freeform with design_id={design['id']} "
            "to check this geometry."
        )
    return _envelope(
        tier,
        status,
        label,
        detail,
        design_id=design["id"],
        revision=design["revision"],
        builder_validation=state,
        **payload,
        composition=design["composition"],
    )


def _freeform_modules(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The builder catalog (GET /api/builder/catalog), without the evidence text."""
    return [
        {
            "module_id": e["id"],
            "name": e["display_name"],
            "connector": e["is_connector"],
            "parameters": [
                {k: p[k] for k in ("name", "units", "default", "min", "max", "validated_band")}
                for p in e["parameters"]
            ],
            "ports": [
                {"id": p["id"], "role": p["role"], "groundable": p["groundable"]}
                for p in e["ports"]
            ],
            "caveat": e["caveat_message"],
        }
        for e in catalog
    ]


def build_server(studio: Studio | None = None) -> MCPServer:
    """Create the MCP server. Tests pass a Studio bound to their own app."""
    local = studio or Studio()
    designs = FreeformDesigns()
    server = MCPServer(
        name="flexure-designer",
        title="Flexure Designer",
        version=__version__,
        log_level="WARNING",
        instructions=(
            "Design planar flexures with the local Flexure Designer solver. "
            "Call describe_brief before writing a brief. Point design: search_point_design, "
            "then verify_point_design on a candidate size (about a minute), then export_plate "
            "with the same brief and size. Export works only after that exact design passed "
            "verification in this session. Moving stage: moving_stage_plan, "
            "moving_stage_search, then moving_stage_check with the same settings and a "
            "candidate id. Freeform: validate_freeform on a composition (freeform_example "
            "gives working ones). To build or change a Freeform design, freeform_new starts "
            "one (from an example, a composition or an empty plate), then "
            "freeform_add_module, freeform_update_module, freeform_remove_module, "
            "freeform_connect and freeform_disconnect edit it, and validate_freeform with "
            "its design_id checks it. Any geometry edit makes an earlier validation "
            "historical. Use freeform_compare to rank current revisions against one beam brief. "
            "Use freeform_force_curve or freeform_bistable_states with the "
            "design id and revision for a "
            "read-only beam trace. A trace does not validate the design. "
            "Report the validation tier and the caveat with "
            "every result, and read model_limits before recommending a design. " + CAVEAT
        ),
    )

    # The SDK turns unexpected keywords into internal errors before a typed
    # handler runs. Advertise only supported keys and reject typos explicitly.
    prompt_fields = {
        "widths_mm": "Comma-separated blade widths in mm.",
        "budget": "Optional number of widths to request.",
        "max_force_n": "Maximum input force in newtons.",
        "max_stress_mpa": "Maximum stress in MPa.",
    }

    def explore_parallel_guide_prompt(**arguments: str) -> str:
        unknown = arguments.keys() - prompt_fields.keys()
        if unknown:
            raise MCPError(
                INVALID_PARAMS,
                f"Unknown prompt argument(s): {', '.join(sorted(unknown))}. "
                f"Use {', '.join(prompt_fields)}.",
            )
        return explore_parallel_guide(**arguments)

    server.add_prompt(
        Prompt(
            name="explore_parallel_guide",
            title="Explore parallel guide widths",
            description=explore_parallel_guide.__doc__ or "",
            arguments=[
                ServerPromptArgument(name=name, description=description)
                for name, description in prompt_fields.items()
            ],
            fn=explore_parallel_guide_prompt,
            context_kwarg=None,
        )
    )

    @server.tool(title="List design families")
    async def list_families() -> dict[str, Any]:
        """List the Point design kinds, materials and processes, and the indexer families."""
        from flexure_designer_gen3.builder import indexer
        from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
        from flexure_designer_gen3.builder.materials import MATERIALS
        from flexure_designer_gen3.builder.stage_layout import STEEL, StageSpec
        from flexure_designer_gen3.builder.studio import PROCESS_NAMES, Targets

        materials = typing.get_args(Targets.model_fields["material_id"].annotation)
        return _reference(
            point_design={
                "kinds": _kinds(),
                "families": {
                    "guide": "Two blade roots and a folded parallelogram, 1:1 motion.",
                    "reducer": "Two pivots and a vertical coupler, ratio above 1:1.",
                    "auto": "Four interface points. Ratio 1 makes a guide, above 1 a reducer.",
                },
                "materials": {
                    m: {
                        "E_mpa": MATERIALS[m].E_mpa,
                        "yield_mpa": MATERIALS[m].yield_mpa,
                        # Grade, condition, thickness and per-property sources (#22).
                        "entry": MATERIALS[m].to_dict(),
                    }
                    for m in materials
                },
                "processes": {
                    p: {"name": name, "minimum_web_mm": _PROCESS_FLOOR_MM[p]}
                    for p, name in PROCESS_NAMES.items()
                },
                "tools": ["search_point_design", "verify_point_design", "export_plate"],
            },
            indexer={
                "families": {
                    f: _INDEXER_NAMES.get(f, f)
                    for f in typing.get_args(indexer.Request.model_fields["family"].annotation)
                },
                "tools": ["check_indexer"],
            },
            moving_stage={
                "families": {
                    f: _STAGE_FAMILIES.get(f, f)
                    for f in typing.get_args(StageSpec.model_fields["family"].annotation)
                },
                "material": {
                    "id": "spring_steel",
                    "E_mpa": STEEL.E_mpa,
                    "yield_mpa": STEEL.yield_mpa,
                },
                "tools": ["moving_stage_plan", "moving_stage_search", "moving_stage_check"],
            },
            freeform={
                "processes": list(_FREEFORM_PROCESSES),
                "tools": [
                    "freeform_example",
                    "freeform_new",
                    "freeform_get",
                    "freeform_compare",
                    "freeform_force_curve",
                    "freeform_bistable_states",
                    "freeform_add_module",
                    "freeform_update_module",
                    "freeform_remove_module",
                    "freeform_connect",
                    "freeform_disconnect",
                    "validate_freeform",
                ],
            },
        )

    @server.tool(title="Describe the brief fields")
    async def describe_brief() -> dict[str, Any]:
        """Fields, units, limits and defaults of the Point design brief, size, indexer,
        Moving stage settings and Freeform modules."""
        from flexure_designer_gen3.builder import indexer
        from flexure_designer_gen3.builder.stage_layout import StageSpec
        from flexure_designer_gen3.builder.studio import Brief, Size

        return _reference(
            point_design={
                "brief": _schema_fields(Brief, POINT_UNITS),
                "size": _schema_fields(Size, SIZE_UNITS),
                "rules": [
                    "Unknown or misspelt keys are rejected and the message names the field.",
                    "kind auto needs points and no layout dimensions (x, y, span, reach, "
                    "length). kind guide or reducer needs those dimensions and no points.",
                    "A guide needs ratio 1, a reducer a ratio above 1.",
                    "With stock_depth_mm set, the size depth must equal it.",
                    'Numbers are strict: send 3 or 3.0, not "3".',
                ],
                "example": "examples/guide-6061-laser.flexure.json holds a brief in spec "
                "and a size in size.",
            },
            indexer={
                "family": list(_INDEXER_NAMES),
                "brief": _schema_fields(indexer.Brief, None),
                "geometry": _schema_fields(indexer.Cell, None),
                "rules": ["Omit geometry to let the study size the leaves from the brief."],
            },
            moving_stage={
                "settings": _schema_fields(StageSpec, STAGE_UNITS),
                "rules": [
                    "Every setting is optional. {} is the app's default 15:1 folded reducer.",
                    "Unknown or misspelt keys are rejected and the message names the field.",
                    "A candidate id is valid only with the exact settings of the search that "
                    "returned it, in this session. Otherwise the check asks to regenerate "
                    "the stage (409).",
                    "Piezo fields (stack_*, preload, max_seat_*) apply with drive piezo.",
                    'Numbers are strict: send 3 or 3.0, not "3".',
                ],
            },
            freeform={
                "modules": _freeform_modules(
                    (await local.get("/api/builder/catalog")).json()["modules"]
                ),
                "rules": [
                    "Lengths in mm, angles in degrees, positions from the plate's lower-left "
                    "corner. rotation_deg turns a module counterclockwise about its origin.",
                    "Ports are '<instance_id>.<port_id>'. Anchors are named by their id.",
                    "Two ends are joined when they meet within 0.05 mm, as in the builder. "
                    "freeform_connect moves one module so that they meet exactly.",
                    "A value outside a parameter's range is accepted, as in the builder, "
                    "and reported in notes. validated_band is the range with module evidence.",
                    "Add anchors (mount, input, output) through the composition given to "
                    "freeform_new. Validation needs all anchors connected.",
                ],
            },
            json_schema={
                "point_design_brief": Brief.model_json_schema(),
                "moving_stage_settings": StageSpec.model_json_schema(),
            },
        )

    @server.tool(title="Search point design sizes")
    async def search_point_design(brief: BriefArg) -> dict[str, Any]:
        """Search sizes for a Point design brief (POST /api/studio/search).

        Returns up to four candidates with beam estimates. None is verified yet."""
        result = (await local.post("/api/studio/search", brief, rename="brief")).json()
        candidates = [_studio_candidate(c) for c in result["candidates"]]
        best = candidates[0]["validation"] if candidates else _studio_validation({})
        return _envelope(
            "Beam estimate",
            best["status"],
            best["label"],
            "Best candidate. " + best["detail"] + " Run verify_point_design before export.",
            tried=result["tried"],
            candidates=candidates,
            omitted=list(_STUDIO_BULK),
        )

    @server.tool(title="Verify a point design")
    async def verify_point_design(brief: BriefArg, size: SizeArg, ctx: Context) -> dict[str, Any]:
        """Plate and nonlinear beam verification of one size (POST /api/studio/verify).

        Allow about a minute. Progress is reported while the local solver runs."""
        body = {**size, "spec": brief}
        response = await _with_progress(
            ctx,
            local.post("/api/studio/verify", body, rename="brief"),
            "Waiting for the local solver.",
            "Verifying: {elapsed} s elapsed. Allow about a minute.",
        )
        candidate = _studio_candidate(response.json())
        v = candidate["validation"]
        return _envelope(
            v["tier"],
            v["status"],
            v["label"],
            v["detail"],
            export_allowed=v["status"] == "pass",
            design=candidate,
            omitted=list(_STUDIO_BULK),
        )

    @server.tool(title="Export the verified plate")
    async def export_plate(
        brief: BriefArg,
        size: SizeArg,
        format: Literal["svg", "dxf"],
        path: Annotated[
            str | None,
            Field(description="File to write. Defaults to the app's file name in the cwd."),
        ] = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Write the cut outline in millimetres (POST /api/studio/export/{svg,dxf}).

        Only a design that passed verify_point_design with the exact same brief and
        size in this session can be exported. Otherwise the route refuses (409)."""
        body = {**size, "spec": brief}
        response = await local.post(f"/api/studio/export/{format}", body, rename="brief")
        match = re.search(r'filename="([^"]+)"', response.headers.get("content-disposition", ""))
        target = Path(path or (match.group(1) if match else f"flexure.{format}")).expanduser()
        target = target.resolve()
        if target.suffix.lower() != "." + format:
            raise ToolError(f"Use a .{format} file name for {format} export.")
        if not target.parent.is_dir():
            raise ToolError(f"The folder {target.parent} does not exist.")
        if target.exists() and not overwrite:
            raise ToolError(f"{target} exists. Pass overwrite=true to replace it.")
        target.write_bytes(response.content)
        return _envelope(
            "Simulation",
            "pass",
            _STUDIO_LABELS["pass"],
            "Exported the exact plate that passed verification. "
            "The outline has no kerf compensation.",
            path=str(target),
            format=format,
            units="mm",
            bytes=len(response.content),
        )

    @server.tool(title="Check a Force & travel indexer")
    async def check_indexer(
        family: Annotated[str, Field(description="Indexer family, see list_families.")] = "wave",
        brief: Annotated[
            dict[str, Any] | None, Field(description="Indexer brief, see describe_brief.")
        ] = None,
        geometry: Annotated[
            dict[str, Any] | None, Field(description="Optional fixed leaf geometry.")
        ] = None,
    ) -> dict[str, Any]:
        """Beam check of a one-piece indexer (POST /api/builder/indexer).

        The plate check on two meshes runs in the Force & travel workspace."""
        body: dict[str, Any] = {"family": family}
        if brief is not None:
            body["brief"] = brief
        if geometry is not None:
            body["geometry"] = geometry
        report = (await local.post("/api/builder/indexer", body)).json()
        status, label = _indexer_verdict(report)
        if report.get("issues"):
            detail = " ".join(report["issues"])
        elif report.get("plate"):
            detail = report["plate"].get("reason", "")
        else:
            # Wording from static/force-indexer.js.
            detail = (
                "The beam checks pass. Run the independent plate check before reviewing "
                "the drawing."
                if status == "pass"
                else ""
            )
        return _envelope(
            "Beam + recorded plate" if report.get("plate") else "Beam check",
            status,
            label,
            detail,
            report={k: v for k, v in report.items() if k not in _INDEXER_BULK},
            omitted=list(_INDEXER_BULK),
        )

    @server.tool(title="Plan a moving stage")
    async def moving_stage_plan(spec: StageArg) -> dict[str, Any]:
        """Mechanism families eligible for Moving stage settings (POST /api/stage/plan).

        Runs no numerical search."""
        result = (await local.post("/api/stage/plan", spec)).json()
        return _reference(
            families={f: _STAGE_FAMILIES.get(f, f) for f in result["families"]},
            **({"interfaces": result["interfaces"]} if "interfaces" in result else {}),
        )

    @server.tool(title="Search moving stage layouts")
    async def moving_stage_search(spec: StageArg, ctx: Context) -> dict[str, Any]:
        """Generate and rank Moving stage layouts (POST /api/stage/search).

        Returns beam estimates. Each candidate id works with moving_stage_check and the
        same settings until they change."""
        response = await _with_progress(
            ctx,
            local.post("/api/stage/search", spec),
            "Waiting for the local solver.",
            "Evaluating stage layouts: {elapsed} s elapsed.",
        )
        result = response.json()
        candidates = [_stage_candidate(c) for c in result["candidates"]]
        if candidates:
            best = candidates[0]["validation"]
            status, label, detail = best["status"], best["label"], "Highest ranked. "
            detail += best["detail"] + " Run moving_stage_check for the plate cross-check."
        else:
            # Wording from static/stage.js.
            status, label = "incomplete", "No layout"
            detail = "No stage layout fit these settings."
        return _envelope(
            "Beam estimate",
            status,
            label,
            detail,
            tried=result["tried"],
            evaluated=result["evaluated"],
            evolution=result.get("evolution"),
            notes=result["notes"],
            candidates=candidates,
            omitted=list(_STAGE_BULK),
        )

    @server.tool(title="Check a moving stage on the plate")
    async def moving_stage_check(
        spec: StageArg,
        id: Annotated[str, Field(description="Candidate id from moving_stage_search.")],
        ctx: Context,
    ) -> dict[str, Any]:
        """Plate cross-check of one stage layout on two meshes (POST /api/stage/check).

        Use the exact settings of the search that returned the id."""
        response = await _with_progress(
            ctx,
            local.post("/api/stage/check", {"spec": spec, "id": id}),
            "Waiting for the local solver.",
            "Running plate model: {elapsed} s elapsed.",
        )
        checked = response.json()
        status, label, detail = _stage_plate(checked)
        plate = checked.get("plate")
        omitted = []
        if plate and isinstance(plate.get("convergence"), dict):
            convergence = plate["convergence"]
            plate["convergence"] = {
                k: v for k, v in convergence.items() if k not in _STAGE_MESH_BULK
            }
            omitted = [f"plate.convergence.{k}" for k in _STAGE_MESH_BULK if k in convergence]
        return _envelope(
            "Plate cross-check",
            status,
            label,
            detail,
            failed_labels=_failed_labels(checked.get("failed", [])),
            check=checked,
            omitted=omitted,
        )

    @server.tool(title="Freeform example compositions")
    async def freeform_example(
        example_id: Annotated[
            str | None,
            Field(description="Example id. Omit to list the examples."),
        ] = None,
    ) -> dict[str, Any]:
        """Working Freeform compositions (GET /api/builder/examples).

        Without an id, lists them. With an id, returns the composition for
        validate_freeform."""
        if example_id is None:
            return _reference(**(await local.get("/api/builder/examples")).json())
        path = "/api/builder/examples/" + quote(example_id, safe="")
        return _reference(composition=(await local.get(path)).json())

    @server.tool(title="Validate a Freeform composition")
    async def validate_freeform(
        composition: Annotated[
            dict[str, Any] | None,
            Field(description="Freeform composition, the builder's saved composition JSON."),
        ] = None,
        process: Annotated[
            Literal["wire_edm", "fdm", "laser"],
            Field(description="Manufacturing process for the manufacturability gate."),
        ] = "wire_edm",
        design_id: Annotated[
            str | None,
            Field(description="Validate a design from freeform_new instead of a composition."),
        ] = None,
    ) -> dict[str, Any]:
        """The builder's Validate step: coupled beam audit, linear precision solve and
        buckling margin (POST /api/builder/validate, /precision, /buckling).

        The status word is the builder's Validation card word. With design_id the
        result is kept with that design until its geometry changes."""
        from flexure_designer_gen3.freeform_edit import geometry_key

        if (composition is None) == (design_id is None):
            raise ToolError("Give either a composition or a design_id.")
        design = None
        if design_id is not None:
            design = designs.get(design_id)
            composition = design["composition"]
            key, revision = geometry_key(composition), design["revision"]
        result = await _validate(composition, process)
        if design is None:
            return result
        v = result["validation"]
        # Keep the result only if the geometry it checked is still the design's.
        if geometry_key(design["composition"]) == key:
            design["validation"] = {"geometry_key": key, "revision": revision, "process": process}
            design["validation"].update(v)
        return {
            **result,
            "design_id": design["id"],
            "revision": revision,
            "builder_validation": _validation_state(design),
        }

    async def _validate(composition: dict[str, Any], process: str) -> dict[str, Any]:
        audit = (await local.post(f"/api/builder/validate?process={process}", composition)).json()
        # runValidate() in the builder treats a failed precision or buckling request
        # as absent. Both routes return {ok: false, note} on a solver error.
        precision = buckling = None
        with suppress(ToolError):
            precision = (await local.post("/api/builder/precision", composition)).json()
        with suppress(ToolError):
            buckling = (await local.post("/api/builder/buckling", composition)).json()
        key, detail = _freeform_status(audit, precision)
        status, label = _FREEFORM_WORDS[key]
        return _envelope(
            "Linear precision" if key == "precision" else "Coupled beam audit",
            status,
            label,
            detail,
            process=process,
            audit=audit,
            precision=precision,
            buckling=buckling,
        )

    def _edit(
        design_id: str, revision: int | None, edit: Any, focus: str | None = None
    ) -> dict[str, Any]:
        """Apply edit(composition) -> (composition, info) to a design."""
        from flexure_designer_gen3 import freeform_edit as ff

        design = designs.get(design_id, revision)
        before = ff.joins(design["composition"])
        try:
            composition, info = edit(design["composition"])
        except ff.EditError as exc:
            raise ToolError(str(exc)) from None
        except Exception as exc:
            logger.exception("Freeform edit failed")
            raise ToolError(
                f"The edit failed ({type(exc).__name__}). Details are in the server log on stderr."
            ) from exc
        designs.commit(design, composition)
        after = ff.joins(composition)
        focus = info.pop("focus", focus)
        if focus is not None:
            info["ports"] = ff.module_ports(composition, focus)
        return _design_result(
            design,
            joins_added=sorted(map(list, after - before)),
            joins_removed=sorted(map(list, before - after)),
            **info,
        )

    @server.tool(title="Start a Freeform design")
    async def freeform_new(
        example_id: Annotated[
            str | None, Field(description="Start from this example (see freeform_example).")
        ] = None,
        composition: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "Start from this composition, for example a builder JSON file. "
                    "Use it to set anchors."
                )
            ),
        ] = None,
        width_mm: Annotated[
            float | None, Field(description="Empty plate width (mm).", gt=0)
        ] = None,
        height_mm: Annotated[
            float | None, Field(description="Empty plate height (mm).", gt=0)
        ] = None,
        label: Annotated[str | None, Field(description="Design name.")] = None,
    ) -> dict[str, Any]:
        """Start an editable Freeform design in this session.

        Give one of example_id, composition, or width_mm and height_mm for an empty
        plate. Returns its design_id and the composition in the builder's file format.
        Not yet validated."""
        from flexure_designer_gen3 import freeform_edit as ff

        sources = [example_id is not None, composition is not None, width_mm is not None]
        if sum(sources) != 1 or (width_mm is None) != (height_mm is None):
            raise ToolError("Give one of example_id, composition, or width_mm with height_mm.")
        if example_id is not None:
            path = "/api/builder/examples/" + quote(example_id, safe="")
            data, source = (await local.get(path)).json(), f"example {example_id}"
        elif composition is not None:
            data, source = composition, "composition"
        else:
            data = {"envelope": {"width_mm": width_mm, "height_mm": height_mm}}
            source = "empty plate"
        if label is not None:
            data = {**data, "label": label}
        try:
            data = ff.canonical(data)
        except ff.EditError as exc:
            raise ToolError(str(exc)) from None
        return _design_result(designs.new(data, source), source=source)

    @server.tool(title="Read a Freeform design")
    async def freeform_get(
        design_id: Annotated[
            str | None, Field(description="Design id. Omit to list this session's designs.")
        ] = None,
    ) -> dict[str, Any]:
        """A design's composition (builder file format), revision, port positions and
        validation state. Without an id, lists the designs."""
        from flexure_designer_gen3 import freeform_edit as ff

        if design_id is None:
            return _reference(designs=designs.summary())
        design = designs.get(design_id)
        composition = design["composition"]
        return _design_result(
            design,
            source=design["source"],
            ports={
                m["instance_id"]: ff.module_ports(composition, m["instance_id"])
                for m in composition["modules"]
            },
            anchors={a["id"]: [a["x_mm"], a["y_mm"]] for a in composition["anchors"]},
            joins=sorted(map(list, ff.joins(composition))),
        )

    get_revision = designs.get

    @server.tool(
        title="Compare Freeform revisions against one brief",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def freeform_compare(
        brief: BeamBrief,
        designs: Annotated[list[ComparisonDesign], Field(min_length=2, max_length=8)],
        objective: Literal["force", "stress", "drift", "footprint"] = "force",
    ) -> dict[str, Any]:
        """Compare distinct current session designs with a shared linear beam brief.
        Ratio is input travel / output travel. Drift and max_drift are percent of output
        travel. Tilt is in µrad, max_rotation_deg in degrees. Travel is in mm, input_side_um
        in µm, force in N, stress in MPa, footprint area in mm² and k_* in N/mm.
        Supply each intended process explicitly.
        Inspect flags, unresolved rows and failed limits before using the ranking.
        No validation changes or export authorization."""
        if len({item.design_id for item in designs}) != len(designs):
            raise ToolError("Choose distinct design IDs for comparison.")
        rows = []
        for item in designs:
            saved = get_revision(item.design_id, item.revision)
            rows.append(
                {
                    "label": item.design_id,
                    "revision": str(item.revision),
                    "composition": saved["composition"],
                    "process": item.process,
                }
            )
        body = {"brief": brief.model_dump(mode="json"), "designs": rows, "objective": objective}
        comparison = (await local.post("/api/builder/brief-compare", body)).json()
        # A concurrent edit can supersede a revision while the solver runs.
        for item in designs:
            get_revision(item.design_id, item.revision)
        detail = comparison["ranking_note"]
        if comparison["ranking"] is not None and all(
            row["metrics"]["failed"] for row in comparison["designs"]
        ):
            detail += " No design meets all limits."
        return _envelope(
            "Beam estimate",
            "info" if comparison["ranking"] is not None else "incomplete",
            "Freeform comparison",
            detail + " No plate verification.",
            comparison=comparison,
        )

    @server.tool(
        title="Trace Freeform force and displacement",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def freeform_force_curve(
        design_id: DesignIdArg,
        revision: Annotated[
            int, Field(strict=True, ge=1, description="Revision from freeform_get.")
        ],
        direction: Annotated[
            int, Field(strict=True, description="Drive sense, +1 or -1.")
        ] | None = None,
        stroke_mm: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] | None = None,
        n_points: Annotated[int, Field(strict=True, ge=2, le=400)] = 40,
        target: ForceTarget | None = None,
    ) -> dict[str, Any]:
        """Trace a saved revision without editing or validating it. Returns beam samples in
        mm and N, stop and step checks, and an optional target score. Defaults to the
        declared stroke and target direction (otherwise +1). Inspect trace.ok, ended,
        step_check and notes before interpreting any samples. No export authorization."""
        design = designs.get(design_id, revision)
        body = {"composition": design["composition"], "n_points": n_points}
        if direction is not None:
            if direction not in (-1, 1):
                raise ToolError("direction must be +1 or -1.")
            body["direction"] = direction
        if stroke_mm is not None:
            body["stroke_mm"] = stroke_mm
        if target is not None:
            body["target"] = target.model_dump(mode="json")
        trace = (await local.post("/api/builder/force_curve", body)).json()
        complete = trace.get("ok") and trace.get("reached_stroke")
        return _envelope(
            "Beam estimate",
            "info" if complete else "incomplete",
            "Force trace" if complete else "Incomplete force trace",
            trace.get("reason") or "Inspect the stop reason and step check. No plate verification.",
            design_id=design_id,
            revision=revision,
            trace=trace,
        )

    @server.tool(
        title="Check Freeform toggle equilibria",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def freeform_bistable_states(
        design_id: DesignIdArg,
        revision: Annotated[
            int, Field(strict=True, ge=1, description="Revision from freeform_get.")
        ],
        max_arc_steps: Annotated[int, Field(strict=True, ge=20, le=2000)] = 240,
    ) -> dict[str, Any]:
        """Trace toward -Y regardless of the declared input axis. Rotate the toggle first
        if it snaps another way. Compare max_path_stress_mpa with path_stress_limit_mpa
        even for locally stable positions. Returns shapes in mm and a
        force curve in mm and N. Read states.metrics.bistable_result, second_state_stability
        and states.note. A snapped shape alone does not establish stability. A finite trace
        can miss other equilibria. Does not edit, validate or authorize export."""
        design = designs.get(design_id, revision)
        path = f"/api/builder/bistable_states?max_arc_steps={max_arc_steps}"
        states = (await local.post(path, design["composition"])).json()
        metrics = states["metrics"]
        verdict = metrics["bistable_result"]
        detail = "Drive is fixed toward -Y regardless of the declared input axis. "
        detail += states["note"] if verdict != "bistable" else "Local in-plane beam stability only."
        peak, limit = metrics.get("max_path_stress_mpa"), metrics.get("path_stress_limit_mpa")
        if peak is None or limit is None:
            detail += " Path stress comparison unavailable."
        elif peak > limit:
            detail += f" Peak path stress {peak:.6g} MPa exceeds the {limit:.6g} MPa limit."
        labels = {
            "bistable": "Locally stable second equilibrium",
            "not_found_within_limits": "No stable second equilibrium found within trace limits",
        }
        return _envelope(
            "Beam estimate",
            "info" if verdict in labels else "incomplete",
            labels.get(verdict, "Unresolved toggle stability"),
            detail,
            design_id=design_id,
            revision=revision,
            states=states,
        )

    @server.tool(title="Add a Freeform module")
    async def freeform_add_module(
        design_id: DesignIdArg,
        module_id: Annotated[str, Field(description="Catalog module, see describe_brief.")],
        x_mm: Annotated[float, Field(description="Module origin x (mm).")],
        y_mm: Annotated[float, Field(description="Module origin y (mm).")],
        rotation_deg: Annotated[float, Field(description="Counterclockwise (°).")] = 0.0,
        parameters: Annotated[
            dict[str, Any] | None,
            Field(description="Parameters to change from the catalog defaults."),
        ] = None,
        instance_id: Annotated[
            str | None, Field(description="New instance id. Defaults to <module_id>_<n>.")
        ] = None,
        mirror_x: bool = False,
        sign_flip: bool = False,
        label: str | None = None,
        revision: RevisionArg = None,
    ) -> dict[str, Any]:
        """Place a catalog module with its default parameters, as the builder palette
        does. Returns its ports with world positions (mm)."""
        from flexure_designer_gen3 import freeform_edit as ff

        def edit(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            out, new_id, notes = ff.add_module(
                data,
                module_id,
                x_mm,
                y_mm,
                rotation_deg=rotation_deg,
                parameters=parameters,
                instance_id=instance_id,
                mirror_x=mirror_x,
                sign_flip=sign_flip,
                label=label,
            )
            return out, {"instance_id": new_id, "notes": notes, "focus": new_id}

        return _edit(design_id, revision, edit)

    @server.tool(title="Change a Freeform module")
    async def freeform_update_module(
        design_id: DesignIdArg,
        instance_id: Annotated[str, Field(description="Module instance id.")],
        x_mm: Annotated[float | None, Field(description="New origin x (mm).")] = None,
        y_mm: Annotated[float | None, Field(description="New origin y (mm).")] = None,
        rotation_deg: Annotated[float | None, Field(description="New rotation (°).")] = None,
        parameters: Annotated[
            dict[str, Any] | None,
            Field(description="Parameters to change. Others keep their values."),
        ] = None,
        mirror_x: bool | None = None,
        sign_flip: bool | None = None,
        label: Annotated[
            str | None, Field(description="New name. An empty string clears it.")
        ] = None,
        revision: RevisionArg = None,
    ) -> dict[str, Any]:
        """Move, rotate, mirror, rename or change parameters of one module.

        Moving a module can break joins; the result lists joins_removed."""
        from flexure_designer_gen3 import freeform_edit as ff

        changes: dict[str, Any] = {
            k: v
            for k, v in {
                "x_mm": x_mm,
                "y_mm": y_mm,
                "rotation_deg": rotation_deg,
                "parameters": parameters,
                "mirror_x": mirror_x,
                "sign_flip": sign_flip,
            }.items()
            if v is not None
        }
        if label is not None:
            changes["label"] = label or None
        if not changes:
            raise ToolError("Give at least one field to change.")

        def edit(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            out, notes = ff.update_module(data, instance_id, changes)
            return out, {"notes": notes}

        return _edit(design_id, revision, edit, focus=instance_id)

    @server.tool(title="Remove a Freeform module")
    async def freeform_remove_module(
        design_id: DesignIdArg,
        instance_id: Annotated[str, Field(description="Module instance id.")],
        revision: RevisionArg = None,
    ) -> dict[str, Any]:
        """Remove a module with its connection records and group memberships, as the
        builder does."""
        from flexure_designer_gen3 import freeform_edit as ff

        return _edit(
            design_id,
            revision,
            lambda data: (ff.remove_module(data, instance_id), {"removed": instance_id}),
        )

    @server.tool(title="Connect Freeform ends")
    async def freeform_connect(
        design_id: DesignIdArg,
        from_endpoint: Annotated[
            str, Field(description="A port '<instance_id>.<port_id>' or an anchor id.")
        ],
        to_endpoint: Annotated[
            str, Field(description="A port '<instance_id>.<port_id>' or an anchor id.")
        ],
        move: Annotated[
            Literal["to", "from", "none"],
            Field(
                description=(
                    "to: move the module of to_endpoint onto from_endpoint. from: the "
                    "reverse. none: move nothing; the ends must already meet."
                )
            ),
        ] = "to",
        record: Annotated[
            bool,
            Field(
                description=(
                    "Also store a connection record. The audit follows records from "
                    "from_endpoint's module to to_endpoint's module."
                )
            ),
        ] = False,
        via_connector_instance: Annotated[
            str | None, Field(description="Connector module that bridges the two ends.")
        ] = None,
        revision: RevisionArg = None,
    ) -> dict[str, Any]:
        """Join two ends so that they meet exactly, as the builder's snap does.

        Translates one module; its rotation is kept. Anchors never move."""
        from flexure_designer_gen3 import freeform_edit as ff

        def edit(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            out, info = ff.connect(
                data,
                from_endpoint,
                to_endpoint,
                move=move,
                record=record,
                via_connector_instance=via_connector_instance,
            )
            if info["moved"]:
                info["focus"] = info["moved"]["instance_id"]
            return out, info

        return _edit(design_id, revision, edit)

    @server.tool(title="Disconnect Freeform ends")
    async def freeform_disconnect(
        design_id: DesignIdArg,
        from_endpoint: Annotated[str, Field(description="One end of the record.")],
        to_endpoint: Annotated[str, Field(description="The other end.")],
        revision: RevisionArg = None,
    ) -> dict[str, Any]:
        """Remove the connection record between two ends. Ends that meet stay joined
        until a module moves."""
        from flexure_designer_gen3 import freeform_edit as ff

        return _edit(
            design_id,
            revision,
            lambda data: (ff.disconnect(data, from_endpoint, to_endpoint), {}),
        )

    @server.tool(title="Model limits")
    async def model_limits() -> dict[str, Any]:
        """The Model limits section of the user guide. State these caveats with results."""
        return _reference(model_limits=model_limits_text(), evidence="docs/validation.md")

    @server.resource(
        "flexure://docs/guide",
        name="guide",
        title="Flexure Designer user guide",
        mime_type="text/markdown",
    )
    def guide() -> str:
        return guide_text()

    @server.resource(
        "flexure://docs/model-limits",
        name="model-limits",
        title="Model limits",
        mime_type="text/markdown",
    )
    def limits() -> str:
        return model_limits_text()

    return server


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    build_server().run("stdio")
    return 0


__all__ = ["CAVEAT", "Studio", "build_server", "main"]
