"""Small-displacement response of a radial ortho-planar spring (#30)."""

import argparse
import json
import math
from pathlib import Path

from .design_bench.oop_payload import rect_torsion_constant


def radial_response(
    *,
    legs: int,
    length_mm: float,
    hub_radius_mm: float,
    width_mm: float,
    depth_mm: float,
    E_mpa: float,
    nu: float,
    force_n: float,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    clamp_index: int | None = None,
) -> dict:
    """Apply a signed Z force to a rigid hub on equally spaced, outer-clamped legs.

    The free span starts at the hub attachment radius. Width lies in the
    sheet and depth runs along Z. Offsets are measured from the hub centre.
    Request one clamp reaction by zero-based index, counterclockwise from +X.
    Forces and moments act on the spring at the outer clamp in global axes.
    """
    if type(legs) is not int or legs < 3:
        raise ValueError("Use at least three equally spaced legs.")
    if clamp_index is not None and (type(clamp_index) is not int or not 0 <= clamp_index < legs):
        raise ValueError("clamp_index must be an integer from zero through legs minus one.")
    dimensions = (length_mm, hub_radius_mm, width_mm, depth_mm, E_mpa)
    if any(
        type(v) not in (int, float) or not math.isfinite(v)
        for v in (*dimensions, force_n, x_mm, y_mm, nu)
    ):
        raise ValueError("Supply finite numeric dimensions, properties and loads.")
    if min(dimensions) <= 0 or not -1 < nu < 0.5:
        raise ValueError("Use positive dimensions and modulus with -1 < nu < 0.5.")
    # A point on the circle can round one float above the supplied radius.
    if math.hypot(x_mm, y_mm) > math.nextafter(hub_radius_mm, math.inf):
        raise ValueError("The load must lie inside or on the attachment circle.")
    if width_mm >= 2 * hub_radius_mm * math.tan(math.pi / legs):
        raise ValueError("Adjacent leg roots touch or overlap at the hub.")

    # Shear and bending compliances add for fixed-guided translation.
    shear = E_mpa / (2 * (1 + nu))
    ei = E_mpa * width_mm * depth_mm**3 / 12
    shear_area = (5 / 6) * width_mm * depth_mm
    bending = length_mm**3 / (12 * ei)
    shearing = length_mm / (shear * shear_area)
    k_leg = 1 / (bending + shearing)
    k_z = legs * k_leg

    # For rocking, a leg sees twist about its radius and bending about its
    # tangent. Summing squared direction cosines gives N/2 for each term.
    twist = shear * rect_torsion_constant(width_mm, depth_mm) / length_mm
    lever = hub_radius_mm + length_mm / 2
    k_tilt = legs / 2 * (twist + ei / length_mm + k_leg * lever**2)
    center = force_n / k_z
    rx = force_n * y_mm / k_tilt
    ry = -force_n * x_mm / k_tilt
    load = center + rx * y_mm - ry * x_mm
    if not all(math.isfinite(v) for v in (k_z, k_tilt, center, rx, ry, load)):
        raise ValueError("Nonfinite spring response. Check the dimensions and load.")
    response: dict[str, object] = {
        "model": "linear-radial-beam",
        "legs": legs,
        "length_mm": length_mm,
        "hub_radius_mm": hub_radius_mm,
        "width_mm": width_mm,
        "depth_mm": depth_mm,
        "E_mpa": E_mpa,
        "nu": nu,
        "force_n": force_n,
        "x_mm": x_mm,
        "y_mm": y_mm,
        "k_z_n_per_mm": k_z,
        "k_tilt_nmm_per_rad": k_tilt,
        "center_z_mm": center,
        "rx_rad": rx,
        "ry_rad": ry,
        "load_z_mm": load,
        "center_shear_fraction": shearing / (bending + shearing),
    }

    if clamp_index is not None:
        angle = math.tau * clamp_index / legs
        c, s = math.cos(angle), math.sin(angle)
        radial = rx * c + ry * s
        tangent = -rx * s + ry * c
        # The hub end translates by center - r*tangent. Its rotation
        # contributes another half-span to the shear displacement.
        fz = -k_leg * (center - lever * tangent)
        mr = -twist * radial
        mt = length_mm / 2 * fz - ei / length_mm * tangent
        reaction = {
            "x_mm": (hub_radius_mm + length_mm) * c,
            "y_mm": (hub_radius_mm + length_mm) * s,
            "fz_n": fz,
            "mx_nmm": mr * c - mt * s,
            "my_nmm": mr * s + mt * c,
        }
        if not all(math.isfinite(value) for value in reaction.values()):
            raise ValueError("Nonfinite clamp reaction. Check the dimensions and load.")
        response["clamp_reaction"] = {"index": clamp_index, **reaction}
    return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "specimen", type=Path, help="Radial spring dimensions, material and load JSON"
    )
    args = parser.parse_args()
    try:
        data = json.loads(args.specimen.read_text(encoding="utf-8"))
        print(json.dumps(radial_response(**data), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
