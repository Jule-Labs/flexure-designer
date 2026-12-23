"""Linear Freeform force sweep with one frictionless output stop (#29)."""

import argparse
import json
import math
import re
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from scipy.linalg import cho_factor, cho_solve

from flexure_designer_gen3.nonlinear_compiler import (
    get_pivot_grounded_dofs,
    get_pivot_moment_springs,
)
from flexure_designer_gen3.nonlinear_linear_solve import LinearSolveError, _assemble

from .composition import Composition, composition_from_dict
from .freeform_seed import validated_frame
from .lowering import LoweredModel


def _compliance(frame: LoweredModel) -> list[list[float]]:
    """Condense the mounted frame to input and output translations in mm/N."""
    fixed = set(frame.fixed_dofs).union(get_pivot_grounded_dofs(frame.model))
    if frame.input_dof in fixed or frame.output_dof in fixed:
        raise ValueError("Both input and output axes must be free before contact.")
    try:
        stiffness, dofs, _ = _assemble(frame.model, get_pivot_moment_springs(frame.model))
        free = np.ones(len(stiffness), dtype=bool)
        for node, axis in fixed:
            free[dofs[node][axis]] = False
        # Separate columns also handle coincident input and output ports.
        loads = np.zeros((len(stiffness), 2))
        for column, (node, axis) in enumerate((frame.input_dof, frame.output_dof)):
            loads[dofs[node][axis], column] = 1
        factor = cho_factor(stiffness[np.ix_(free, free)])
        rhs = loads[free]
        compliance = rhs.T @ cho_solve(factor, rhs)
    except (LinearSolveError, np.linalg.LinAlgError, ValueError) as exc:
        raise ValueError(f"Cannot solve the free frame: {exc}") from exc
    if not np.isfinite(compliance).all() or min(compliance.diagonal()) <= 0:
        raise ValueError("Expected finite positive drive and stop compliances.")
    return compliance.tolist()


def stop_sweep(
    comp: Composition, *, forces_n: Iterable[float], gap_mm: float, direction: int = 1
) -> dict:
    """Apply signed input forces in order. The stop bounds direction * output <= gap.

    Reaction is the signed force exerted on the mechanism along the output
    axis. Each point is static and reversible. There is no adhesion or friction.
    """
    if type(direction) is not int or direction not in (-1, 1):
        raise ValueError("Stop direction must be +1 or -1.")
    if isinstance(gap_mm, bool) or not math.isfinite(gap_mm) or gap_mm < 0:
        raise ValueError("Stop gap must be finite and nonnegative.")
    if len({a.id for a in comp.anchors}) != len(comp.anchors):
        raise ValueError("Anchor IDs must be unique.")
    frame = validated_frame(comp)
    (drive, feedback), (transfer, local) = _compliance(frame)
    points = []
    for force in forces_n:
        if isinstance(force, bool) or not math.isfinite(force):
            raise ValueError("Input forces must be finite numbers.")
        free = transfer * force
        approach = direction * free
        # At first touch the stop carries no load. Use only a relative
        # tolerance so small positive gaps do not disappear at zero load.
        # The assembled frame solve accumulates roundoff (about 7e-10
        # relative at 30 elements per half of the example cantilever).
        if math.isclose(approach, gap_mm, rel_tol=1e-8):
            state, reaction, output = "touching", 0.0, direction * gap_mm
        elif approach > gap_mm:
            state = "loaded"
            output = direction * gap_mm
            reaction = (output - free) / local
        else:
            state, reaction, output = "open", 0.0, free
        travel = drive * force + feedback * reaction
        remaining = gap_mm - direction * output
        if not all(map(math.isfinite, (free, reaction, travel, remaining))):
            raise ValueError("Nonfinite response for the requested load.")
        points.append(
            {
                "force_n": float(force),
                "free_output_mm": free,
                "input_mm": travel,
                "output_mm": output,
                "reaction_n": reaction,
                "remaining_gap_mm": remaining,
                "state": state,
            }
        )
    if not points:
        raise ValueError("Supply at least one input force.")
    return {
        "model": "linear-in-plane-frictionless-stop",
        "input_id": frame.input_anchor_id,
        "input_axis": "xy"[frame.input_dof[1]],
        "output_id": next(a.id for a in comp.anchors if a.role == "output"),
        "output_axis": "xy"[frame.output_dof[1]],
        "gap_mm": gap_mm,
        "direction": direction,
        "points": points,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    # argparse otherwise treats negative exponent notation (e.g. -1e-3)
    # as an option rather than as one of the float arguments.
    parser._negative_number_matcher = re.compile(
        r"^-(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$"
    )
    parser.add_argument("composition", type=Path, help="Freeform composition JSON")
    parser.add_argument("--gap-mm", required=True, type=float)
    parser.add_argument("--direction", choices=(-1, 1), type=int, default=1)
    parser.add_argument("--forces-n", required=True, type=float, nargs="+")
    args = parser.parse_args()
    try:
        data = json.loads(args.composition.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("kind") != "builder_composition":
            raise ValueError("Supply a Freeform composition JSON file.")
        report = stop_sweep(
            composition_from_dict(data),
            forces_n=args.forces_n,
            gap_mm=args.gap_mm,
            direction=args.direction,
        )
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
