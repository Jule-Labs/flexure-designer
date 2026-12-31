"""Open a selected design as editable Freeform geometry with no imported evidence."""

from copy import deepcopy
from typing import Any


def make_project(
    composition: dict[str, Any],
    brief: dict[str, Any],
    locked: list[str],
    revision: int,
    *,
    process: str = "wire_edm",
    design_id: str | None = None,
) -> dict[str, Any]:
    settings = {
        "tuning": {
            "objective": "force",
            "stroke": brief["stroke"],
            "ratio": brief["ratio"],
            "locked": list(locked),
        },
        "analysis": {"realizedProcess": process},
    }
    data = {
        "beamBrief": deepcopy(brief),
        "composition": deepcopy(composition),
        "source": {
            "kind": "freeform",
            "composition": deepcopy(composition),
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
