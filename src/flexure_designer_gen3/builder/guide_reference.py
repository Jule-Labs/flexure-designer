"""Independent linear beam check for the stock two-blade parallel guide.

This estimate assumes two identical, parallel, fixed-guided Euler--Bernoulli
beams move together with the stage. It is a small-stroke tangent estimate:
it omits geometric stiffening, shear deformation, joint compliance, and any
non-identical blade or stage motion. Inputs and dimensions are millimetres;
E is N/mm², so the resulting force is N.
"""

from __future__ import annotations

import math

from flexure_designer_gen3.builder.materials import material_E_mpa


def reference_force(comp, stroke_mm: float) -> float:
    """Return signed linear input force (N) for two identical guide blades.

    Validates that the composition has exactly two fixed-guided blades with
    matching length, in-plane thickness, out-of-plane thickness, and material.
    Material defaults to spring_steel, matching fixed_guided_blade lowering.
    """
    blades = [m for m in comp.modules if m.module_id == "fixed_guided_blade"]
    if len(blades) != 2:
        raise ValueError("reference requires exactly two fixed_guided_blade modules")
    dims = []
    for blade in blades:
        p = blade.parameters or {}
        length = float(p["length_mm"])
        t = float(p.get("thickness_mm", 0.5))
        h = float(p.get("out_of_plane_thickness_mm", 3.0))
        mat = p.get("material", "spring_steel")
        if not all(math.isfinite(v) and v > 0 for v in (length, t, h)):
            raise ValueError("blade dimensions must be finite and positive")
        dims.append((length, t, h, mat))
    if dims[0] != dims[1]:
        raise ValueError("reference requires identical blade dimensions and material")
    length, t, h, material = dims[0]
    # The stock blades end at the horizontal centreline of the stage.
    # Only the span below its lower edge is free to bend.
    stages = [m for m in comp.modules if m.instance_id == "moving_stage"]
    if len(stages) != 1 or any(
        b.rotation_deg != 90 or b.y_mm + length != stages[0].y_mm for b in blades
    ):
        raise ValueError("reference requires the stock parallel guide layout")
    span = length - stages[0].parameters["height_mm"] / 2
    if not span > 0:
        raise ValueError("reference requires a positive exposed span")
    E = material_E_mpa(material)
    inertia = h * t**3 / 12.0
    return 2.0 * 12.0 * E * inertia / span**3 * float(stroke_mm)
