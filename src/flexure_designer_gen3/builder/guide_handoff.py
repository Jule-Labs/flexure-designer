"""Export or check a nominal guide DXF against a fresh Studio verification."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from shapely.geometry import Point, Polygon

from . import studio
from .export import geometry_to_dxf_bytes
from .fabrication import default_mounting_holes
from .guide_dxf import read_plate


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous fields before a JSON decoder can discard an earlier value."""
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate JSON field {key!r} in guide handoff.")
        fields[key] = value
    return fields


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)


def load_guide(path: Path) -> studio.Selection:
    project = _read_json(path)
    if (
        not isinstance(project, dict)
        or project.get("format") != "flexure-designer-studio"
        or isinstance(project.get("version"), bool)
        or project.get("version") != 1
    ):
        raise ValueError("Expected a version 1 Studio project.")
    size = project.get("size")
    if not isinstance(size, dict) or "spec" in size:
        raise ValueError("Save the selected guide size first.")
    selection = studio.Selection(spec=project.get("spec"), **size)
    if selection.spec.family != "guide":
        raise ValueError("Only Studio guides are supported.")
    return selection


def _metadata(selection: studio.Selection) -> dict:
    spec = selection.spec
    design = selection.model_dump(mode="json")
    canonical = json.dumps(design, sort_keys=True, separators=(",", ":"), allow_nan=False)
    comp = selection.build()
    holes = comp.mounting_holes or default_mounting_holes(comp)
    return {
        "format": "flexure-guide-handoff-v1",
        "revision": hashlib.sha256(canonical.encode()).hexdigest(),
        "selection": design,
        "units": "mm",
        "frame": "XY, lower-left origin, +X right, +Y up, +Z through stock",
        "thickness_mm": selection.depth,
        "material_id": spec.material_id,
        "process": spec.process,
        "mounting_holes_mm": [{"x": h.x_mm, "y": h.y_mm, "diameter": h.diameter_mm} for h in holes],
        "kerf": "Nominal outline. Apply compensation once in downstream CAM.",
        "verification": {
            "status": "pass",
            "scope": "Studio full beam and plate checks against the saved brief at positive stroke",
            "stroke_mm": spec.stroke,
            "excludes": ["physical validation", "fatigue life", "machine setup"],
        },
    }


def _check_mounting_holes(imported: Polygon, holes: list[dict]) -> None:
    """Match nominal holes directly to DXF openings, independently of the plate."""
    openings = [Polygon(ring) for ring in imported.interiors]
    for hole in holes:
        x, y, diameter = hole["x"], hole["y"], hole["diameter"]
        # The nominal Studio DXF uses 32 straight segments per quadrant.
        expected = Point(x, y).buffer(diameter / 2, quad_segs=32)
        for index, opening in enumerate(openings):
            if opening.equals(expected):
                openings.pop(index)
                break
        else:
            raise ValueError(
                f"DXF needs a distinct mounting hole at ({x:g}, {y:g}) mm "
                f"with diameter {diameter:g} mm."
            )


def handoff(selection: studio.Selection, directory: Path, *, check: bool = False) -> dict:
    """Never use imported metadata as authorization to export or as proof of a pass."""
    if selection.spec.family != "guide":
        raise ValueError("Only Studio guides are supported.")
    manifest = directory / "manifest.json"
    drawing = directory / "guide.dxf"
    metadata = _metadata(selection)
    if check:
        saved = _read_json(manifest)
        if not isinstance(saved, dict) or saved.get("units") != "mm":
            raise ValueError("Expected explicit mm units in manifest.")
        if saved.get("revision") != metadata["revision"]:
            raise ValueError("Project revision differs from the handoff.")
        data = drawing.read_bytes()
        expected = {**metadata, "dxf_sha256": hashlib.sha256(data).hexdigest()}
        # Compare JSON types too. Python dictionary equality accepts True as 1.
        serialized = json.dumps(saved, sort_keys=True, allow_nan=False)
        if serialized != json.dumps(expected, sort_keys=True):
            raise ValueError("Manifest or DXF differs from the handoff.")
    elif directory.exists():
        raise ValueError("Choose a new directory for the handoff.")

    result, plate = studio.verify(selection)
    if not result["verified"] or result["status"] != "pass":
        raise ValueError(f"Full verification did not pass ({result['status']}).")
    if not check:
        data = geometry_to_dxf_bytes(plate)
    imported = read_plate(data)
    if not imported.equals(plate):
        raise ValueError("DXF outline or cutouts differ from the verified guide.")
    _check_mounting_holes(imported, metadata["mounting_holes_mm"])
    metadata["dxf_sha256"] = hashlib.sha256(data).hexdigest()
    if not check:
        directory.mkdir(parents=True)
        drawing.write_bytes(data)
        text = json.dumps(metadata, allow_nan=False, indent=2)
        manifest.write_text(text + "\n", encoding="utf-8")
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "check"))
    parser.add_argument("project", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        info = handoff(load_guide(args.project), args.directory, check=args.action == "check")
    except (OSError, ValueError, ArithmeticError) as exc:
        parser.error(str(exc))
    print(f"Verified guide {info['revision']} · {info['thickness_mm']} mm · {args.directory}")


if __name__ == "__main__":
    main()
