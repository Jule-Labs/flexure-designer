"""Small-angle response of a symmetric lamina emergent torsional joint (#30)."""

import argparse
import json
import math
from pathlib import Path

from .design_bench.oop_payload import rect_torsion_constant


def let_joint(
    *,
    torsion_length_mm: float,
    torsion_width_mm: float,
    bending_length_mm: float,
    bending_width_mm: float,
    thickness_mm: float,
    young_mpa: float,
    shear_mpa: float,
    moment_n_mm: float,
) -> dict:
    """Clamp one end and apply a signed pure fold moment at the other.

    Lengths are free spans of individual members. Widths lie in the sheet.
    Each of two identical parallel paths has a bending strip between two
    torsion bars. See Wilding (2011), Fig. 3.2 and Eqs. 3.1–3.3.
    """
    positive = (
        torsion_length_mm,
        torsion_width_mm,
        bending_length_mm,
        bending_width_mm,
        thickness_mm,
        young_mpa,
        shear_mpa,
    )
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (*positive, moment_n_mm)):
        raise ValueError("Supply finite numeric dimensions, moduli and moment.")
    if min(positive) <= 0:
        raise ValueError("Dimensions and moduli must be positive.")

    try:
        j = rect_torsion_constant(torsion_width_mm, thickness_mm)
        inertia = bending_width_mm * thickness_mm**3 / 12
        kt = shear_mpa * j / torsion_length_mm
        kb = young_mpa * inertia / bending_length_mm
        compliance = 1 / kt + 0.5 / kb
        stiffness = 1 / compliance
        branch = moment_n_mm / 2
        twist = branch / kt
        bend = branch / kb
        rotation = 2 * twist + bend
        fraction = (1 / kt) / compliance
    except ArithmeticError as exc:
        raise ValueError("Section or stiffness outside the numeric range.") from exc
    if not all(math.isfinite(x) and x > 0 for x in (kt, kb, stiffness)) or not math.isfinite(
        rotation
    ):
        raise ValueError("Non-finite or unresolved LET response.")
    return {
        "model": "Symmetric LET joint, linear rotational springs, small angles only",
        "torsion_stiffness_n_mm_per_rad": kt,
        "bending_stiffness_n_mm_per_rad": kb,
        "joint_stiffness_n_mm_per_rad": stiffness,
        "branch_moment_n_mm": branch,
        "reaction_n_mm": -moment_n_mm,
        "twist_per_bar_rad": twist,
        "bend_per_strip_rad": bend,
        "rotation_rad": rotation,
        "torsion_compliance_fraction": fraction,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("specimen", type=Path, help="LET dimensions, moduli and moment JSON")
    args = parser.parse_args()
    try:
        data = json.loads(args.specimen.read_text(encoding="utf-8"))
        print(json.dumps(let_joint(**data), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
