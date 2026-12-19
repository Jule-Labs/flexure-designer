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
import logging
import re
import time
import typing
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from flexure_designer_gen3 import __version__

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

    async def post(self, path: str, body: Any, *, rename: str | None = None) -> httpx.Response:
        try:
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
        for key in ("default", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
            if key in prop:
                entry[key] = prop[key]
        options = prop.get("enum") or [c["const"] for c in prop.get("anyOf", ()) if "const" in c]
        if options:
            entry["options"] = options
        fields.append(entry)
    return fields


def build_server(studio: Studio | None = None) -> MCPServer:
    """Create the MCP server. Tests pass a Studio bound to their own app."""
    local = studio or Studio()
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
            "verification in this session. Report the validation tier and the caveat with "
            "every result, and read model_limits before recommending a design. " + CAVEAT
        ),
    )

    @server.tool(title="List design families")
    async def list_families() -> dict[str, Any]:
        """List the Point design kinds, materials and processes, and the indexer families."""
        from flexure_designer_gen3.builder import indexer
        from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
        from flexure_designer_gen3.builder.materials import MATERIALS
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
        )

    @server.tool(title="Describe the brief fields")
    async def describe_brief() -> dict[str, Any]:
        """Fields, units, limits and defaults of the Point design brief, size and indexer."""
        from flexure_designer_gen3.builder import indexer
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
            json_schema={"point_design_brief": Brief.model_json_schema()},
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
        task = asyncio.ensure_future(local.post("/api/studio/verify", body, rename="brief"))
        start = time.monotonic()
        try:
            await ctx.report_progress(0, None, "Waiting for the local solver.")
            while True:
                done, _ = await asyncio.wait({task}, timeout=5)
                if done:
                    break
                elapsed = round(time.monotonic() - start)
                await ctx.report_progress(
                    elapsed, None, f"Verifying: {elapsed} s elapsed. Allow about a minute."
                )
        finally:
            if not task.done():
                task.cancel()
        candidate = _studio_candidate(task.result().json())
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
