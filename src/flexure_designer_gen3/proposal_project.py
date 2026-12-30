"""Open a selected guide as editable Freeform geometry with no imported evidence."""

from copy import deepcopy


def make_project(composition: dict, brief: dict, locked: list[str], revision: int) -> dict:
    settings = {
        "tuning": {
            "objective": "force",
            "stroke": brief["stroke"],
            "ratio": brief["ratio"],
            "locked": list(locked),
        },
        "analysis": {"realizedProcess": "wire_edm"},
    }
    data = {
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
        "name": "Parallel guide proposals",
        "active": 0,
        "designs": [
            {
                "id": 0,
                "route": "/builder",
                "label": f"Selected guide · revision {revision}",
                "parentId": None,
                "data": data,
            }
        ],
    }
