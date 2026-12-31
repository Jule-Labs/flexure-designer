"""Open a selected design as editable Freeform geometry with no imported evidence."""

from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .builder.interface_points import Keepout


class _SavedTuning(BaseModel):
    """Native Tune flexures settings from Save JSON."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    objective: Literal["travel", "force", "stress", "drift", "rotation"] = "force"
    locked: list[str] = Field(default_factory=list)
    keepouts: list[Keepout] = Field(default_factory=list, max_length=32)
    min_web: float = Field(0.2, ge=0.05, le=2)
    range_pct: float = Field(25, ge=1, le=60)
    simpleModel: bool = False
    plateSearch: bool = False


def make_project(
    composition: dict[str, Any],
    brief: dict[str, Any],
    locked: list[str],
    revision: int,
    *,
    process: str = "wire_edm",
    design_id: str | None = None,
) -> dict[str, Any]:
    geometry = deepcopy(composition)
    tuning = geometry.pop("flexure_tuning", {})
    interface = geometry.pop("interface_brief", None)
    if not isinstance(tuning, dict) or set(tuning) - {"settings", "link", "coupled"}:
        raise ValueError("Invalid saved tuning settings.")
    if tuning.get("link") is not None or tuning.get("coupled") is not None:
        raise ValueError("Open linked stage files with Load JSON to retain stage constraints.")
    if interface is not None:
        points = interface.get("points") if isinstance(interface, dict) else None
        if not isinstance(points, dict) or not all(
            isinstance(points.get(key), dict) for key in ("a", "b", "input", "output")
        ):
            raise ValueError("Invalid saved interface points.")
    saved = tuning.get("settings", {})
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved tuning settings.")
    # The requested beam brief supplies the new stroke and ratio.
    options = _SavedTuning.model_validate(
        {k: v for k, v in saved.items() if k not in ("stroke", "ratio")}
    )
    tunable = {
        m["instance_id"]
        for m in geometry["modules"]
        if m["module_id"] in ("fixed_guided_blade", "notch_hinge")
    }
    missing_saved_locks = sorted(set(options.locked) - tunable)
    if missing_saved_locks:
        missing = ", ".join(missing_saved_locks)
        raise ValueError(
            f"Saved locks refer to missing or non-tunable modules: {missing}. "
            "Remove those IDs from saved tuning settings or restore the modules."
        )
    locks = list(dict.fromkeys([*options.locked, *locked]))
    if len(set(locked)) != len(locked) or not set(locks) <= tunable:
        raise ValueError("Use distinct guided blade or notch hinge instance IDs for locks.")
    settings = {
        "tuning": {
            "objective": "force",
            **options.model_dump(exclude_unset=True),
            "stroke": brief["stroke"],
            "ratio": brief["ratio"],
            "locked": locks,
        },
        "analysis": {"realizedProcess": process},
    }
    data = {
        "beamBrief": deepcopy(brief),
        "composition": geometry,
        "interfaceBrief": interface,
        "source": {
            "kind": "freeform",
            "composition": deepcopy(geometry),
            "interfaceBrief": deepcopy(interface),
            "settings": deepcopy(settings),
            "beamBrief": deepcopy(brief),
        },
        "settings": settings,
    }
    return {
        "format": "flexure-designer-project",
        "version": 1,
        "units": "mm",
        "name": f"Freeform · {design_id}" if design_id else "Parallel guide proposals",
        "active": 0,
        "designs": [
            {
                "id": 0,
                "route": "/builder",
                "label": f"{design_id or 'Selected guide'} · revision {revision}",
                "parentId": None,
                "data": data,
            }
        ],
    }
