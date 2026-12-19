"""Curated editable examples. Each preview uses the same source as its editor."""

import json
from functools import lru_cache
from pathlib import Path

from . import studio
from .composition import composition_from_dict, composition_to_dict

ROOT = Path(__file__).resolve().parents[1] / "static" / "library"

# Key, title, function, stock/process, evidence, expected motion, limitation, original PR.
ENTRIES = (
    (
        "guide-6061-laser",
        "Parallel guide",
        "Translation",
        "Laser",
        "Plate",
        "Move 1 mm along Y with a folded return.",
        "3 mm 6061-T6. Recheck before export.",
        13,
    ),
    (
        "folded-reducer",
        "Folded reducer",
        "Transmission",
        "Wire EDM",
        "Beam",
        "Reduce 1 mm of input to about 67 µm.",
        "Two lever stages. Check drift at full stroke.",
        None,
    ),
    (
        "double-parallelogram-3mm-6061",
        "Double parallelogram",
        "Translation",
        "Laser",
        "Beam",
        "Translate along X with a folded second stage.",
        "Static estimate only. Review fatigue.",
        32,
    ),
    (
        "watt-straight-line-3mm-6061",
        "Watt linkage",
        "Translation",
        "Laser",
        "Beam",
        "Guide the coupler midpoint along X.",
        "Near-straight motion over a limited stroke.",
        33,
    ),
    (
        "roberts-straight-line-3mm-6061",
        "Roberts linkage",
        "Translation",
        "Laser",
        "Beam",
        "Translate the apex of a triangular coupler.",
        "Check lateral travel and hinge stress.",
        34,
    ),
    (
        "printed-parallel-guide-petg",
        "Printed guide",
        "Translation",
        "FDM",
        "Experimental",
        "Guide a shuttle along X on two blades.",
        "10 mm depth exceeds the blade validation range.",
        42,
    ),
    (
        "printed-serpentine-spring-petg",
        "Serpentine spring",
        "Spring",
        "FDM",
        "Experimental",
        "Deflect a folded spring along Y.",
        "10 mm depth exceeds the blade validation range.",
        43,
    ),
    (
        "printed-cross-pivot-petg",
        "Cross-spring pivot",
        "Rotation",
        "FDM",
        "Experimental",
        "Rotate an arm about crossed leaves.",
        "Check the fused crossing and printed properties.",
        44,
    ),
    (
        "indexer-2-3mm-6061",
        "Three-position indexer",
        "Switching",
        "Laser",
        "Unresolved",
        "Step a shuttle between three positions.",
        "Plate check: 3 mm passes, 2 mm misses the up return force.",
        19,
    ),
)


def catalogue():
    return [
        dict(
            zip(
                ("key", "title", "family", "process", "evidence", "motion", "limit", "pr"),
                row,
                strict=True,
            )
        )
        for row in ENTRIES
    ]


@lru_cache(maxsize=len(ENTRIES))
def example(key):
    """Only bundled, enumerated designs may be requested. Never reuse saved verdicts."""
    entry = next((e for e in catalogue() if e["key"] == key), None)
    if entry is None:
        raise KeyError(key)
    file = json.loads((ROOT / f"{key}.flexure.json").read_text(encoding="utf-8"))
    process = {"Laser": "laser", "Wire EDM": "wire_edm", "FDM": "fdm"}[entry["process"]]
    if file["format"] == "flexure-designer-studio":
        selection = studio.Selection(spec=file["spec"], **file["size"])
        comp = selection.build()
        stroke = selection.spec.stroke
        data = {"composition": composition_to_dict(comp)}
        data["source"] = {
            "kind": "studio",
            "composition": data["composition"],
            "pointSource": {
                "name": entry["title"],
                "brief": file["spec"],
                "selection": file["size"],
            },
        }
        tuning = {
            "stroke": stroke,
            "ratio": selection.spec.ratio,
            "min_web": studio._PROCESS_FLOOR_MM[process],
        }
    else:
        data = file["designs"][0]["data"]
        if data.get("forceStudy", {}).get("indexer"):
            return {"project": file, **_indexer_preview(data["forceStudy"]["indexer"])}
        comp = composition_from_dict(data["composition"])
        stroke = next(a.max_stroke_mm for a in comp.anchors if a.role == "input")
        tuning = {"stroke": min(stroke, 2), "min_web": studio._PROCESS_FLOOR_MM[process]}
        data["source"] = {"kind": "example", "composition": data["composition"]}
    technique = {"laser": "slot_plate_laser", "wire_edm": "slot_plate_edm", "fdm": "fdm"}[process]
    data["settings"] = {
        "analysis": {"fields": {"fab-technique": technique}, "realizedProcess": process},
        "tuning": tuning,
    }
    data["source"]["settings"] = data["settings"]
    data["source"]["libraryKey"] = key
    preview = studio._motion(comp, stroke)
    if not preview:
        raise ValueError("Beam preview unavailable.")
    return {
        "data": data,
        "preview": preview,
        "stroke": stroke,
        "model": "Linear beam",
        "brief": file if file["format"] == "flexure-designer-studio" else None,
    }


def _indexer_preview(settings):
    from . import indexer, indexer_outline

    request = indexer.Request(**settings)
    geometry = indexer.size(request)
    sweep = indexer.solve(geometry, request.brief, 16)
    mid = len(sweep.poses) // 2
    end = min(
        range(mid, len(sweep.poses)),
        key=lambda i: abs(sweep.positions[i][0] - request.brief.pitch_mm),
    )

    def rings(i):
        return [part["polygon"] for part in indexer_outline.pose(geometry, *sweep.poses[i])]

    return {
        "preview": {"rest": rings(mid), "end": rings(end)},
        "stroke": sweep.positions[end][0],
        "model": "Indexer beam",
    }
